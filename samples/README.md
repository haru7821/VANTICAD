# samples

`python samples/make_samples.py` 로 테스트용 DXF·PNG·PDF를 생성한다.
여기 있는 파일은 전부 생성물이며, 숫자는 **입력 도면의 기하(테스트 픽스처)** 다.
설계 기준 수치가 아니다 — 설계 수치는 `data/rules/dialysis_rules_v1.json`에만 있다.

| 파일 | 용도 |
|---|---|
| `rect_12x9.dxf` | 단순 직사각형 (12,000 × 9,000 mm) |
| `with_columns.dxf` | 기둥(hole) 4개 포함 |
| `lshape.dxf` | L자 경계 (배치엔진 한계 테스트용) |
| `no_units.dxf` | `$INSUNITS = 0` — 단위 되묻기(needs_input) 경로 |
| `rect_inches.dxf` | `$INSUNITS = 1` — 인치 → mm 환산 확인 |
| `wall_layer_priority.dxf` | 도면틀이 더 커도 WALL 레이어가 우선하는지 확인 |
| `open_polyline.dxf` | 닫힌 폴리라인 없음 — 실패 경로 |
| `floorplan.png` | 4점 캘리브레이션 테스트용 합성 평면 이미지(원근 왜곡 포함) |
| `floorplan_calibration.json` | 위 이미지의 기준점 4개 + 기준변 실측 길이 |
| `plan_a3.pdf` | PDF 1페이지 래스터화 → 4점 보정 경로 |

`backend/tests/test_ingest.py`는 커밋된 파일에 의존하지 않고
`make_samples.py`의 빌더 함수를 tmp 디렉터리에 직접 호출한다.
