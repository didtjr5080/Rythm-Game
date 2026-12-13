"""실기기 없이 전처리, 수학, 스트림 및 GUI를 검증합니다."""
from dataclasses import asdict
import os
from pathlib import Path
from queue import Queue
import struct
import time
from types import SimpleNamespace

import numpy as np
import pytest

from experiments.myo_pinch.alignment import align, calibrate, multiply, twist
from experiments.myo_pinch.core import ANONYMOUS, FEATURES, SEMANTIC, Model, RLS, Windows, ridge
from experiments.myo_pinch.hardware import Dongle, EMG_HANDLES, IMU_HANDLE, MODE, MYO_SERVICE, decode
from experiments.myo_pinch.session import REST, Session


def model(semantic=False, reference=None):
    metadata = dict(schema=1, classes=list(SEMANTIC if semantic else ANONYMOUS),
                    semantic_labels_verified=semantic, features=list(FEATURES),
                    channels=list(range(8)), bias="unpenalized_last", windows=asdict(Windows()),
                    gate=dict(activity=.1, margin=0), reference=reference)
    return Model(np.zeros((33, len(metadata["classes"]))), np.eye(33), np.zeros(32), np.ones(32), metadata)


@pytest.mark.parametrize("raw", [[], np.zeros((40, 7)), np.zeros((40, 9)),
                               np.full((40, 8), np.nan), np.full((40, 8), np.inf)])
def test_invalid_raw(raw):
    with pytest.raises(ValueError):
        Windows().extract(raw)


def test_features_timing_and_integer_range():
    w = Windows()
    assert w.extract(np.empty((0, 8))).shape == (0, 32)
    assert w.extract(np.zeros((39, 8))).size == 0
    np.testing.assert_array_equal(w.extract(np.zeros((40, 8))), np.zeros((1, 32)))
    raw = np.repeat(np.tile([-128, 127], 20)[:, None], 8, axis=1).astype(np.int8)
    expected = np.repeat([127.5, np.sqrt((128**2+127**2)/2), 39*255, 39], 8)
    np.testing.assert_allclose(w.extract(raw)[0], expected)
    assert Windows(hz=100).extract(np.zeros((20, 8))).shape == (1, 32)
    assert w.extract(np.zeros((40, 8)), np.r_[np.arange(20)/200, 1+np.arange(20)/200]).size == 0
    assert w.extract(np.zeros((40, 8)), np.zeros(40)).size == 0


def test_rls_batch_equivalence_and_persistence(tmp_path):
    rng = np.random.default_rng(1)
    base = model()
    x = rng.normal(size=(300, 32))
    y = rng.integers(0, 4, len(x))
    w, p = ridge(base.x(x[:200]), np.eye(4)[y[:200]], 10.)
    base = Model(w, p, base.mean, base.scale, base.meta)
    online = RLS(base)
    for row, label in zip(x[200:], y[200:]):
        online.update(row, base.classes[label], confirmed=True, good=True)
    expected_w, expected_p = ridge(base.x(x), np.eye(4)[y], 10.)
    for name, actual, expected in (("W", online.w, expected_w), ("P", online.p, expected_p)):
        print(name, "max_abs", np.max(np.abs(actual-expected)),
              "relative_l2", np.linalg.norm(actual-expected)/np.linalg.norm(expected))
        np.testing.assert_allclose(actual, expected, rtol=1e-7, atol=1e-9)
    assert online.count == 100 and not base.w.flags.writeable and not base.p.flags.writeable
    for label, confirmed, good in (("Index Pinch", True, True), ("Pinch1", False, True), ("Pinch1", True, False)):
        with pytest.raises(ValueError):
            online.update(x[0], label, confirmed=confirmed, good=good)
    with np.errstate(over="ignore", invalid="ignore"), pytest.raises(ValueError):
        online.update(np.vstack((x[0], np.full(32, 1e300))), "Pinch1", confirmed=True, good=True)
    assert online.count == 100
    base.save(tmp_path / "base")
    path = tmp_path / "state.npz"
    online.save(path)
    restored = RLS(Model.load(tmp_path / "base"))
    restored.load(path)
    np.testing.assert_array_equal(restored.w, online.w)
    online.undo()
    assert online.count == 99
    online.reset()
    np.testing.assert_array_equal(online.w, base.w)
    np.testing.assert_array_equal(online.p, base.p)
    with pytest.raises(ValueError):
        RLS(base, .995).load(path)


