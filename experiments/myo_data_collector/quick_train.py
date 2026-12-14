"""MyoSync 데이터셋으로 분류 모델을 바꿔 가며 가볍게 비교한다 (오프라인, 결과는 화면 출력만).

예)
  python -m experiments.myo_data_collector.quick_train --model all
  python -m experiments.myo_data_collector.quick_train --model lda,knn --cv loto --confusion
"""
import argparse
import collections
from pathlib import Path

import numpy as np

from experiments.myo_data_collector.storage import Dataset
from experiments.myo_pinch.core import Windows

LOCAL = Path(__file__).resolve().parent / "local"
FEATURES = ("mav", "rms", "wl", "zc")   # Windows.extract 출력 순서 (특징 4 x 채널 8)


# ---------------------------------------------------------------- 모델 (fit(x, y) -> predict(x))
class Ridge:
    def __init__(self, a): self.alpha = a.alpha

    def fit(self, x, y):
        self.classes = np.unique(y)
        x1 = np.c_[x, np.ones(len(x))]
        penalty = np.eye(x1.shape[1]) * self.alpha
        penalty[-1, -1] = 0
        target = (y[:, None] == self.classes).astype(float)
        self.w = np.linalg.solve(x1.T @ x1 + penalty, x1.T @ target)
        return self

    def predict(self, x):
        return self.classes[(np.c_[x, np.ones(len(x))] @ self.w).argmax(1)]


class LDA:
    def __init__(self, a): self.shrink = a.shrinkage

    def fit(self, x, y):
        self.classes = np.unique(y)
        self.means = np.array([x[y == c].mean(0) for c in self.classes])
        centered = x - self.means[np.searchsorted(self.classes, y)]
        cov = centered.T @ centered / max(len(x) - len(self.classes), 1)
        d = cov.shape[0]
        cov = (1 - self.shrink) * cov + self.shrink * np.trace(cov) / d * np.eye(d)
        inv = np.linalg.pinv(cov)
        self.w = self.means @ inv
        self.b = -0.5 * np.einsum("ij,ij->i", self.w, self.means) + np.log(
            [np.mean(y == c) for c in self.classes])
        return self

    def predict(self, x):
        return self.classes[(x @ self.w.T + self.b).argmax(1)]


class Centroid:
    def __init__(self, a): pass

    def fit(self, x, y):
        self.classes = np.unique(y)
        self.means = np.array([x[y == c].mean(0) for c in self.classes])
        return self

    def predict(self, x):
        return self.classes[((x[:, None] - self.means) ** 2).sum(-1).argmin(1)]


class KNN:
    def __init__(self, a): self.k = a.k

    def fit(self, x, y):
        self.x, self.y = x, y
        return self

    def predict(self, x):
        dist = (x ** 2).sum(1)[:, None] - 2 * x @ self.x.T + (self.x ** 2).sum(1)
        nearest = self.y[np.argsort(dist, axis=1)[:, :self.k]]
        return np.array([collections.Counter(row).most_common(1)[0][0] for row in nearest])


class LogReg:
    def __init__(self, a): self.alpha, self.epochs, self.lr = a.alpha * 1e-3, a.epochs, a.lr

    def fit(self, x, y):
        self.classes = np.unique(y)
        target = (y[:, None] == self.classes).astype(float)
        x1 = np.c_[x, np.ones(len(x))]
        self.w = np.zeros((x1.shape[1], len(self.classes)))
        for _ in range(self.epochs):
            p = softmax(x1 @ self.w)
            grad = x1.T @ (p - target) / len(x) + self.alpha * np.r_[self.w[:-1], np.zeros((1, self.w.shape[1]))]
            self.w -= self.lr * grad
        return self

    def predict(self, x):
        return self.classes[(np.c_[x, np.ones(len(x))] @ self.w).argmax(1)]


