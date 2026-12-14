# Laptop 하드웨어 연결 기록

2026-12-14 Windows에서 사용자 지정 USB 시리얼 포트를 열었다. 열거 결과는 FTDI USB Serial이었다. 실험 코드가 자동 탐지하는 BLED112 USB 장치는 확인되지 않았다.

기존 `Dongle.command`로 BGAPI System Hello를 보냈다. 응답 대기 시간이 초과됐다. 노출된 USB 인터페이스 뒤에 어떤 하드웨어가 있는지 확인하려면 동글 본체의 모델명을 확인해야 한다.

Myo 연결 및 초기화, 8채널 Raw EMG, IMU Quaternion, 수신률, 패킷 간격, 누락, 휴식과 동작 비교 및 재연결은 미측정이다.