@pytest.mark.parametrize("forgetting", [1, .999, .995, .99])
def test_rls_candidates_match_weighted_batch(forgetting):
    rng = np.random.default_rng(31)
    x = rng.normal(size=(100, 32))
    y = rng.integers(0, 4, len(x))
    base = model()
    initial, p = ridge(base.x(x[:60]), np.eye(4)[y[:60]], 5)
    base = Model(initial, p, base.mean, base.scale, base.meta)
    step = RLS(base, forgetting, prior=.1)
    for row, label in zip(x[60:80], y[60:80]):
        step.update(row, base.classes[label], confirmed=True, good=True)
    weight = forgetting ** np.arange(19, -1, -1)
    prior = forgetting**20 * .1 * np.linalg.solve(p, np.eye(33))
    d = base.x(x[60:80])
    expected = np.linalg.solve(prior + d.T @ (weight[:, None]*d),
                               prior @ initial + d.T @ (weight[:, None]*np.eye(4)[y[60:80]]))
    np.testing.assert_allclose(step.w, expected, rtol=1e-7, atol=1e-9)
    print("lambda", forgetting, "synthetic validation MSE", np.mean((base.x(x[80:])@step.w-np.eye(4)[y[80:]])**2))


def q(angle, axis=(1, 0, 0)):
    theta = np.deg2rad(angle) / 2
    return np.r_[np.cos(theta), np.sin(theta) * np.array(axis)]


@pytest.mark.parametrize("angle", [0, 45, -45, 90, -90, 360, 15, -15, 30, -30])
def test_twist_and_feature_interpolation(angle):
    reference = q(70, (0, 0, 1))
    current = multiply(reference, q(angle))
    estimated, _ = twist(reference, current)
    assert estimated == pytest.approx((angle+180)%360-180)
    assert twist(reference, -current)[0] == pytest.approx(estimated)
    pattern = np.tile(np.arange(8), 4)
    expected = np.interp(np.arange(8)+angle/45, np.arange(8), np.arange(8), period=8)
    np.testing.assert_allclose(align(pattern, estimated), np.tile(expected, 4), atol=1e-12)


def test_alignment_quality_and_reversed_direction():
    pulse = np.array([10., 2, 1, 1, 2, 1, 1, 4])
    rotated = np.roll(pulse, -1)
    assert calibrate(q(0), q(45), pulse, rotated, -1)["correlation"] == pytest.approx(1)
    with pytest.raises(ValueError, match="상관"):
        calibrate(q(0), q(45), pulse, rotated, 1)
    with pytest.raises(ValueError, match="자세"):
        twist(q(0), multiply(q(25, (0, 1, 0)), q(45)))
    with pytest.raises(ValueError):
        twist(np.zeros(4), q(0))


def test_bgapi_packets(monkeypatch):
    # EMG 알림은 두 샘플, IMU 알림은 20바이트를 전달합니다.
    raw = tuple(range(-8, 8))
    assert decode(EMG_HANDLES[0], struct.pack("<16b", *raw)) == ("emg", (raw[:8], raw[8:]))
    imu = struct.pack("<10h", 16384, 0, 0, 0, 0, 2048, 0, 0, -16, 0)
    assert decode(IMU_HANDLE, imu)[1] == ((1., 0., 0., 0.), (0., 1., 0.), (0., -1., 0.))
    with pytest.raises(struct.error):
        decode(IMU_HANDLE, imu[:-1])

    import serial

    def frame(event, group, command, data):
        return bytes((0x80 if event else 0, len(data), group, command)) + data

    class Port:
        def __init__(self, *args, **kwargs):
            self.readable = bytearray()
            self.writes = []
            self.closed = False

        def write(self, data):
            self.writes.append(data)
            group, command = data[2:4]
            response = b"\x00\x00"
            event = b""
            if (group, command) == (6, 2):
                event = frame(True, 6, 0, bytes(10) + bytes([len(MYO_SERVICE)]) + MYO_SERVICE)
            elif (group, command) == (6, 3):
                response += b"\x00"
                event = frame(True, 3, 0, b"\x00\x01")
            elif (group, command) == (4, 5):
                response = b"\x00\x00\x00"
                event = frame(True, 4, 1, bytes(3) + data[5:7])
            self.readable += frame(False, group, command, response) + event

        def read(self, count):
            chunk = bytes(self.readable[:min(count, 2)])
            del self.readable[:len(chunk)]
            return chunk

        def close(self):
            self.closed = True

    monkeypatch.setattr(serial, "Serial", Port)
    adapter = Dongle("COM1", lambda: False)
    adapter.connect()
    assert adapter.serial.writes[-1].endswith(MODE)
    assert [x[5] for x in adapter.serial.writes if x[2:4] == bytes((4, 5))] == [44, 47, 50, 53, 29, 25]
    adapter.serial.readable += frame(True, 4, 5, struct.pack("<BHBB", 0, IMU_HANDLE, 1, len(imu)) + imu)
    assert adapter.poll()[1] == "imu"
    adapter.serial.readable += frame(True, 3, 4, bytes(3))
    with pytest.raises(OSError, match="끊겼습니다"):
        adapter.poll()
    adapter.close()
    assert adapter.serial.closed


