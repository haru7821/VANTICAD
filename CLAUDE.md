# CLAUDE.md — 프로젝트 헌법

이 파일은 Claude Code가 매 세션 시작 시 읽는 최상위 컨텍스트다. **작업 전 반드시 이 파일을 따른다.**

---

## 1. 제품 한 줄 정의

**혈액투석실(인공신장실) 전용 AI 배치설계 웹앱.**
공간(도면/PDF/사진/치수)을 넣으면 → AI가 투석 스테이션 배치를 자동 생성하고 → 설계 기준으로 검증한 뒤 → DXF·PDF 도면으로 내보낸다.

## 2. 절대 원칙 (위반 금지)

1. **간단함이 최우선.** 기능 추가보다 "직원이 5분 안에 쓸 수 있는가"가 우선이다. 설정 화면, 로그인, 권한관리, 멀티테넌시 전부 만들지 않는다.
2. **수치를 지어내지 않는다.** 모든 설계 규칙은 `data/rules/dialysis_rules_v1.json`에만 존재하며, 각 규칙에는 `source`와 `confidence`가 반드시 있다. 코드에 매직넘버로 치수를 하드코딩하면 그 PR은 리젝이다.
3. **한국 현실 반영.** 국내에는 인공신장실 전용 **법정** 시설기준이 없다(2026년 기준 미법제화). 따라서 프로그램은 어떤 규칙도 "법적 필수"라고 표시하지 않는다. 등급은 `recommended`(국내 권고안) / `reference`(해외·타기관 참고) 두 가지뿐이다.
4. **법적 검토는 범위 밖.** 인허가·심의 대응 기능은 만들지 않는다. 산출물에는 "설계 검토용 참고자료" 문구만 넣는다.
5. **한글 UI.** 모든 사용자 대면 문구는 한국어. 코드·변수·커밋은 영어.
6. **단위는 mm 정수.** 내부 좌표계는 전부 밀리미터 정수. 표시할 때만 m/㎡로 변환한다.

## 3. 아키텍처 (변경 시 CTO 승인 필요)

```
[브라우저 React]  ──HTTP──▶  [FastAPI]
                                 │
        ┌────────────────────────┼────────────────────────┐
        ▼                        ▼                        ▼
   ingest/                   design/                   export/
   DXF·PDF·이미지 →         자동배치 + 규칙검증        DXF·PDF 생성
   공통 SpaceModel
```

- **단일 데이터 모델**: `backend/app/model/space.py`의 `SpaceModel`이 유일한 진실의 원천. 모든 입력은 여기로 수렴하고, 모든 출력은 여기서 파생된다. 이 계약을 깨지 마라.
- **상태 저장 없음**: DB 없음. 프로젝트는 JSON 파일 하나(`SpaceModel` 직렬화)로 저장/불러오기 한다.
- **AI의 역할**: 배치 알고리즘 자체는 결정론적(deterministic) 기하 알고리즘이다. LLM은 (a) 레퍼런스 해석, (b) 배치 전략 파라미터 선택, (c) 결과 설명문 생성에만 쓴다. LLM이 좌표를 직접 뱉게 하지 마라 — 반드시 깨진다.

## 4. 기술 스택 (확정)

| 레이어 | 선택 | 이유 |
|---|---|---|
| 백엔드 | Python 3.11 + FastAPI | ezdxf·pdfplumber·OpenCV 생태계 |
| DXF | `ezdxf` | 읽기·쓰기 모두 지원되는 사실상 유일한 선택 |
| DWG | **변환기로 DXF 변환 후 처리** — LibreDWG(`dwg2dxf`) 또는 ODA File Converter. 둘 다 없으면 안내 메시지 | 고객이 주는 파일은 대부분 DWG다. 변환기가 있으면 그대로 읽고, 없으면 DXF 저장을 안내한다. DWG 바이너리를 직접 파싱하지는 않는다 |
| PDF | `pdfplumber` (벡터) + `pypdfium2` (래스터화) | 벡터 PDF는 선분 추출, 스캔본은 이미지 경로로 |
| 이미지 | `OpenCV` 윤곽선 추출 + 사용자 스케일 지정 | 자동 스케일 추정은 하지 않는다 (오차 폭탄) |
| 프런트 | React + Vite + TypeScript, Canvas 2D | 무설치, 즉시 배포 |
| 배포 | `uvicorn` 단일 프로세스 + 정적 파일 서빙 | 사내 서버 1대에 올리면 끝 |

**금지 목록**: Docker Compose 다중 서비스, Postgres, Redis, 인증 프레임워크, 상태관리 라이브러리(Redux 등), Three.js/3D.

## 5. 디렉토리 계약

```
backend/app/
  main.py            FastAPI 진입점 + 정적 서빙
  core/config.py     설정 (경로, 단위, 기본 파라미터)
  model/space.py     ★ SpaceModel — 모든 것의 중심
  ingest/            dxf_reader.py · pdf_reader.py · image_reader.py · dwg.py
  design/            rules.py(규칙 로더·검증) · autolayout.py(배치엔진) · strategy.py(LLM 파라미터 선택)
  export/            dxf_writer.py · pdf_writer.py
  api/               routes_ingest.py · routes_design.py · routes_export.py
data/rules/          ★ dialysis_rules_v1.json — 유일한 수치 저장소
docs/                요구사항·아키텍처·도메인지식·출처
frontend/src/        App.tsx + components/(Canvas, RulePanel, Toolbar)
```

## 6. 정의된 완료 조건 (DoD)

기능이 "완료"되려면 4개를 전부 만족해야 한다.

1. `pytest backend/tests` 통과
2. `samples/` 안의 샘플 입력으로 실제 실행되어 결과물 파일이 생성됨
3. 새 규칙을 썼다면 `dialysis_rules_v1.json`에 `source` URL 포함
4. 사용자 대면 문구가 한국어

## 7. 커밋 규칙

`feat:` `fix:` `docs:` `test:` `refactor:` 접두어. 한 커밋 = 한 목적. 작동하지 않는 코드는 커밋하지 않는다.

## 8. 범위 밖 — 손대지 마라

- **DWG 바이너리 직접 파싱** (변환기를 통한 DXF 변환은 2026-08-05부터 범위 안이다 — §4 참조)
- Revit·IFC / BIM 연동
- 3D 뷰, 렌더링
- 배관·전기·HVAC 설계
- 다중 층(multi-floor), 다중 프로젝트 관리
- 사용자 계정, 협업, 버전관리
- 자동 스케일 추정, OCR 기반 치수 자동인식

이 중 하나라도 하고 싶어지면 `docs/BACKLOG.md`에 적고 넘어간다.

### 개정 이력

| 날짜 | 조항 | 무엇을 왜 |
|---|---|---|
| 2026-08-05 | §4 · §8 | DWG를 **변환기 경유로 지원**하도록 개정. 국내 실무에서 병원이 주는 파일이 대부분 DWG여서, "DXF로 저장해 오세요"가 도구를 쓰지 못하게 만드는 벽이 되고 있었다. 변환기(LibreDWG `dwg2dxf` 또는 ODA File Converter)가 있으면 자동 변환해 읽고, 없으면 종전대로 안내한다. **DWG 바이너리를 직접 파싱하지 않는다는 원칙은 유지한다** — 변환은 검증된 외부 도구에 맡긴다. |
