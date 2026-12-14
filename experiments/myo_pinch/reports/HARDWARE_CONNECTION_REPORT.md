# Laptop 하드웨어 연결 기록

2026-12-14 Windows에서 사용자 지정 USB 시리얼 포트를 열었다. 열거 결과는 FTDI USB Serial이었다. 실험 코드가 자동 탐지하는 BLED112 USB 장치는 확인되지 않았다.

기존 `Dongle.command`로 BGAPI System Hello를 보냈다. 응답 대기 시간이 초과됐다. 사용자가 암밴드의 `gForcePro+` 표기를 확인했다. 기존 게임의 OYMotion 연결 검사에서도 같은 모델명이 사용된다. 이 조합은 현재 Myo 실험의 연결 요건을 충족하지 않는다. [기존 OYMotion 검사](../../../docs/check_oymotion.py)

Myo 연결 및 초기화, 8채널 Raw EMG, IMU Quaternion, 수신률, 패킷 간격, 누락, 휴식과 동작 비교 및 재연결은 미측정이다.
