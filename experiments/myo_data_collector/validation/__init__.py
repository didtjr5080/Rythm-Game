from collections import Counter

from ..storage import Dataset


def validate_dataset(root):
    dataset = Dataset(root)
    findings = []
    counts = Counter()
    ids = set()
    for block, record in dataset.records():
        identity = record["trial_id"]
        status, label = record["label_status"], record["confirmed_label"]
        counts[status] += 1
        if identity in ids:
            findings.append((identity, "duplicate_trial_id"))
        ids.add(identity)
        if (status not in ("pending", "confirmed", "corrected", "rejected")
                or (status in ("pending", "rejected") and label is not None)
                or (status == "confirmed" and label != record["commanded_label"])
                or (status == "corrected" and label == record["commanded_label"])
                or (status in ("confirmed", "corrected") and label not in dataset.classes)):
            findings.append((identity, "label_inconsistent"))
        for kind, width in (("emg", 13), ("imu", 13)):
            rows = record[kind]
            if len(rows) != record[f"{kind}_sample_count"] or any(len(row) != width for row in rows):
                findings.append((identity, f"{kind}_shape"))
            if any(b[1] < a[1] for a, b in zip(rows, rows[1:])):
                findings.append((identity, f"{kind}_clock"))
        if record["quality_status"] == "warning":
            counts["quality_warning"] += 1
    return dict(source=dataset.manifest["source"], trials=len(ids), counts=dict(counts), findings=findings)