def test_live_gap_and_anonymous_block(tmp_path):
    session = Session(model(), hardware=True, directory=tmp_path)
    for i in range(30):
        session.packet(1+i*.01, np.ones((2, 8)), i%4)
    assert session.features is not None and session.result is None
    assert session.rate(session.emg_times, 1.3) == pytest.approx(203.45, abs=.01)
    session.packet(1.3, np.ones((2, 8)), 3)
    assert len(session.raw) == 2 and session.features is None
    assert session.loss == 1
    with pytest.raises(ValueError):
        session.rls(1, 1)
    session.health(2)
    assert not session.raw


def test_confirmed_trials_fit_update_and_holdout(tmp_path):
    session = Session(model(), hardware=True, directory=tmp_path)
    with pytest.raises(ValueError):
        session.confirm(SEMANTIC[0])
    rng = np.random.default_rng(36)

    def trial(role, instructed, label, now):
        session.emg_times.clear()
        session.imu_times.clear()
        session.emg_times.extend(np.linspace(now-.4, now, 81))
        session.imu_times.extend(np.linspace(now-.4, now, 21))
        session.last_emg = session.last_imu = now
        session.start(now, role, instructed)
        actual = (*SEMANTIC, REST).index(label)
        for i in range(600):
            t = now+i*.01
            if i%2 == 0:
                session.orientation(t, (q(0), None, None))
            signal = np.zeros((2, 8)) if label == REST else rng.normal(0, 2, (2, 8))
            if label != REST:
                signal[:, actual] += 30
            session.packet(t, signal.round().astype(np.int8))
        session.tick(now+6.1)
        session.confirm(label)

    trial("참조 기준", SEMANTIC[0], SEMANTIC[0], 100)
    trial("참조 현재", SEMANTIC[0], SEMANTIC[0], 110)
    assert session.alignment["applied"] == 0
    for i, cls in enumerate(SEMANTIC):
        trial("기준 Ridge", SEMANTIC[0], cls, 120+i*20)
        trial("거부 검증", cls, cls, 130+i*20)
    trial("거부 검증", REST, REST, 240)
    session.fit()
    assert session.base.verified
    assert Model.load(tmp_path / "semantic").classes == SEMANTIC
    trial("RLS 보정", SEMANTIC[0], SEMANTIC[1], 250)
    session.rls(1., 1.)
    assert session.personal[0].count > 0
    with pytest.raises(ValueError):
        session.rls(1., 1.)
    trial("독립 평가", SEMANTIC[1], SEMANTIC[1], 260)
    trial("독립 평가", REST, REST, 270)
    before = session.personal[0].w.copy()
    assert set(session.evaluate()) == {"A", "B", "C", "D"}
    np.testing.assert_array_equal(session.personal[0].w, before)
    session.undo()
    assert session.personal[0].count == 0
    trial_file = next(tmp_path.glob("trial-*.npz"))
    with np.load(trial_file, allow_pickle=False) as data:
        assert data["emg"].shape == (400, 8)
        assert data["phases"].tolist() == [0, 1, 3, 6]


def test_qt_replay_and_failure(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication
    from experiments.myo_pinch.live_test import Panel

    app = QApplication.instance() or QApplication([])
    args = SimpleNamespace(port="COM65535", local=tmp_path, replay_zip=None, hardware=False)
    panel = Panel(model(), args)
    panel.show()

    def wait_for(predicate):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            app.processEvents()
            if predicate():
                return
            time.sleep(.02)
        pytest.fail(f"{panel.worker.snapshot.get('status')} / {panel.worker.snapshot.get('message')}")

    try:
        panel.connect_button.click()
        wait_for(lambda: panel.worker.snapshot.get("result") is not None)
        assert "Replay" in panel.worker.snapshot["status"]
        panel.worker.submit("start", "RLS 보정", SEMANTIC[0])
        wait_for(lambda: "실기기" in panel.worker.snapshot.get("message", ""))
        panel.worker.submit("train", 1., 1.)
        wait_for(lambda: "의미 모델" in panel.worker.snapshot.get("message", ""))
        assert panel.worker.snapshot["count"] == 0
        panel.worker.submit("save")
        wait_for(lambda: "저장 완료" in panel.worker.snapshot.get("message", ""))
        assert (tmp_path/"replay/results.json").exists()
        panel.worker.submit("restore")
        wait_for(lambda: "복원 완료" in panel.worker.snapshot.get("message", ""))
        panel.disconnect_button.click()
        wait_for(lambda: not panel.worker.isRunning())
        panel.mode.setCurrentIndex(1)
        panel.connect_source()
        wait_for(lambda: "오류" in panel.worker.snapshot["status"])
        assert panel.worker.snapshot.get("result") is None
    finally:
        panel.close()
