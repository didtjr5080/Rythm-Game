# 데이터셋 QA

아래 명령은 원본 trial ID 중복, 라벨 상태 모순, EMG/IMU 행 수와 시간 순서를 확인한다.

```powershell
.\experiments\myo_data_collector\local\venv\Scripts\python.exe -m experiments.myo_data_collector.validation '<dataset directory>'
```

검토 화면에서는 세션·각도·라벨별 집계, 수신률, 시간 이상과 라벨 수정 이력을 확인한다. 장치 측 패킷 순번을 얻을 수 없는 경우 실제 손실률은 산출하지 않는다. Myo 채널 순환으로 검출한 값은 추정 하한이며 OYMotion에는 적용하지 않는다.
