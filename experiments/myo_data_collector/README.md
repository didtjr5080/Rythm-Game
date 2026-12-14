# MyoSync Data Collector

OYMotion gForcePro+와 OYMotion USB 동글을 기본 장비로 사용하는 독립 수집기다. 기존 게임과 Ridge/RLS 실험을 실행할 필요가 없다.

## Windows 실행

저장소 루트에서 실행한다. 가상환경이 없으면 64비트 Python으로 한 번 구성한다.

```powershell
python -m venv experiments/myo_data_collector/local/venv
.\experiments\myo_data_collector\local\venv\Scripts\python.exe -m pip install -r experiments/myo_data_collector/requirements.txt
.\experiments\myo_data_collector\run.ps1 -Port COM9
```

포트 번호가 바뀌면 실제 번호로 변경한다. 단일 FTDI 동글은 포트를 비워 자동 선택할 수 있다. 기존 게임이 COM 포트를 사용 중이면 먼저 종료한다.

**OYMotion 수신 구성**은 연결 전에 고른다. 동글 UART(115,200 baud) 대역폭 때문에 EMG 500Hz와 가속도·자이로를 함께 받을 수 없어, 실측 검증한 세 가지만 제공한다. ① Raw EMG 500Hz 전용(기존 게임과 동일) ② Raw EMG 500Hz + Quaternion ③ Raw EMG 250Hz + Quaternion·가속도·자이로. 선택한 구성은 데이터셋에 기록되고, 같은 구성으로 연결해야 착용 확인이 된다. 연결 중 모든 스트림이 멈추고 재검색이 실패하면 동글을 다시 꽂는다. 자세한 내용은 [실기기 검증](reports/HARDWARE_VALIDATION.md)을 참고한다. 연결 진단은 `python -m experiments.myo_data_collector.hardware.probe --port COM9 [--imu --switch 0x90] --duration 30`으로 하며, 집계 결과만 `local/diagnostics/`에 저장된다.

1. **장치** 탭에서 연결하고 EMG와 IMU 수신 상태를 본다.
2. **수집 계획**에서 피험자 가명, 팔, 착용 위치, 각도, 반복을 정해 **새 데이터셋**을 누른다.
3. **착용 방향**에서 세션과 각도를 고른다. 0° 기준 자세에서 Quaternion을 저장하고, 착용 조건을 확인한다. 외부 각도 측정값이 없으면 확인 각도를 비워 둔다.
4. **측정**에서 **시작**을 누르고 화면 지시를 따른다. 원본은 trial 종료 후 `pending`으로 저장된다. 다음 trial도 같은 방식으로 시작한다.
5. **검토 및 완료**에서 직접 수행한 동작을 확인하거나 수정한다. 실패한 trial은 제외하거나 재측정한다. 내보내기는 확인·수정 완료 및 품질 정상인 trial만 포함한다.

중단 후 **기존 데이터셋 열기**로 계획과 이전 trial을 복원한다. 착용을 다시 확인한 뒤 미완료 슬롯부터 시작한다. Raw 데이터와 SDK 진단 파일은 기본으로 Git 제외 경로인 `local/`에 저장된다.

`-Mode synthetic`은 테스트 신호, `-Mode replay -ReplayZip <Pinch.zip>`은 공개 EMG 재생, `-Mode hardware`는 기존 Myo/BLED112 경로다. 공개 Replay에는 IMU가 없으며 별도 출처로 기록된다.

수집한 데이터로 분류 모델을 가볍게 비교하려면 `python -m experiments.myo_data_collector.quick_train --model all`을 실행한다. 모델은 ridge·lda·centroid·knn·logreg·mlp이고, scikit-learn을 설치하면 svm·rf도 쓸 수 있다. 평가는 반복 회차별(`--cv rep`) 또는 trial 하나씩 빼기(`--cv loto`)로 하며, 결과는 화면에만 출력한다. 옵션은 `--help`로 확인한다.

[수집 절차](COLLECTION_PROTOCOL.md) · [데이터 스키마](DATA_SCHEMA.md) · [인수인계](HANDOFF.md) · [SDK 공식 형식](https://developer.oymotion.com/SDK/gForceSDK/)
