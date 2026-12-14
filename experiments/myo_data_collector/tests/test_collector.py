import pytest

from experiments.myo_data_collector.protocol import Plan, ANGLES
from experiments.myo_data_collector.acquisition import Capture
from experiments.myo_data_collector.storage import Dataset


def test_plan_balanced_reproducible():
    plan = Plan(angles=ANGLES, repeats=3, sessions=2, seed=17)
    assert plan.sequence() == Plan(**plan.metadata()).sequence()
    for block in plan.sequence():
        assert sorted(block["labels"]) == sorted(list(range(7)) * 3)
        assert all(a != b for a, b in zip(block["labels"], block["labels"][1:]))
    assert len(plan.sequence()) == 18


def test_capture_quality_and_state():
    capture = Capture(10**9, (1, 2, 3))
    assert capture.phase(10**9) == "PREPARATION"
    assert capture.phase(2*10**9) == "ACTION"
    assert capture.phase(4*10**9) == "REST"
    assert capture.phase(7*10**9) == "LABEL_CONFIRMATION"
    capture.add(2*10**9, "emg", [[0]*7], 0)
    capture.add(2*10**9, "imu", ([0]*4, [0]*3, [0]*3))
    capture.add(2*10**9, "emg", [[0]*8]*2, 0)
    capture.add(10**9, "emg", [[0]*8]*2, 1)
    capture.flags.add("disconnected")
    assert {"invalid_emg", "invalid_imu", "timestamp_regression", "disconnected",
            "emg_action_short", "imu_action_short"} <= set(capture.quality()["warnings"])
    assert Capture(0, (1, 2, 3)).quality()["warnings"]


def test_store_restore_labels_export_and_collision(tmp_path, monkeypatch):
    plan = Plan(angles=(0,), sessions=1, repeats=1)
    store = Dataset.create(tmp_path / "data", plan, "synthetic")
    with pytest.raises(FileExistsError):
        Dataset.create(store.root, plan, "synthetic")
    block = store.open_block(store.protocol["blocks"][0], {"target_angle_deg": 0})
    trial = {"trial_id": "trial-1", "commanded_label": 1, "slot": 0,
             "quality": {"warnings": []}, "emg": [], "imu": []}
    store.save(block, trial)
    with pytest.raises(FileExistsError):
        store.save(block, trial)
    restored = Dataset(store.root)
    assert restored.records()[0][1]["label_status"] == "pending"
    assert restored.export(tmp_path / "empty") == 0
    restored.label(block, "trial-1", 2)
    assert restored.records()[0][1]["label_status"] == "corrected"
    assert restored.export(tmp_path / "confirmed") == 1
    def fail(*args, **kwargs):
        raise OSError("disk error")
    monkeypatch.setattr(restored, "_atomic", fail)
    with pytest.raises(OSError):
        restored.save(block, {**trial, "trial_id": "trial-2"})
    assert len(restored.records()) == 1


def test_oymotion_independent_streams():
    capture = Capture(0, (1, 2, 3), "oymotion")
    capture.add(10**9, "emg", [[2050]*8]*8)
    capture.add(10**9 + 1, "quat", (1, 0, 0, 0))
    capture.add(10**9 + 2, "acc", (0, 0, 1))
    capture.add(10**9 + 3, "gyro", (1, 2, 3))
    assert len(capture.emg) == 8 and capture.emg[0][-1] == 2050
    assert capture.imu[0][6:12] == [None]*6
    assert capture.imu[1][2:6] == [None]*4
    assert capture.imu[2][-4:] == [1., 2., 3., "gyro"]


