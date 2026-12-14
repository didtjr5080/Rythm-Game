"""OYMotion receive profiles verified on hardware (dependency-free)."""

# 2026-12-14 실측: 동글 UART(115200 baud, 흐름 제어 없음)는 500Hz/12bit EMG와
# Quaternion·가속도·자이로를 동시에 전달하지 못한다(약 0.5초 후 전체 정지, 동글 무응답).
# 아래 구성만 30초 연속 수신을 확인했다. reports/HARDWARE_VALIDATION.md 참고.
OYMOTION_PROFILES = {
    "emg500": dict(label="Raw EMG 500Hz 전용", switch=0x80, emg_rate=500, imu=()),
    "emg500_quat": dict(label="Raw EMG 500Hz + Quaternion", switch=0x90, emg_rate=500, imu=("quat",)),
    "emg250_imu": dict(label="Raw EMG 250Hz + Quaternion·가속도·자이로", switch=0x93, emg_rate=250,
                       imu=("quat", "acc", "gyro")),
}
