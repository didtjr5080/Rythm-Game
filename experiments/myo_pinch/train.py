"""공식 PINCH 자료의 익명 Ridge 학습 및 독립 평가."""
import argparse
from collections import Counter
from dataclasses import asdict
from importlib.metadata import version
import json
from pathlib import Path
import platform
import re
import subprocess
import time
from zipfile import ZipFile

import numpy as np

from .core import ANONYMOUS, FEATURES, Model, Windows, design, digest, ridge
from .download import verify

ALPHAS = np.logspace(-2, 4, 7)
TRIM_MS = 150


def recordings(path):
    verify(path)
    with ZipFile(path) as archive:
        names = [name for name in archive.namelist() if not name.endswith("/")]
        expected = {f"Pinch/subject{s:02}_session{v:02}_{suffix}.npy"
                    for s in range(1, 23) for v in range(1, 4) for suffix in ("ann", "emg")}
        if len(names) != len(expected) or set(names) != expected:
            raise ValueError("PINCH 세션 파일 목록 불일치")
        for name in sorted(n for n in names if n.endswith("_ann.npy")):
            subject, session = map(int, re.findall(r"\d+", name))
            with archive.open(name) as stream:
                labels = np.load(stream, allow_pickle=False)
            with archive.open(name.replace("_ann.", "_emg.")) as stream:
                raw = np.load(stream, allow_pickle=False)
            if (labels.ndim != 1 or labels.dtype.kind != "U" or raw.shape != (len(labels), 8)
                    or raw.dtype.kind != "i" or raw.min() < -128 or raw.max() > 127):
                raise ValueError(f"세션 데이터 형식 오류 {subject}/{session}")
            cuts = np.r_[0, np.flatnonzero(labels[:-1] != labels[1:]) + 1, len(labels)]
            observed = Counter(str(labels[i]) for i in cuts[:-1])
            if observed != {"none": 20, **dict.fromkeys(ANONYMOUS, 5)}:
                raise ValueError(f"예상 클래스 또는 반복 횟수 불일치 {subject}/{session}")
            yield subject, session, raw, labels, cuts


def metrics(y, pred, classes):
    matrix = np.zeros((len(classes), len(classes)), dtype=int)
    np.add.at(matrix, (y, pred), 1)
    hits = matrix.diagonal()
    precision = hits / np.maximum(1, matrix.sum(axis=0))
    recall = hits / np.maximum(1, matrix.sum(axis=1))
    f1 = 2 * precision * recall / np.maximum(1e-12, precision + recall)
    return dict(accuracy=float(np.mean(y == pred)), macro_f1=float(f1.mean()),
                precision=dict(zip(classes, precision.tolist())),
                recall=dict(zip(classes, recall.tolist())),
                confusion=matrix.tolist(), classes=list(classes), windows=len(y))


def scores_to_labels(features, scores, activity, margin):
    sorted_scores = np.sort(scores, axis=-1)
    rest = features[..., :8].mean(axis=-1) <= activity
    uncertain = sorted_scores[..., -1] - sorted_scores[..., -2] <= margin
    return np.where(rest | uncertain, scores.shape[-1], scores.argmax(axis=-1))


