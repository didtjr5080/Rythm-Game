"""독립 PyQt6 검증 프로그램."""
import argparse
import json
from pathlib import Path
from queue import Empty, Full, Queue
from struct import error as PacketError
import sys
import time

import numpy as np
from PyQt6.QtCore import QPointF, Qt, QThread, QTimer
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QGridLayout, QLabel, QLineEdit, QMainWindow,
    QProgressBar, QPushButton, QWidget,
)

from .core import FEATURES, Model, RLS, validate_state, write_npz
from .hardware import Dongle, EMG_HANDLES
from .session import FORGETTING, REST, ROLES, TITLES, Session
from .train import recordings

ROOT = Path(__file__).resolve().parent


def replay(path, size):
    if path:
        return next(raw for subject, session, raw, *_ in recordings(path) if (subject, session) == (19, 1))
    rng = np.random.default_rng(7)
    raw = rng.normal(size=(size * 40, 8)) * np.arange(1, 9)
    raw[size*10:size*20] = 0
    return raw.astype(np.int8)


class Worker(QThread):
    def __init__(self, model, hardware, port, replay_zip, directory):
        super().__init__()
        self.model, self.hardware, self.port, self.replay_zip = model, hardware, port, replay_zip
        self.directory = directory
        self.commands = Queue(maxsize=16)
        self.snapshot = {"status": "연결 중" if hardware else "Replay 준비 중"}

    def submit(self, kind, *args):
        try:
            self.commands.put_nowait((kind, args))
        except Full as exc:
            raise ValueError("처리 대기 중인 요청이 많습니다") from exc

    def command(self, run, time_now, kind, args):
        if kind == "start":
            run.start(time_now, *args)
        elif kind == "confirm":
            run.confirm(*args)
        elif kind == "discard":
            run.pending = run.active = None
        elif kind == "rewear":
            run.rewear()
        elif kind == "fit":
            run.fit()
        elif kind == "load_base":
            run.load_base(Model.load(self.directory / "semantic"))
        elif kind == "train":
            run.rls(*args)
        elif kind == "reset":
            run.personal = [RLS(run.base), RLS(run.base)]
            run.applied.clear()
            run.previous = None
            run.rls_report = None
        elif kind == "undo":
            run.undo()
        elif kind == "evaluate":
            self.results = run.evaluate()
            if not self.results:
                raise ValueError("평가 가능한 실험군이 없습니다")
            self.message = " · ".join(f"{k} 정확도 {v['accuracy']:.1%}" for k, v in self.results.items())
        elif kind == "save":
            self.directory.mkdir(parents=True, exist_ok=True)
            state = dict(alignment=run.alignment, reference=run.reference, evaluation=self.results,
                         rls=getattr(run, "rls_report", None), applied=sorted(run.applied),
                         settings=[run.personal[0].forgetting, run.personal[0].prior],
                         base=run.personal[0].identity(), count=run.personal[0].count)
            write_npz(self.directory / "personal.npz", w=np.stack([m.w for m in run.personal]),
                      p=np.stack([m.p for m in run.personal]), state=json.dumps(state, ensure_ascii=False))
            (self.directory / "results.json").write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
            self.message = "로컬 결과 및 모델 저장 완료"
        elif kind == "restore":
            with np.load(self.directory / "personal.npz", allow_pickle=False) as arrays:
                state = json.loads(arrays["state"].item())
                models = [RLS(run.base, *state["settings"]) for _ in range(2)]
                if (state["base"] != models[0].identity() or type(state["count"]) is not int
                        or state["count"] < 0 or len(arrays["w"]) != 2 or len(arrays["p"]) != 2):
                    raise ValueError("?? ?? ?? ??? ?? ?? ??")
                for model, w, p in zip(models, arrays["w"], arrays["p"]):
                    validate_state(w, p, len(run.base.classes))
                    model.w, model.p, model.count = w, p, state["count"]
            run.personal, run.applied = models, set(state["applied"])
            run.previous = None
            self.message = "개인화 복원 완료 · 재착용 보정은 다시 수행하세요"

    def run(self):
        device = None
        mode = "Hardware" if self.hardware else "Replay"
        self.results, self.message = {}, ""
        try:
            run = Session(self.model, self.hardware, self.directory)
            if self.hardware:
                device = Dongle(self.port, self.isInterruptionRequested)
                device.connect()
            else:
                tape = replay(self.replay_zip, self.model.windows.size)
            cursor = 0
            start = time.perf_counter()
            replay_time = start
            last_draw = 0.
            while not self.isInterruptionRequested():
                now = time.perf_counter()
                try:
                    kind, args = self.commands.get_nowait()
                except Empty:
                    pass
                else:
                    try:
                        self.message = ""
                        self.command(run, now, kind, args)
                        if kind in ("fit", "load_base", "train", "reset", "undo", "restore", "rewear"):
                            self.results = {}
                    except (ValueError, OSError, KeyError) as exc:
                        self.message = str(exc)
                if device:
                    packet = device.poll()
                    now = time.perf_counter()
                    if packet:
                        handle, kind, data = packet
                        if kind == "emg":
                            run.packet(now, data, EMG_HANDLES.index(handle))
                        else:
                            run.orientation(now, data)
                    if now - (run.last_emg or start) > 3 or now - (run.last_imu or start) > 3:
                        raise TimeoutError("EMG 또는 IMU 스트림 수신이 중단되었습니다")
                else:
                    if cursor == len(tape):
                        cursor = 0
                        run.invalidate()
                    step = max(1, run.windows.hz // 20)
                    rows = tape[cursor:cursor+step]
                    run.packet(replay_time, rows)
                    cursor += len(rows)
                    replay_time += len(rows) / run.windows.hz
                    delay = replay_time - time.perf_counter()
                    if delay > 0:
                        time.sleep(delay)
                if now - last_draw >= .09:
                    emg, imu = run.health(now)
                    phase = run.tick(now)
                    kind = "의미 라벨 확인" if run.base.verified else "익명 4개 클래스 · 손가락 출력 차단"
                    elapsed = now-run.active["start"] if run.active else 0
                    status = "실기기 EMG/IMU 수신" if device and emg and imu else (
                        "실기기 스트림 대기" if device else "기록 신호 재생" if self.replay_zip else "합성 신호 재생")
                    self.snapshot = dict(status=f"{mode} · {status}", model=kind, emg=emg, imu=imu,
                                         gaps=run.gaps, loss=run.loss, last=run.last_emg, last_imu=run.last_imu,
                                         raw=run.chart(), result=run.result, features=run.features,
                                         latency=getattr(run, "latency", 0.), phase=phase,
                                         pending=run.pending is not None, progress=int(min(100, 100*elapsed/6)),
                                         angle=run.alignment, reference=run.reference is not None,
                                         orientation=run.imu, message=self.message, count=run.personal[0].count)
                    last_draw = now
        except (OSError, ValueError, ImportError, KeyError, SystemError, PacketError) as exc:
            self.snapshot = {"status": f"{mode} · 오류 · {exc}"}
        finally:
            if device:
                try:
                    device.close()
                except OSError:
                    pass


class Trace(QWidget):
    def __init__(self):
        super().__init__()
        self.raw = []
        self.setMinimumHeight(210)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#111a29"))
        values = np.asarray(self.raw)
        height = self.height() / 8
        for channel in range(8):
            middle = height * (channel + .5)
            painter.setPen(QColor("#90a3bc"))
            painter.drawText(8, int(middle + 4), str(channel))
            painter.setPen(QColor("#35455d"))
            painter.drawLine(28, int(middle), self.width(), int(middle))
            if len(values) >= 2:
                painter.setPen(QPen(QColor("#66d8cc"), 1))
                painter.drawPolyline(QPolygonF([
                    QPointF(28 + (self.width()-30)*i/max(199, len(values)-1), middle-float(v)*height*.45/128)
                    for i, v in enumerate(values[:, channel])]))


def combo(values):
    widget = QComboBox()
    widget.addItems(values)
    return widget


class Panel(QMainWindow):
    def __init__(self, model, args):
        super().__init__()
        self.setWindowTitle("Myo 핀치 독립 검증")
        self.resize(940, 770)
        self.model, self.args, self.worker = model, args, None
        self.mode = combo(("Replay", "Hardware"))
        self.port = QLineEdit(args.port or "")
        self.port.setPlaceholderText("BLED112 COM 포트 (비우면 자동)")
        self.selection = combo(("Base Ridge", "Personalized Ridge"))
        self.aligned = QCheckBox("IMU 특징 정렬")
        self.role = combo((*ROLES, "참조 기준", "참조 현재"))
        self.instruction = combo(TITLES.values())
        self.label = combo(("실제 라벨 선택", *TITLES.values()))
        self.direction = combo(("채널 회전 부호 +1", "채널 회전 부호 −1"))
        self.forgetting = combo(map(str, FORGETTING))
        self.prior = combo(("1.0", "0.1", "0.01"))
        self.status, self.telemetry, self.result, self.imu, self.phase = (QLabel() for _ in range(5))
        for label in (self.status, self.telemetry, self.result, self.imu, self.phase):
            label.setWordWrap(True)
        self.features = QLabel()
        self.features.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.trace, self.progress = Trace(), QProgressBar()
        body, grid = QWidget(), QGridLayout()
        body.setLayout(grid)
        self.setCentralWidget(body)
        self.connect_button = self.button("연결 / 재생 시작", self.connect_source)
        self.disconnect_button = self.button("해제", self.disconnect)
        grid.addWidget(self.mode, 0, 0)
        grid.addWidget(self.port, 0, 1, 1, 2)
        grid.addWidget(self.connect_button, 0, 3)
        grid.addWidget(self.disconnect_button, 0, 4)
        for row, widget in enumerate((self.status, self.telemetry, self.trace, self.features, self.imu), start=1):
            grid.addWidget(widget, row, 0, 1, 5)
        grid.addWidget(self.selection, 6, 0)
        grid.addWidget(self.aligned, 6, 1)
        grid.addWidget(self.direction, 6, 2)
        grid.addWidget(self.result, 7, 0, 1, 5)
        grid.addWidget(self.role, 8, 0)
        grid.addWidget(self.instruction, 8, 1)
        grid.addWidget(self.button("수집 시작", self.start_trial), 8, 2)
        grid.addWidget(self.button("재착용", lambda: self.send("rewear")), 8, 3)
        grid.addWidget(self.button("로컬 Ridge 학습", lambda: self.send("fit")), 8, 4)
        grid.addWidget(self.phase, 9, 0, 1, 5)
        grid.addWidget(self.progress, 10, 0, 1, 5)
        grid.addWidget(self.label, 11, 0)
        grid.addWidget(self.button("실제 라벨 확인", self.confirm), 11, 1)
        grid.addWidget(self.button("폐기", lambda: self.send("discard")), 11, 2)
        grid.addWidget(self.button("로컬 Ridge 불러오기", lambda: self.send("load_base")), 11, 3)
        grid.addWidget(self.button("개인화 복원", lambda: self.send("restore")), 11, 4)
        grid.addWidget(QLabel("망각 계수 λ / prior 강도 ρ"), 12, 0)
        grid.addWidget(self.forgetting, 12, 1)
        grid.addWidget(self.prior, 12, 2)
        grid.addWidget(self.button("RLS 학습", self.update_model), 12, 3)
        grid.addWidget(self.button("모델 초기화", lambda: self.send("reset")), 12, 4)
        grid.addWidget(self.button("독립 평가", lambda: self.send("evaluate")), 13, 0)
        grid.addWidget(self.button("결과 및 모델 저장", lambda: self.send("save")), 13, 1)
        grid.addWidget(self.button("최근 업데이트 취소", lambda: self.send("undo")), 13, 2)
        self.mode.setCurrentIndex(int(args.hardware))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.render)
        self.timer.start(100)

    def button(self, title, click):
        button = QPushButton(title)
        button.clicked.connect(click)
        return button

    def connect_source(self):
        if self.worker and self.worker.isRunning():
            return
        hardware = self.mode.currentIndex() == 1
        directory = self.args.local / ("hardware" if hardware else "replay")
        self.worker = Worker(self.model, hardware, self.port.text().strip(), self.args.replay_zip, directory)
        self.worker.start()

    def disconnect(self):
        if self.worker:
            self.worker.requestInterruption()

    def send(self, kind, *args):
        try:
            if not self.worker or not self.worker.isRunning():
                raise ValueError("연결 또는 Replay 재생을 시작하세요")
            self.worker.submit(kind, *args)
        except ValueError as exc:
            self.statusBar().showMessage(str(exc), 3500)

    def start_trial(self):
        self.label.setCurrentIndex(0)
        self.send("start", self.role.currentText(), tuple(TITLES)[self.instruction.currentIndex()])

    def confirm(self):
        index = self.label.currentIndex()
        if index == 0:
            self.statusBar().showMessage("실제로 수행한 동작 라벨을 선택하세요", 3500)
            return
        self.send("confirm", tuple(TITLES)[index-1], 1 if self.direction.currentIndex() == 0 else -1)

    def update_model(self):
        self.send("train", float(self.forgetting.currentText()), float(self.prior.currentText()))

    def render(self):
        worker = self.worker
        running = bool(worker and worker.isRunning())
        self.connect_button.setEnabled(not running)
        self.disconnect_button.setEnabled(running)
        self.mode.setEnabled(not running)
        self.port.setEnabled(not running)
        s = worker.snapshot if worker else {"status": "소스를 선택하세요"}
        if worker and worker.isInterruptionRequested() and not running:
            s = {"status": "해제됨"}
        self.status.setText(s["status"] + (" · " + s["model"] if s.get("model") else ""))
        self.trace.raw = s.get("raw", [])
        self.trace.update()
        if "emg" in s:
            self.telemetry.setText(
                f"EMG {s['emg']:.1f} Hz · IMU {s['imu']:.1f} Hz · 간격 이상 {s['gaps']} · "
                f"채널 순환 누락 추정 하한 {s['loss']} · 최근 EMG/IMU 호스트 시각 {s['last']}/{s['last_imu']}")
        else:
            self.telemetry.clear()
        self.features.setText("\n".join(
            f"{name:4}  " + "  ".join(f"{v:7.2f}" for v in values)
            for name, values in zip(FEATURES, s["features"].reshape(4, 8))) if s.get("features") is not None else "")
        a, q = s.get("angle"), s.get("orientation")
        angle = f"추정 twist {a['angle']:.1f}° · 적용 {a['applied']:.1f}° · 상관 {a['correlation']:.2f}" if a else "보정 대기"
        orientation = np.array2string(q, precision=3) if q is not None else "대기"
        self.imu.setText(f"IMU wxyz {orientation} · 기준 {'저장됨' if s.get('reference') else '없음'} · {angle}")
        results = s.get("result")
        if results and (not self.aligned.isChecked() or len(results) == 2):
            base, personal = results[int(self.aligned.isChecked())]
            selected = (base, personal)[self.selection.currentIndex()]
            self.result.setText(f"{self.selection.currentText()} · {selected[1] or selected[0]} · "
                                f"점수 {np.round(selected[2], 3)} · Base {base[1] or base[0]} / "
                                f"Personalized {personal[1] or personal[0]} · "
                                f"계산 {s['latency']:.2f} ms · RLS {s['count']}회")
        else:
            self.result.setText("추론 대기 · 유효 윈도우, 모델 및 선택한 보정 상태 확인")
        self.phase.setText(" · ".join(filter(None, (s.get("phase"), s.get("message")))))
        self.progress.setValue(s.get("progress", 0))

    def closeEvent(self, event):
        self.disconnect()
        if self.worker and not self.worker.wait(2000):
            event.ignore()
        else:
            event.accept()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=ROOT / "checkpoints/pinch")
    parser.add_argument("--local", type=Path, default=ROOT / "local")
    parser.add_argument("--replay-zip", type=Path)
    parser.add_argument("--hardware", action="store_true")
    parser.add_argument("--port")
    args = parser.parse_args()
    app = QApplication(sys.argv[:1])
    try:
        model = Model.load(args.model)
    except (ValueError, OSError, KeyError) as exc:
        parser.exit(2, f"모델 로딩 실패 · {exc}\n")
    panel = Panel(model, args)
    panel.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
