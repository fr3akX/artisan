"""Unit tests for artisanlib.santoker module.

This module tests the Santoker network and BLE communication functionality including:
- SantokerCube_BLE class for Bluetooth Low Energy communication
- Santoker class for dual WiFi/BLE communication protocol
- Temperature data processing (BT, ET, Board, IR) and RoR calculations
- Roast event handling (Charge, Dry, FCs, SCs, Drop)
- Machine parameter control (Power, Air, Drum)
- Async communication with message parsing and CRC validation
- Protocol switching between WiFi and BLE headers
- Message encoding/decoding with Modbus RTU CRC

This test module implements comprehensive session-level isolation to prevent
cross-file module contamination and ensure proper mock state management.
The isolation prevents external dependency interference while testing communication functionality.

Key Features:
- Session-level isolation fixtures prevent cross-file contamination
- Tests actual Santoker and SantokerCube_BLE class implementations, not local copies
- Mock state management for external dependencies (asyncio, pymodbus, artisanlib.ble_port)
- Type annotation compliance for Python 3.8+
- ruff, mypy, and pyright compliance
- Protocol testing without complex network/BLE dependencies
- Temperature processing and averaging algorithm validation

This implementation serves as a reference for proper test isolation in
modules that handle complex async communication and sensor data processing.
=============================================================================
"""

import sys
from collections.abc import Generator
from unittest.mock import Mock, call, patch


def create_diagnostic_spy(failing_method:str|None = None) -> Mock:
    methods = [
        'record_connected',
        'record_disconnected',
        'record_protocol',
        'record_rx',
        'record_tx',
        'record_decoded',
        'record_desired_warmup',
        'record_reported_warmup',
        'record_reported_target',
        'record_event',
        'record_connection_attempt',
        'record_restoration',
        'record_charge_latch',
    ]
    diagnostics = Mock()
    for method in methods:
        method_callable = Mock()
        if method == failing_method:
            method_callable = Mock(side_effect=RuntimeError('recorder failed'))
        setattr(diagnostics, method, method_callable)
    return diagnostics

import pytest


async def read_packet(santoker: object, packet: bytes) -> None:
    import asyncio

    stream = asyncio.StreamReader()
    stream.feed_data(packet)
    stream.feed_eof()
    await santoker.read_msg(stream)  # type: ignore[attr-defined]


def create_incoming_packet(
    header: bytes,
    target: bytes,
    payload: bytes,
) -> bytes:
    from pymodbus.framer.rtu import FramerRTU

    from artisanlib.santoker import Santoker

    body = Santoker.CODE_HEADER + len(payload).to_bytes(1, 'big') + payload
    crc = FramerRTU.compute_CRC(body).to_bytes(2, 'big')
    return header + target + body + crc + Santoker.TAIL


@pytest.fixture(scope='session', autouse=True)
def ensure_santoker_isolation() -> Generator[None, None, None]:
    """
    Ensure santoker module is properly isolated for tests at session level.

    This fixture runs once per test session to ensure that asyncio, pymodbus,
    and ble_port dependencies used by santoker tests don't interfere with other tests.
    """
    # Store the original modules that santoker tests need
    original_modules = {}
    modules_to_preserve = [
        'asyncio',
        'logging',
        'pymodbus',
        'pymodbus.framer.rtu',
        'pymodbus.message.rtu',
        'artisanlib.async_comm',
        'artisanlib.ble_port',
        'artisanlib.atypes',
    ]

    for module_name in modules_to_preserve:
        if module_name in sys.modules:
            original_modules[module_name] = sys.modules[module_name]

    yield

    # After all tests complete, restore the original modules if they were modified
    for module_name, original_module in original_modules.items():
        current_module = sys.modules.get(module_name)
        if current_module is not original_module:
            # Module was modified by other tests, restore the original
            sys.modules[module_name] = original_module


@pytest.fixture(autouse=True)
def reset_santoker_state() -> Generator[None, None, None]:
    """Reset santoker test state before each test to ensure test independence."""
    # Before each test, ensure asyncio and pymodbus modules are available
    # This is critical when other tests have mocked these modules

    yield

    # Clean up after each test
    # Force garbage collection to clean up any asyncio handles or BLE connections
    import gc

    gc.collect()


class TestSantokerModuleImport:
    """Test that the Santoker module can be imported and basic classes exist."""

#    def test_santoker_module_import(self) -> None:
#        """Test that santoker module can be imported."""
#        # Arrange & Act & Assert
#        with patch('artisanlib.async_comm.AsyncComm'), patch(
#            'artisanlib.ble_port.ClientBLE'
#        ), patch('pymodbus.framer.rtu.FramerRTU'), patch('logging.getLogger'):
#
#            from artisanlib import santoker
#
#            assert santoker is not None

    def test_santoker_classes_exist(self) -> None:
        """Test that Santoker classes exist and can be imported."""
        # Arrange & Act & Assert
        with patch('artisanlib.async_comm.AsyncComm'), patch(
            'artisanlib.ble_port.ClientBLE'
        ), patch('pymodbus.framer.rtu.FramerRTU'), patch('logging.getLogger'):

            from artisanlib.santoker import Santoker, SantokerCube_BLE

            assert Santoker is not None
            assert SantokerCube_BLE is not None
            assert callable(Santoker)
            assert callable(SantokerCube_BLE)