def run(path, output, report, code_commit):
    start = time.perf_counter()
    windows = Windows()
    protocols = {"subject_independent": {s: "train" if s <= 14 else "validation" if s <= 18 else "test"
                                         for s in range(1, 23)},
                 "session_independent": {1: "train", 2: "validation", 3: "test"}}
    groups = {key: {split: [] for split in ("train", "validation", "test")} for key in protocols}
    counts, trials = Counter(), Counter()
    lengths = {}
    zc_observations = {0: 0, 1: 0, 2: 0, 4: 0}
    for subject, session, raw, labels, cuts in recordings(path):
        part = {key: split[subject if key == "subject_independent" else session]
                for key, split in protocols.items()}
        step = round(windows.hz * TRIM_MS / 1000)
        for index, (i, j) in enumerate(zip(cuts[:-1], cuts[1:])):
            label = str(labels[i])
            counts[label] += int(j-i)
            trials[label] += 1
            lo, hi = lengths.get(label, (j-i, j-i))
            lengths[label] = (int(min(lo, j-i)), int(max(hi, j-i)))
            sample = raw[i+step:j-step]
            features = windows.extract(sample)
            if not len(features):
                raise ValueError("사용 가능한 윈도우가 없는 trial")
            if part["subject_independent"] == "train" and label == "none":
                for threshold in zc_observations:
                    zc_observations[threshold] += int(Windows(zc=threshold).extract(sample)[:, 24:].sum())
            y = ANONYMOUS.index(label) if label in ANONYMOUS else len(ANONYMOUS)
            for key, split in part.items():
                groups[key][split].append((subject, session, index, y, features))
    run_report = dict(dataset_sha256=digest(path), samples=counts, trials=trials, trial_lengths=lengths,
                      train_none_zc_counts=zc_observations, protocols={})
    for protocol, parts in groups.items():
        arrays, manifest = {}, {}
        for part, items in parts.items():
            ids = sorted(set((s, v) for s, v, *_ in items))
            manifest[part] = dict(sessions=[f"{s:02}/{v:02}" for s, v in ids],
                                  subjects=len({s for s, _ in ids}), trials=len(items))
            arrays[part] = (np.concatenate([x for *_, x in items]),
                            np.repeat([y for *_, y, x in items], [len(x) for *_, x in items]))
            manifest[part]["windows"] = len(arrays[part][1])
        raw_train, train_y = arrays["train"]
        active = train_y < len(ANONYMOUS)
        train = raw_train[active]
        mean, scale = train.mean(0), train.std(0)
        scale[scale == 0] = 1
        x = design(train, mean, scale)
        y = np.eye(len(ANONYMOUS))[train_y[active]]
        val, vy = arrays["validation"]
        vx = design(val, mean, scale)
        va = vy < len(ANONYMOUS)
        candidates = []
        for alpha in ALPHAS:
            w, p = ridge(x, y, alpha)
            result = metrics(vy[va], (vx[va] @ w).argmax(axis=1), ANONYMOUS)
            candidates.append((result["macro_f1"], float(alpha), w, p))
        _, alpha, w, p = max(candidates, key=lambda row: row[0])
        val_scores = vx @ w
        sorted_scores = np.sort(val_scores, axis=1)
        amplitudes = val[:, :8].mean(1)
        act_candidates = np.unique(np.r_[0, np.quantile(amplitudes[~va], [.25, .5, .75, .9, .95])])
        gaps = sorted_scores[va, -1] - sorted_scores[va, -2]
        margin_candidates = np.r_[0, np.quantile(gaps, [.05, .1, .2])]
        classes = ANONYMOUS + ("reject",)
        f1, activity, margin = max(
            (metrics(vy, scores_to_labels(val, val_scores, a, m), classes)["macro_f1"], float(a), float(m))
            for a in act_candidates for m in margin_candidates)
        test, ty = arrays["test"]
        test_scores = design(test, mean, scale) @ w
        ta = ty < len(ANONYMOUS)
        run_report["protocols"][protocol] = dict(
            alpha=alpha, alpha_validation={a: f for f, a, *_ in candidates}, manifest=manifest,
            active_test=metrics(ty[ta], test_scores[ta].argmax(axis=1), ANONYMOUS),
            gated_test=metrics(ty, scores_to_labels(test, test_scores, activity, margin), classes),
            gate=dict(activity=activity, margin=margin, validation_macro_f1=f1))
        if protocol == "subject_independent":
            metadata = dict(schema=1, classes=list(ANONYMOUS), semantic_labels_verified=False,
                            features=list(FEATURES), channels=list(range(8)), windows=asdict(windows),
                            alpha=alpha, bias="unpenalized_last", alignment_reference_available=False,
                            dataset_sha256=digest(path), split_manifest=manifest, code_commit=code_commit,
                            versions=dict(numpy=version("numpy"), python=platform.python_version()),
                            gate=dict(activity=activity, margin=margin), source="https://doi.org/10.5281/zenodo.3194792")
            Model(w, p, mean, scale, metadata).save(output)
    run_report["seconds"] = time.perf_counter() - start
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(run_report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--code-commit")
    args = parser.parse_args()
    commit = args.code_commit or subprocess.check_output(
        ["git", "-c", f"safe.directory={Path.cwd().as_posix()}", "rev-parse", "HEAD"], text=True).strip()
    run(args.zip, args.output, args.report, commit)
