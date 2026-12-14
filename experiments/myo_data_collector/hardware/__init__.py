import struct
from threading import Event
import time

import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal
from serial.tools.list_ports import comports

from experiments.myo_pinch.hardware import Dongle, EMG_HANDLES
from experiments.myo_pinch.train import recordings

from .profiles import OYMOTION_PROFILES


def ports():
    return [p.device for p in comports() if (p.vid, p.pid) in ((0x0403, 0x6001), (0x2458, 1))]


class Source(QThread):
    packet = pyqtSignal(object, str, object, object)
    status = pyqtSignal(str, str)

    def __init__(self, mode, port, replay, reconnect, *, oymotion_profile="emg500"):
        super().__init__()
        self.mode, self.port, self.replay, self.reconnect = mode, port, replay, reconnect
        self.oymotion_profile = oymotion_profile
        self.profile = OYMOTION_PROFILES[oymotion_profile]

    @property
    def oymotion_imu(self):
        return bool(self.profile["imu"])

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

        attempt = 0
        previous_error = ""
        while not self.isInterruptionRequested():
            attempt += 1
            reader = None
            ready = False
            last_emg = 0
            link_lost = Event()
            started = time.perf_counter_ns()
            configured_since = None
            last_stage = ""

            def status(code, message):
                if code == "disconnected":
                    link_lost.set()
                else:
                    self.status.emit(code, message)

            def forward(stamp, kind, data, handle):
                nonlocal last_emg
                if kind == "emg":
                    last_emg = stamp
                self.packet.emit(stamp, kind, data, handle)

            try:
                message = f"OYMotion 검색 및 연결 시도 {attempt}"
                if previous_error:
                    message += f" · 직전 오류: {previous_error}"
                self.status.emit("connecting", message)
                reader = CollectorReader(self.port, forward, status, imu=self.oymotion_imu,
                                         switch=self.profile["switch"], emg_rate=self.profile["emg_rate"])
                while not self.isInterruptionRequested():
                    if reader.error:
                        raise OSError(reader.error)
                    configured = reader.connected and reader.verified
                    now = time.perf_counter_ns()
                    stage = reader.status
                    if not ready and stage != last_stage:
                        last_stage = stage
                        self.status.emit("connecting", f"{message} · {stage}")
                    if link_lost.is_set() or (ready and not configured):
                        raise OSError("gForcePro+ Bluetooth 연결이 끊겼습니다")
                    if configured:
                        if configured_since is None:
                            configured_since = now
                        if last_emg and not ready:
                            ready = True
                            self.status.emit("connected", "gForcePro+ Raw EMG 수신 시작")
                        if ready and now-last_emg > 3_000_000_000:
                            raise TimeoutError("OYMotion Raw EMG 수신이 3초 이상 중단됐습니다")
                        if not ready and now-configured_since > 5_000_000_000:
                            raise TimeoutError("장치는 연결됐지만 Raw EMG가 시작되지 않았습니다")
                    elif now-started > 30_000_000_000:
                        # 실측: 검색 1주기(~10초)를 놓치면 발견에 ~12초, 연결 완료까지 ~13초가 걸린다.
                        raise TimeoutError(f"30초 안에 gForcePro+ 연결을 완료하지 못했습니다 · 마지막 단계: {stage}")
                    self.msleep(20)
            except (OSError, ValueError) as exc:
                previous_error = str(exc)
                self.status.emit("error", previous_error)
            finally:
                if reader:
                    reader.close()
                if ready and self.isInterruptionRequested():
                    self.status.emit("disconnected", "장치 연결 해제")
            if reader and not reader.stopped:
                self.status.emit("error", "OYMotion SDK 종료 지연 · 동글을 재연결한 뒤 다시 시도하세요")
                return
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