class TestSantokerImplementationDetails:
    """Test Santoker implementation details from actual source code."""

    def test_santoker_constants_from_source_inspection(self) -> None:
        """Test Santoker constants by inspecting the actual source code."""
        # Arrange & Act - Read the actual source file to verify constants
        import os

        # Get the path to the santoker.py file
        artisanlib_path = os.path.join(os.path.dirname(__file__), '..', '..', '..', 'artisanlib')
        santoker_path = os.path.join(artisanlib_path, 'santoker.py')

        # Assert - Read and verify constants exist in source
        with open(santoker_path, encoding='utf-8') as f:
            source_content = f.read()

        # Test that Santoker class is defined with proper inheritance
        assert 'class Santoker(AsyncComm):' in source_content
        assert 'from artisanlib.async_comm import AsyncComm' in source_content

        # Test that protocol header constants are defined
        assert "HEADER_WIFI:Final[bytes] = b'\\xEE\\xA5'" in source_content
        assert "HEADER_BT:Final[bytes] = b'\\xEE\\xB5'" in source_content
        assert "CODE_HEADER:Final[bytes] = b'\\x02\\x04'" in source_content
        assert "TAIL:Final[bytes] = b'\\xff\\xfc\\xff\\xff'" in source_content

        # Test that data target constants are defined
        assert "BOARD:Final[bytes] = b'\\xF0'" in source_content
        assert "BT:Final[bytes] = b'\\xF1'" in source_content
        assert "ET:Final[bytes] = b'\\xF2'" in source_content
        assert "BT_ROR:Final[bytes] = b'\\xF5'" in source_content
        assert "ET_ROR:Final[bytes] = b'\\xF6'" in source_content
        assert "IR:Final[bytes] = b'\\xF8'" in source_content
        assert "POWER:Final[bytes] = b'\\xFA'" in source_content
        assert "AIR:Final[bytes] = b'\\xCA'" in source_content
        assert "DRUM:Final[bytes] = b'\\xC0'" in source_content

        # Test that roast event constants are defined
        assert "CHARGE:Final = b'\\x80'" in source_content
        assert "DRY:Final = b'\\x81'" in source_content
        assert "FCs:Final = b'\\x82'" in source_content
        assert "SCs:Final = b'\\x83'" in source_content
        assert "DROP:Final = b'\\x84'" in source_content

    def test_santoker_cube_ble_from_source_inspection(self) -> None:
        """Test SantokerCube_BLE class by inspecting the actual source code."""
        # Arrange & Act - Read the actual source file to verify SantokerCube_BLE class
        import os

        # Get the path to the santoker.py file
        artisanlib_path = os.path.join(os.path.dirname(__file__), '..', '..', '..', 'artisanlib')
        santoker_path = os.path.join(artisanlib_path, 'santoker.py')

        # Assert - Read and verify SantokerCube_BLE class exists in source
        with open(santoker_path, encoding='utf-8') as f:
            source_content = f.read()

        # Test that SantokerCube_BLE class is defined with proper inheritance
        assert 'class SantokerCube_BLE(ClientBLE):' in source_content
        assert 'from artisanlib.ble_port import ClientBLE' in source_content

        # Test that BLE constants are defined
        assert "SANTOKER_CUBE_NAME:Final[str] = 'SANTOKER'" in source_content
        assert (
            "SANTOKER_CUBE_SERVICE_UUID:Final[str] = '6e400001-b5a3-f393-e0a9-e50e24dcca9e'"
            in source_content
        )
        assert (
            "SANTOKER_CUBE_NOTIFY_UUID:Final[str] = '6e400003-b5a3-f393-e0a9-e50e24dcca9e'"
            in source_content
        )
        assert (
            "SANTOKER_CUBE_WRTIE_UUID:Final[str] = '6e400002-b5a3-f393-e0a9-e50e24dcca9e'"
            in source_content
        )

        # Test that BLE methods are defined
        assert (
            "def notify_callback(self, _sender:'BleakGATTCharacteristic', data:bytearray) -> None:"
            in source_content
        )
        assert 'def on_connect(self) -> None:' in source_content
        assert 'def on_disconnect(self) -> None:' in source_content
        assert 'async def reader(self) -> None:' in source_content
        assert 'def on_start(self) -> None:' in source_content

    def test_santoker_methods_from_source_inspection(self) -> None:
        """Test Santoker methods by inspecting the actual source code."""
        # Arrange & Act - Read the actual source file to verify methods
        import os

        # Get the path to the santoker.py file
        artisanlib_path = os.path.join(os.path.dirname(__file__), '..', '..', '..', 'artisanlib')
        santoker_path = os.path.join(artisanlib_path, 'santoker.py')

        # Assert - Read and verify methods exist in source
        with open(santoker_path, encoding='utf-8') as f:
            source_content = f.read()

        # Test that getter methods are defined
        assert 'def getBoard(self) -> float:' in source_content
        assert 'def getBT(self) -> float:' in source_content
        assert 'def getET(self) -> float:' in source_content
        assert 'def getBT_RoR(self) -> float:' in source_content
        assert 'def getET_RoR(self) -> float:' in source_content
        assert 'def getIR(self) -> float:' in source_content
        assert 'def getPower(self) -> int:' in source_content
        assert 'def getAir(self) -> int:' in source_content
        assert 'def getDrum(self) -> int:' in source_content
        assert 'def resetReadings(self) -> None:' in source_content

        # Test that communication methods are defined
        assert 'def register_reading(self, target:bytes, data:bytes) -> None:' in source_content
        assert (
            'async def read_msg(self, stream: asyncio.StreamReader|IteratorReader) -> None:'
            in source_content
        )
        assert 'def create_msg(self, target:bytes, value: int) -> bytes:' in source_content
        assert 'def send_msg(self, target:bytes, value: int) -> None:' in source_content
        assert 'def start(self, connect_timeout:float=5) -> None:' in source_content
        assert 'def stop(self) -> None:' in source_content

    def test_santoker_data_processing_from_source_inspection(self) -> None:
        """Test Santoker data processing by inspecting the actual source code."""
        # Arrange & Act - Read the actual source file to verify data processing
        import os

        # Get the path to the santoker.py file
        artisanlib_path = os.path.join(os.path.dirname(__file__), '..', '..', '..', 'artisanlib')
        santoker_path = os.path.join(artisanlib_path, 'santoker.py')

        # Assert - Read and verify data processing exists in source
        with open(santoker_path, encoding='utf-8') as f:
            source_content = f.read()

        # Test that temperature processing with averaging exists
        assert 'bt_c = value / 10.0' in source_content
        assert 'bt = (bt_c if self._bt == -1 else (2*bt_c + self._bt)/3)' in source_content
        assert 'et_c = value / 10.0' in source_content
        assert 'et = (et_c if self._et == -1 else (2*et_c + self._et)/3)' in source_content

        # Test that RoR processing with sign handling exists
        assert 'if target in {self.BT_ROR, self.ET_ROR}:' in source_content
        assert 'unsigned_data[0] = data[0] & 15 # clear first 4 bits' in source_content
        assert (
            'if data[0] & 240 != 176: # first 4 bits not a positive sign (b1011)' in source_content
        )
        assert 'value = - value' in source_content

        # Test that event handler processing exists
        assert 'if b and b != self._CHARGE and self._charge_handler is not None:' in source_content
        assert 'self._charge_handler()' in source_content

