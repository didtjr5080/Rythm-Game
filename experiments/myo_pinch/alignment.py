"""참조 자세의 전완 장축 twist와 특징별 채널 정렬."""
import math
import numpy as np


def unit(value, size):
    value = np.asarray(value, dtype=float)
    norm = np.linalg.norm(value)
    if value.shape != (size,) or not np.isfinite(norm) or norm < 1e-12:
        raise ValueError("자세 또는 축 벡터 오류")
    return value / norm


def multiply(a, b):
    return np.r_[a[0] * b[0] - a[1:] @ b[1:],
                 a[0] * b[1:] + b[0] * a[1:] + np.cross(a[1:], b[1:])]


def twist(reference, current, axis=(1, 0, 0), max_swing=15):
    # wxyz, 센서 좌표에서 공간 좌표로의 능동 회전.
    reference, current, axis = unit(reference, 4), unit(current, 4), unit(axis, 3)
    relative = multiply(reference * [1, -1, -1, -1], current)
    projected = relative[1:] @ axis
    magnitude = math.hypot(relative[0], projected)
    swing = math.degrees(2 * math.acos(min(1.0, magnitude)))
    if not np.isfinite(max_swing) or not 0 <= max_swing < 180 or magnitude < 1e-12 or swing > max_swing:
        raise ValueError(f"기준 자세와 전완 방향 차이가 큽니다 ({swing:.1f}°)")
    angle = math.degrees(2 * math.atan2(projected, relative[0]))
    return (angle + 180) % 360 - 180, swing


def mapping(angle):
    if not np.isfinite(angle):
        raise ValueError("보정 각도 오류")
    shift = (angle % 360) / 45
    lower = math.floor(shift)
    channels = (np.arange(8) + lower) % 8
    return channels, (channels + 1) % 8, shift - lower


def align(features, angle):
    features = np.asarray(features, dtype=float)
    if features.ndim not in (1, 2) or features.shape[-1] != 32 or not np.isfinite(features).all():
        raise ValueError("정렬할 32차원 특징 오류")
    left, right, weight = mapping(angle)
    rings = features.reshape(*features.shape[:-1], 4, 8)
    return ((1 - weight) * rings[..., left] + weight * rings[..., right]).reshape(features.shape)


def calibrate(reference, current, reference_mav, current_mav, direction):
    if direction not in (-1, 1):
        raise ValueError("채널 회전 부호를 확인하세요")
    angle, swing = twist(reference, current)
    applied = angle * direction
    a = np.asarray(reference_mav, dtype=float)
    b = align(np.tile(current_mav, 4), applied)[:8]
    a, b = unit(a - a.mean(), 8), unit(b - b.mean(), 8)
    correlation = float(a @ b)
    if correlation < .7:
        raise ValueError(f"참조 EMG 상관이 낮습니다 ({correlation:.2f})")
    left, right, weight = mapping(applied)
    return dict(angle=angle, applied=applied, swing=swing, correlation=correlation,
                reference=unit(reference, 4).tolist(), current=unit(current, 4).tolist(),
                reference_mav=np.asarray(reference_mav).tolist(), current_mav=np.asarray(current_mav).tolist(),
                left=left.tolist(), right=right.tolist(), weight=weight)
