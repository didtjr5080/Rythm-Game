# PINCH 자료 감사

## 공식 기록과 원본

- EXTRACTED · Elisa Donati, *EMG from forearm datasets for hand gestures recognition*, 2019, v1, DOI 10.5281/zenodo.3194792. 2026-12-14에 공식 `Pinch.zip`을 새로 다운로드했다. 첨부본과 다운로드본은 모두 7,803,683 bytes, MD5 `57b8002da1bfffabc60cfda47f67fe29`, SHA-256 `e586490e5e1b4e6b49e4699431d989311384ebd9fd3e09a8094380741729c9a1`이며 ZIP CRC를 통과했다. [Zenodo Description, Files, Rights](https://zenodo.org/records/3194792)
- EXTRACTED · 공식 설명은 “4 pinches between thumb and index/middle/ring/pinky finger”라고 기술한다. 압축에는 파일 132개와 폴더 엔트리 1개가 있으며 README, 라벨 표, IMU, timestamp는 들어 있지 않다. 공식 설명은 네 동작의 목록을 제공한다. 번호와 손가락의 대응 문장은 찾지 못했다. Zenodo가 인용하는 BioCAS 논문은 Roshambo 자료의 참고 문헌으로 소개되어 있으며, 공개 본문의 실험도 open/closed hand를 설명한다. [Zenodo Description](https://zenodo.org/records/3194792#description) · [Donati et al., Abstract/Methods](https://www.researchgate.net/publication/329904242_Processing_EMG_signals_using_reservoir_computing_on_an_event-based_neuromorphic_system)
- EXTRACTED · 피험자 파일 ID 01–22, 세션 01–03. 66개 EMG/annotation 쌍 및 856,466개 행이 일치한다. 세션당 각 핀치 연속 라벨 run 5개와 `none` run 20개. N×8 signed int64 EMG의 실제 범위는 −128…127 a.u.이며 N개 annotation은 Unicode `<U6`이다. 누락 파일, 알 수 없는 라벨, 행 불일치, 비유한 EMG가 발견되지 않았다.
- EXTRACTED · 공식 설명의 Myo는 전완 중간에 배치한 등간격 센서 8개, 200 Hz이며 nominal gesture/rest 기간은 2초/1초다. 아래의 annotation 연속 구간은 실제 라벨 길이이며 설명의 동작·휴식 타이밍과 다르다. trial 분할은 관측된 라벨 경계를 사용했다. [Zenodo Description](https://zenodo.org/records/3194792#description)
- AMBIGUOUS · 번호별 핀치 손가락, 해부학적 채널 0 위치, 안쪽/바깥쪽 순서, 착용 팔, 기준 회전·자세, 마킹/동기화 방식, 장치 펌웨어와 수집 스트림 설정은 unknown이다. 원본 열 순서 0–7을 사용하고 단위 환산을 적용하지 않았다. 공개 PINCH에는 Hand Open 라벨이 없다. `none`은 공식 휴식 구간을 참조하는 비동작 주석이며 근육 이완의 독립 확인값은 없다.

| 원본 라벨 | EMG 행 | 연속 구간 수 | 길이 범위 (샘플, 200 Hz) | 모델 용도 |
|---|---:|---:|---:|---|
| Pinch1 | 106,918 | 330 | 244–374 | 익명 클래스 |
| Pinch2 | 107,399 | 330 | 253–386 | 익명 클래스 |
| Pinch3 | 106,968 | 330 | 241–375 | 익명 클래스 |
| Pinch4 | 106,941 | 330 | 242–377 | 익명 클래스 |
| none | 428,240 | 1,320 | 247–382 | 입력 거부 검증/평가 |

## 보조 자료와 배포

- EXTRACTED · EMG-EPN-612는 Myo, CC BY 4.0, open/relaxed 및 일반 pinch를 제공한다. UCI EMG Data for Gestures는 Myo, CC BY 4.0, 일부 피험자의 extended palm과 rest를 제공하고 손가락별 pinch가 없다. 전극 방향·스케일과 클래스 호환성을 확립할 수 없어 두 후보를 합치거나 다운로드하지 않았다. [EMG-EPN-612 Description/Rights](https://zenodo.org/records/4421500) · [UCI Additional Variable Information/License](https://archive.ics.uci.edu/dataset/481/emg%2Bdata%2Bfor%2Bgestures)
- EXTRACTED · Zenodo Rights는 CC BY 4.0이며 라이선스는 출처·변경 표시를 조건으로 공유 및 가공을 허용한다. 해당 조건을 적용해 집계 통계와 가공 Ridge 파라미터를 배포한다. attribution과 변경 사항은 [체크포인트 안내](../checkpoints/ATTRIBUTION.md)에 있다. 원본 신호 및 개인화 모델은 로컬 경로에 저장한다. [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