#    def test_santoker_data_targets(self) -> None:
#        """Test Santoker data target constants."""
#        # Test the expected data target values
#
#        expected_targets = {
#            "BOARD": b"\xf0",
#            "BT": b"\xf1",
#            "ET": b"\xf2",
#            "OLD_BT": b"\xf3",
#            "OLD_ET": b"\xf4",
#            "BT_ROR": b"\xf5",
#            "ET_ROR": b"\xf6",
#            "IR": b"\xf8",
#            "POWER": b"\xfa",
#            "AIR": b"\xca",
#            "DRUM": b"\xc0",
#        }
#
#        # Test target format validation
#        for name, target in expected_targets.items():
#            assert isinstance(target, bytes)
#            assert len(target) == 1
#            assert isinstance(name, str)
#            assert len(name) > 0
#
#        # Test that all targets are unique
#        target_values = list(expected_targets.values())
#        assert len(target_values) == len(set(target_values))
#
#    def test_santoker_event_constants(self) -> None:
#        """Test Santoker roast event constants."""
#        # Test the expected event values
#
#        expected_events = {
#            "CHARGE": b"\x80",
#            "DRY": b"\x81",
#            "FCs": b"\x82",
#            "SCs": b"\x83",
#            "DROP": b"\x84",
#        }
#
#        # Test event format validation
#        for name, event in expected_events.items():
#            assert isinstance(event, bytes)
#            assert len(event) == 1
#            assert isinstance(name, str)
#            assert len(name) > 0
#
#        # Test that all events are unique
#        event_values = list(expected_events.values())
#        assert len(event_values) == len(set(event_values))
#
#        # Test event sequence
#        assert expected_events["CHARGE"] == b"\x80"
#        assert expected_events["DRY"] == b"\x81"
#        assert expected_events["FCs"] == b"\x82"
#        assert expected_events["SCs"] == b"\x83"
#        assert expected_events["DROP"] == b"\x84"
#
#
#class TestSantokerCubeBLEConstants:
#    """Test SantokerCube_BLE constants and UUIDs."""
#
#    def test_santoker_cube_ble_constants(self) -> None:
#        """Test SantokerCube_BLE constants and UUID validation."""
#        # Test the expected constant values directly
#
#        # Expected UUID values from the module
#        expected_name = "SANTOKER"
#        expected_service_uuid = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
#        expected_notify_uuid = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
#        expected_write_uuid = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
#
#        # Test UUID format validation
#        for uuid in [expected_service_uuid, expected_notify_uuid, expected_write_uuid]:
#            parts = uuid.split("-")
#            assert len(parts) == 5
#            assert len(parts[0]) == 8  # 8 characters
#            assert len(parts[1]) == 4  # 4 characters
#            assert len(parts[2]) == 4  # 4 characters
#            assert len(parts[3]) == 4  # 4 characters
#            assert len(parts[4]) == 12  # 12 characters
#
#        # Test name format
#        assert isinstance(expected_name, str)
#        assert len(expected_name) > 0
#        assert expected_name == "SANTOKER"
#
#        # Test UUID differences
#        assert expected_service_uuid != expected_notify_uuid
#        assert expected_service_uuid != expected_write_uuid
#        assert expected_notify_uuid != expected_write_uuid
#
#        # Test Nordic UART Service pattern consistency
#        assert expected_service_uuid.startswith("6e400001")
#        assert expected_notify_uuid.startswith("6e400003")
#        assert expected_write_uuid.startswith("6e400002")
#
#        # Test that all UUIDs share the same base pattern
#        base_pattern = "-b5a3-f393-e0a9-e50e24dcca9e"
#        assert expected_service_uuid.endswith(base_pattern)
#        assert expected_notify_uuid.endswith(base_pattern)
#        assert expected_write_uuid.endswith(base_pattern)
#
#
#class TestSantokerDataParsing:
#    """Test Santoker data parsing and processing algorithms."""
#
#    def test_temperature_parsing_logic(self) -> None:
#        """Test temperature data parsing from bytes."""
#        # Test the temperature parsing logic used in the module
#
#        def parse_temperature_from_bytes(data: bytes) -> float:
#            """Local implementation of temperature parsing for testing."""
#            value = int.from_bytes(data, "big")
#            return value / 10.0
#
#        # Test with known values
#        # 200.5°C = 2005 in big-endian
#        test_data = (2005).to_bytes(2, "big")
#        result = parse_temperature_from_bytes(test_data)
#        assert result == 200.5
#
#        # Test with different value
#        # 180.3°C = 1803 in big-endian
#        test_data2 = (1803).to_bytes(2, "big")
#        result2 = parse_temperature_from_bytes(test_data2)
#        assert result2 == 180.3
#
#        # Test with zero value
#        test_data_zero = (0).to_bytes(2, "big")
#        result_zero = parse_temperature_from_bytes(test_data_zero)
#        assert result_zero == 0.0
#
#    def test_ror_parsing_logic(self) -> None:
#        """Test Rate of Rise (RoR) data parsing with sign handling."""
#        # Test the RoR parsing logic with sign bit handling
#
#        def parse_ror_from_bytes(data: bytes) -> float:
#            """Local implementation of RoR parsing for testing."""
#            if len(data) != 2:
#                return 0.0
#
#            unsigned_data = bytearray(data)
#            unsigned_data[0] = data[0] & 15  # clear first 4 bits
#            value = int.from_bytes(bytes(unsigned_data), "big")
#
#            if data[0] & 240 != 176:  # first 4 bits not a positive sign (b1011)
#                value = -value
#
#            return value / 10.0
#
#        # Test positive RoR value
#        # Positive sign: b1011 (176) + value bits
#        positive_data = bytes([176 | 1, 244])  # 176 + 1 = 177, 244 = 0xF4
#        result_positive = parse_ror_from_bytes(positive_data)
#        expected_positive = ((1 << 8) + 244) / 10.0  # 500 / 10 = 50.0
#        assert result_positive == expected_positive
#
#        # Test negative RoR value
#        # Negative sign: not b1011
#        negative_data = bytes([160 | 1, 244])  # 160 + 1 = 161 (not 176)
#        result_negative = parse_ror_from_bytes(negative_data)
#        expected_negative = -(((1 << 8) + 244) / 10.0)  # -50.0
#        assert result_negative == expected_negative
#
#        # Test with insufficient data
#        short_data = bytes([177])
#        result_short = parse_ror_from_bytes(short_data)
#        assert result_short == 0.0
#
#    def test_temperature_averaging_algorithm(self) -> None:
#        """Test temperature averaging algorithm."""
#        # Test the averaging algorithm: (2*new + old)/3
#
#        def calculate_temperature_average(new_temp: float, old_temp: float) -> float:
#            """Local implementation of temperature averaging for testing."""
#            if old_temp == -1:  # First reading
#                return new_temp
#            return (2 * new_temp + old_temp) / 3
#
#        # Test first reading (no averaging)
#        first_reading = calculate_temperature_average(200.0, -1)
#        assert first_reading == 200.0
#
#        # Test second reading (averaging)
#        second_reading = calculate_temperature_average(210.0, 200.0)
#        expected_second = (2 * 210.0 + 200.0) / 3  # 620.0 / 3 ≈ 206.67
#        assert abs(second_reading - expected_second) < 0.01
#
#        # Test third reading (continued averaging)
#        third_reading = calculate_temperature_average(205.0, second_reading)
#        expected_third = (2 * 205.0 + second_reading) / 3
#        assert abs(third_reading - expected_third) < 0.01
#
#    def test_initial_values_validation(self) -> None:
#        """Test initial sensor values and invalid reading indicators."""
#        # Test the initial values used in the module
#
#        initial_values = {
#            "board": -1.0,
#            "bt": -1.0,
#            "et": -1.0,
#            "bt_ror": -1.0,
#            "et_ror": -1.0,
#            "ir": -1.0,
#            "power": -1,
#            "air": -1,
#            "drum": -1,
#        }
#
#        # Test that all initial values indicate "no reading"
#        for name, value in initial_values.items():
#            assert value in {-1, -1.0}
#            assert value < 0  # All invalid readings are negative
#            assert isinstance(name, str)
#            assert len(name) > 0
#
#        # Test that initial values are distinguishable from valid readings
#        for value in initial_values.values():
#            assert value < 0  # Valid readings are always positive or zero
#
#
#class TestSantokerMessageEncoding:
#    """Test Santoker message encoding and protocol formatting."""
#
#    def test_message_structure_validation(self) -> None:
#        """Test message structure components."""
#        # Test the message structure used in the module
#
#        def validate_message_structure(
#            header: bytes,
#            target: bytes,
#            code_header: bytes,
#            data_len: int,
#            data: bytes,
#            crc: bytes,
#            tail: bytes,
#        ) -> bool:
#            """Local implementation of message structure validation for testing."""
#            # Validate component sizes
#            if len(header) != 2:
#                return False
#            if len(target) != 1:
#                return False
#            if len(code_header) != 2:
#                return False
#            if data_len != len(data):
#                return False
#            if len(crc) != 2:
#                return False
#            return len(tail) == 4
#
#        # Test valid message structure
#        header = b"\xee\xa5"
#        target = b"\xf1"  # BT
#        code_header = b"\x02\x04"
#        data_len = 3
#        data = b"\x00\x07\xd5"  # 2005 (200.5°C)
#        crc = b"\x12\x34"  # Mock CRC
#        tail = b"\xff\xfc\xff\xff"
#
#        assert (
#            validate_message_structure(header, target, code_header, data_len, data, crc, tail)
#            is True
#        )
#
#        # Test invalid structures
#        assert (
#            validate_message_structure(b"\xee", target, code_header, data_len, data, crc, tail)
#            is False
#        )  # Short header
#        assert (
#            validate_message_structure(header, b"\xf1\xf2", code_header, data_len, data, crc, tail)
#            is False
#        )  # Long target
#        assert (
#            validate_message_structure(header, target, code_header, 2, data, crc, tail) is False
#        )  # Wrong data length
#
#    def test_data_length_calculation(self) -> None:
#        """Test data length calculation for message encoding."""
#        # Test the data length calculation used in the module
#
#        def calculate_data_length(_value: int) -> int:
#            """Local implementation of data length calculation for testing."""
#            return 3  # Fixed length as used in the module
#
#        # Test with various values
#        assert calculate_data_length(0) == 3
#        assert calculate_data_length(100) == 3
#        assert calculate_data_length(1000) == 3
#        assert calculate_data_length(65535) == 3
#
#        # Test that fixed length is always 3 bytes
#        for value in [0, 1, 255, 256, 65535]:
#            assert calculate_data_length(value) == 3
#
#    def test_value_to_bytes_conversion(self) -> None:
#        """Test value to bytes conversion for message data."""
#        # Test the value to bytes conversion used in the module
#
#        def convert_value_to_bytes(value: int, length: int) -> bytes:
#            """Local implementation of value to bytes conversion for testing."""
#            return value.to_bytes(length, "big")
#
#        # Test with known values
#        result1 = convert_value_to_bytes(2005, 3)
#        assert result1 == b"\x00\x07\xd5"
#
#        result2 = convert_value_to_bytes(1000, 3)
#        assert result2 == b"\x00\x03\xe8"
#
#        result3 = convert_value_to_bytes(0, 3)
#        assert result3 == b"\x00\x00\x00"
#
#        # Test big-endian byte order
#        result4 = convert_value_to_bytes(0x123456, 3)
#        assert result4 == b"\x12\x34\x56"
#
#    def test_header_selection_logic(self) -> None:
#        """Test header selection based on connection type."""
#        # Test the header selection logic used in the module
#
#        def select_header(connect_using_ble: bool) -> bytes:
#            """Local implementation of header selection for testing."""
#            header_wifi = b"\xee\xa5"
#            header_bt = b"\xee\xb5"
#            return header_bt if connect_using_ble else header_wifi
#
#        # Test WiFi header selection
#        wifi_header = select_header(False)
#        assert wifi_header == b"\xee\xa5"
#
#        # Test BLE header selection
#        ble_header = select_header(True)
#        assert wifi_header == b"\xee\xa5"
#        assert ble_header == b"\xee\xb5"
#
#        # Test that headers are different
#        assert wifi_header != ble_header
#
#
#class TestSantokerProtocolHandling:
#    """Test Santoker protocol handling and message parsing."""
#
#    def test_header_detection_logic(self) -> None:
#        """Test header detection and protocol switching."""
#        # Test the header detection logic used in the module
#
#        def detect_header_type(second_byte: bytes) -> Optional[str]:
#            """Local implementation of header detection for testing."""
#            header_bt_second = b"\xb5"
#            header_wifi_second = b"\xa5"
#
#            if second_byte == header_bt_second:
#                return "BT"
#            if second_byte == header_wifi_second:
#                return "WIFI"
#            return None
#
#        # Test BT header detection
#        bt_result = detect_header_type(b"\xb5")
#        assert bt_result == "BT"
#
#        # Test WiFi header detection
#        wifi_result = detect_header_type(b"\xa5")
#        assert wifi_result == "WIFI"
#
#        # Test invalid header
#        invalid_result = detect_header_type(b"\xff")
#        assert invalid_result is None
#
#    def test_crc_validation_logic(self) -> None:
#        """Test CRC validation for message integrity."""
#        # Test the CRC validation logic used in the module
#
#        def validate_crc_second_byte(received_crc: bytes, calculated_crc: bytes) -> bool:
#            """Local implementation of CRC validation for testing."""
#            # Module only checks the second CRC byte
#            return received_crc[1] == calculated_crc[1]
#
#        # Test matching CRC
#        received = b"\x12\x34"
#        calculated = b"\x56\x34"
#        assert validate_crc_second_byte(received, calculated) is True
#
#        # Test non-matching CRC
#        received2 = b"\x12\x34"
#        calculated2 = b"\x56\x78"
#        assert validate_crc_second_byte(received2, calculated2) is False
#
#        # Test with first byte difference (should still pass)
#        received3 = b"\x00\x34"  # First byte is 0 (common case mentioned in module)
#        calculated3 = b"\x56\x34"
#        assert validate_crc_second_byte(received3, calculated3) is True
#
#    def test_tail_validation(self) -> None:
#        """Test message tail validation."""
#        # Test the tail validation used in the module
#
#        def validate_tail(tail: bytes) -> bool:
#            """Local implementation of tail validation for testing."""
#            expected_tail = b"\xff\xfc\xff\xff"
#            return tail == expected_tail
#
#        # Test valid tail
#        valid_tail = b"\xff\xfc\xff\xff"
#        assert validate_tail(valid_tail) is True
#
#        # Test invalid tails
#        invalid_tail1 = b"\xff\xfc\xff\xfe"
#        assert validate_tail(invalid_tail1) is False
#
#        invalid_tail2 = b"\xff\xfc\xff"  # Too short
#        assert validate_tail(invalid_tail2) is False
#
#        invalid_tail3 = b"\x00\x00\x00\x00"
#        assert validate_tail(invalid_tail3) is False
#
#    def test_data_target_recognition(self) -> None:
#        """Test data target recognition and categorization."""
#        # Test the data target recognition used in the module
#
#        def categorize_target(target: bytes) -> str:
#            """Local implementation of target categorization for testing."""
#            temperature_targets = {
#                b"\xf0",
#                b"\xf1",
#                b"\xf2",
#                b"\xf3",
#                b"\xf4",
#                b"\xf8",
#            }  # BOARD, BT, ET, OLD_BT, OLD_ET, IR
#            ror_targets = {b"\xf5", b"\xf6"}  # BT_ROR, ET_ROR
#            control_targets = {b"\xfa", b"\xca", b"\xc0"}  # POWER, AIR, DRUM
#            event_targets = {
#                b"\x80",
#                b"\x81",
#                b"\x82",
#                b"\x83",
#                b"\x84",
#            }  # CHARGE, DRY, FCs, SCs, DROP
#
#            if target in temperature_targets:
#                return "TEMPERATURE"
#            if target in ror_targets:
#                return "ROR"
#            if target in control_targets:
#                return "CONTROL"
#            if target in event_targets:
#                return "EVENT"
#            return "UNKNOWN"
#
#        # Test temperature targets
#        assert categorize_target(b"\xf1") == "TEMPERATURE"  # BT
#        assert categorize_target(b"\xf2") == "TEMPERATURE"  # ET
#        assert categorize_target(b"\xf0") == "TEMPERATURE"  # BOARD
#
#        # Test RoR targets
#        assert categorize_target(b"\xf5") == "ROR"  # BT_ROR
#        assert categorize_target(b"\xf6") == "ROR"  # ET_ROR
#
#        # Test control targets
#        assert categorize_target(b"\xfa") == "CONTROL"  # POWER
#        assert categorize_target(b"\xca") == "CONTROL"  # AIR
#        assert categorize_target(b"\xc0") == "CONTROL"  # DRUM
#
#        # Test event targets
#        assert categorize_target(b"\x80") == "EVENT"  # CHARGE
#        assert categorize_target(b"\x84") == "EVENT"  # DROP
#
#        # Test unknown target
#        assert categorize_target(b"\xff") == "UNKNOWN"
#
#
#class TestSantokerEventHandling:
#    """Test Santoker roast event handling and state management."""
#
#    def test_event_state_transitions(self) -> None:
#        """Test roast event state transitions."""
#        # Test the event state transition logic used in the module
#
#        def should_trigger_handler(new_state: bool, old_state: bool) -> bool:
#            """Local implementation of event trigger logic for testing."""
#            return new_state and new_state != old_state
#
#        # Test event triggering conditions
#        assert should_trigger_handler(True, False) is True  # Event starts
#        assert should_trigger_handler(False, True) is False  # Event ends (no trigger)
#        assert should_trigger_handler(True, True) is False  # Event continues (no trigger)
#        assert should_trigger_handler(False, False) is False  # Event remains off (no trigger)
#
#    def test_roast_event_sequence(self) -> None:
#        """Test typical roast event sequence validation."""
#        # Test the typical roast event sequence
#
#        def validate_event_sequence(events: List[str]) -> bool:
#            """Local implementation of event sequence validation for testing."""
#            expected_sequence = ["CHARGE", "DRY", "FCs", "SCs", "DROP"]
#
#            # Check that events appear in the correct order (but not necessarily consecutive)
#            last_index = -1
#            for event in events:
#                if event in expected_sequence:
#                    current_index = expected_sequence.index(event)
#                    if current_index <= last_index:
#                        return False  # Out of order
#                    last_index = current_index
#            return True
#
#        # Test valid sequences
#        assert validate_event_sequence(["CHARGE", "DRY", "FCs", "DROP"]) is True
#        assert validate_event_sequence(["CHARGE", "FCs", "SCs", "DROP"]) is True
#        assert validate_event_sequence(["CHARGE", "DROP"]) is True
#
#        # Test invalid sequences
#        assert validate_event_sequence(["DRY", "CHARGE"]) is False  # Wrong order
#        assert validate_event_sequence(["FCs", "DRY"]) is False  # Wrong order
#        assert validate_event_sequence(["DROP", "SCs"]) is False  # Wrong order
#
#    def test_event_value_conversion(self) -> None:
#        """Test event value conversion to boolean."""
#        # Test the event value conversion used in the module
#
#        def convert_to_event_state(value: int) -> bool:
#            """Local implementation of event value conversion for testing."""
#            return bool(value)
#
#        # Test value conversions
#        assert convert_to_event_state(0) is False
#        assert convert_to_event_state(1) is True
#        assert convert_to_event_state(255) is True
#        assert convert_to_event_state(-1) is True  # Any non-zero value is True
#
#    def test_event_handler_safety(self) -> None:
#        """Test event handler exception safety."""
#        # Test the exception handling pattern used in the module
#
#        def safe_call_handler(
#            handler_func: Optional[Callable[[], None]], should_raise: bool = False
#        ) -> bool:
#            """Local implementation of safe handler calling for testing."""
#            try:
#                if should_raise:
#                    raise ValueError("Test exception")
#                if handler_func:
#                    handler_func()
#                return True
#            except Exception:  # noqa: BLE001
#                # Module logs exception but continues
#                return False
#
#        # Test successful handler call
#        def dummy_handler() -> None:
#            pass
#
#        assert safe_call_handler(dummy_handler) is True
#
#        # Test handler with exception
#        assert safe_call_handler(dummy_handler, should_raise=True) is False
#
#        # Test None handler
#        assert safe_call_handler(None) is True


