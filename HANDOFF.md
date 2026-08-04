# HANDOFF — Claude Code 지시문 모음

프로젝트 폴더에서 `claude` 실행 후, 아래 블록을 **순서대로 그대로 복사·붙여넣기** 한다.
각 블록은 하나의 스프린트다. **이전 블록이 끝나고 검증되기 전에 다음으로 넘어가지 마라.**

---

## S0 — 셋업 (직접 실행, 5분)

```bash
cd dialysis-cad
python -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt
cd backend && python -m pytest tests -q && cd ..
cd backend && uvicorn app.main:app --reload --port 8000
# 다른 터미널: curl -s localhost:8000/api/health
```

`7 passed`와 `{"ok":true,...}`가 나와야 다음으로 간다.

---

## S1 — 입력 파이프라인 (builder)

```
CLAUDE.md와 backend/app/model/space.py를 먼저 읽어. SpaceModel이 유일한 데이터 계약이다.

builder 서브에이전트로 입력 파이프라인을 구현해줘.

1. backend/app/ingest/dxf_reader.py
   - ezdxf로 DXF를 읽어 SpaceModel을 만든다.
   - 경계 추출: LWPOLYLINE/POLYLINE 중 (a) 닫혀 있고 (b) 면적이 가장 큰 것을 외곽으로 잡는다.
     그 안에 완전히 포함된 닫힌 폴리곤은 holes(기둥)로 넣는다.
   - 레이어 이름에 WALL/벽/A-WALL이 있으면 우선한다. 없으면 위 면적 규칙으로 폴백.
   - $INSUNITS를 읽어 단위를 mm로 정규화한다. 단위 불명이면 추측하지 말고
     {"needs_input": "unit", "message_ko": "..."} 를 반환한다.
   - 좌표는 정수 mm로 반올림한다.

2. backend/app/ingest/image_reader.py
   - 자동 스케일 추정은 금지다. 사용자가 이미지 위에서 4점을 찍고
     그중 한 변의 실제 길이(mm)를 입력하는 방식만 지원한다.
   - 입력: 이미지 파일 + 4점 픽셀좌표 + (기준변 인덱스, 실치수 mm)
   - 출력: 원근 보정된 사각형 경계를 가진 SpaceModel + scale_note에 산출 근거 기록

3. backend/app/ingest/pdf_reader.py
   - pypdfium2로 1페이지를 PNG 래스터화만 한다(벡터 파싱은 오늘 범위 밖).
   - 이후는 image_reader와 동일 경로를 탄다.

4. routes_ingest.py를 위 3개에 연결하고, DWG는 안내 메시지(현재 코드 유지).

5. samples/ 에 테스트용 DXF를 ezdxf로 생성하는 스크립트(samples/make_samples.py)를 만들고 실행해둬.

6. backend/tests/test_ingest.py에 각 경로별 테스트를 추가하고 pytest를 실제로 돌려서 출력을 보여줘.

치수 매직넘버 금지. 필요한 수치는 app.design.rules의 rule()/footprint()/defaults()로 가져와.
```

---

## S1' — 레퍼런스 보강 (reference-scout, S1과 병렬)

```
reference-scout 서브에이전트를 실행해줘. data/rules/dialysis_rules_v1.json의 known_gaps를 메우는 것이 목표다.

우선순위:
1. 투석 리클라이너·투석베드·인공신장기 제조사별 실측 외형 치수
   (Fresenius 4008S/5008/6008, Nikkiso DBB-27/DBB-EXA, JMS, 국내 인성메디칼 등)
   → equipment_footprints의 confidence를 planning에서 confirmed로 올리는 것이 목표
2. 2021 보건복지부 인공신장실 설치·운영 세부기준 권고안 원문 [별첨1]
   → 수처리실·손위생 정량 수치
3. 국내 장애인등편의법 의료시설 복도 유효폭 원문 조항 (law.go.kr)
4. 국내 인공신장실 실제 평면도 사례 5건 이상 → 배치 패턴 유형화
   (single_row / double_row_facing / perimeter_then_island / pod_cluster 중 어느 것이 실제로 쓰이는지)

못 찾으면 confidence를 unverified로 두고 절대 지어내지 마.
찾은 것은 dialysis_rules_v1.json 스키마에 맞춰 반환하고, 내가 확인한 뒤 반영한다.
```

