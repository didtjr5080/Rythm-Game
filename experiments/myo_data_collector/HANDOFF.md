# MyoSync 인수인계

Desktop 기준 `b86d49dfe754a4e4e490492b80c9448df94f68e9`에서 `experiment/myo-data-collector`를 별도 작업 트리로 시작했다. 이전 Ridge/RLS 브랜치의 Laptop 변경과 로컬 데이터는 이전 작업 트리에 보존돼 있다.

사용자 확인에 따라 기본 하드웨어는 OYMotion gForcePro+와 USB 동글이다. 게임의 OYMotion SDK 바인딩과 원시 ADC 디코더를 재사용한다. Myo/BLED112 및 공개 Replay도 소스 선택에 남겨 두었다.

소프트웨어 검증은 [SOFTWARE_VALIDATION](reports/SOFTWARE_VALIDATION.md), 실기기 상태는 [HARDWARE_VALIDATION](reports/HARDWARE_VALIDATION.md)을 참고한다. 2026-12-14 실기기 검증에서 EMG 500Hz + 전체 IMU 동시 수신 정지의 원인을 동글 UART 대역폭 초과로 확인했다. 실측 검증한 세 가지 수신 구성을 GUI에서 선택하도록 바꿨다. EMG 500Hz + Quaternion 구성으로 0°·7개 동작×2회 장치 검증 데이터를 수집하고 라벨 검토와 무결성 검사를 마쳤다. 남은 항목은 실기기 검증 보고서 끝에 정리했다.
