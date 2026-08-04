# BACKLOG — 오늘 하지 않기로 한 것

작업 중 하고 싶어진 것은 여기에 적고 넘어간다.

## 확정 폐기 (1일 범위 밖)
- DWG 직접 파싱 / ODA File Converter 번들
- Revit·IFC·BIM 연동
- PDF 벡터 자동 경계 추출
- 사진 자동 스케일 추정, OCR 치수 인식
- 3D 뷰, 렌더링
- 배관·전기·HVAC 설계
- 다층(multi-floor), 다중 프로젝트 관리
- 사용자 계정, 권한, 협업, 버전관리

## 다음 라운드 후보
- L자·U자 등 비직사각형 경계 완전 지원 (shapely offset polygon)
- 격리실·수처리실 자동 위치 최적화
- 배관 경로 길이 최소화를 배치 목적함수에 추가
- 실제 병원 도면 학습을 통한 배치 패턴 추천
- 장비 제조사별 실측 치수 DB
- 비용 추정 (면적당 공사비)

## 작업 중 추가된 것 (2026-08-04)

### 미확인 수치 — 최우선
- **국내 전동 투석침대 실측 외형 치수** — 국내 인공신장실의 실제 기본 유닛인데 `planning` 플레이스홀더.
  규칙집에서 가장 위험한 값이다.
- 2021 권고안 [붙임1] HWP 원문 확보 — 수처리실·세면대 정량 기준과 침상 간 0.8 m의 근거
- 국내 인공신장실 평면도 사례 5건 — `preferred_arrangement`에 국내 실증 근거가 없다
- law.go.kr 원문 대조로 편의증진법 [별표1] 조·호 번호 확정
- Nikkiso DBB-27 / DBB-100NX 외형 치수
- 세면대·간호카운터·휠체어 파킹 외형 치수 (`planning`)

### 미구현 검증기 2건
- `SIGHTLINE_OBSTRUCTION_HEIGHT` — `PlacedItem`에 높이(h_mm)가 없어 판정 불가.
  가구·파티션에만 적용해야 하므로 아이템 종류별 높이 정보가 먼저 필요하다.
- `MED_SAFETY_ZONE_GAP` — `ZoneKind`에 약품조제구역이 없다.

### 엔진
- 헤드월 쪽 `perimeter_offset`을 0으로 두는 옵션 — 지금은 네 방향 모두 914 mm를 띄워
  수용 대수를 실제보다 보수적으로 잡는다. `STATION_WALL_GAP`은 원래 '측면-벽' 규칙이다.
- 200대 규모에서 `GEOM_NO_OVERLAP`이 O(n²)라 20초 넘게 걸린다 (40대는 1.7초로 실용상 문제 없음)
- 곡선 경계 미지원

### 운영
- `out/staged/` 업로드 임시파일 자동 정리 (TTL) — 지금은 계속 쌓인다
- `backend/requirements.txt`에서 개발 의존성(pytest·httpx) 분리
- `app/core/config.py`가 import 시점에 `OUT_DIR.mkdir()`을 해서 읽기전용 설치 위치에서 import가 실패한다
- CI에 `npm audit` 게이트 추가