class TestSantokerPowerProtocol:
    def test_operating_mode_reports_are_independently_fresh(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()

        assert Santoker.MACHINE_ON == b'\x7A'
        assert Santoker.HEATING_ON == b'\x7B'
        santoker.resetProtocolState()
        assert santoker.getMachineOn() == -1
        assert santoker.getHeatingOn() == -1
        assert not santoker.isMachineOnFresh()
        assert not santoker.isHeatingOnFresh()

        santoker.register_reading(Santoker.MACHINE_ON, b'\x01')
        assert santoker.getMachineOn() == 1
        assert santoker.isMachineOnFresh()
        assert not santoker.isHeatingOnFresh()

        santoker.register_reading(Santoker.HEATING_ON, b'\x00')
        assert santoker.getHeatingOn() == 0
        assert santoker.isHeatingOnFresh()

    @pytest.mark.parametrize(
        ('target_name', 'getter_name', 'freshness_name'),
        [
            ('MACHINE_ON', 'getMachineOn', 'isMachineOnFresh'),
            ('HEATING_ON', 'getHeatingOn', 'isHeatingOnFresh'),
        ],
    )
    @pytest.mark.parametrize('reported_value', [2, 255])
    def test_operating_mode_reports_ignore_invalid_values(
        self,
        target_name: str,
        getter_name: str,
        freshness_name: str,
        reported_value: int,
    ) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()
        target = getattr(Santoker, target_name)

        santoker.register_reading(target, reported_value.to_bytes(1, 'big'))

        assert getattr(santoker, getter_name)() == -1
        assert not getattr(santoker, freshness_name)()

    @pytest.mark.parametrize('setter_name', ['setMachineOn', 'setHeatingOn'])
    @pytest.mark.parametrize('value', [-1, 2, True])
    def test_operating_mode_setters_reject_invalid_values(
        self,
        setter_name: str,
        value: int,
    ) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()
        santoker._header_ready = True

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert not getattr(santoker, setter_name)(value)

        send_msg.assert_not_called()

    @pytest.mark.parametrize('setter_name', ['setMachineOn', 'setHeatingOn'])
    def test_operating_mode_setters_wait_for_protocol_readiness(
        self,
        setter_name: str,
    ) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert not getattr(santoker, setter_name)(1)

        send_msg.assert_not_called()

    def test_operating_mode_setters_send_and_invalidate_only_their_report(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()
        santoker._header_ready = True
        santoker.register_reading(Santoker.MACHINE_ON, b'\x01')
        santoker.register_reading(Santoker.HEATING_ON, b'\x00')

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert santoker.setMachineOn(1)
            assert not santoker.isMachineOnFresh()
            assert santoker.isHeatingOnFresh()

            santoker.register_reading(Santoker.MACHINE_ON, b'\x01')
            assert santoker.setHeatingOn(0)
            assert santoker.isMachineOnFresh()
            assert not santoker.isHeatingOnFresh()

        assert send_msg.call_args_list == [
            call(Santoker.MACHINE_ON, 1),
            call(Santoker.HEATING_ON, 0),
        ]

    def test_set_power_sends_valid_value_when_protocol_ready(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()
        santoker._header_ready = True

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert santoker.setPower(100)

        send_msg.assert_called_once_with(Santoker.POWER, 100)

    @pytest.mark.parametrize('value', [-1, 101])
    def test_set_power_rejects_out_of_range_value(self, value: int) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()
        santoker._header_ready = True

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert not santoker.setPower(value)

        send_msg.assert_not_called()

    def test_set_power_waits_for_protocol_readiness(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert not santoker.setPower(100)

        send_msg.assert_not_called()

    def test_valid_control_setters_require_later_reports_for_freshness(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()
        santoker._header_ready = True
        santoker.register_reading(Santoker.POWER, b'\x46')
        santoker.register_reading(Santoker.AIR, b'\x50')
        santoker.register_reading(Santoker.DRUM, b'\x1e')

        with patch.object(Santoker, 'send_msg'):
            assert santoker.setPower(70)
            assert not santoker.isPowerFresh()
            assert santoker.isAirFresh()
            assert santoker.isDrumFresh()

            santoker.register_reading(Santoker.POWER, b'\x46')
            assert santoker.setAir(80)
            assert santoker.isPowerFresh()
            assert not santoker.isAirFresh()
            assert santoker.isDrumFresh()

            santoker.register_reading(Santoker.AIR, b'\x50')
            assert santoker.setDrum(30)
            assert santoker.isPowerFresh()
            assert santoker.isAirFresh()
            assert not santoker.isDrumFresh()

    def test_power_report_freshness_resets_on_transport_loss(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()
        assert not santoker.isPowerFresh()

        santoker.register_reading(Santoker.POWER, b'\x46')
        assert santoker.isPowerFresh()
        assert santoker.getPower() == 70

        santoker.resetProtocolState()
        assert not santoker.isPowerFresh()
        assert santoker.getPower() == 70

    def test_control_freshness_is_tracked_independently(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()
        santoker.resetProtocolState()
        assert not santoker.isPowerFresh()
        assert not santoker.isAirFresh()
        assert not santoker.isDrumFresh()

        santoker.register_reading(Santoker.POWER, b'\x46')
        assert santoker.isPowerFresh()
        assert not santoker.isAirFresh()
        assert not santoker.isDrumFresh()

        santoker.resetProtocolState()
        santoker.register_reading(Santoker.AIR, b'\x50')
        assert not santoker.isPowerFresh()
        assert santoker.isAirFresh()
        assert not santoker.isDrumFresh()

        santoker.resetProtocolState()
        santoker.register_reading(Santoker.DRUM, b'\x1e')
        assert not santoker.isPowerFresh()
        assert not santoker.isAirFresh()
        assert santoker.isDrumFresh()

    def test_control_setters_send_fan_and_drum_when_protocol_ready(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()
        santoker._header_ready = True

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert santoker.setAir(80)
            assert santoker.setDrum(30)

        assert send_msg.call_args_list == [
            call(Santoker.AIR, 80),
            call(Santoker.DRUM, 30),
        ]

    @pytest.mark.parametrize('value', [-1, 101])
    def test_control_setters_reject_out_of_range_values(self, value: int) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()
        santoker._header_ready = True

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert not santoker.setAir(value)
            assert not santoker.setDrum(value)

        send_msg.assert_not_called()

    def test_control_setters_wait_for_protocol_readiness(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert not santoker.setAir(80)
            assert not santoker.setDrum(30)

        send_msg.assert_not_called()


class TestSantokerWarmupProtocol:
    def test_warmup_packets_use_expected_targets_and_crc(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()

        assert santoker.create_msg(b'\x7f', 1900) == bytes.fromhex(
            'eea57f02040300076cf260fffcffff'
        )
        assert santoker.create_msg(b'\x7e', 1) == bytes.fromhex(
            'eea57e02040300000131bdfffcffff'
        )
        assert santoker.create_msg(b'\x7e', 0) == bytes.fromhex(
            'eea57e020403000000f07dfffcffff'
        )

    def test_start_warmup_sends_target_before_on(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()
        santoker._header_ready = True

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert santoker.setWarmup(True)

        assert send_msg.call_args_list == [
            call(Santoker.WARMUP_TEMP, 1900),
            call(Santoker.WARMUP, 1),
        ]
        assert santoker.getWarmup() is None

    def test_target_change_is_cached_while_inactive(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert santoker.setWarmupTarget(205.5)

        send_msg.assert_not_called()
        assert santoker.getWarmupTarget() == 205.5

    def test_target_change_is_sent_while_active(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()
        santoker._header_ready = True
        santoker._desired_warmup = True

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert santoker.setWarmupTarget(205.5)

        send_msg.assert_called_once_with(Santoker.WARMUP_TEMP, 2055)

    @pytest.mark.parametrize('temp_c', [100.0, 300.0])
    def test_warmup_target_accepts_inclusive_boundaries(self, temp_c: float) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert santoker.setWarmupTarget(temp_c)

        send_msg.assert_not_called()
        assert santoker.getWarmupTarget() == temp_c

    @pytest.mark.parametrize('temp_c', [99.9, 300.1])
    def test_warmup_target_rejects_out_of_range_values(self, temp_c: float) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()
        santoker._header_ready = True

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert not santoker.setWarmupTarget(temp_c)

        send_msg.assert_not_called()
        assert santoker.getWarmupTarget() == Santoker.DEFAULT_WARMUP_TEMP_C

    def test_start_warmup_rejects_unready_header(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert not santoker.setWarmup(True)

        send_msg.assert_not_called()
        assert santoker.getWarmup() is None

    def test_stop_warmup_sends_only_off(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()
        santoker._header_ready = True

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert santoker.setWarmup(False)

        send_msg.assert_called_once_with(Santoker.WARMUP, 0)
        assert santoker.getWarmup() is None

    def test_active_target_edit_sends_only_target_and_preserves_desired_on(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker
        from artisanlib.santoker_diagnostics import SantokerDiagnosticsSession

        diagnostics = SantokerDiagnosticsSession('Wi-Fi')
        santoker = Santoker(diagnostics=diagnostics)
        santoker._header_ready = True

        with patch.object(Santoker, 'send_msg') as send_msg:
            assert santoker.requestWarmupOn(190.0)
            send_msg.reset_mock()
            assert santoker.setWarmupTarget(205.0)

        send_msg.assert_called_once_with(Santoker.WARMUP_TEMP, 2050)
        state = diagnostics.view().state
        assert state.desired_warmup is True
        assert state.desired_target_c == 205.0

    def test_warmup_reports_update_state_and_target(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        state_handler = Mock()
        target_handler = Mock()
        santoker = Santoker(
            warmup_handler=state_handler,
            warmup_temp_handler=target_handler,
        )

        santoker.register_reading(Santoker.WARMUP, b'\x00\x00\x01')
        santoker.register_reading(Santoker.WARMUP, b'\x00\x00\x01')
        santoker.register_reading(Santoker.WARMUP_TEMP, (1900).to_bytes(3, 'big'))
        santoker.register_reading(Santoker.WARMUP_TEMP, (1900).to_bytes(3, 'big'))

        assert santoker.getWarmup() is True
        assert santoker.getWarmupTarget() == 190.0
        assert santoker.getReportedWarmupTarget() == 190.0
        state_handler.assert_called_once_with(True)
        target_handler.assert_called_once_with(190.0)

    def test_repeated_target_report_reconciles_local_target_update(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        target_handler = Mock()
        santoker = Santoker(warmup_temp_handler=target_handler)

        santoker.register_reading(Santoker.WARMUP_TEMP, (1900).to_bytes(3, 'big'))
        assert santoker.setWarmupTarget(200.0)
        santoker.register_reading(Santoker.WARMUP_TEMP, (1900).to_bytes(3, 'big'))
        santoker.register_reading(Santoker.WARMUP_TEMP, (1900).to_bytes(3, 'big'))

        assert target_handler.call_args_list == [call(190.0)]
        assert santoker.getReportedWarmupTarget() == 190.0
        assert santoker.getWarmupTarget() == 200.0

    @pytest.mark.asyncio
    async def test_accepted_frame_is_only_recorded_once_for_unchanged_fields(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        frame_handler = Mock()
        diagnostics = create_diagnostic_spy()
        sender = Santoker()
        receiver = Santoker(diagnostics=diagnostics, frame_handler=frame_handler)
        packet = sender.create_msg(Santoker.WARMUP_TEMP, 1900)

        await read_packet(receiver, packet)
        await read_packet(receiver, packet)

        assert receiver.isHeaderReady()
        assert receiver.HEADER == Santoker.HEADER_WIFI
        assert receiver.getWarmupTarget() == 190.0
        assert receiver.getReportedWarmupTarget() == 190.0
        assert diagnostics.record_reported_target.call_count == 1
        description = diagnostics.record_rx.call_args_list[-1].args[1]
        assert 'accepted frame' in description
        assert 'target=7F' in description
        assert 'value=1900' in description
        assert diagnostics.record_rx.call_args_list[-1].args[0] == packet
        assert diagnostics.record_rx.call_args_list[-1].kwargs == {'accepted': True}
        assert frame_handler.call_count == 2
        assert frame_handler.call_args_list == [call(), call()]

    @pytest.mark.parametrize(
        ('target', 'data'),
        [
            (b'\x7e', b'\x00\x00\x02'),
            (b'\x7f', (999).to_bytes(3, 'big')),
            (b'\x7f', (3001).to_bytes(3, 'big')),
        ],
    )
    def test_invalid_warmup_reports_are_ignored(self, target: bytes, data: bytes) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        state_handler = Mock()
        target_handler = Mock()
        santoker = Santoker(
            warmup_handler=state_handler,
            warmup_temp_handler=target_handler,
        )

        santoker.register_reading(target, data)

        assert santoker.getWarmup() is None
        assert santoker.getWarmupTarget() == Santoker.DEFAULT_WARMUP_TEMP_C
        assert santoker.getReportedWarmupTarget() is None
        state_handler.assert_not_called()
        target_handler.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize('payload', [b'\x01', b'\x00\x00\x01'])
    async def test_accepts_one_and_three_byte_telemetry_payloads(
        self,
        payload: bytes,
    ) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        diagnostics = create_diagnostic_spy()
        receiver = Santoker(diagnostics=diagnostics)
        packet = create_incoming_packet(
            Santoker.HEADER_WIFI,
            Santoker.WARMUP,
            payload,
        )

        await read_packet(receiver, packet)

        assert receiver.isHeaderReady()
        assert receiver.getWarmup() is True
        assert diagnostics.record_rx.call_args.kwargs == {'accepted': True}

    @pytest.mark.asyncio
    async def test_initial_ble_session_accepts_two_byte_telemetry_and_adapts_control_header(
        self,
    ) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        ready_handler = Mock()
        diagnostics = create_diagnostic_spy()
        receiver = Santoker(
            connect_using_ble=True,
            diagnostics=diagnostics,
            ready_handler=ready_handler,
        )
        packet = create_incoming_packet(
            Santoker.HEADER_WIFI,
            Santoker.BT,
            (2300).to_bytes(2, 'big'),
        )

        await read_packet(receiver, packet)

        assert receiver.isHeaderReady()
        assert receiver.HEADER == Santoker.HEADER_WIFI
        assert receiver.getBT() == 230.0
        ready_handler.assert_called_once_with(True)
        assert diagnostics.record_rx.call_args.args[0] == packet
        assert 'accepted frame' in diagnostics.record_rx.call_args.args[1]
        assert diagnostics.record_rx.call_args.kwargs == {'accepted': True}

        ble_client = Mock()
        receiver._ble_client = ble_client
        receiver.send_msg(Santoker.AIR, 50)

        sent_packet = ble_client.send.call_args.args[0]
        assert sent_packet.startswith(Santoker.HEADER_WIFI + Santoker.AIR)

    @pytest.mark.asyncio
    async def test_complete_wifi_packet_sets_header_ready(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        sender = Santoker()
        receiver = Santoker(ready_handler=Mock())
        packet = sender.create_msg(Santoker.WARMUP_TEMP, 1900)

        await read_packet(receiver, packet)

        assert receiver.isHeaderReady()
        assert receiver.HEADER == Santoker.HEADER_WIFI
        assert receiver.getWarmupTarget() == 190.0
        assert receiver.getReportedWarmupTarget() == 190.0

    @pytest.mark.asyncio
    async def test_readiness_handler_tracks_only_accepted_transitions(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        sender = Santoker()
        ready_handler = Mock()
        receiver = Santoker(ready_handler=ready_handler)
        packet = sender.create_msg(Santoker.WARMUP_TEMP, 1900)

        await read_packet(receiver, packet)
        await read_packet(receiver, packet)
        receiver.resetProtocolState()
        receiver.resetProtocolState()

        assert ready_handler.call_args_list == [call(True), call(False)]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ('corruption', 'reason', 'available_length'),
        [
            ('code_header', 'invalid code header', 5),
            ('data_length', 'invalid data length', 6),
            ('crc', 'CRC mismatch', 11),
            ('tail', 'invalid tail', 15),
            ('second_header', 'invalid second header', 2),
        ],
    )
    async def test_invalid_complete_packet_does_not_set_header_ready(self, corruption: str, reason: str, available_length: int) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        sender = Santoker()
        packet = bytearray(sender.create_msg(Santoker.WARMUP_TEMP, 1900))
        diagnostics = create_diagnostic_spy()
        frame_handler = Mock()

        if corruption == 'code_header':
            packet[3] ^= 0x01
        elif corruption == 'data_length':
            packet[5] = 0
        elif corruption == 'crc':
            packet[-5] ^= 0x01
        elif corruption == 'tail':
            packet[-1] ^= 0x01
        else:
            packet[1] ^= 0x01

        receiver = Santoker(diagnostics=diagnostics, frame_handler=frame_handler)
        await read_packet(receiver, bytes(packet))

        assert not receiver.isHeaderReady()
        assert receiver.getReportedWarmupTarget() is None
        assert diagnostics.record_rx.call_args.args[0] == bytes(packet[:available_length])
        assert diagnostics.record_rx.call_args.args[1] == reason
        assert diagnostics.record_rx.call_args.kwargs == {'accepted': False}
        assert frame_handler.call_count == 0

    @pytest.mark.asyncio
    async def test_oversized_telemetry_payload_is_rejected(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        diagnostics = create_diagnostic_spy()
        receiver = Santoker(diagnostics=diagnostics)
        packet = create_incoming_packet(
            Santoker.HEADER_WIFI,
            Santoker.BT,
            b'\x00\x00\x08\xfc',
        )

        await read_packet(receiver, packet)

        assert not receiver.isHeaderReady()
        assert diagnostics.record_rx.call_args.args == (
            packet[:6],
            'invalid data length',
        )
        assert diagnostics.record_rx.call_args.kwargs == {'accepted': False}

    @pytest.mark.asyncio
    async def test_truncated_frame_is_recorded_as_rejected(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        import asyncio

        sender = Santoker()
        diagnostics = create_diagnostic_spy()
        receiver = Santoker(connect_using_ble=True, diagnostics=diagnostics)
        packet = sender.create_msg(Santoker.WARMUP_TEMP, 1900)
        truncated = packet[:-3]

        with pytest.raises(asyncio.IncompleteReadError):
            await read_packet(receiver, truncated)

        assert not receiver.isHeaderReady()
        assert receiver.getReportedWarmupTarget() is None
        assert diagnostics.record_rx.call_args.args[0] == truncated
        assert diagnostics.record_rx.call_args.args[1] == 'truncated frame'
        assert diagnostics.record_rx.call_args.kwargs == {'accepted': False}

    @pytest.mark.asyncio
    async def test_incomplete_read_without_header_is_reraised_without_recording(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        import asyncio

        diagnostics = create_diagnostic_spy()
        receiver = Santoker(diagnostics=diagnostics)

        with pytest.raises(asyncio.IncompleteReadError):
            await read_packet(receiver, b'\x11\x22\x33')

        assert diagnostics.record_rx.call_count == 0

    def test_send_records_exact_frame_passed_to_transport(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        expected_packet = Santoker().create_msg(Santoker.WARMUP_TEMP, 1900)

        with patch.object(Santoker, 'send') as transport_send:
            santoker = Santoker()
            santoker.send_msg(Santoker.WARMUP_TEMP, 1900)

        transport_send.assert_called_once_with(expected_packet)

    def test_send_records_exact_frame_passed_to_ble_transport(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        mock_client = Mock()
        mock_client.send = Mock()
        santoker = Santoker(connect_using_ble=True)
        expected_packet = santoker.create_msg(Santoker.WARMUP_TEMP, 1900)
        santoker._ble_client = mock_client
        santoker.send_msg(Santoker.WARMUP_TEMP, 1900)

        mock_client.send.assert_called_once_with(expected_packet)

    def test_reported_target_does_not_replace_desired_target(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        diagnostics = create_diagnostic_spy()
        target_handler = Mock()
        santoker = Santoker(diagnostics=diagnostics, warmup_temp_handler=target_handler)
        assert santoker.setWarmupTarget(190.0)
        santoker.register_reading(Santoker.WARMUP_TEMP, (2000).to_bytes(3, 'big'))

        assert santoker.getWarmupTarget() == 190.0
        assert santoker.getReportedWarmupTarget() == 200.0
        assert target_handler.call_args_list == [call(200.0)]

    @pytest.mark.asyncio
    async def test_reject_recording_errors_does_not_block_protocol_readiness(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        sender = Santoker()
        diagnostics = create_diagnostic_spy('record_protocol')
        receiver = Santoker(diagnostics=diagnostics)
        packet = sender.create_msg(Santoker.WARMUP_TEMP, 1900)

        await read_packet(receiver, packet)

        assert receiver.isHeaderReady()
        assert receiver.getReportedWarmupTarget() == 190.0

    @pytest.mark.asyncio
    async def test_reject_recording_errors_does_not_block_decoded_recording(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        sender = Santoker()
        diagnostics = create_diagnostic_spy('record_decoded')
        receiver = Santoker(diagnostics=diagnostics)
        packet = sender.create_msg(Santoker.BT, 2300)

        await read_packet(receiver, packet)

        assert receiver.isHeaderReady()
        assert receiver.getBT() == 230.0

    @pytest.mark.asyncio
    async def test_reject_recording_errors_does_not_block_rx_recording(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        sender = Santoker()
        diagnostics = create_diagnostic_spy('record_rx')
        receiver = Santoker(diagnostics=diagnostics)
        packet = sender.create_msg(Santoker.WARMUP_TEMP, 1900)

        await read_packet(receiver, packet)

        assert receiver.isHeaderReady()
        assert receiver.getReportedWarmupTarget() == 190.0

    def test_reject_recording_errors_does_not_block_transport_send(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        diagnostics = create_diagnostic_spy('record_tx')
        with patch.object(Santoker, 'send') as transport_send:
            santoker = Santoker(diagnostics=diagnostics)
            santoker.send_msg(Santoker.WARMUP, 1)

        transport_send.assert_called_once()

    @pytest.mark.asyncio
    async def test_read_msg_is_tolerant_without_diagnostics(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        sender = Santoker()
        receiver = Santoker(diagnostics=None)
        packet = sender.create_msg(Santoker.WARMUP_TEMP, 1900)

        await read_packet(receiver, packet)

        assert receiver.isHeaderReady()
        assert receiver.getReportedWarmupTarget() == 190.0

    @pytest.mark.asyncio
    async def test_request_warmup_on_sends_target_and_state(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        santoker = Santoker()
        assert not santoker.requestWarmupOn(210.0)

        santoker._header_ready = True
        with patch.object(Santoker, 'send_msg') as send_msg:
            assert santoker.requestWarmupOn(210.0)

        send_msg.assert_has_calls(
            [
                call(Santoker.WARMUP_TEMP, 2100),
                call(Santoker.WARMUP, 1),
            ]
        )
        assert santoker.getWarmupTarget() == 210.0
        assert not santoker.requestWarmupOn(300.1)

        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        state_handler = Mock()
        santoker = Santoker(warmup_handler=state_handler)
        santoker._header_ready = True
        assert santoker.setWarmupTarget(195.0)
        assert santoker.setWarmup(True)

        santoker.resetProtocolState()

        assert not santoker.isHeaderReady()
        assert santoker.getWarmup() is None
        assert santoker.getWarmupTarget() == 195.0
        assert state_handler.call_args_list == []

    def test_disconnect_handler_resets_protocol_state_before_callback(self) -> None:
        sys.modules.pop('artisanlib.santoker', None)
        from artisanlib.santoker import Santoker

        state_handler = Mock()
        callback_events: list[tuple[str, bool, bool | None, float]] = []
        callback_state: list[tuple[bool, bool | None, float]] = []
        ready_calls: list[bool] = []
        santoker_ref: list[Santoker] = []

        def ready_handler(ready: bool) -> None:
            santoker = santoker_ref[0]
            ready_calls.append(ready)
            callback_events.append(
                (
                    'ready',
                    ready,
                    santoker.getWarmup(),
                    santoker.getWarmupTarget(),
                )
            )

        def disconnected_handler() -> None:
            santoker = santoker_ref[0]
            callback_events.append(
                (
                    'disconnect',
                    santoker.isHeaderReady(),
                    santoker.getWarmup(),
                    santoker.getWarmupTarget(),
                )
            )
            callback_state.append(
                (
                    santoker.isHeaderReady(),
                    santoker.getWarmup(),
                    santoker.getWarmupTarget(),
                )
            )

        santoker = Santoker(
            warmup_handler=state_handler,
            ready_handler=ready_handler,
            disconnected_handler=disconnected_handler,
        )
        santoker_ref.append(santoker)
        assert santoker.setWarmupTarget(195.0)
        santoker.register_reading(Santoker.WARMUP, b'\x00\x00\x01')

        assert santoker._disconnected_handler is not None
        santoker._disconnected_handler()

        assert callback_state == [(False, None, 195.0)]
        assert callback_events == [
            ('disconnect', False, None, 195.0),
        ]
        assert state_handler.call_args_list[-1] == call(None)
        assert ready_calls == []


def test_bean_reading_age() -> None:
    from artisanlib.santoker import Santoker

    device = Santoker()
    assert device.getBTAge() is None
    with patch('artisanlib.santoker.monotonic', return_value=100.0) as clock:
        device.register_reading(Santoker.BT, (1900).to_bytes(2, 'big'))
        clock.return_value = 105.5
        device.register_reading(Santoker.POWER, bytes([50]))
        assert device.getBTAge() == pytest.approx(5.5)
        for target in (Santoker.BT, Santoker.OLD_BT):
            device.register_reading(target, (1900).to_bytes(2, 'big'))
            assert device.getBTAge() == pytest.approx(0.0)
            clock.return_value += 1
        device.resetReadings()
        assert device.getBTAge() is None
