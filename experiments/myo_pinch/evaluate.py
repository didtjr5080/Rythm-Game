"""저장한 PINCH 모델을 분할 명세의 고정 test 세션에서 검증합니다."""
import argparse
import json
from pathlib import Path

import numpy as np

from .core import ANONYMOUS, Model, digest
from .train import TRIM_MS, metrics, recordings, scores_to_labels


def evaluate(path, model):
    if model.verified or model.meta.get("dataset_sha256") != digest(path):
        raise ValueError("PINCH 데이터 해시 또는 익명 모델 종류가 일치하지 않습니다")
    held = set(model.meta["split_manifest"]["test"]["sessions"])
    chunks, truth = [], []
    trim = round(model.windows.hz*TRIM_MS/1000)
    for subject, session, raw, labels, cuts in recordings(path):
        entry = f"{subject:02}/{session:02}"
        if entry not in held:
            continue
        held.remove(entry)
        for i, j in zip(cuts[:-1], cuts[1:]):
            features = model.windows.extract(raw[i+trim:j-trim])
            chunks.append(features)
            label = str(labels[i])
            truth.extend([ANONYMOUS.index(label) if label in ANONYMOUS else 4] * len(features))
    if held or not chunks:
        raise ValueError("분할 명세의 test 세션을 찾지 못했습니다")
    features, y = np.concatenate(chunks), np.asarray(truth)
    scores = model.x(features) @ model.w
    active = y < 4
    return dict(active_test=metrics(y[active], scores[active].argmax(1), ANONYMOUS),
                gated_test=metrics(y, scores_to_labels(features, scores, **model.meta["gate"]),
                                   (*ANONYMOUS, "reject")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.zip, Model.load(args.model)), indent=2))
