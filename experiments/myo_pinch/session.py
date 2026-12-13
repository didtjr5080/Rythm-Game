"""실시간 상태, 확인된 trial 수집과 독립 평가."""
from collections import deque
from dataclasses import asdict
from itertools import islice, takewhile
import time
import uuid

import numpy as np

from .alignment import align, calibrate, unit
from .core import FEATURES, SEMANTIC, Model, RLS, Windows, design, ridge, write_npz
from .train import metrics, scores_to_labels

REST = "휴식"
TITLES = dict(zip(SEMANTIC, ("손 펼치기", "검지 핀치", "중지 핀치", "약지 핀치", "소지 핀치")))
TITLES[REST] = REST
ROLES = ("기준 Ridge", "거부 검증", "RLS 보정", "독립 평가")
FORGETTING = (1., .999, .995, .99)


class Session:
    def __init__(self, base, hardware=False, directory=None):
        self.hardware, self.directory = hardware, directory
        self.windows = base.windows
        self.raw = deque(maxlen=400)
        self.emg_times = deque(maxlen=800)
        self.imu_times = deque(maxlen=250)
        self.samples = 0
        self.imu = None
        self.last_emg = None
        self.last_imu = None
        self.last_handle = None
        self.gaps = 0
        self.loss = 0
        self.window_count = 0
        self.result = None
        self.features = None
        self.alignment = None
        self.reference = None
        self.active = None
        self.pending = None
        self.trials = []
        self.wear = str(uuid.uuid4())
        self.load_base(base)

    def load_base(self, base):
        if base.windows != self.windows or self.active or self.pending:
            raise ValueError("윈도우 설정 또는 수집 상태가 다릅니다")
        self.base = base
        self.reference = base.meta.get("reference")
        self.alignment = None
        self.personal = [RLS(base), RLS(base)]
        self.applied = set()
        self.previous = None
        self.rls_report = None
        self.result = None

    def invalidate(self):
        self.raw.clear()
        self.window_count = 0
        self.features = self.result = None
        if self.active:
            self.active["good"] = False

    def orientation(self, now, data):
        self.imu = unit(data[0], 4)
        self.last_imu = now
        self.imu_times.append(now)
        if self.active and self.active["start"] + 1 <= now < self.active["start"] + 3:
            self.active["orientations"].append((now, self.imu.copy()))

    def packet(self, now, rows, handle=None):
        if handle is not None and self.last_handle is not None:
            missing = (handle - self.last_handle - 1) % 4
            self.loss += missing
            if missing:
                self.gaps += 1
                self.invalidate()
        if self.last_emg is not None and (now < self.last_emg or now - self.last_emg > .08):
            self.gaps += 1
            self.invalidate()
        self.last_handle, self.last_emg = handle, now
        rows = np.asarray(rows)
        if (rows.ndim != 2 or rows.shape[1] != 8 or not len(rows) or not np.isfinite(rows).all()
                or self.hardware and (rows.min() < -128 or rows.max() > 127)):
            self.invalidate()
            raise ValueError("EMG 패킷 형식 오류")
        for row in rows:
            self.emg_times.append(now)
            self.raw.append(row)
            self.samples += 1
            self.window_count += 1
            if self.active and self.active["start"] + 1 <= now < self.active["start"] + 3:
                self.active["rows"].append(row)
                self.active["times"].append(now)
            if (self.window_count >= self.windows.size
                    and (self.window_count - self.windows.size) % self.windows.stride == 0):
                self.predict()

    def predict(self):
        start = time.perf_counter_ns()
        self.features = self.windows.extract(np.array(list(self.raw)[-self.windows.size:]))[0]
        if self.hardware and (not self.base.verified or self.last_imu is None or
                              self.last_emg - self.last_imu > .25):
            return
        variants = [self.features]
        if self.alignment:
            variants.append(align(self.features, self.alignment["applied"]))
        self.result = []
        for i, features in enumerate(variants):
            x = self.base.x(features)
            self.result.append((self.score(features, x @ self.base.w), self.score(features, x @ self.personal[i].w)))
        self.latency = (time.perf_counter_ns() - start) / 1e6

    def score(self, features, scores):
        gate = self.base.meta["gate"]
        amplitude = features[:8].mean()
        two = np.sort(scores)[-2:]
        state = "휴식" if amplitude <= gate["activity"] else "불확실" if two[1]-two[0] <= gate["margin"] else ""
        return self.base.classes[int(scores.argmax())], state, scores.tolist()

    @staticmethod
    def rate(times, now):
        while times and times[0] < now - 3:
            times.popleft()
        if not times or times[-1] <= times[0]:
            return 0.
        first_batch = sum(1 for _ in takewhile(lambda stamp: stamp == times[0], times))
        return (len(times) - first_batch) / (times[-1] - times[0])

    def health(self, now):
        if self.hardware and (self.last_imu is None or now-self.last_imu > .25
                              or self.last_emg is None or now-self.last_emg > .25):
            self.invalidate()
        return self.rate(self.emg_times, now), self.rate(self.imu_times, now)

    def start(self, now, role, label):
        if not self.hardware or self.pending or self.active:
            raise ValueError("실기기 연결 및 이전 trial 확인이 필요합니다")
        if role not in (*ROLES, "참조 기준", "참조 현재") or label not in TITLES:
            raise ValueError("수집 용도 또는 라벨 오류")
        if role in ("참조 기준", "참조 현재") and label != SEMANTIC[0]:
            raise ValueError("기준과 현재 참조 동작으로 손 펼치기를 선택하세요")
        if role in ("RLS 보정", "독립 평가") and not self.base.verified:
            raise ValueError("먼저 로컬 의미 기반 Ridge를 학습하세요")
        if role == "RLS 보정" and label == REST:
            raise ValueError("휴식은 거부 검증 또는 독립 평가에서 수집하세요")
        emg_rate, imu_rate = self.health(now)
        if not .8 * self.windows.hz <= emg_rate <= 1.2 * self.windows.hz or not 35 <= imu_rate <= 65:
            raise ValueError("EMG 및 IMU 수신률이 안정된 후 수집하세요")
        self.active = dict(id=str(uuid.uuid4()), start=now, role=role, instructed=label,
                           rows=deque(maxlen=1000), times=deque(maxlen=1000),
                           orientations=deque(maxlen=250), good=True, wear=self.wear)

    def tick(self, now):
        if self.active is None:
            return ""
        elapsed = now - self.active["start"]
        label = TITLES[self.active["instructed"]]
        if elapsed < 1:
            return f"준비 · {label} · {elapsed:.1f}/6초"
        if elapsed < 3:
            return f"동작 · {label} · {elapsed:.1f}/6초"
        if elapsed < 6:
            return f"휴식 · {elapsed:.1f}/6초"
        self.pending, self.active = self.active, None
        return f"확인 대기 · {label}"

    def confirm(self, label, direction=1):
        trial = self.pending
        if not self.hardware or trial is None or label not in TITLES:
            raise ValueError("수집한 trial과 실제 동작 라벨이 필요합니다")
        times = np.array(trial["times"])
        orientations = trial["orientations"]
        if (not trial["good"] or not 1.8*self.windows.hz <= len(times) <= 2.2*self.windows.hz
                or np.diff(times).max(initial=0) > .08 or len(orientations) < 70):
            raise ValueError("누락 또는 수신률 이상으로 trial을 폐기하세요")
        raw = np.asarray(trial["rows"], dtype=np.int8)
        edge = round(.15 * self.windows.hz)
        features = self.windows.extract(raw[edge:-edge])
        if label != REST and (features[:, :8].mean() <= 0 or np.mean((raw == -128) | (raw == 127)) > .05):
            raise ValueError("평탄 신호 또는 포화 신호를 확인하세요")
        role = trial["role"]
        if role in ("참조 기준", "참조 현재") and label != SEMANTIC[0]:
            raise ValueError("참조 기준 및 현재 동작은 실제 손 펼치기를 확인해야 합니다")
        if role == "RLS 보정" and label not in SEMANTIC:
            raise ValueError("RLS에는 확인된 의미 클래스가 필요합니다")
        rotation = np.array([q for _, q in orientations])
        q = unit((rotation * np.where(rotation @ rotation[0] >= 0, 1, -1)[:, None]).mean(0), 4)
        if (role.startswith("참조") and np.min(np.abs(rotation @ q)) < np.cos(np.deg2rad(5))):
            raise ValueError("참조 동작 중 자세가 변했습니다")
        mav = features[:, :8].mean(0)
        alignment = self.alignment
        reference = self.reference
        if role == "참조 기준":
            if self.base.verified:
                raise ValueError("새 기준은 새 로컬 모델에서 설정하세요")
            reference = dict(q=q.tolist(), mav=mav.tolist(), wear=self.wear)
            alignment = None
        elif role == "참조 현재":
            if reference is None:
                raise ValueError("기준 자세를 먼저 수집하세요")
            alignment = calibrate(reference["q"], q, reference["mav"], mav, direction)
        applied = alignment["applied"] if alignment else None
        trial_path = self.directory / ("trial-" + trial["id"] + ".npz")
        write_npz(trial_path, emg=raw, times=times-trial["start"], q=rotation,
                  imu_times=np.array([t for t, _ in orientations])-trial["start"],
                  label=label, instructed=trial["instructed"], role=role, wear=self.wear,
                  angle=float("nan") if applied is None else applied, phases=[0, 1, 3, 6])
        self.alignment, self.reference = alignment, reference
        if role not in ("참조 기준", "참조 현재"):
            self.trials.append(dict(id=trial["id"], wear=self.wear, role=role, label=label,
                                    features=features, angle=applied, path=trial_path))
        self.pending = None

    def fit(self):
        train = [item for item in self.trials if item["role"] == "기준 Ridge" and item["label"] != REST]
        validation = [item for item in self.trials if item["role"] == "거부 검증"]
        if ({item["label"] for item in train} != set(SEMANTIC)
                or {item["label"] for item in validation} != {*SEMANTIC, REST}):
            raise ValueError("기준 Ridge 5개 클래스 및 거부 검증 5개 클래스와 휴식이 필요합니다")
        if (self.reference is None or any(item["wear"] != self.reference["wear"] for item in train + validation)):
            raise ValueError("기준 자세와 동일한 착용에서 기준 Ridge와 거부 검증 trial을 수집하세요")
        features = np.concatenate([item["features"] for item in train])
        labels = np.repeat([SEMANTIC.index(item["label"]) for item in train], [len(item["features"]) for item in train])
        mean, scale = features.mean(0), features.std(0)
        scale[scale == 0] = 1
        w, p = ridge(design(features, mean, scale), np.eye(5)[labels], 10.)
        val = np.concatenate([item["features"] for item in validation])
        truth = np.repeat([(*SEMANTIC, REST).index(item["label"]) for item in validation],
                          [len(item["features"]) for item in validation])
        scores = design(val, mean, scale) @ w
        gaps = np.diff(np.sort(scores, axis=1)[:, -2:], axis=1).ravel()
        _, activity, margin = max(
            (metrics(truth, scores_to_labels(val, scores, a, m), (*SEMANTIC, REST))["macro_f1"], float(a), float(m))
            for a in np.r_[0, np.quantile(val[truth == 5, :8].mean(1), [.25, .5, .75, .95])]
            for m in np.r_[0, np.quantile(gaps[truth != 5], [.05, .1, .2])])
        metadata = dict(schema=1, classes=list(SEMANTIC), semantic_labels_verified=True,
                        features=list(FEATURES), channels=list(range(8)), windows=asdict(self.windows),
                        alpha=10., bias="unpenalized_last", alignment_reference_available=True,
                        reference=self.reference, gate=dict(activity=activity, margin=margin),
                        split_manifest=dict(train=[item["id"] for item in train],
                                            validation=[item["id"] for item in validation]))
        model = Model(w, p, mean, scale, metadata)
        model.save(self.directory / "semantic")
        self.load_base(model)

    def rls(self, forgetting, prior):
        if not self.hardware or not self.base.verified:
            raise ValueError("확인된 실기기 의미 모델에서만 RLS를 적용합니다")
        items = [item for item in self.trials if item["role"] == "RLS 보정" and item["id"] not in self.applied]
        if not items:
            raise ValueError("새 확인 trial이 없습니다")
        if any(item["angle"] is None and item["wear"] != self.reference["wear"] for item in items):
            raise ValueError("재착용과 동일한 참조 현재 보정이 필요합니다")
        models = [RLS(self.base, forgetting, prior), RLS(self.base, forgetting, prior)]
        for old, new in zip(self.personal, models):
            if old.count:
                if (old.forgetting, old.prior) != (forgetting, prior):
                    raise ValueError("설정을 바꾸려면 개인화 모델을 초기화하세요")
                new.w, new.p, new.count = old.w, old.p, old.count
        start = time.perf_counter()
        for item in items:
            for index, model in enumerate(models):
                # 겹치는 윈도우 중 매 window_ms 간격으로 골라 반복 상관을 줄입니다.
                step = int(np.ceil(self.windows.size / self.windows.stride))
                features = item["features"][::step]
                if index and item["angle"] is not None:
                    features = align(features, item["angle"])
                model.update(features, item["label"], confirmed=True, good=True)
        self.previous = self.personal, self.applied.copy(), self.rls_report
        self.personal = models
        self.applied.update(item["id"] for item in items)
        self.rls_report = dict(seconds=time.perf_counter() - start, forgetting=forgetting, prior=prior,
                               windows=models[0].count,
                               weight_delta=[float(np.linalg.norm(m.w-self.base.w)) for m in models])

    def undo(self):
        if getattr(self, "previous", None):
            self.personal, self.applied, self.rls_report = self.previous
            self.previous = None

    def rewear(self):
        self.invalidate()
        self.active = self.pending = None
        self.wear, self.alignment = str(uuid.uuid4()), None

    def evaluate(self):
        items = [item for item in self.trials if item["role"] == "독립 평가"]
        if not self.base.verified or not items:
            raise ValueError("확인된 독립 평가 trial이 없습니다")
        results = {}
        classes = (*SEMANTIC, REST)
        for name, aligned, personalized in (("A", False, False), ("B", True, False),
                                            ("C", False, True), ("D", True, True)):
            truth, predictions, trial_hits, latencies = [], [], [], []
            if personalized and self.personal[int(aligned)].count == 0:
                continue
            if aligned and any(item["angle"] is None and item["wear"] != self.reference["wear"] for item in items):
                continue
            for item in items:
                start = time.perf_counter_ns()
                features = item["features"]
                if aligned and item["angle"] is not None:
                    features = align(features, item["angle"])
                w = self.personal[int(aligned)].w if personalized else self.base.w
                scores = self.base.x(features) @ w
                pred = scores_to_labels(features, scores, **self.base.meta["gate"])
                latencies.append((time.perf_counter_ns()-start)/1e6/len(features))
                label = classes.index(item["label"])
                truth.extend([label]*len(pred))
                predictions.extend(pred)
                trial_hits.append(int(np.bincount(pred, minlength=6).argmax()) == label)
            y, pred = np.array(truth), np.array(predictions)
            results[name] = dict(**metrics(y, pred, classes), trial_accuracy=float(np.mean(trial_hits)),
                                 trials=len(items), rejection=float(np.mean(pred == 5)),
                                 rest_false_accepts=int(np.sum((y == 5) & (pred != 5))),
                                 accepted_accuracy=float(np.mean(y[pred != 5] == pred[pred != 5]))
                                 if np.any(pred != 5) else None,
                                 batch_compute_ms_per_window_p50_p95=np.percentile(latencies, [50, 95]).tolist())
        return results

    def chart(self):
        return list(islice(reversed(self.raw), 200))[::-1]
