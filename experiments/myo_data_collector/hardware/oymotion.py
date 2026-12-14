import ctypes
import struct
import time

from app.input.oymotion_activity import OYMotionActivity
from app.input.oymotion_reader import OYMotionReader


class CollectorReader(OYMotionReader):
    def __init__(self, port, packet, status, *, imu=False):
        self.capture_imu = imu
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

    def _config_done(self, handle, result):
        if not self.capture_imu:
            super()._config_done(handle, result)
            return
        try:
            self.sdk.check(result, "EMG configuration")
            # Raw EMG | Quaternion | Gyroscope | Accelerometer.
            self.sdk.check(self.sdk.dll.device_set_data_switch(handle, 0x93, self._switch_callback),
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
                kind, data = "emg", OYMotionActivity.decode(payload)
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

    @property
    def stopped(self):
        return not self._thread.is_alive()