class MLP:
    """은닉층 1개(ReLU) + softmax, Adam, 전체 배치."""

    def __init__(self, a):
        self.hidden, self.epochs, self.lr, self.l2, self.seed = a.hidden, a.epochs, a.lr * 0.1, a.alpha * 1e-4, a.seed

    def fit(self, x, y):
        rng = np.random.default_rng(self.seed)
        self.classes = np.unique(y)
        t = (y[:, None] == self.classes).astype(float)
        shapes = [(x.shape[1], self.hidden), (self.hidden,), (self.hidden, len(self.classes)), (len(self.classes),)]
        self.p = [rng.normal(0, np.sqrt(2 / s[0]), s) if len(s) == 2 else np.zeros(s) for s in shapes]
        m = [np.zeros_like(v) for v in self.p]
        v2 = [np.zeros_like(v) for v in self.p]
        for step in range(1, self.epochs + 1):
            w1, b1, w2, b2 = self.p
            h = np.maximum(x @ w1 + b1, 0)
            d2 = (softmax(h @ w2 + b2) - t) / len(x)
            dh = (d2 @ w2.T) * (h > 0)
            grads = [x.T @ dh + self.l2 * w1, dh.sum(0), h.T @ d2 + self.l2 * w2, d2.sum(0)]
            for i, g in enumerate(grads):
                m[i] = .9 * m[i] + .1 * g
                v2[i] = .999 * v2[i] + .001 * g * g
                self.p[i] -= self.lr * (m[i] / (1 - .9 ** step)) / (np.sqrt(v2[i] / (1 - .999 ** step)) + 1e-8)
        return self

    def predict(self, x):
        w1, b1, w2, b2 = self.p
        return self.classes[(np.maximum(x @ w1 + b1, 0) @ w2 + b2).argmax(1)]


def sklearn_model(name):
    def build(a):
        try:
            from sklearn.ensemble import RandomForestClassifier
            from sklearn.svm import SVC
        except ImportError:
            raise SystemExit(f"'{name}' 모델은 scikit-learn이 필요합니다:\n"
                             "  .\\experiments\\myo_data_collector\\local\\venv\\Scripts\\python.exe -m pip install scikit-learn")
        if name == "svm":
            return SVC(C=a.C, gamma="scale", kernel="rbf")
        return RandomForestClassifier(n_estimators=a.trees, random_state=a.seed)
    return build


def softmax(z):
    z = np.exp(z - z.max(1, keepdims=True))
    return z / z.sum(1, keepdims=True)


MODELS = {"ridge": Ridge, "lda": LDA, "centroid": Centroid, "knn": KNN, "logreg": LogReg, "mlp": MLP,
          "svm": sklearn_model("svm"), "rf": sklearn_model("rf")}
NUMPY_MODELS = ("ridge", "lda", "centroid", "knn", "logreg", "mlp")


# ---------------------------------------------------------------- 데이터
def load(args):
    root = Path(args.dataset) if args.dataset else max((LOCAL / "device_check").glob("MyoSync_*"),
                                                       key=lambda p: p.stat().st_mtime)
    ds = Dataset(root)
    names = {k: v["ko"] for k, v in ds.classes.items()}
    rate = 250 if ds.manifest.get("oymotion_profile") == "emg250_imu" else 500
    win = Windows(hz=rate, window_ms=args.window_ms, stride_ms=args.stride_ms, zc=args.zc)
    columns = [f * 8 + ch for f, name in enumerate(FEATURES) if name in args.features for ch in range(8)]
    records = sorted((r for _, r in ds.records() if r["label_status"] in ("confirmed", "corrected")
                      and (r["quality_status"] == "ok" or not args.exclude_warnings)),
                     key=lambda r: r["preparation_start_ns"])
    trials, seen = [], collections.Counter()
    for r in records:
        emg = np.array([row[5:] for row in r["emg"] if row[4] == "ACTION"], dtype=float)
        emg = emg[round(rate * args.skip_ms / 1000):]
        emg -= np.median(emg, axis=0)                 # unsigned ADC의 DC 제거 (trial별)
        feats = win.extract(emg)[:, columns]          # 호스트 시각은 묶음 도착이라 샘플 순서로 창 분할
        label = r["confirmed_label"]
        trials.append(dict(label=label, rep=seen[label], x=feats, id=r["trial_id"]))
        seen[label] += 1
    print(f"데이터셋: {root.name} · trial {len(trials)}개 · 클래스별 {dict(sorted(seen.items()))} · "
          f"EMG {rate}Hz · 특징 {','.join(args.features)} ({len(columns)}차원)")
    return trials, names


def folds(trials, mode):
    if mode == "loto":
        return [([t for t in trials if t is not test], [test]) for test in trials]
    reps = sorted({t["rep"] for t in trials})
    return [([t for t in trials if t["rep"] != r], [t for t in trials if t["rep"] == r]) for r in reps]


