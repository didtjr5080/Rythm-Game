import numpy as np

NS = 1_000_000_000


class Capture:
    def __init__(self, start_ns, durations, source="hardware", *, emg_rate=500,
                 imu_kinds=("quat", "acc", "gyro")):
        self.emg_rate, self.imu_kinds = emg_rate, tuple(imu_kinds)
        edges = np.r_[0, np.cumsum(durations)]
        self.edges = [start_ns + round(t * NS) for t in edges]
        self.emg, self.imu = [], []
        self.flags = set()
        self.packet_index = 0
        self.last_handle = None
        self.loss = 0
        self.source = source

    def phase(self, stamp):
        a, b, c, d = self.edges
        if stamp < a:
            return "READY"
        if stamp < b:
            return "PREPARATION"
        if stamp < c:
            return "ACTION"
        return "REST" if stamp < d else "LABEL_CONFIRMATION"

    def add(self, stamp, kind, data, handle=None):
        phase = self.phase(stamp)
        if phase not in ("PREPARATION", "ACTION", "REST"):
            return
        rows = self.emg if kind == "emg" else self.imu
        if rows and stamp < rows[-1][1]:
            self.flags.add("timestamp_regression")
            return
        if kind == "emg":
            values = np.asarray(data)
            low, high = (0, 4095) if self.source == "oymotion" else (-128, 127)
            if (values.ndim != 2 or values.shape[1] != 8 or not len(values)
                    or not np.isfinite(values).all() or np.any(values != np.floor(values))
                    or np.any((values < low) | (values > high))):
                self.flags.add("invalid_emg")
                return
            if handle is not None and self.last_handle is not None:
                self.loss += (handle - self.last_handle - 1) % 4
            self.last_handle = handle
            for offset, row in enumerate(values):
                rows.append([len(rows), stamp, self.packet_index, offset, phase, *map(int, row)])
            self.packet_index += 1
        else:
            if kind == "imu":
                start, values, size = 0, np.asarray([*data[0], *data[1], *data[2]], dtype=float), 10
            else:
                start, size = {"quat": (0, 4), "acc": (4, 3), "gyro": (7, 3)}[kind]
                values = np.asarray(data, dtype=float)
            if values.shape != (size,) or not np.isfinite(values).all():
                self.flags.add("invalid_imu")
                return
            if start == 0 and not .8 <= np.linalg.norm(values[:4]) <= 1.2:
                self.flags.add("invalid_imu")
            rows.append([len(rows), stamp, *([None]*start), *values.tolist(),
                         *([None]*(10-start-size)), kind])

    def quality(self, ended_ns=None):
        start, action, end, finish = self.edges
        warnings = set(self.flags)
        rates, gaps = {}, {}
        specs = [("emg", self.emg, 200, .08), ("imu", self.imu, 50, .15)]
        if self.source == "oymotion":
            specs = [("emg", self.emg, self.emg_rate, .4)]
            specs.extend((kind, [row for row in self.imu if row[-1] == kind], None, .5)
                         for kind in self.imu_kinds)
        for name, rows, expected, tolerance in specs:
            stamps = np.array([row[1] for row in rows], dtype=np.int64)
            selected = stamps[(stamps >= action) & (stamps < end)]
            rates[name] = len(selected) * NS / (end-action)
            if rates[name] < (.8*expected if expected else 1):
                warnings.add(f"{name}_action_short")
            if expected and not .8*expected <= rates[name] <= 1.2*expected:
                warnings.add(f"{name}_rate")
            gaps[name] = int(np.count_nonzero(np.diff(np.r_[start, stamps, finish]) > tolerance*NS))
            if gaps[name]:
                warnings.add(f"{name}_host_gap")
        if len(self.emg) >= 40:
            values = np.asarray([row[5:] for row in self.emg])
            flat = np.all(np.lib.stride_tricks.sliding_window_view(values, 40, axis=0)
                          == values[:-39, :, None], axis=2)
            if flat.any():
                warnings.add("emg_constant_channel")
        if self.loss:
            warnings.add("emg_handle_cycle_lower_bound")
        if ended_ns is not None and abs(ended_ns - finish) > .25*NS:
            warnings.add("duration_deviation")
        return dict(warnings=sorted(warnings), action_rates_hz=rates, host_gaps=gaps,
                    handle_cycle_missing_lower_bound=self.loss)
