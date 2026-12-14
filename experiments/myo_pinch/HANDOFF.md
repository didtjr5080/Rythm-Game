# Myo PINCH Desktop → Laptop 인수인계

- 저장소 [didtjr5080/Rythm-Game](https://github.com/didtjr5080/Rythm-Game), 브랜치 `experiment/myo-ridge-rls`.
- Desktop 코드 기준 `e7f44f702c06402a835e0d28c44397aea5b39fde`. 공개 모델 학습 코드 기준 `13114a031aba5378de76b3aad291d9bf1b374ee4`. 이후 배포 커밋은 체크포인트, 보고서 및 이 문서를 포함한다.
- [Desktop 검증 결과](reports/DESKTOP_VALIDATION.md) · [데이터/라이선스 감사](reports/DATASET_AUDIT.md) · [학습 보고서](reports/TRAINING.json) · [실행/프로토콜 안내](README.md)

## 1. Laptop 환경 및 체크포인트

기존 복제본의 작업 파일을 보존하고 저장소 루트에서 실행한다. 처음 복제하는 경우 `git clone --branch experiment/myo-ridge-rls https://github.com/didtjr5080/Rythm-Game.git` 후 저장소로 이동한다.

```powershell
git status --short --branch
git fetch origin
git switch experiment/myo-ridge-rls
git pull --ff-only origin experiment/myo-ridge-rls
git rev-parse HEAD
python -m venv experiments/myo_pinch/local/venv
$py = 'experiments/myo_pinch/local/venv/Scripts/python.exe'
& $py -m pip install -r experiments/myo_pinch/requirements.txt
Get-FileHash experiments/myo_pinch/checkpoints/pinch.npz,experiments/myo_pinch/checkpoints/pinch.json
& $py -m experiments.myo_pinch.live_test
```

로컬 브랜치가 없고 자동 추적 생성이 되지 않으면 `git switch --track origin/experiment/myo-ridge-rls`를 실행한다.

| 파일 | SHA-256 |
|---|---|
| `checkpoints/pinch.npz` | `ccd80f040c72fc9a6cee197f0714b648c1e9dbd2d7eb670c299507c9d1ce5a40` |
| `checkpoints/pinch.json` | `b32513420f0ab726a95dda777fcb4bd8d2e695dba3c3f2c72481ada2247e6734` |

공개 모델은 재학습 없이 Replay에서 작동한다. 모델의 `semantic_labels_verified=false`이며 `Pinch1`–`Pinch4`의 손가락 대응과 공개 데이터 기준 착용 방향은 unknown이다. 의미 모델 가중치는 로컬의 확인 라벨로 처음부터 생성한다. 익명 모델의 가중치 또는 공개 성능 수치를 의미 모델에 사용하지 않는다. Myo Replay에 공개 원본을 사용하려면 README의 download와 `--replay-zip` 명령을 실행한다.

## 2. L1 실기기 수신

노트북에서 L0와 기존 게임 회귀 검사를 재실행했다. 연결된 암밴드는 OYMotion gForcePro+였고, 해당 USB 시리얼 포트에서 BGAPI 응답이 없었다. Thalmic Labs Myo와 BLED112를 준비한 후 L1을 재개한다. [Laptop 검증 기록](reports/LAPTOP_VALIDATION.md) · [하드웨어 연결 기록](reports/HARDWARE_CONNECTION_REPORT.md)

1. BLED112와 충전한 Myo를 사용자와 준비한다. 장치 관리자에서 Bluegiga COM 포트를 확인하고 해당 포트를 점유하는 앱을 닫는다. [실행/프로토콜 안내](README.md)
2. `& $py -m experiments.myo_pinch.live_test --hardware --port COM5`에서 COM5를 실제 포트로 바꾸고 **연결 / 재생 시작**을 누른다. 단일 동글은 `--port` 생략 가능하다. Desktop에서 이 연결은 모의 BGAPI 및 잘못된 COM 오류까지 검증했다.
3. 10초 이상 Raw EMG 8채널, EMG/IMU 수신률, 호스트 시각, 간격 이상 및 손실 하한을 관찰·기록한다. 200/50 Hz는 기준값이며 노트북 실측으로 확인한다. 휴식과 자발적 동작을 비교한다. 센서 타임스탬프와 정확한 손실률은 미제공이다. 실기기 연결 실패 시 오류 메시지, 동글 COM 상태와 펌웨어를 남긴다.

## 3. L2–L5 의미 모델과 개인화

1. 최초 기준 착용에서 전완 높이, 착용 팔, 센서 방향을 기록한다. 동일 기준 자세로 **참조 기준** 및 **손 펼치기**를 수집하고 실제 라벨을 확인한다. **기준 Ridge**로 5개 클래스 각각 여러 trial을 수집한다. **거부 검증**으로 휴식과 5개 클래스의 별도 trial을 수집한다. **로컬 Ridge 학습**으로 `local/hardware/semantic.npz`와 메타데이터를 생성한다.
2. 독립·보정 블록은 각각 사용자가 수행한 손 펼치기, 검지·중지·약지·소지 핀치, 독립 블록의 휴식으로 구성한다. 초기 가이드로 각 10회를 균형 배치한다. 지시 클래스와 실제 클래스가 다르면 실제 클래스를 명시해 확인한다. 판단이 어려우면 폐기한다. Raw trial은 즉시 로컬에 저장된다. 현재 GUI는 확인된 trial의 학습/평가 목록을 실행 중 메모리에 유지한다. 같은 실행에서 결과를 저장하고, 다시 실행할 때 **로컬 Ridge 불러오기**, **개인화 복원** 및 새 trial 수집을 사용한다.
3. 재착용 시 **재착용**을 누른다. 동일 자세, 동일 높이의 **참조 현재** 손 펼치기 동작을 수집한다. 먼저 정상 착용과 ±45°, 이후 ±90°와 ±15°/±30°에서 각도 부호와 채널 이동을 확인한다. 회전 부호 ±1을 실제 확인해 선택한다. 정렬 실패 시 각도·상관을 확인하고 다시 수집한다. 의도한 것과 다른 팔 자세나 팔 방향은 별도로 기록한다.
4. **RLS 보정**에 확인된 trial만 수집하고 **RLS 학습**을 누른다. 처음은 λ=1, ρ=1. 후보 비교는 별도 검증 블록 또는 독립 재실행을 사용한다. 재착용 후 고정 상태와 재개인화 후 상태를 비교할 때 결과 저장 디렉터리를 다르게 보관한다. **Base Ridge / Personalized Ridge** 및 **IMU 특징 정렬**을 바꾸면 동일 입력 윈도우에서 결과를 비교할 수 있다.
5. **독립 평가**에서 A/B/C/D가 가능한 조건을 평가하고 **결과 및 모델 저장**을 누른다. A=Base, B=Aligned, C=Personalized, D=Aligned+Personalized. `local/hardware/results.json`의 혼동 행렬, 거부율, 휴식 중 오수락, trial 정확도, 계산 지연을 기록한다. 출력은 JSON 집계다. 노트북 보고서와 CSV·혼동 행렬 이미지는 L6에서 실제 데이터를 바탕으로 생성한다.

## Laptop 완료 조건

L1–L6은 데스크톱 작업 범위 이후다. 실측 재착용 보정과 독립 평가 결과가 확보될 때까지 실제 장치 성능 판정을 보류한다. `local/`에 기록된 신호, 개인화 상태, 장치 식별자, SDK/드라이버와 가상환경은 Git에 stage하지 않는다. L6은 집계 보고서와 확인한 소프트웨어 수정만 실험 브랜치에 반영한다.
