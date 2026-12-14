# MyoSync 인수인계

Desktop 기준 `b86d49dfe754a4e4e490492b80c9448df94f68e9`에서 `experiment/myo-data-collector`를 별도 작업 트리로 시작했다. 이전 Ridge/RLS 브랜치의 Laptop 변경과 로컬 데이터는 이전 작업 트리에 보존돼 있다.

사용자 확인에 따라 기본 하드웨어는 OYMotion gForcePro+와 USB 동글이다. 게임의 OYMotion SDK 바인딩과 원시 ADC 디코더를 재사용한다. Myo/BLED112 및 공개 Replay도 소스 선택에 남겨 두었다.

소프트웨어 검증은 [SOFTWARE_VALIDATION](reports/SOFTWARE_VALIDATION.md), 실기기 상태는 [HARDWARE_VALIDATION](reports/HARDWARE_VALIDATION.md)을 참고한다. 실기기 확인 후에는 0°에서 7개 동작을 2회씩 별도 장치 검증 데이터셋에 기록하고, 라벨 검토 및 QA를 수행한다.
