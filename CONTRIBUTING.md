# 기여 안내 (CONTRIBUTING)

이 저장소는 인공신장실 배치설계 도구입니다. 산출물이 병원 도면이 되기 때문에,
일반적인 웹 프로젝트보다 **수치의 출처**에 훨씬 엄격합니다. 먼저 [`CLAUDE.md`](CLAUDE.md)를 읽어주세요.
그 파일이 이 프로젝트의 헌법이고, 아래 규칙은 전부 거기서 나옵니다.

---

## 가장 중요한 한 가지

> **수치를 지어내지 마세요.**

설계 수치(이격거리·면적·통로폭·장비 외형)는 오직 `data/rules/dialysis_rules_v1.json`에만 존재합니다.
코드에 치수를 하드코딩한 PR은 리뷰 없이 반려됩니다. 코드는 이렇게 값을 가져옵니다.

```python
from app.design.rules import rule, footprint, defaults

gap   = rule("STATION_SIDE_GAP")["value_mm"]
chair = footprint("dialysis_chair")
aisle = defaults()["main_aisle_w_mm"]
```

새 수치가 필요해지면 **코드가 아니라 규칙 JSON에 먼저 추가**하고, 반드시 다음을 함께 씁니다.

| 필드 | 뜻 |
|---|---|
| `source_id` | `sources`에 정의된 출처 키 |
| `confidence` | `confirmed` / `estimated` / `unverified` / `planning` |
| `grade` | `recommended`(국내 권고) 또는 `reference`(해외·타기관 참고) — **이 둘뿐입니다** |
| `note` | 무엇을 확인했고 무엇을 확인하지 못했는지 |

출처를 찾지 못했다면 `confidence: "unverified"`로 두고 `known_gaps`에 적으세요.
**그럴듯한 수치를 채워 넣는 것이 빈칸으로 두는 것보다 훨씬 나쁩니다.**

### 절대 하면 안 되는 표기

2026년 현재 국내에는 인공신장실 전용 **법정** 시설기준이 없습니다.
따라서 어떤 규칙도 "법적 필수", "법정 최소", "의무" 로 표시할 수 없습니다.
이 규칙은 `backend/tests/test_gate1_regressions.py::test_b5_no_rule_claims_legal_obligation`
에서 자동으로 검사합니다.

---

## 개발 환경

```bash
git clone <repo> && cd dialysis-cad
python -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements-dev.txt

cd backend && python -m pytest tests -q        # 322 passed
uvicorn app.main:app --reload --port 8000

cd ../frontend && npm install && npm run build  # 결과는 backend가 / 로 서빙
```

`http://localhost:8000` 에서 화면이, `http://localhost:8000/api/health` 에서 규칙집 상태가 뜹니다.

---

## 아키텍처 계약 (깨지 마세요)

```
[브라우저 React]  ──HTTP──▶  [FastAPI]
                                 │
        ┌────────────────────────┼────────────────────────┐
        ▼                        ▼                        ▼
   ingest/                   design/                   export/
   DXF·PDF·이미지 →         자동배치 + 규칙검증        DXF·PDF 생성
                    ↘  SpaceModel  ↙
```

- `backend/app/model/space.py`의 `SpaceModel`이 **유일한 진실의 원천**입니다.
  모든 입력이 여기로 수렴하고 모든 출력이 여기서 파생됩니다.
- **DB 없음.** 프로젝트는 `SpaceModel` JSON 파일 하나로 저장/불러오기 합니다.
- **LLM은 좌표를 만들지 않습니다.** `design/strategy.py`에서 배치 전략 파라미터
  (`arrangement`·`main_aisle_w_mm`·`machine_position`)와 근거문만 고르고,
  좌표는 `design/autolayout.py`의 결정론적 기하 알고리즘이 찍습니다.
  LLM 호출이 실패해도 프로그램은 규칙 JSON 기본값으로 완전히 동작해야 합니다.

---

## PR 체크리스트

- [ ] `cd backend && python -m pytest tests -q` 통과
- [ ] 새 수치를 썼다면 `dialysis_rules_v1.json`에 `source_id`·`confidence`와 함께 추가
- [ ] 코드에 치수 매직넘버 없음 (`rule()`/`footprint()`/`defaults()` 경유)
- [ ] 사용자 대면 문구가 전부 한국어
- [ ] 배치 엔진을 건드렸다면 `geometry_audit(model) == []` 을 확인하는 테스트 추가
- [ ] 반례 테스트를 함께 넣었는가 — "돌아간다"가 아니라 "깨져야 할 때 깨지는가"

### 배치 엔진에 손댈 때

`app.design.autolayout.geometry_audit(model)`이 엔진 불변식 검사기입니다.
아이템이 경계를 뚫거나 서로 겹치면 문자열 목록을 돌려줍니다. **모든 배치 테스트에서
이 값이 빈 리스트인지 확인하세요.** 게이트 1에서 발견된 BLOCKER 3건 중 2건이
이 확인을 생략한 테스트 때문에 통과해버린 것이었습니다.

---

## 커밋 규칙

`feat:` `fix:` `docs:` `test:` `refactor:` 접두어. 한 커밋 = 한 목적.
**작동하지 않는 코드는 커밋하지 않습니다.** 커밋 메시지는 영어, 코드·변수도 영어,
사용자 대면 문구만 한국어입니다.

---

## 지금 가장 도움이 되는 기여

`data/rules/dialysis_rules_v1.json`의 `known_gaps`를 보세요. 우선순위 순으로:

1. **국내 전동 투석침대 실측 외형 치수** — 국내 인공신장실의 실제 기본 유닛인데
   아직 `planning` 플레이스홀더입니다. 현재 규칙집에서 가장 위험한 값입니다.
2. **2021 보건복지부 권고안 [붙임1] 원문(HWP)** — 확보하면 수처리실·손위생 세면대
   정량 기준과 침상 간 0.8 m의 근거가 한 번에 해결됩니다.
3. **국내 인공신장실 실제 평면도 사례** — 현재 0건이라 `preferred_arrangement`에
   국내 실증 근거가 없습니다.
4. **미구현 검증기 2건** — `SIGHTLINE_OBSTRUCTION_HEIGHT`(아이템에 높이 정보가 없어
   보류), `MED_SAFETY_ZONE_GAP`(약품구역 `ZoneKind`가 없음).

수치 조사 결과는 코드가 아니라 규칙 JSON에 대한 PR로 보내주시고,
어디까지 확인했고 어디부터 추정인지 `note`에 남겨주세요.