---

## S2 — 배치 엔진 + 검증기 (builder)

```
builder 서브에이전트로 backend/app/design/를 강화해줘.

A. autolayout.py
   현재 16000×11000 공간에 24대를 요청하면 14대만 배치된다. 이걸 고친다.
   1. 모듈 폭 계산 재검토 — 인공신장기를 체어 옆이 아니라 헤드월 쪽에 두면 폭이 줄어든다
   2. double_row_facing(마주보기 이중열) 전략 추가 — 통로 1개를 두 열이 공유
   3. holes(기둥) 충돌 회피
   4. 개구부(문) 스윙 영역 회피
   5. 목표 대수를 못 채우면 예외를 던지지 말고
      brief.notes에 "이 공간의 최대 수용 대수: N대" 를 한국어로 기록
   6. refine 루프: 배치 → validate() → 위반이 있으면 파라미터 조정 후 최대 2회 재시도

B. rules.py — 미구현 검증기를 채운다. 현재 4/17.
   최소 다음 8개를 추가해서 12개 이상으로:
   STATION_WALL_GAP, STATION_FOOT_CLEARANCE, AISLE_WIDTH_GENERAL,
   AISLE_WIDTH_STRETCHER, ISOLATION_ROOM_AREA, WATER_TREATMENT_AREA,
   NURSE_STATION_COVERAGE, WHEELCHAIR_PARKING_RATIO
   - 통로 폭 검사는 배치된 아이템들의 AABB로 빈 공간 폭을 계산해서 판정
   - 각 Violation에 location을 채워라. 프런트에서 그 지점을 하이라이트한다.

C. strategy.py
   Claude API로 arrangement 후보 중 최적안을 고르고 근거문(한국어)을 생성.
   API 호출 실패 시 반드시 defaults()로 폴백. 좌표는 절대 LLM이 만들지 않는다.

D. 테스트: 오목 경계, 기둥 있는 경우, 초소형 공간, 스테이션 0/1/200대 반례를 넣어라.

끝나면 python -c "from app.design.rules import coverage; print(coverage())" 출력을 보여줘.
```

---

## 게이트 1 (13:30) — validator

```
validator 서브에이전트로 지금까지 작업을 적대적으로 검증해줘.
.claude/agents/validator.md의 5단계를 전부 실행하고, 특히:
- 치수 매직넘버 grep 감사
- 배치 결과가 벽을 뚫거나 아이템이 겹치는 반례 찾기
- dialysis_rules_v1.json의 출처 URL 표본 검증
- grade가 recommended인데 법정기준처럼 보이는 문구가 있는지

BLOCKER가 있으면 목록만 주고 멈춰. 고치지 마.
```

---

## S3 — 프런트엔드 (builder)

```
frontend-design 스킬을 먼저 읽고, builder 서브에이전트로 프런트엔드를 만들어줘.

Vite + React + TypeScript, 단일 화면. 상태관리 라이브러리 쓰지 마.

레이아웃: 좌측 사이드바(280px) | 중앙 캔버스 | 우측 위반패널(320px)

좌측 — 프로젝트 브리프 폼
  공간 입력방식(직접치수 / DXF업로드 / 이미지·PDF)
  목표 스테이션 수, 체어/베드, 격리실 수, 수처리실 포함 여부
  [자동배치] 버튼

중앙 — Canvas 2D
  경계·기둥·아이템 렌더, 휠 줌 / 드래그 팬
  아이템 클릭 선택 → 드래그 이동, R키 회전, L키 잠금, Del 삭제
  이동을 놓는 순간 /api/design/validate 호출해서 위반 즉시 갱신
  치수선은 경계 외곽에만 간단히

우측 — 위반 패널
  severity별 그룹(warn 먼저), 각 항목에 규칙명·실제값·요구값·출처 배지
  항목 클릭 → 캔버스에서 해당 위치로 이동 + 하이라이트
  각 항목에 grade 배지를 반드시 표시:
    recommended = "국내 권고" (주황), reference = "해외 참고" (회색)
  패널 상단에 고정 문구: "설계 검토용 참고자료입니다. 국내 인공신장실 전용 법정 시설기준은 없습니다."

하단 — [DXF 저장] [PDF 저장] [프로젝트 저장(JSON)] [불러오기]

모든 문구 한국어. 색은 3색 이내 + 회색조. 아이콘 라이브러리 쓰지 말고 텍스트 버튼.
과한 애니메이션 금지 — 의료 실무자가 쓰는 도구다.

완료 후 npm run build 결과를 backend가 정적 서빙하도록 main.py에 연결하고,
실제로 브라우저 전체 흐름(치수입력→자동배치→드래그→위반갱신)이 도는지 확인해줘.
```

