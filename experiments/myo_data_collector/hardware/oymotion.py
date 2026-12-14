import ctypes
import struct
import time

from app.input.oymotion_activity import OYMotionActivity
from app.input.oymotion_reader import OYMotionReader


# device_set_data_switch flags (gForce SDK DataNotifFlags).
ACC, GYRO, QUAT, EMG_RAW = 0x01, 0x02, 0x10, 0x80
FULL_IMU = EMG_RAW | QUAT | GYRO | ACC


def decode_emg(payload, bits):
    """12-bit frames are 8 little-endian uint16; 8-bit frames are 8 uint8."""
    if bits == 12:
        return OYMotionActivity.decode(payload)
    if bits != 8 or not payload or len(payload) % 8 or len(payload) > 4096:
        raise ValueError("Expected complete 8-channel 8-bit frames.")
    return [tuple(payload[i:i+8]) for i in range(0, len(payload), 8)]


class CollectorReader(OYMotionReader):
    def __init__(self, port, packet, status, *, imu=False, switch=None,
                 emg_rate=500, emg_bits=12, packet_len=128):
        self.capture_imu = imu
        self.switch = switch if switch is not None else (FULL_IMU if imu else EMG_RAW)
        self.emg_rate, self.emg_bits, self.packet_len = emg_rate, emg_bits, packet_len
        self.packet_callback, self.status_callback = packet, status
        super().__init__(port=port or "auto")

    @property
    def sdk(self):
        return self._sdk

    @sdk.setter
    def sdk(self, binding):
        # The inherited reader assigns the binding before registering its listener.
        callback_type = dict(type(binding.listener)._fields_)["orientation"]
        self._orientation_callback = callback_type(self.on_orientation)
        binding.listener.orientation = self._orientation_callback
        self._sdk = binding

    def on_orientation(self, handle, w, x, y, z):
        if handle == self._device and self._configured:
            self.packet_callback(time.perf_counter_ns(), "quat", (w, x, y, z), None)

    def on_connected(self, handle):
        if (self.emg_rate, self.emg_bits, self.packet_len) == (500, 12, 128):
            super().on_connected(handle)
            return
        try:
            self._device, self._connecting = handle, None
            self.connected = True
            name, address = self._found.get(handle, ("OYMotion", ""))
            self.connected_identity = "oymotion:" + address
            self.board_name = name
            self.status = f"OYMOTION / CONFIGURING 8CH {self.emg_bits}BIT {self.emg_rate}HZ"
            self.sdk.check(self.sdk.dll.device_enable_data_notification(handle, 0), "pause data")
            self.sdk.check(self.sdk.dll.device_set_emg_config(
                handle, self.emg_rate, 0xFF, self.packet_len, self.emg_bits, self._config_callback),
                "set EMG configuration")
        except Exception as exc:
            self.fail(exc)

    def _config_done(self, handle, result):
        if self.switch == EMG_RAW:
            super()._config_done(handle, result)
            return
        try:
            self.sdk.check(result, "EMG configuration")
            self.sdk.check(self.sdk.dll.device_set_data_switch(handle, self.switch, self._switch_callback),
                           "EMG/IMU data switch")
        except RuntimeError as exc:
            self.fail(exc)

    def on_data(self, handle, data_type, length, pointer):
        if handle != self._device or not self._configured or data_type not in (1, 2, 8):
            return
        stamp = time.perf_counter_ns()
        try:
            if not pointer or not 0 < length <= 4096:
                raise ValueError("Invalid payload length")
            payload = ctypes.string_at(pointer, length)
            if data_type == 8:
                kind, data = "emg", decode_emg(payload, self.emg_bits)
            else:
                kind = "acc" if data_type == 1 else "gyro"
                data = tuple(value / 65536 for value in struct.unpack("<3i", payload))
        except (ValueError, struct.error):
            self.status_callback("invalid", "잘못된 OYMotion 패킷")
            return
        self.packet_callback(stamp, kind, data, None)

    def on_disconnected(self, handle, reason):
        connected = handle is not None and handle in (self._device, self._connecting)
        super().on_disconnected(handle, reason)
        if connected:
            self.status_callback("disconnected", "OYMotion 연결 해제")

    # The vendor hub_deinit waits up to ~5.5 s (50 x ~110 ms) for the BLE link to terminate.
    # Joining for less let the process exit mid-teardown, leaving the dongle holding a stale
    # link so the armband stopped advertising and the next scan timed out.
    CLOSE_TIMEOUT = 10.0

    def close(self, timeout=None):
        self._stop.set()
        self._thread.join(timeout=self.CLOSE_TIMEOUT if timeout is None else timeout)

    @property
    def stopped(self):
        return not self._thread.is_alive()