def evaluate(name, trials, args):
    results = []
    for train, test in folds(trials, args.cv):
        xtr = np.concatenate([t["x"] for t in train])
        ytr = np.concatenate([[t["label"]] * len(t["x"]) for t in train])
        tf = (lambda x: np.log1p(np.abs(x))) if not args.no_log else (lambda x: x)
        mean, scale = tf(xtr).mean(0), tf(xtr).std(0) + 1e-9
        model = MODELS[name](args).fit((tf(xtr) - mean) / scale, ytr)
        for t in test:
            results.append((t["label"], np.asarray(model.predict((tf(t["x"]) - mean) / scale))))
    return results


def report(name, results, names, confusion):
    classes = sorted(names)
    window = np.mean(np.concatenate([p == c for c, p in results]))
    votes = [(c, collections.Counter(p.tolist()).most_common(1)[0][0]) for c, p in results]
    trial = np.mean([c == v for c, v in votes])
    print(f"\n[{name}] 창 정확도 {window:.1%} · trial 다수결 {trial:.1%} "
          f"({sum(c == v for c, v in votes)}/{len(votes)}) · 우연 수준 {1/len(classes):.1%}")
    for k in classes:
        acc = np.mean(np.concatenate([p == c for c, p in results if c == k]))
        print(f"   {names[k]:<10} {acc:6.1%}  → {[names[v] for c, v in votes if c == k]}")
    if confusion:
        cm = np.zeros((len(classes),) * 2, int)
        for c, p in results:
            for x in p:
                cm[classes.index(c), classes.index(x)] += 1
        print("   혼동행렬(행=정답, 열=예측, 창 수)\n         " + " ".join(f"{i:>4}" for i in range(len(classes))))
        for i, k in enumerate(classes):
            print(f"   {i} {names[k][:5]:<5}" + " ".join(f"{v:>4}" for v in cm[i]))
    return window, trial


def main(argv=None):
    p = argparse.ArgumentParser(description="MyoSync 분류 모델 빠른 비교")
    p.add_argument("--dataset", help="데이터셋 폴더 (기본: local/device_check의 최신)")
    p.add_argument("--model", default="ridge",
                   help=f"쉼표 구분 또는 all(numpy 모델 전체). 선택: {', '.join(MODELS)}")
    p.add_argument("--cv", choices=("rep", "loto"), default="rep",
                   help="rep: 반복 회차별 fold, loto: trial 하나씩 빼기")
    p.add_argument("--features", default="mav,rms,wl,zc", type=lambda s: tuple(s.split(",")))
    p.add_argument("--window-ms", type=int, default=200)
    p.add_argument("--stride-ms", type=int, default=50)
    p.add_argument("--skip-ms", type=int, default=250, help="동작 시작 후 제외할 반응 시간")
    p.add_argument("--zc", type=float, default=8.0, help="영교차 최소 진폭 (12bit ADC 단위)")
    p.add_argument("--no-log", action="store_true", help="log1p 특징 변환 끄기")
    p.add_argument("--exclude-warnings", action="store_true", help="품질 경고 trial 제외 (내보내기 기준)")
    p.add_argument("--alpha", type=float, default=1.0, help="ridge/logreg/mlp 정규화 강도")
    p.add_argument("--shrinkage", type=float, default=0.1, help="LDA 공분산 수축 (0~1)")
    p.add_argument("--k", type=int, default=5, help="kNN 이웃 수")
    p.add_argument("--hidden", type=int, default=64, help="MLP 은닉 유닛")
    p.add_argument("--epochs", type=int, default=500, help="logreg/mlp 반복 수")
    p.add_argument("--lr", type=float, default=0.1, help="logreg 학습률 (mlp는 x0.1)")
    p.add_argument("--C", type=float, default=1.0, help="SVM C")
    p.add_argument("--trees", type=int, default=200, help="랜덤포레스트 트리 수")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--confusion", action="store_true", help="혼동행렬 출력")
    args = p.parse_args(argv)
    if unknown := set(args.features) - set(FEATURES):
        p.error(f"알 수 없는 특징: {unknown}")
    names_ = NUMPY_MODELS if args.model == "all" else tuple(args.model.split(","))
    if unknown := set(names_) - set(MODELS):
        p.error(f"알 수 없는 모델: {unknown}")

    trials, names = load(args)
    summary = {name: report(name, evaluate(name, trials, args), names, args.confusion) for name in names_}
    if len(summary) > 1:
        print("\n요약 (창 정확도 순)")
        for name, (w, t) in sorted(summary.items(), key=lambda kv: -kv[1][0]):
            print(f"   {name:<9} 창 {w:6.1%}   trial {t:6.1%}")


if __name__ == "__main__":
    main()
