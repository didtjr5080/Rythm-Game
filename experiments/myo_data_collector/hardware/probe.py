"""Headless gForcePro+ connection probe.

Runs the collector's real OYMotion reader without the GUI and records, per attempt,
which stage was reached and per-stream reception statistics. Only aggregate numbers
are written (no raw EMG, no device name or address).

    python -m experiments.myo_data_collector.hardware.probe --port COM9 --imu --duration 30
"""
import argparse
import json
import os
import time
from datetime import datetime
from pathlib import Path

STAGES = ("usb_init", "scan", "found", "ble_connect", "emg_config_ack", "switch_ack",
          "first_sample", "sustained", "end")
STREAMS = ("emg", "quat", "acc", "gyro")
LOCAL = Path(__file__).resolve().parents[1] / "local"


class StreamStats:
    def __init__(self):
        self.count = self.notifications = 0
        self.first = self.last = None
        self.max_gap = 0

    def add(self, stamp, rows):
        if self.last is not None:
            self.max_gap = max(self.max_gap, stamp - self.last)
        if self.first is None:
            self.first = stamp
        self.last = stamp
        self.count += rows
        self.notifications += 1

    def summary(self, origin, end):
        span = (self.last - self.first) / 1e9 if self.count and self.last > self.first else 0
        return {
            "samples": self.count,
            "notifications": self.notifications,
            "rate_hz": round((self.count - (self.count / self.notifications)) / span, 1) if span else None,
            "first_s": round((self.first - origin) / 1e9, 3) if self.first else None,
            "last_s": round((self.last - origin) / 1e9, 3) if self.last else None,
            "silent_at_end_s": round((end - self.last) / 1e9, 3) if self.last else None,
            "max_gap_ms": round(self.max_gap / 1e6, 1),
        }


def attempt(port, imu, duration, stall_s=3.0, connect_timeout_s=15.0, close_timeout_s=10.0, **config):
    from .oymotion import CollectorReader

    origin = time.perf_counter_ns()
    stages = {}
    streams = {name: StreamStats() for name in STREAMS}
    events = {"invalid": 0, "disconnect_reason": None, "found_non_gforce": 0, "found": 0}

    def mark(stage):
        stages.setdefault(stage, round((time.perf_counter_ns() - origin) / 1e9, 3))

    def packet(stamp, kind, data, handle):
        streams[kind].add(stamp, len(data) if kind == "emg" else 1)

    def status(code, message):
        if code == "invalid":
            events["invalid"] += 1

    class Probe(CollectorReader):
        def on_found(self, handle):
            events["found"] += 1
            try:
                if not self.sdk.text(handle).lower().startswith("gforce"):
                    events["found_non_gforce"] += 1
            except Exception:
                pass
            mark("found")
            super().on_found(handle)

        def on_connected(self, handle):
            mark("ble_connect")
            super().on_connected(handle)

        def _config_done(self, handle, result):
            events["emg_config_result"] = result
            mark("emg_config_ack")
            super()._config_done(handle, result)

        def _switch_done(self, handle, result):
            events["switch_result"] = result
            mark("switch_ack")
            super()._switch_done(handle, result)

        def on_disconnected(self, handle, reason):
            if handle is not None and handle in (self._device, self._connecting):
                events["disconnect_reason"] = reason
                mark("link_lost")
            super().on_disconnected(handle, reason)

    reader = Probe(port, packet, status, imu=imu, **config)
    outcome = "ok"
    try:
        while True:
            time.sleep(0.01)
            now = time.perf_counter_ns()
            elapsed = (now - origin) / 1e9
            if reader.status.startswith("OYMOTION USB / SCANNING"):
                mark("usb_init")
                mark("scan")
            if reader.error:
                outcome = "sdk_error: " + reader.error
                break
            if "link_lost" in stages:
                outcome = "link_lost"
                break
            emg = streams["emg"]
            if emg.first:
                mark("first_sample")
                if (now - emg.first) / 1e9 >= duration:
                    mark("sustained")
                    break
                if (now - emg.last) / 1e9 > stall_s:
                    outcome = f"emg_stalled_{stall_s:g}s"
                    break
            elif "switch_ack" in stages and elapsed - stages["switch_ack"] > 5:
                outcome = "no_emg_after_config"
                break
            elif "ble_connect" not in stages and elapsed > connect_timeout_s:
                outcome = "connect_timeout"
                break
    except KeyboardInterrupt:
        outcome = "interrupted"
    end = time.perf_counter_ns()
    close_started = time.perf_counter()
    reader.close(timeout=close_timeout_s)
    mark("end")
    reached = [stage for stage in STAGES if stage in stages]
    return {
        "mode": "emg+imu" if imu else "emg",
        "config": {"switch": hex(reader.switch), "emg_rate": reader.emg_rate,
                   "emg_bits": reader.emg_bits, "packet_len": reader.packet_len},
        "outcome": outcome,
        "last_stage": reached[-1] if reached else None,
        "stages_s": stages,
        "streams": {name: s.summary(origin, end) for name, s in streams.items()},
        "events": events,
        "close_s": round(time.perf_counter() - close_started, 2),
        "sdk_stopped": reader.stopped,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", default="auto")
    parser.add_argument("--imu", action="store_true", help="also request quaternion/acc/gyro")
    parser.add_argument("--duration", type=float, default=30.0)
    parser.add_argument("--repeat", type=int, default=1, help="reconnect without power/USB reset")
    parser.add_argument("--pause", type=float, default=3.0, help="seconds between repeats")
    parser.add_argument("--label", default="")
    parser.add_argument("--switch", type=lambda v: int(v, 0), default=None,
                        help="data switch mask, e.g. 0x90 = raw EMG + quaternion")
    parser.add_argument("--emg-rate", type=int, default=500)
    parser.add_argument("--emg-bits", type=int, choices=(8, 12), default=12)
    parser.add_argument("--packet-len", type=int, default=128)
    args = parser.parse_args(argv)

    out = LOCAL / "diagnostics"
    (out / "sdk").mkdir(parents=True, exist_ok=True)
    os.chdir(out / "sdk")  # The vendor SDK writes its own log into the working directory.
    run = datetime.now().strftime("%Y%m%d_%H%M%S")
    results = []
    for index in range(args.repeat):
        if index:
            time.sleep(args.pause)
        result = attempt(args.port, args.imu, args.duration, switch=args.switch, emg_rate=args.emg_rate,
                         emg_bits=args.emg_bits, packet_len=args.packet_len)
        result.update(index=index, label=args.label, started=datetime.now().isoformat(timespec="seconds"))
        results.append(result)
        print(json.dumps(result, ensure_ascii=False))
        if not result["sdk_stopped"]:
            print("SDK thread did not stop; aborting further repeats on this port.")
            break
    (out / f"{run}_{'imu' if args.imu else 'emg'}{'_' + args.label if args.label else ''}.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