---

## S4 — 출력 (builder)

```
builder 서브에이전트로 출력을 완성해줘.

1. backend/app/export/pdf_writer.py — reportlab
   A3 가로. 구성:
   - 상단: 프로젝트명, 축척, 작성일, 입력출처(source_kind/source_name/scale_note)
   - 본문: 배치 평면도 (경계·기둥·스테이션 번호·세면대·간호스테이션)
   - 주요 치수선: 전체 폭·깊이, 주통로 폭, 스테이션 간 이격 대표값
   - 범례: 아이템 종류별 기호
   - 하단 표: 적용 규칙 목록 — 규칙명 / 요구값 / 실제값 / 판정 / 근거(source_id) / 확실도
   - 최하단 고정 문구: "본 도면은 설계 검토용 참고자료이며 인허가 근거로 사용할 수 없습니다.
     2026년 현재 국내에는 인공신장실 전용 법정 시설기준이 없습니다."
   한글 폰트는 나눔고딕을 번들하거나 시스템 폰트를 찾아 등록해. 깨지면 실패다.

2. dxf_writer.py 보강 — 치수선(DIMENSION) 추가, 레이어명 한글 병기, 범례 블록

3. 근거 리포트: /api/export/report 로 마크다운 반환
   각 배치 결정이 어떤 규칙·출처에 근거했는지 표로

routes_export.py 연결하고 실제 파일을 생성해서 열리는지 확인해줘.
```

---

## S5 — 최종 검증 (validator → 나)

```
validator 서브에이전트로 최종 검증해줘. 5단계 전부 + 추가로:
- 실제 병원 규모 3케이스로 완주: 소형(8대/80㎡), 중형(24대/220㎡), 대형(40대/400㎡)
- 생성된 DXF를 ezdxf로 다시 읽어 아이템 수가 일치하는지
- PDF의 한글이 깨지지 않는지 (텍스트 추출로 확인)
- 처음 여는 직원이 3분 안에 결과를 볼 수 있는지 흐름 점검

BLOCKER/MAJOR를 심각도순으로 보고해. 고치지 마.
```

수정은 내가 우선순위를 정해 builder에게 개별 지시한다.

---

## 배포

```bash
cd frontend && npm run build && cd ..
cd backend && uvicorn app.main:app --host 0.0.0.0 --port 8000
```

사내 서버에서 실행하고 직원에게 `http://<서버IP>:8000` 을 공유한다.

---

## 지시할 때 지킬 것

1. **한 번에 한 스프린트.** 두 개를 같이 시키면 둘 다 어설프게 끝난다.
2. **builder 결과는 반드시 실행 출력을 요구한다.** "동작할 것입니다"는 반려.
3. **validator가 코드를 고치게 두지 마라.** 발견과 수정을 분리해야 판단이 남는다.
4. **규칙 수치가 필요해지면 코드에 박지 말고 reference-scout로 보낸다.**
5. **게이트에서 자르는 결정은 미루지 마라.** 오늘 안에 끝내는 것이 기능 개수보다 중요하다.
