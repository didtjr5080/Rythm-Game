from collections import deque
from pathlib import Path
import secrets
import time
import uuid

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import QLockFile, QSignalBlocker, QTimer
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QMainWindow, QProgressBar, QPushButton, QScrollArea, QTabWidget,
    QVBoxLayout, QWidget,
)

from experiments.myo_pinch.alignment import twist
from ..acquisition import Capture, NS
from ..hardware import OYMOTION_PROFILES, Source, ports
from ..protocol import ANGLES, CLASSES, Plan
from ..storage import Dataset
from .diagrams import Diagram

LOCAL = Path(__file__).resolve().parents[1] / "local"


class Window(QMainWindow):
    def __init__(self, replay=None, mode="oymotion", port=""):
        super().__init__()
        self.setWindowTitle("MyoSync Data Collector")
        self.resize(1120, 810)
        self.replay = replay
        self.source = self.dataset = self.block = self.capture = None
        self.dataset_lock = None
        self.clock_run = uuid.uuid4().hex
        self.connected = self.paused = False
        self.reference = self.latest_q = None
        self.active_source = None
        self.phase_events = set()
        self.emg_trace = deque(maxlen=1000)
        self.stamps = {name: deque() for name in ("emg", "quat", "acc", "gyro")}
        self.imu_seen = {}
        self.records = []
        self.messages = QLabel()
        self.messages.setWordWrap(True)
        self.tabs = QTabWidget()
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.addWidget(self.tabs)
        layout.addWidget(self.messages)
        self.setCentralWidget(body)

        device = self.page("장치")
        self.mode = QComboBox()
        for label, value in (("OYMotion gForcePro+", "oymotion"), ("Myo / BLED112", "hardware"),
                             ("합성", "synthetic"), ("공개 EMG Replay", "replay")):
            self.mode.addItem(label, value)
        self.mode.setCurrentIndex(self.mode.findData(mode))
        self.port = QComboBox()
        self.port.setEditable(True)
        self.refresh_ports()
        if port:
            self.port.setEditText(port)
        self.auto = QCheckBox("자동 재연결")
        self.auto.setChecked(True)
        self.oymotion_profile = QComboBox()
        for key, profile in OYMOTION_PROFILES.items():
            self.oymotion_profile.addItem(profile["label"], key)
        self.device_status = QLabel("연결 대기")
        self.telemetry = QLabel()
        self.telemetry.setWordWrap(True)
        device.addRow("센서", self.mode)
        device.addRow("USB 시리얼 포트", self.port)
        device.addRow(self.buttons(("검색", self.refresh_ports), ("연결", self.connect_source),
                                   ("해제", self.disconnect_source)), self.auto)
        device.addRow(self.device_status)
        device.addRow("OYMotion 수신 구성", self.oymotion_profile)
        device.addRow(self.telemetry)

        plan = self.page("수집 계획")
        self.fields = {}
        for key, title, value in (
            ("subject", "Subject ID (가명)", "S001"), ("session_start", "시작 Session 번호", "1"),
            ("sessions", "세션 수", "3"), ("repeats", "클래스당 반복", "20"),
            ("angles", "목표 착용각 (쉼표 구분)", "0"),
            ("durations", "준비, 동작, 휴식 (초)", "1, 2, 3"),
            ("seed", "무작위 시드", str(secrets.randbelow(2**31))),
            ("position", "전완부 착용 높이 및 기준 위치", ""),
        ):
            self.fields[key] = field = QLineEdit(value)
            plan.addRow(title, field)
        self.arm = QComboBox()
        self.arm.addItems(("right", "left"))
        plan.addRow("착용 팔", self.arm)
        self.purpose = QComboBox()
        self.purpose.addItem("정식 수집", "research")
        self.purpose.addItem("짧은 장치 검증", "hardware_check")
        plan.addRow("데이터 용도", self.purpose)
        self.classes = [QCheckBox(row["ko"]) for row in CLASSES.values()]
        for box in self.classes:
            box.setChecked(True)
        classes = QWidget()
        grid = QGridLayout(classes)
        for i, box in enumerate(self.classes):
            grid.addWidget(box, i//4, i%4)
            box.toggled.connect(self.update_plan)
        plan.addRow("수집 클래스", classes)
        plan.addRow(self.buttons(("장치 검증 0°×2", self.device_check_preset),
                                 ("파일럿 0°", lambda: self.preset((0,), 10)),
                                 ("1차 0°/±45°", lambda: self.preset((0, 45, -45), 20)),
                                 ("전체 9각도", lambda: self.preset(ANGLES, 20))))
        self.summary = QLabel()
        plan.addRow(self.summary)
        self.destination = QLineEdit(str(LOCAL / self.mode.currentData()))
        self.mode.currentIndexChanged.connect(self.default_destination)
        plan.addRow("저장 상위 폴더", self.destination)
        plan.addRow(self.buttons(("폴더 선택", self.choose_folder), ("새 데이터셋", self.create),
                                 ("기존 데이터셋 열기", self.restore)))
        for field in self.fields.values():
            field.textChanged.connect(self.update_plan)
        self.update_plan()

        wearing = self.page("착용 방향")
        self.block_selector = QComboBox()
        self.block_selector.currentIndexChanged.connect(self.select_block)
        self.ring = Diagram(ring=True)
        self.reworn = QCheckBox("암밴드를 실제로 벗었다가 다시 착용함")
        self.verified = QLineEdit()
        self.verified.setPlaceholderText("외부 측정값이 없으면 비워 두세요")
        self.method = QLineEdit()
        self.current_orientation = QLabel()
        self.current_orientation.setWordWrap(True)
        wearing.addRow("세션 / 목표 각도", self.block_selector)
        wearing.addRow(self.ring)
        wearing.addRow(QLabel("같은 팔과 착용 높이를 유지하세요. 전완을 기준 자세에 두고 암밴드만 회전하세요."))
        wearing.addRow("외부 확인 각도 (°)", self.verified)
        wearing.addRow("외부 확인 방법", self.method)
        wearing.addRow(self.reworn)
        wearing.addRow(self.current_orientation)
        wearing.addRow(self.buttons(("0° 기준 Quaternion 저장", self.save_reference),
                                    ("착용 조건 확인", self.confirm_wear)))

        capture = self.page("측정")
        self.cue = QLabel("착용 조건을 확인하세요")
        self.cue.setWordWrap(True)
        self.drawing = Diagram()
        self.progress = QProgressBar()
        self.progress_label = QLabel()
        capture.addRow(self.cue)
        capture.addRow(self.drawing)
        capture.addRow(self.progress_label)
        capture.addRow(self.progress)
        self.trace_plot, self.curves = self.plot()
        capture.addRow(self.trace_plot)
        self.capture_status = QLabel()
        self.capture_status.setWordWrap(True)
        capture.addRow(self.capture_status)
        capture.addRow(self.buttons(("시작", self.start), ("일시 정지", self.pause), ("재개", self.resume),
                                    ("세션 CSV 갱신", self.save_csv), ("종료", self.close)))

        review = self.page("검토 및 완료")
        self.review_summary = QLabel()
        self.review_summary.setWordWrap(True)
        self.entries = QListWidget()
        self.entries.setMaximumHeight(150)
        self.entries.currentRowChanged.connect(self.show_record)
        self.review_plot, self.review_curves = self.plot()
        self.label = QComboBox()
        for key, row in CLASSES.items():
            self.label.addItem(row["ko"], key)
        self.reason = QLineEdit()
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        review.addRow(self.review_summary)
        review.addRow(self.entries)
        review.addRow(self.review_plot)
        review.addRow(self.detail)
        review.addRow("실제 수행", self.label)
        review.addRow("제외 또는 변경 사유", self.reason)
        review.addRow(self.buttons(("지시 동작 확인", lambda: self.review_label("same")),
                                  ("선택 라벨로 수정", lambda: self.review_label("correct")),
                                  ("제외", lambda: self.review_label("reject")),
                                  ("재측정", lambda: self.review_label("retry")),
                                  ("검증 데이터 내보내기", self.export)))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(45)

    def page(self, name):
        panel = QWidget()
        form = QFormLayout(panel)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(panel)
        self.tabs.addTab(scroll, name)
        return form

    def buttons(self, *items):
        panel = QWidget()
        row = QHBoxLayout(panel)
        row.setContentsMargins(0, 0, 0, 0)
        for name, callback in items:
            button = QPushButton(name)
            button.clicked.connect(lambda checked=False, fn=callback: self.safe(fn))
            row.addWidget(button)
        return panel

    def safe(self, callback):
        try:
            callback()
        except (OSError, ValueError, RuntimeError) as exc:
            self.messages.setText(str(exc))

    @staticmethod
    def plot():
        plot = pg.PlotWidget(background="#121c27")
        plot.setMinimumHeight(230)
        plot.setMaximumHeight(365)
        plot.setMouseEnabled(x=False, y=False)
        plot.setLabel("bottom", "수신 샘플 · 채널별 중앙값 및 공통 스케일로 표시")
        plot.getAxis("left").setTicks([[(i*2.5, f"CH{i+1}") for i in range(8)]])
        plot.setYRange(-1.5, 19)
        colors = ("#8dc5f5", "#65d9cc", "#9acf8c", "#e5cf84", "#f5aa86", "#ed9fb7", "#c1a4ee", "#a0b0df")
        return plot, [plot.plot(pen=color) for color in colors]

    @staticmethod
    def draw(curves, raw):
        if len(raw) == 0:
            for curve in curves:
                curve.clear()
            return
        data = np.asarray(raw)
        centered = data - np.median(data, axis=0)
        scale = max(float(np.max(np.abs(centered))), 10.)
        for i, curve in enumerate(curves):
            curve.setData(centered[:, i]/scale + i*2.5)

    def refresh_ports(self):
        previous = self.port.currentText()
        self.port.clear()
        self.port.addItems(["", *ports()])
        self.port.setEditText(previous)

    def connect_source(self):
        if self.source and self.source.isRunning():
            raise ValueError("먼저 현재 장치 연결을 해제하세요")
        mode = self.mode.currentData()
        if mode == "replay" and not self.replay:
            path, _ = QFileDialog.getOpenFileName(self, "공개 Pinch.zip 선택", filter="ZIP (*.zip)")
            if not path:
                return
            self.replay = Path(path)
        self.active_source = mode
        self.source = Source(mode, self.port.currentText().strip(), self.replay, self.auto.isChecked(),
                             oymotion_profile=self.oymotion_profile.currentData())
        self.source.packet.connect(self.packet)
        self.source.status.connect(self.status)
        self.source.start()

    def disconnect_source(self):
        if self.source and self.source.isRunning():
            self.status("disconnected", "사용자가 연결 해제")
            self.source.requestInterruption()

    def status(self, code, message):
        self.device_status.setText(message)
        if code == "connected":
            self.connected = True
        elif code in ("disconnected", "error"):
            self.connected = False
            self.latest_q = None
            self.imu_seen.clear()
            self.emg_trace.clear()
            for stamps in self.stamps.values():
                stamps.clear()
            if self.capture:
                self.safe(lambda: self.interrupt("disconnected"))
            self.block = None
        elif code == "invalid" and self.capture:
            self.capture.flags.add("malformed_packet")
        self.safe(lambda: self.log_event(code, detail=message))

    def packet(self, stamp, kind, data, handle):
        if kind == "emg":
            self.emg_trace.extend(data)
            self.stamps["emg"].extend([stamp]*len(data))
        else:
            parts = dict(zip(("quat", "acc", "gyro"), data)) if kind == "imu" else {kind: data}
            for name, value in parts.items():
                self.imu_seen[name] = value
                self.stamps[name].append(stamp)
                if name == "quat" and np.isfinite(value).all() and .8 <= np.linalg.norm(value) <= 1.2:
                    self.latest_q = (stamp, list(value))
        if self.capture:
            self.capture.add(stamp, kind, data, handle)

    def read_plan(self):
        data = {key: widget.text().strip() for key, widget in self.fields.items()}
        for key in ("sessions", "session_start", "repeats", "seed"):
            data[key] = int(data[key])
        for key in ("angles", "durations"):
            data[key] = tuple(float(x) for x in data[key].split(","))
        return Plan(**data, arm=self.arm.currentText(),
                    labels=tuple(key for key, box in zip(CLASSES, self.classes) if box.isChecked()))

    def update_plan(self):
        try:
            plan = self.read_plan()
            n = len(plan.angles)*len(plan.labels)*plan.sessions*plan.repeats
            seconds = n*sum(plan.durations)
            self.summary.setText(f"{n} trials · 최소 {seconds/60:.1f}분 · 예상 CSV 약 {seconds*.07:.1f} MB")
        except ValueError:
            self.summary.setText("계획 값을 확인하세요")

    def preset(self, angles, repeats):
        self.fields["angles"].setText(", ".join(map(str, angles)))
        self.fields["repeats"].setText(str(repeats))

    def device_check_preset(self):
        # COLLECTION_PROTOCOL: 0°·1세션·클래스당 2회, 정식 데이터와 분리된 폴더.
        self.preset((0,), 2)
        self.fields["sessions"].setText("1")
        self.purpose.setCurrentIndex(self.purpose.findData("hardware_check"))
        self.destination.setText(str(LOCAL / "device_check"))

    def default_destination(self):
        self.destination.setText(str(LOCAL / self.mode.currentData()))

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "저장 상위 폴더")
        if path:
            self.destination.setText(path)

    def create(self):
        self.check_dataset_change()
        root = Path(self.destination.text()).expanduser().resolve() / f"MyoSync_{uuid.uuid4().hex[:12]}"
        source = self.mode.currentData()
        purpose = "software_test" if source in ("synthetic", "replay") else self.purpose.currentData()
        self.set_dataset(Dataset.create(root, self.read_plan(), source, purpose,
                                        oymotion_profile=self.oymotion_profile.currentData()))

    def restore(self):
        self.check_dataset_change()
        path = QFileDialog.getExistingDirectory(self, "dataset_manifest.json이 있는 폴더")
        if path:
            self.set_dataset(Dataset(path))

    def check_dataset_change(self):
        if self.capture:
            raise ValueError("현재 trial을 종료하세요")

    def set_dataset(self, dataset):
        lock = QLockFile(str(dataset.root / ".write.lock"))
        if not lock.tryLock(0):
            raise ValueError("다른 창이 이 데이터셋을 열고 있습니다")
        if self.dataset_lock:
            self.dataset_lock.unlock()
        self.dataset_lock = lock
        self.dataset, self.block, self.reference = dataset, None, None
        self.paused = False
        with QSignalBlocker(self.block_selector):
            self.block_selector.clear()
            for item in dataset.protocol["blocks"]:
                self.block_selector.addItem(f"{item['session_id']} · {item['angle']:+g}°", item)
        target_mode = self.mode.findData(dataset.manifest["source"])
        self.mode.setCurrentIndex(target_mode)
        self.select_block()
        for block in dataset.blocks():
            dataset.materialize(block)
        self.reload_review()
        self.messages.setText(str(dataset.root))
        self.tabs.setCurrentIndex(2)

    def select_block(self):
        if self.capture:
            self.safe(lambda: self.interrupt("wear_changed"))
        self.block = None
        self.verified.clear()
        self.method.clear()
        self.reworn.setChecked(False)
        item = self.block_selector.currentData()
        if item:
            self.ring.angle = item["angle"]
            self.ring.update()
            self.cue.setText("착용 조건을 확인하세요")

    def quaternion(self):
        if not self.latest_q or time.perf_counter_ns() - self.latest_q[0] > NS:
            raise ValueError("최근 Quaternion을 수신한 뒤 기준 자세를 확인하세요")
        return self.latest_q[1]

    def save_reference(self):
        item = self.block_selector.currentData()
        if not self.dataset or not item or item["angle"] != 0 or self.active_source != self.dataset.manifest["source"]:
            raise ValueError("데이터셋과 같은 센서를 연결하고 0° 블록에서 기준을 저장하세요")
        q = self.quaternion()
        self.reference = (item["session_id"], q)
        self.dataset.event(None, "reference_pose", time.perf_counter_ns(), clock_run_id=self.clock_run,
                           quaternion=q, session_id=item["session_id"])
        self.messages.setText("0° 기준 Quaternion 저장됨")

    def confirm_wear(self):
        if self.capture:
            raise ValueError("현재 trial을 종료하세요")
        if not self.dataset or not self.connected or self.active_source != self.dataset.manifest["source"]:
            raise ValueError("데이터셋과 동일한 입력 소스를 먼저 연결하세요")
        expected = self.dataset.manifest.get("oymotion_profile")
        if self.active_source == "oymotion" and expected and expected != self.source.oymotion_profile:
            raise ValueError(f"데이터셋 수신 구성({OYMOTION_PROFILES[expected]['label']})으로 다시 연결하세요")
        item = self.block_selector.currentData()
        verified = float(self.verified.text()) if self.verified.text().strip() else None
        if verified is not None and (not np.isfinite(verified) or abs(verified) > 180 or not self.method.text().strip()):
            raise ValueError("확인 각도와 외부 측정 방법을 확인하세요")
        emg_only = self.active_source == "oymotion" and not self.source.oymotion_imu
        q = self.quaternion() if self.active_source != "replay" and not emg_only else None
        reference = self.reference[1] if self.reference and self.reference[0] == item["session_id"] else (
            self.dataset.reference(item["session_id"]))
        estimate, swing = None, None
        if reference and q:
            try:
                estimate, swing = twist(reference, q)
            except ValueError:
                pass
        settings = self.dataset.protocol["settings"]
        self.block = self.dataset.open_block(item, dict(target_angle_deg=item["angle"], verified_angle_deg=verified,
                 imu_requested=not emg_only and self.active_source != "replay",
                 verified_method=self.method.text().strip() if verified is not None else None,
                 estimated_angle_deg=estimate, estimated_valid=estimate is not None and self.active_source != "oymotion",
                 swing_deg=swing,
                 quat_order="wxyz", coordinate_convention=("SDK sensor axes; twist sign unverified"
                 if self.active_source == "oymotion" else "sensor-to-world; local +X twist"),
                 reference_quaternion=reference, current_quaternion=q, arm=settings["arm"],
                 position=settings["position"], reworn=self.reworn.isChecked()))
        self.paused = False
        self.log_event("wear_confirmed", target_angle_deg=item["angle"])
        self.messages.setText(f"착용 확인 · 목표 {item['angle']:+g}° · IMU 추정 {estimate}")
        self.tabs.setCurrentIndex(3)

    def log_event(self, name, stamp=None, **details):
        if self.dataset:
            self.dataset.event(self.block, name, stamp if stamp is not None else time.perf_counter_ns(),
                               clock_run_id=self.clock_run, **details)

    def start(self):
        if self.capture or self.paused or not self.block or not self.connected:
            raise ValueError("장치와 착용 조건을 확인하고 일시 정지를 해제하세요")
        item = self.block_selector.currentData()
        previous = [r for _, r in self.dataset.records()
                    if r["session_id"] == item["session_id"] and r["target_angle_deg"] == item["angle"]]
        completed = {r["slot"] for r in previous if r["label_status"] != "rejected"}
        slot = next((i for i in range(len(item["labels"])) if i not in completed), None)
        if slot is None:
            self.cue.setText("COMPLETED · 검토 후 다음 착용 조건을 시작하세요")
            self.log_event("block_completed")
            return
        now = time.perf_counter_ns()
        self.trial = dict(trial_id=uuid.uuid4().hex, slot=slot, clock_run_id=self.clock_run,
                          attempt=1+sum(r["slot"] == slot for r in previous), commanded_label=item["labels"][slot])
        profile = OYMOTION_PROFILES[self.source.oymotion_profile] if self.active_source == "oymotion" else None
        self.capture = Capture(now, self.dataset.protocol["settings"]["durations"], self.active_source,
                               **(dict(emg_rate=profile["emg_rate"], imu_kinds=profile["imu"]) if profile else {}))
        self.drawing.label = self.trial["commanded_label"]
        self.drawing.update()
        self.phase_events = set()
        self.progress_label.setText(f"Trial {slot+1}/{len(item['labels'])}")
        self.messages.clear()

    def finish(self, now, rejected=None):
        capture = self.capture
        self.capture = None
        edges = capture.edges
        if rejected:
            capture.flags.add(rejected)
        fields = ("preparation_start_ns", "action_start_ns", "action_end_ns", "rest_end_ns")
        record = dict(self.trial, **dict(zip(fields, edges)), emg=capture.emg, imu=capture.imu,
                      quality=capture.quality(now), actual_end_ns=now)
        try:
            self.dataset.save(self.block, record)
        except (OSError, ValueError):
            self.capture = capture
            raise
        if rejected:
            self.dataset.label(self.block, record["trial_id"], None, rejected, now, self.clock_run)
        self.dataset.materialize(self.block)
        self.log_event("trial_saved", now, trial_id=record["trial_id"])
        self.cue.setText("REJECTED · 원본 보존" if rejected else "LABEL_CONFIRMATION · 저장됨. 검토 탭에서 라벨을 확인하세요")
        self.reload_review()

    def interrupt(self, reason):
        if self.capture:
            self.finish(time.perf_counter_ns(), reason)

    def pause(self):
        self.interrupt("paused_partial_trial")
        self.paused = True
        self.log_event("paused")
        self.cue.setText("PAUSED · 중단된 trial은 재개 후 처음부터 측정합니다")

    def resume(self):
        if not self.block or not self.connected:
            raise ValueError("재연결한 뒤 착용 조건을 다시 확인하세요")
        self.paused = False
        self.log_event("resumed")
        self.cue.setText("READY · 시작을 누르세요")

    def save_csv(self):
        if not self.dataset:
            raise ValueError("데이터셋을 먼저 여세요")
        for block in self.dataset.blocks():
            self.dataset.materialize(block)
        self.log_event("session_checkpoint")
        self.messages.setText(f"CSV 갱신 완료 · {self.dataset.root}")

    def tick(self):
        now = time.perf_counter_ns()
        rates = {}
        for name, stamps in self.stamps.items():
            while stamps and stamps[0] < now - 2*NS:
                stamps.popleft()
            rates[name] = len(stamps)/2
        self.telemetry.setText(" · ".join(f"{name} {rate:.1f} Hz" for name, rate in rates.items()))
        self.current_orientation.setText(" · ".join(f"{k} {np.round(v, 3)}" for k, v in self.imu_seen.items()))
        warnings = ", ".join(sorted(self.capture.flags)) if self.capture else ""
        self.capture_status.setText(" · ".join(filter(None, (
            self.device_status.text(), self.telemetry.text(), self.current_orientation.text(), warnings))))
        self.draw(self.curves, self.emg_trace)
        if not self.capture:
            return
        current = self.capture
        phase = current.phase(now)
        trial_id = self.trial["trial_id"]
        for name, stamp in zip(("preparation_start", "action_start", "rest_start", "rest_end"), current.edges):
            if now >= stamp and name not in self.phase_events:
                self.phase_events.add(name)
                self.safe(lambda: self.log_event(name, stamp, trial_id=trial_id, observed_ns=now))
        if phase == "LABEL_CONFIRMATION":
            if now >= current.edges[-1] + 100_000_000:
                self.safe(lambda: self.finish(now))
            return
        spec = self.dataset.classes[self.trial["commanded_label"]]
        end = current.edges[("READY", "PREPARATION", "ACTION", "REST").index(phase)]
        self.cue.setText(f"{phase} · {spec['ko']} · {max(0, (end-now)/NS):.1f}초\n{spec['cue']}")
        self.progress.setValue(int(100*(now-current.edges[0])/(current.edges[-1]-current.edges[0])))

    def reload_review(self):
        from collections import Counter

        with QSignalBlocker(self.entries):
            index = self.entries.currentRow()
            self.records = self.dataset.records()
            self.entries.clear()
            for _, record in self.records:
                spec = self.dataset.classes[record["commanded_label"]]
                self.entries.addItem(f"{record['session_id']} / {record['target_angle_deg']:+g}° / "
                                     f"{spec['ko']} / {record['label_status']} / {record['quality_status']}")
            self.entries.setCurrentRow(min(max(index, 0), len(self.records)-1))
        statuses = Counter(r["label_status"] for _, r in self.records)
        balance = Counter((r["session_id"], r["target_angle_deg"], self.dataset.classes[
            r["confirmed_label"] if r["confirmed_label"] is not None else r["commanded_label"]]["ko"])
                          for _, r in self.records)
        valid = sum(r["quality_status"] == "ok" and r["label_status"] in ("confirmed", "corrected")
                    for _, r in self.records)
        groups = "; ".join(f"{session}/{angle:+g}°/{label} {n}" for (session, angle, label), n in sorted(balance.items()))
        self.review_summary.setText(f"전체 {len(self.records)} · 유효 {valid} · {dict(statuses)}\n"
                                    f"{groups}\n{self.dataset.root}")
        self.show_record(self.entries.currentRow())

    def show_record(self, index):
        if not 0 <= index < len(self.records):
            self.detail.clear()
            self.draw(self.review_curves, [])
            return
        _, record = self.records[index]
        self.draw(self.review_curves, [row[5:] for row in record["emg"]])
        last = next((row for row in reversed(record["imu"]) if row), None)
        self.detail.setText(f"EMG {record['emg_sample_count']} / IMU {record['imu_sample_count']}\n"
                            f"품질 {record['quality']}\n최근 IMU 이벤트 {last}\n라벨 이력 {record['history']}")

    def review_label(self, operation):
        index = self.entries.currentRow()
        if not 0 <= index < len(self.records):
            raise ValueError("검토할 trial을 선택하세요")
        block, record = self.records[index]
        label = record["commanded_label"] if operation == "same" else self.label.currentData() if operation == "correct" else None
        reason = self.reason.text().strip() or ("재측정" if operation == "retry" else "사용자 제외" if label is None else "")
        now = time.perf_counter_ns()
        self.dataset.label(block, record["trial_id"], label, reason, now, self.clock_run)
        self.dataset.materialize(block)
        self.dataset.event(block, "retry" if operation == "retry" else "label_review", now,
                           clock_run_id=self.clock_run, trial_id=record["trial_id"], label=label, reason=reason)
        self.reload_review()

    def export(self):
        if not self.dataset:
            raise ValueError("데이터셋을 먼저 여세요")
        path = QFileDialog.getExistingDirectory(self, "내보낼 상위 폴더")
        if path:
            target = Path(path) / f"MyoSync_export_{uuid.uuid4().hex[:12]}"
            count = self.dataset.export(target)
            self.messages.setText(f"유효 라벨 {count}개 내보냄 · {target}")

    def closeEvent(self, event):
        try:
            self.interrupt("session_closed")
            self.log_event("session_closed")
        except (OSError, ValueError) as exc:
            self.messages.setText(str(exc))
            event.ignore()
            return
        if self.source and self.source.isRunning():
            self.source.requestInterruption()
            # CollectorReader.close waits up to 10 s for the vendor SDK to drop the BLE link.
            if not self.source.wait(12000):
                event.ignore()
                return
        if self.dataset_lock:
            self.dataset_lock.unlock()
        event.accept()
