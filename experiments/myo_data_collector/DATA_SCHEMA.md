# MyoSync 데이터 스키마

루트는 `dataset_manifest.json`, `label_map.json`, `protocol.json`을 가진다. 피험자·세션·각도·블록 디렉터리 아래에 착용 메타데이터와 trial 원본을 기록한다. 동일 조건을 다시 열어도 새 UUID 블록을 생성한다.

| 파일 | 내용 |
|---|---|
| `protocol.json` | 세션·각도·선택 클래스, 시간, 반복 및 시드와 예정 순서 |
| `metadata.json` | 목표/확인/추정 각도, 추정 유효성, 기준/현재 Quaternion, 좌표 가정, 착용 팔과 높이, 재착용 |
| `records/<trial>.json` | 원본 EMG/IMU, 호스트 시각, 상태, 품질, 라벨 검토 이력 |
| `emg_raw.csv` | Trial ID, 로컬 샘플/패킷 인덱스, 패킷 내부 인덱스, 호스트 시각, 구간, 원래 채널의 8개 ADC |
| `imu_raw.csv` | Trial ID, 로컬 인덱스, 호스트 시각, wxyz, 가속도, 자이로 및 알림 유형 |
| `events.csv`, `trials.csv` | 시간·프로토콜 이벤트, 수행 순서 복원용 슬롯/시도, 라벨과 품질 요약 |

gForcePro+ EMG는 unsigned 12비트 ADC로 요청한다. 수신률은 매니페스트의 `oymotion_profile`에 따른다(`emg500`, `emg500_quat`: 500Hz, `emg250_imu`: 250Hz). 이 필드가 없는 이전 데이터셋은 500Hz다. 가속도·자이로는 SDK의 little-endian signed int32를 65536으로 나눈다. Quaternion은 little-endian float32 wxyz다. 각 IMU 알림은 별도 행으로 저장하고 다른 센서 성분을 공란으로 둔다. 물리 단위 및 전완 좌표의 부호는 gForcePro+ 실측 검증 전까지 미확정으로 표시한다.

같은 실행의 모든 데이터는 `clock_run_id`와 호스트 `perf_counter_ns` 기준이다. SDK 알림 단위로 동일 호스트 시각이 반복될 수 있다. 생성한 인덱스와 시각은 기기에서 송신한 시퀀스나 센서 시각을 뜻하지 않는다. 데이터에는 채널 정렬·보간·정규화를 적용하지 않는다. 차트에서만 채널별 중앙값 제거와 표시 스케일링을 적용한다.

trial 원본은 동기화한 임시 파일을 같은 볼륨의 최종 경로에 원자적으로 게시한다. CSV는 재생성 가능한 투영이다. 원본 저장 실패와 CSV 갱신 실패를 구분하며, 기존 데이터셋을 다시 열면 CSV를 원본에서 재생성한다.
