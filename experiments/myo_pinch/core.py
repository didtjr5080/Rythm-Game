"""Myo EMG 특징과 Ridge/RLS의 공통 계산."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

FEATURES = ("MAV", "RMS", "WL", "ZC")
ANONYMOUS = ("Pinch1", "Pinch2", "Pinch3", "Pinch4")
SEMANTIC = ("Hand Open", "Index Pinch", "Middle Pinch", "Ring Pinch", "Little Pinch")


def digest(path, algorithm="sha256"):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, algorithm).hexdigest()


@dataclass(frozen=True)
class Windows:
    hz: int = 200
    window_ms: int = 200
    stride_ms: int = 50
    zc: float = 2.0

    def __post_init__(self):
        if (any(type(x) is not int or x <= 0 for x in (self.hz, self.window_ms, self.stride_ms))
                or not np.isfinite(self.zc) or self.zc < 0
                or not 1 <= self.stride <= self.size or self.size < 2):
            raise ValueError("윈도우 설정 오류")

    @property
    def size(self):
        return round(self.hz * self.window_ms / 1000)

    @property
    def stride(self):
        return round(self.hz * self.stride_ms / 1000)

    def extract(self, raw, timestamps=None):
        raw = np.asarray(raw, dtype=np.float64)
        if raw.ndim != 2 or raw.shape[1] != 8 or not np.isfinite(raw).all():
            raise ValueError("유한한 8채널 EMG 배열이 필요합니다")
        breaks = np.array([], dtype=int)
        if timestamps is not None:
            times = np.asarray(timestamps, dtype=float)
            if times.shape != (len(raw),) or not np.isfinite(times).all():
                raise ValueError("타임스탬프 배열 오류")
            intervals = np.diff(times)
            breaks = np.flatnonzero((intervals <= 0) | (intervals > 1.8 / self.hz)) + 1
        blocks = []
        for block in np.split(raw, breaks):
            if len(block) < self.size:
                continue
            windows = np.lib.stride_tricks.sliding_window_view(block, self.size, axis=0)[::self.stride]
            delta = np.abs(np.diff(windows, axis=-1))
            crossing = (windows[..., 1:] * windows[..., :-1] < 0) & (delta >= self.zc)
            features = np.stack((np.abs(windows).mean(-1), np.sqrt(np.square(windows).mean(-1)),
                                 delta.sum(-1), crossing.sum(-1)), axis=1)
            if not np.isfinite(features).all():
                raise ValueError("특징 계산 범위 초과")
            blocks.append(features.reshape(-1, 32))
        return np.concatenate(blocks) if blocks else np.empty((0, 32))


def design(features, mean, scale):
    features = np.asarray(features, dtype=float)
    if features.ndim not in (1, 2) or features.shape[-1] != 32 or not np.isfinite(features).all():
        raise ValueError("유한한 32차원 특징이 필요합니다")
    x = (features - mean) / scale
    return np.concatenate((x, np.ones((*x.shape[:-1], 1))), axis=-1)


def ridge(x, y, alpha):
    penalty = np.eye(x.shape[1]) * alpha
    penalty[-1, -1] = 0
    gram = x.T @ x + penalty
    return np.linalg.solve(gram, x.T @ y), np.linalg.solve(gram, np.eye(len(gram)))


def validate_state(w, p, classes):
    if (w.shape != (33, classes) or p.shape != (33, 33)
            or not np.isfinite(w).all() or not np.isfinite(p).all()
            or not np.allclose(p, p.T, rtol=1e-9, atol=1e-12)):
        raise ValueError("모델 가중치 또는 공분산 오류")
    try:
        np.linalg.cholesky(p)
    except np.linalg.LinAlgError as exc:
        raise ValueError("공분산이 양의 정부호가 아닙니다") from exc


def write_npz(path, **arrays):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            np.savez_compressed(stream, **arrays)
        except BaseException:
            stream.close()
            temporary.unlink()
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


class Model:
    def __init__(self, w, p, mean, scale, metadata):
        classes = tuple(metadata["classes"])
        verified = metadata["semantic_labels_verified"]
        if (metadata["schema"] != 1 or type(verified) is not bool
                or classes != (SEMANTIC if verified else ANONYMOUS)
                or metadata["features"] != list(FEATURES)
                or metadata["channels"] != list(range(8))
                or metadata["bias"] != "unpenalized_last"):
            raise ValueError("지원하지 않는 모델 스키마 또는 클래스 순서입니다")
        validate_state(w, p, len(classes))
        if (mean.shape != (32,) or scale.shape != (32,)
                or not np.isfinite(mean).all() or not np.isfinite(scale).all() or np.any(scale <= 0)):
            raise ValueError("모델 정규화 통계 오류")
        self.windows = Windows(**metadata["windows"])
        gate = metadata["gate"]
        if set(gate) != {"activity", "margin"} or any(not np.isfinite(v) or v < 0 for v in gate.values()):
            raise ValueError("입력 거부 임계값 오류")
        self.classes = classes
        self.verified = verified
        self.meta = metadata.copy()
        self.w, self.p, self.mean, self.scale = (np.array(a, dtype=float, copy=True) for a in (w, p, mean, scale))
        for array in (self.w, self.p, self.mean, self.scale):
            array.flags.writeable = False

    def x(self, features):
        return design(features, self.mean, self.scale)

    def save(self, prefix):
        prefix = Path(prefix)
        npz = prefix.with_suffix(".npz")
        write_npz(npz, W0=self.w, P0=self.p, mean=self.mean, scale=self.scale)
        prefix.with_suffix(".json").write_text(
            json.dumps({**self.meta, "npz_sha256": digest(npz)}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8", newline="\n")

    @classmethod
    def load(cls, prefix):
        prefix = Path(prefix)
        npz = prefix.with_suffix(".npz")
        metadata = json.loads(prefix.with_suffix(".json").read_text(encoding="utf-8"))
        if digest(npz) != metadata["npz_sha256"]:
            raise ValueError("모델 SHA-256 불일치")
        with np.load(npz, allow_pickle=False) as arrays:
            return cls(arrays["W0"], arrays["P0"], arrays["mean"], arrays["scale"], metadata)


class RLS:
    def __init__(self, base, forgetting=1.0, prior=1.0):
        if not np.isfinite(forgetting) or not 0 < forgetting <= 1 or not np.isfinite(prior) or prior <= 0:
            raise ValueError("RLS 파라미터 오류")
        self.base, self.forgetting, self.prior = base, forgetting, prior
        self.reset()

    def reset(self):
        w, p = self.base.w.copy(), self.base.p / self.prior
        validate_state(w, p, len(self.base.classes))
        self.w, self.p, self.count = w, p, 0
        self.previous = None

    def update(self, features, label, *, confirmed=False, good=False):
        if confirmed is not True or good is not True or label not in self.base.classes:
            raise ValueError("확인된 클래스와 정상 신호가 필요합니다")
        x = np.atleast_2d(self.base.x(features))
        if not len(x):
            raise ValueError("업데이트할 윈도우가 없습니다")
        y = np.eye(len(self.base.classes))[self.base.classes.index(label)]
        w, p = self.w, self.p
        for row in x:
            px = p @ row
            denominator = self.forgetting + row @ px
            if not np.isfinite(denominator) or denominator <= 0:
                raise ValueError("RLS 분모 오류")
            w = w + np.outer(px / denominator, y - row @ w)
            p = (p - np.outer(px, px) / denominator) / self.forgetting
            p = (p + p.T) / 2
            validate_state(w, p, len(self.base.classes))
        self.previous = self.w, self.p, self.count
        self.w, self.p, self.count = w, p, self.count + len(x)

    def undo(self):
        if self.previous is not None:
            self.w, self.p, self.count = self.previous
            self.previous = None

    def identity(self):
        h = hashlib.sha256()
        for array in (self.base.w, self.base.p, self.base.mean, self.base.scale):
            h.update(array.astype("<f8").tobytes())
        metadata = {key: value for key, value in self.base.meta.items() if key != "npz_sha256"}
        h.update(json.dumps(metadata, sort_keys=True).encode())
        return h.hexdigest()

    def save(self, path):
        write_npz(path, w=self.w, p=self.p, count=self.count, base=self.identity(),
                  settings=[self.forgetting, self.prior])

    def load(self, path):
        with np.load(path, allow_pickle=False) as arrays:
            count = arrays["count"].item()
            if (arrays["base"].item() != self.identity()
                    or not np.array_equal(arrays["settings"], [self.forgetting, self.prior])
                    or type(count) is not int or count < 0):
                raise ValueError("개인화 모델의 기준 모델 또는 설정이 다릅니다")
            w, p = arrays["w"], arrays["p"]
            validate_state(w, p, len(self.base.classes))
        self.w, self.p, self.count = w, p, count
        self.previous = None