def test_gui_trial_pause_restore_and_export(tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QApplication
    from experiments.myo_data_collector.gui import Window

    app = QApplication.instance() or QApplication([])
    window = Window(mode="synthetic")
    window.destination.setText(str(tmp_path))
    window.fields["sessions"].setText("1")
    window.fields["repeats"].setText("1")
    window.fields["durations"].setText("0.2, 0.4, 0.2")
    window.create()
    window.connected = True
    window.active_source = "synthetic"
    with pytest.raises(ValueError, match="착용"):
        window.start()
    monkeypatch.setattr(window, "quaternion", lambda: [1, 0, 0, 0])
    window.save_reference()
    window.confirm_wear()
    window.start()
    slot = window.trial["slot"]
    window.pause()
    assert window.dataset.records()[0][1]["label_status"] == "rejected"
    window.resume()
    window.start()
    assert window.trial["slot"] == slot and window.trial["attempt"] == 2
    start = window.capture.edges[0]
    for i in range(80):
        stamp = start + i*10**7
        window.packet(stamp, "emg", [[i % 12]*8, [(i+1) % 12]*8], None)
        if i % 2 == 0:
            window.packet(stamp, "imu", ((1, 0, 0, 0), (0, 0, 1), (0, 0, 0)), None)
    window.finish(window.capture.edges[-1])
    root = window.dataset.root
    window.close()
    restored = Window(mode="synthetic")
    restored.set_dataset(Dataset(root))
    pending = next(i for i, (_, row) in enumerate(restored.records) if row["label_status"] == "pending")
    restored.entries.setCurrentRow(pending)
    assert restored.dataset.export(tmp_path / "before-review") == 0
    restored.review_label("same")
    assert restored.dataset.export(tmp_path / "after-review") == 1
    restored.close()


def test_source_connection_failure_and_disconnect(monkeypatch):
    from experiments.myo_data_collector import hardware

    class BrokenDongle:
        def __init__(self, *args):
            pass

        def connect(self):
            raise OSError("test connection failure")

        def close(self):
            pass

    monkeypatch.setattr(hardware, "Dongle", BrokenDongle)
    worker = hardware.Source("hardware", "COM65535", None, False)
    status = []
    worker.status.connect(lambda kind, message: status.append(kind))
    worker.run()
    assert status == ["connecting", "error", "disconnected"]


def test_oymotion_reopens_after_disconnect_and_stuck_search(monkeypatch):
    from experiments.myo_data_collector import hardware
    from experiments.myo_data_collector.hardware import oymotion

    clock = 0
    interrupted = False
    readers, statuses = [], []
    worker = hardware.Source("oymotion", "COM9", None, True)
    worker.status.connect(lambda kind, message: statuses.append((kind, message)))

    class FakeReader:
        error = None
        stopped = False

        def __init__(self, port, packet, status, *, imu, switch, emg_rate):
            assert port == "COM9"
            assert not imu and (switch, emg_rate) == (0x80, 500)
            assert all(reader.stopped for reader in readers)
            readers.append(self)
            self.connected = self.verified = len(readers) != 2
            self.status = "SCANNING FOR ARMBAND"
            self.notify = status
            if self.connected:
                packet(clock+1, "emg", [[2000]*8], None)

        def close(self):
            self.stopped = True

    def sleep(milliseconds):
        nonlocal clock, interrupted
        clock += milliseconds*1_000_000
        if len(readers) == 1 and not readers[0].stopped:
            readers[0].notify("disconnected", "test disconnect")
        if len(readers) == 3:
            interrupted = True

    monkeypatch.setattr(oymotion, "CollectorReader", FakeReader)
    monkeypatch.setattr(hardware.time, "perf_counter_ns", lambda: clock)
    monkeypatch.setattr(worker, "msleep", sleep)
    monkeypatch.setattr(worker, "isInterruptionRequested", lambda: interrupted)
    worker.oymotion()
    assert len(readers) == 3 and all(reader.stopped for reader in readers)
    assert [kind for kind, _ in statuses].count("connected") == 2
    assert any("30초" in message for kind, message in statuses if kind == "error")
    assert any("마지막 단계: SCANNING FOR ARMBAND" in message for kind, message in statuses if kind == "error")


def test_oymotion_profiles_exclude_reproduced_uart_overflow():
    # 2026-12-14: 500Hz/12bit EMG + Quaternion/Acc/Gyro stalled every stream after ~0.5 s and
    # wedged the 115200-baud dongle. Only the hardware-verified profiles may be offered.
    from experiments.myo_data_collector.hardware.profiles import OYMOTION_PROFILES
    from experiments.myo_data_collector.hardware.oymotion import ACC, GYRO, QUAT, EMG_RAW

    for profile in OYMOTION_PROFILES.values():
        assert profile["switch"] & EMG_RAW
        assert not (profile["emg_rate"] == 500 and profile["switch"] & (ACC | GYRO))
        kinds = {"quat": QUAT, "acc": ACC, "gyro": GYRO}
        assert profile["switch"] == EMG_RAW | sum(kinds[k] for k in profile["imu"])


def test_source_passes_profile_to_reader(monkeypatch):
    from experiments.myo_data_collector import hardware
    from experiments.myo_data_collector.hardware import oymotion

    seen = {}

    class FakeReader:
        error, connected, verified, status, stopped = "stop", False, False, "", True

        def __init__(self, port, packet, status, **config):
            seen.update(config)

        def close(self):
            pass

    monkeypatch.setattr(oymotion, "CollectorReader", FakeReader)
    worker = hardware.Source("oymotion", "COM9", None, False, oymotion_profile="emg250_imu")
    worker.oymotion()
    assert seen == dict(imu=True, switch=0x93, emg_rate=250)


def test_collector_reader_close_outlasts_sdk_deinit():
    # The vendor hub_deinit waits ~5.5 s for link termination; a 3 s join let the process exit
    # mid-teardown and the next scan could not find the armband.
    from experiments.myo_data_collector.hardware.oymotion import CollectorReader

    joined = []

    class Thread:
        def join(self, timeout):
            joined.append(timeout)

        def is_alive(self):
            return False

    reader = CollectorReader.__new__(CollectorReader)
    reader._stop = __import__("threading").Event()
    reader._thread = Thread()
    reader.close()
    assert reader._stop.is_set() and joined[0] >= 6 and reader.stopped


def test_emg_decoding_by_resolution():
    from experiments.myo_data_collector.hardware.oymotion import decode_emg

    twelve = bytes(range(16))
    assert decode_emg(twelve, 12)[0][0] == 0x0100
    assert decode_emg(bytes(range(16)), 8) == [tuple(range(8)), tuple(range(8, 16))]
    with pytest.raises(ValueError):
        decode_emg(bytes(12), 8)


def test_capture_quality_follows_profile_rate_and_streams():
    capture = Capture(0, (1, 2, 3), "oymotion", emg_rate=250, imu_kinds=("quat",))
    for tick in range(1, 2000):
        stamp = tick * 2_000_000
        if tick % 2 == 0:
            capture.add(stamp, "emg", [[2048]*8])
        if tick % 10 == 0:
            capture.add(stamp, "quat", (1, 0, 0, 0))
    quality = capture.quality()
    assert round(quality["action_rates_hz"]["emg"]) == 250
    assert set(quality["action_rates_hz"]) == {"emg", "quat"}
    assert not {"emg_rate", "emg_action_short", "quat_action_short"} & set(quality["warnings"])
