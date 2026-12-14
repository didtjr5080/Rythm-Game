from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
import random
import re

ANGLES = (0, 15, -15, 30, -30, 45, -45, 90, -90)
CLASSES = {row["id"]: row for row in json.loads(
    (Path(__file__).resolve().parents[1] / "config/classes.json").read_text(encoding="utf-8"))}


@dataclass(frozen=True)
class Plan:
    subject: str = "S001"
    sessions: int = 3
    repeats: int = 20
    angles: tuple = ANGLES
    labels: tuple = tuple(CLASSES)
    durations: tuple = (1., 2., 3.)
    seed: int = 1
    arm: str = "right"
    position: str = ""
    session_start: int = 1

    def __post_init__(self):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", self.subject):
            raise ValueError("Subject ID는 영문, 숫자, 밑줄, 하이픈만 사용할 수 있습니다")
        if not (1 <= self.sessions <= 99 and 1 <= self.repeats <= 1000 and 1 <= self.session_start <= 999):
            raise ValueError("세션 또는 반복 횟수 범위 오류")
        if (not self.labels or len(set(self.labels)) != len(self.labels)
                or any(label not in CLASSES for label in self.labels)):
            raise ValueError("수집 클래스를 선택하세요")
        if (not self.angles or len(set(self.angles)) != len(self.angles)
                or any(not math.isfinite(a) or abs(a) > 180 for a in self.angles)):
            raise ValueError("고유한 목표 착용각을 -180°~180° 범위에서 입력하세요")
        if len(self.durations) != 3 or any(not math.isfinite(t) or not .1 <= t <= 600 for t in self.durations):
            raise ValueError("각 구간 시간을 0.1~600초 범위에서 입력하세요")
        if self.arm not in ("left", "right"):
            raise ValueError("착용 팔을 선택하세요")

    def metadata(self):
        return asdict(self)

    def sequence(self):
        rng = random.Random(self.seed)
        blocks = []
        for session in range(self.session_start, self.session_start + self.sessions):
            for angle in self.angles:
                order = []
                for _ in range(self.repeats):
                    group = list(self.labels)
                    rng.shuffle(group)
                    if order and len(group) > 1 and order[-1] == group[0]:
                        group[0], group[1] = group[1], group[0]
                    order.extend(group)
                blocks.append(dict(session_id=f"Session_{session:02d}", angle=angle, labels=order))
        return blocks
