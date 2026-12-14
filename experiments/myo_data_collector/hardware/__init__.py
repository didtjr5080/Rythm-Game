import struct
import time

import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal
from serial.tools.list_ports import comports

from experiments.myo_pinch.hardware import Dongle, EMG_HANDLES
from experiments.myo_pinch.train import recordings


def ports():
    return [p.device for p in comports() if (p.vid, p.pid) in ((0x0403, 0x6001), (0x2458, 1))]


class Source(QThread):
    packet = pyqtSignal(object, str, object, object)
    status = pyqtSignal(str, str)

    def __init__(self, mode, port, replay, reconnect):
        super().__init__()
        self.mode, self.port, self.replay, self.reconnect = mode, port, replay, reconnect

    def run(self):
        if self.mode == "oymotion":
            self.oymotion()
            return
        if self.mode != "hardware":
            try:
                self.preview()
            except (OSError, ValueError, StopIteration) as exc:
                self.status.emit("error", str(exc))
            return
        while not self.isInterruptionRequested():
            device = None
            try:
                self.status.emit("connecting", "BLED112 / Myo 연결 시작")
                device = Dongle(self.port, self.isInterruptionRequested)
                device.connect()
                self.status.emit("connected", "Myo 연결 완료")
                last = {"emg": time.perf_counter_ns(), "imu": time.perf_counter_ns()}
                while not self.isInterruptionRequested():
                    try:
                        message = device.poll()
                    except (ValueError, struct.error):
                        self.status.emit("invalid", "잘못된 Myo 패킷")
                        message = None
                    stamp = time.perf_counter_ns()
                    if message:
                        handle, kind, data = message
                        last[kind] = stamp
                        index = EMG_HANDLES.index(handle) if kind == "emg" else None
                        self.packet.emit(stamp, kind, data, index)
                    if any(stamp - seen > 2_000_000_000 for seen in last.values()):
                        raise TimeoutError("EMG 또는 IMU 수신이 2초 이상 중단됐습니다")
            except (OSError, ValueError, struct.error) as exc:
                if not self.isInterruptionRequested():
                    self.status.emit("error", str(exc))
            finally:
                if device:
                    try:
                        device.close()
                    except OSError:
                        pass
                self.status.emit("disconnected", "장치 연결 해제")
            if not self.reconnect:
                break
            for _ in range(20):
                if self.isInterruptionRequested():
                    return
                self.msleep(100)

    def oymotion(self):
        from .oymotion import CollectorReader

        while not self.isInterruptionRequested():
            reader = None
            ready = False
            last_emg = 0

            def forward(stamp, kind, data, handle):
                nonlocal last_emg
                if kind == "emg":
                    last_emg = stamp
                self.packet.emit(stamp, kind, data, handle)

            try:
                self.status.emit("connecting", "OYMotion USB 동글 연결 시작")
                reader = CollectorReader(self.port, forward, self.status.emit)
                while not self.isInterruptionRequested():
                    if reader.error:
                        raise OSError(reader.error)
                    configured = reader.connected and reader.verified
                    now = time.perf_counter_ns()
                    if configured and not ready:
                        last_emg = now
                        self.status.emit("connected", "gForcePro+ 연결 완료")
                    if configured and now-last_emg > 2_000_000_000:
                        raise TimeoutError("OYMotion EMG 수신이 2초 이상 중단됐습니다")
                    if ready and not configured and not self.reconnect:
                        return
                    ready = configured
                    self.msleep(20)
            except (OSError, ValueError) as exc:
                self.status.emit("error", str(exc))
            finally:
                if reader:
                    reader.close()
                if ready:
                    self.status.emit("disconnected", "장치 연결 해제")
            if not self.reconnect:
                return
            for _ in range(20):
                if self.isInterruptionRequested():
                    return
                self.msleep(100)

    def preview(self):
        raw = None
        if self.mode == "replay":
            raw = next(record[2] for record in recordings(self.replay))
        rng = np.random.default_rng(207)
        index = 0
        self.status.emit("connected", f"{self.mode.upper()} · 실기기 데이터 아님")
        start = time.perf_counter_ns()
        while not self.isInterruptionRequested():
            stamp = start + index * 10_000_000
            if stamp > time.perf_counter_ns():
                self.msleep(1)
                continue
            if raw is None:
                rows = rng.integers(-35, 36, (2, 8))
            else:
                indices = (index*2 + np.arange(2)) % len(raw)
                rows = raw[indices]
            self.packet.emit(stamp, "emg", rows.tolist(), None)
            if raw is None and index % 2 == 0:
                self.packet.emit(stamp, "imu", ((1, 0, 0, 0), (0, 0, 1), (0, 0, 0)), None)
            index += 1
        self.status.emit("disconnected", "테스트 소스 종료")
