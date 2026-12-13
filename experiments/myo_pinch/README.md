# Myo PINCH 독립 실험

Myo 8채널 sEMG 입력을 공통 특징과 Ridge 점수로 검증하는 별도 PyQt6 프로그램이다. 공개 모델은 익명 `Pinch1`–`Pinch4` Replay에 사용한다. Hardware 추론은 사용자 확인 trial로 만든 로컬 5클래스 모델이 필요하다. 자세 보정의 IMU는 분류 특징에 들어가지 않는다. 실제 장치 인수인계는 [HANDOFF](HANDOFF.md)를 따른다.

```mermaid
flowchart LR
    A["8채널 EMG"] --> B["MAV · RMS · WL · ZC"]
    Q["기준 자세 + 현재 자세 + 참조 EMG"] --> C["특징 채널 정렬"]
    B --> C
    B --> D["학습 통계로 특징 정규화"]
    C --> D
    D --> E["Base / Personalized Ridge"]
    F["확인된 별도 RLS trial"] --> G["RLS 업데이트"]
    G --> E
    E --> H["입력 거부와 점수 표시"]
```

## Windows 실행

저장소 루트에서 실행한다. Python 3.12 Desktop 검증 환경은 시스템 패키지를 상속하지 않는 가상환경이다.

```powershell
python -m venv experiments/myo_pinch/local/venv
$py = 'experiments/myo_pinch/local/venv/Scripts/python.exe'
& $py -m pip install -r experiments/myo_pinch/requirements.txt
& $py -m experiments.myo_pinch.live_test
$env:QT_QPA_PLATFORM = 'offscreen'
& $py -m pytest -q experiments/myo_pinch/tests
Remove-Item Env:QT_QPA_PLATFORM
```

GUI에서 **연결 / 재생 시작**을 누른다. 기본은 합성 Replay다. 실제 공개 파형을 재생하거나 학습을 재현할 때 아래 명령을 쓴다.

```powershell
$zip = 'experiments/myo_pinch/local/Pinch.zip'
& $py -m experiments.myo_pinch.download $zip
& $py -m experiments.myo_pinch.train --zip $zip --output experiments/myo_pinch/local/pinch --report experiments/myo_pinch/local/training.json
& $py -m experiments.myo_pinch.evaluate --zip $zip --model experiments/myo_pinch/checkpoints/pinch
& $py -m experiments.myo_pinch.live_test --replay-zip $zip
```

## 공통 신호 처리

200 Hz 기준 40샘플/200 ms 윈도우, 10샘플/50 ms stride. 구간 경계 앞뒤 150 ms를 버리고 한 주석 run 안에서만 윈도우를 만든다. 특징 순서는 MAV, RMS, WL, ZC 각각 원본 0–7 채널 순서다. ZC는 연속 샘플이 엄밀한 반대 부호이며 차이가 2 a.u. 이상인 경우를 센다. 이산 샘플 훈련 휴식에서 0/1/2 임계값의 ZC 집계는 동일했고 4는 더 낮았다. 2는 관측 스케일에 맞춘 초기값이며 모든 착용에서 최적임을 검증하지 않았다. 추가 필터와 원파형 보간은 적용하지 않는다. 타임스탬프가 있는 오프라인 배열은 역행·중복·간격 단절에서 분리한다. 실시간은 BLE 묶음 도착시각과 손실 징후로 버퍼를 비운다.

정규화는 활성 train 특징에서만 계산한다. 분산 0인 특징의 분모는 1이다. 편향은 마지막 열이며 Ridge 페널티에서 제외한다. 점수의 1위와 2위 격차 및 MAV 활동량으로 거부한다. Ridge 점수는 확률이 아니다. RLS는 원본 W0/P0 복사, 확인 라벨, 유효 trial을 사용하며 기본 λ=1, ρ=1이다. λ는 실제 검증 세트로 선택할 때만 바꾼다. ρ를 낮추면 prior 정밀도가 줄어드는 별도 가중 목적함수다. GUI는 겹치지 않는 200 ms 간격으로 RLS에 입력한다.

## 연결 및 보정

BLED112 USB CDC 드라이버가 설치되면 Windows 장치 관리자 **포트(COM 및 LPT)**에 Bluegiga가 나타난다. Myo Connect 등 포트를 점유하는 프로그램을 종료한다. 동글 탐색 후 Myo BLE Raw EMG `0x03` + IMU data `0x01`을 설정하고 4개 EMG 특성과 IMU 특성을 함께 구독한다. BLED112 BGAPI 1.x와 Myo 펌웨어 1.x의 참조 GATT 핸들이 전제다. 재연결은 오류 후 **연결 / 재생 시작**으로 수행한다. 패킷 순번이 없어 연결 중 채널 특성 순환에서 검출한 누락은 추정 하한이며, 동일 호스트 timestamp의 두 EMG 샘플을 한 패킷에서 받는다. 실제 센서 시간, 패킷 손실률, 회전 부호는 L1/L3에서 확인한다. [Silicon Labs Windows 드라이버](https://community.silabs.com/s/article/bled112-digitally-signed-windows-drivers-updated-in-the-tech-forum?language=en_US) · [Myo 공식 BLE 규격](https://github.com/ThalmicLabs/myo-bluetooth/blob/master/myohw.h) · [BGAPI 프레임](https://github.com/jrowberg/bglib/blob/master/Python/bglib.py) · [Myo GATT 핸들 참고 구현](https://github.com/PerlinWarp/NeuroLeap/blob/main/myo_raw.py)

장축 후보는 센서 로컬 +X이며 `wxyz` 쿼터니언을 사용한다. 기준/현재 같은 팔, 착용 높이와 기준 자세를 기록하고 손 펼침으로 참조 MAV를 확보한다. 기본 채널 회전 부호는 +1 후보이며 ±45° 착용 시험으로 검증한다. swing >15° 또는 참조 정렬 상관 <0.70이면 보정을 보류한다. 추정각/채널 인덱스/계수/상관은 결과 JSON에 저장된다. 45° 단위는 순환 이동, 중간 각도는 특징별 인접 채널 보간이다. 자유 팔 자세에서 회전 원인이 모호하며 길이 방향 이동, 접촉 압력, 해부학적 차이를 IMU만으로 보정할 수 없다.

수집은 준비 1초, 동작 2초, 휴식 3초다. 지시와 확인 라벨을 별도로 저장한다. 동작마다 실제 라벨을 선택해 확인하고 불명확하거나 불량한 구간은 폐기한다. 기준 모델, 거부 검증, RLS 보정, 독립 평가는 서로 다른 trial 용도를 사용한다. 결과와 공식 원자료를 제외한 실험 신호 및 로컬 모델은 `local/` 아래 Git 제외 경로에 저장한다.
