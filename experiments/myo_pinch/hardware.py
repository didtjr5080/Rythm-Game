"""BLED112 USB CDC를 통한 Myo Raw EMG 및 IMU 스트림."""
from collections import deque
import struct
import time

MYO_SERVICE = bytes.fromhex("4248124a7f2c4847b9de04a9010006d5")
EMG_HANDLES = (0x2B, 0x2E, 0x31, 0x34)
IMU_HANDLE = 0x1C
MODE = bytes((1, 3, 3, 1, 0))


def decode(handle, value):
    if handle in EMG_HANDLES:
        values = struct.unpack("<16b", value)
        return "emg", (values[:8], values[8:])
    if handle == IMU_HANDLE:
        values = struct.unpack("<10h", value)
        q = tuple(x / 16384 for x in values[:4])
        acc = tuple(x / 2048 for x in values[4:7])
        gyro = tuple(x / 16 for x in values[7:])
        return "imu", (q, acc, gyro)
    return None


class Dongle:
    def __init__(self, port, stopped):
        import serial
        from serial.tools.list_ports import comports

        candidates = [p.device for p in comports() if (p.vid, p.pid) == (0x2458, 1)]
        if not port and len(candidates) != 1:
            raise OSError("BLED112 COM 포트를 찾지 못했거나 여러 개입니다. 장치 관리자에서 확인하세요")
        self.serial = serial.Serial(port or candidates[0], baudrate=9600, dsrdtr=True,
                                    timeout=.05, write_timeout=.5)
        self.stopped = stopped
        self.events = deque(maxlen=256)
        self.buffer = bytearray()
        self.connection = None

    def packet(self, deadline):
        while not self.stopped() and time.monotonic() < deadline:
            size = 4
            if self.buffer:
                if self.buffer[0] & 0x78:
                    self.buffer.pop(0)
                    continue
                if len(self.buffer) >= 4:
                    size += ((self.buffer[0] & 7) << 8) + self.buffer[1]
                    if len(self.buffer) == size:
                        header = self.buffer[:4]
                        value = bytes(self.buffer[4:])
                        self.buffer.clear()
                        return bool(header[0] & 0x80), header[2], header[3], value
            self.buffer.extend(self.serial.read(size - len(self.buffer)))
        return None

    def command(self, group, command, data=b"", checked=True, result_offset=0):
        self.serial.write(bytes((0, len(data), group, command)) + data)
        deadline = time.monotonic() + 1.5
        while packet := self.packet(deadline):
            event, category, identifier, payload = packet
            if event:
                self.events.append((category, identifier, payload))
            elif (category, identifier) == (group, command):
                if checked and struct.unpack_from("<H", payload, result_offset)[0]:
                    raise OSError(f"BGAPI 명령 실패 ({group}/{command})")
                return payload
        raise TimeoutError(f"BLED112 응답 시간 초과 ({group}/{command})")

    def event(self, deadline):
        if self.events:
            return self.events.popleft()
        while packet := self.packet(deadline):
            if packet[0]:
                return packet[1:]
        return None

    def wait(self, group, identifier, seconds, predicate=lambda data: True):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and (event := self.event(deadline)):
            category, command, data = event
            if (category, command) == (group, identifier) and predicate(data):
                return data
            if (category, command) == (3, 4) and self.connection is not None and data[0] == self.connection:
                raise OSError("Myo 연결이 끊겼습니다")
        raise TimeoutError(f"Myo 이벤트 대기 시간 초과 ({group}/{identifier})")

    def write(self, handle, value):
        self.command(4, 5, struct.pack("<BHB", self.connection, handle, len(value)) + value, result_offset=1)
        reply = self.wait(4, 1, 2, lambda data: data[0] == self.connection)
        if struct.unpack_from("<H", reply, 1)[0]:
            raise OSError(f"Myo GATT 쓰기 실패 (0x{handle:02x})")

    def connect(self):
        self.command(6, 4, checked=False)
        for handle in range(3):
            self.command(3, 0, bytes([handle]), checked=False)
        self.events.clear()
        self.command(6, 2, b"\x01")
        scan = self.wait(6, 0, 8, lambda data: len(data) >= 11 and MYO_SERVICE in data[11:])
        self.command(6, 4)
        settings = struct.pack("<6sBHHHH", scan[2:8], scan[8], 6, 6, 64, 0)
        self.connection = self.command(6, 3, settings)[2]
        self.wait(3, 0, 4, lambda data: data[0] == self.connection and data[1] & 1)
        for handle in (*EMG_HANDLES, IMU_HANDLE):
            self.write(handle + 1, b"\x01\x00")
        self.write(0x19, MODE)

    def poll(self):
        event = self.event(time.monotonic() + .05)
        if event is None:
            return None
        category, command, data = event
        if (category, command) == (3, 4) and data[0] == self.connection:
            raise OSError("Myo 연결이 끊겼습니다")
        if (category, command) == (4, 5) and data[0] == self.connection:
            handle, _, length = struct.unpack_from("<HBB", data, 1)
            if len(data) != length + 5:
                raise ValueError("Myo 알림 길이 오류")
            decoded = decode(handle, data[5:])
            if decoded:
                return handle, *decoded
        return None

    def close(self):
        try:
            if self.connection is not None:
                payload = bytes([self.connection])
                self.serial.write(bytes((0, len(payload), 3, 0)) + payload)
        finally:
            self.serial.close()
