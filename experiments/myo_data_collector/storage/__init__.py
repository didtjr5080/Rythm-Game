import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import uuid

from ..hardware.profiles import OYMOTION_PROFILES
from ..protocol import CLASSES

EMG = ["sample_index", "host_timestamp_ns", "packet_index", "sample_in_packet", "phase",
       *[f"emg_{i}" for i in range(1, 9)]]
IMU = ["sample_index", "host_timestamp_ns", "quat_w", "quat_x", "quat_y", "quat_z",
       "acc_x", "acc_y", "acc_z", "gyro_x", "gyro_y", "gyro_z", "notification_kind"]
TRIAL = ["trial_id", "subject_id", "session_id", "wearing_id", "block_id", "slot", "attempt",
         "clock_run_id", "target_angle_deg", "verified_angle_deg", "estimated_angle_deg",
         "commanded_label", "confirmed_label", "label_status", "preparation_start_ns",
         "action_start_ns", "action_end_ns", "rest_end_ns", "emg_sample_count", "imu_sample_count",
         "quality_status", "rejection_reason"]


class Dataset:
    def __init__(self, root):
        self.root = Path(root)
        self.manifest = self._read(self.root / "dataset_manifest.json")
        self.protocol = self._read(self.root / "protocol.json")
        self.classes = {row["id"]: row for row in self._read(self.root / "label_map.json")}

    @classmethod
    def create(cls, root, plan, source, purpose="research", oymotion_profile=None):
        root = Path(root)
        root.mkdir(parents=True)
        cls._atomic(root / "label_map.json", list(CLASSES.values()))
        cls._atomic(root / "protocol.json", dict(settings=plan.metadata(), blocks=plan.sequence()))
        cls._atomic(root / "dataset_manifest.json", dict(schema=1, source=source, purpose=purpose,
                    created_utc=datetime.now(timezone.utc).isoformat(),
                    host_clock="time.perf_counter_ns; shared within clock_run_id",
                    oymotion_profile=oymotion_profile if source == "oymotion" else None,
                    emg=(f"unsigned 12-bit ADC at {OYMOTION_PROFILES[oymotion_profile or 'emg500']['emg_rate']} Hz"
                         if source == "oymotion" else "signed 8-bit at 200 Hz")
                    + "; host packet/sample indices, original channel order",
                    imu=("separate wxyz float, acceleration and gyro signed fixed-point /65536; "
                         "physical units and coordinate convention unverified" if source == "oymotion" else
                         "wxyz /16384; acceleration g /2048; angular velocity deg/s /16")))
        return cls(root)

    @staticmethod
    def _read(path):
        return json.loads(path.read_text(encoding="utf-8"))

    @staticmethod
    def _atomic(path, data, *, exclusive=False):
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                if isinstance(data, tuple):
                    header, rows = data
                    writer = csv.writer(stream)
                    writer.writerow(header)
                    writer.writerows(rows)
                else:
                    json.dump(data, stream, ensure_ascii=False, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            except BaseException:
                stream.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            if exclusive:
                os.link(temporary, path)
            else:
                os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def open_block(self, item, wearing):
        angle = item["angle"]
        token = f"{abs(angle):06.2f}".rstrip("0").rstrip(".").replace(".", "_")
        sign = "P" if angle > 0 else "N" if angle < 0 else ""
        identity = uuid.uuid4().hex
        block = self.root / self.protocol["settings"]["subject"] / item["session_id"] / f"Angle_{sign}{token}" / identity
        block.mkdir(parents=True)
        self._atomic(block / "metadata.json", dict(wearing, block_id=identity, wearing_id=identity,
                    subject_id=self.protocol["settings"]["subject"], session_id=item["session_id"],
                    source=self.manifest["source"]))
        return block

    def blocks(self):
        return sorted(path.parent for path in self.root.glob("*/*/*/*/metadata.json"))

    def reference(self, session_id):
        events = [self._read(path) for path in (self.root / "events").glob("*.json")]
        candidates = [event for event in events if event["event"] == "reference_pose"
                      and event.get("session_id") == session_id]
        if not candidates:
            return None
        return max(candidates, key=lambda event: event.get("saved_utc", ""))["quaternion"]

    def records(self, block=None):
        blocks = [block] if block else self.blocks()
        return [(directory, self._read(path)) for directory in blocks
                for path in sorted((directory / "records").glob("*.json"))]

    def event(self, block, event, stamp, **details):
        identity = uuid.uuid4().hex
        path = (block or self.root) / "events" / f"{identity}.json"
        self._atomic(path, dict(event=event, host_timestamp_ns=stamp,
                               saved_utc=datetime.now(timezone.utc).isoformat(), **details))
        self.write_events(block)

    def save(self, block, trial):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", trial["trial_id"]):
            raise ValueError("Invalid trial ID")
        info = self._read(block / "metadata.json")
        record = dict(info, **trial, confirmed_label=None, label_status="pending", history=[],
                      emg_sample_count=len(trial["emg"]), imu_sample_count=len(trial["imu"]),
                      quality_status="warning" if trial["quality"]["warnings"] else "ok")
        path = block / "records" / (trial["trial_id"] + ".json")
        if path.exists():
            raise FileExistsError("Duplicate trial ID")
        self._atomic(path, record, exclusive=True)

    def label(self, block, trial_id, label, reason="", stamp=None, clock_run_id=None):
        path = block / "records" / f"{trial_id}.json"
        record = self._read(path)
        if label is not None and label not in self.classes:
            raise ValueError("Unknown label")
        status = "rejected" if label is None else "confirmed" if label == record["commanded_label"] else "corrected"
        record["history"].append(dict(previous=record["label_status"], previous_label=record["confirmed_label"],
                                      status=status, label=label, reason=reason, host_timestamp_ns=stamp,
                                      clock_run_id=clock_run_id))
        record.update(label_status=status, confirmed_label=label, rejection_reason=reason if label is None else "")
        self._atomic(path, record)

    def write_events(self, block=None):
        directory = block or self.root
        events = [self._read(path) for path in (directory / "events").glob("*.json")]
        fields = ["clock_run_id", "host_timestamp_ns", "event", "trial_id", "detail"]
        self._atomic(directory / "events.csv", (fields, (
            [e.get("clock_run_id"), e["host_timestamp_ns"], e["event"], e.get("trial_id"),
             json.dumps(e, ensure_ascii=False)]
            for e in sorted(events, key=lambda e: (e.get("clock_run_id", ""), e["host_timestamp_ns"])))))

    def materialize(self, block, records=None):
        records = records if records is not None else [row for _, row in self.records(block)]
        records = sorted(records, key=lambda r: (r["slot"], r.get("attempt", 0), r["trial_id"]))
        self._atomic(block / "trials.csv", (TRIAL, ([r.get(key) for key in TRIAL] for r in records)))
        for kind, fields in (("emg", EMG), ("imu", IMU)):
            self._atomic(block / f"{kind}_raw.csv", (["trial_id", *fields], (
                [r["trial_id"], *sample] for r in records for sample in r[kind])))
        self.write_events(block)

    def export(self, destination):
        target = Path(destination)
        target.mkdir(parents=True)
        for name in ("label_map.json", "protocol.json"):
            self._atomic(target / name, self._read(self.root / name))
        count = 0
        for block in self.blocks():
            selected = [row for _, row in self.records(block)
                        if row["label_status"] in ("confirmed", "corrected") and row["quality_status"] == "ok"]
            if selected:
                out = target / block.relative_to(self.root)
                self._atomic(out / "metadata.json", self._read(block / "metadata.json"))
                self.materialize(out, selected)
                count += len(selected)
        self._atomic(target / "dataset_manifest.json", dict(self.manifest, exported_trials=count))
        return count
