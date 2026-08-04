# 투석실 배치설계 (Dialysis Room Layout Designer)

혈액투석실·인공신장실 전용 AI 배치설계 웹앱.
공간을 넣으면 AI가 투석 스테이션 배치를 생성하고, 설계 기준으로 검증한 뒤, DXF·PDF 도면으로 내보낸다.

> ⚠️ **본 프로그램의 산출물은 설계 검토용 참고자료다.** 2026년 현재 한국에는 인공신장실 전용
> 법정 시설기준이 존재하지 않는다(2021년 보건복지부 권고안이 미법제화 상태). 따라서 이 도구는
> 어떤 규칙도 "법적 필수"로 표시하지 않으며, 인허가 근거로 사용할 수 없다.

## 빠른 시작

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt
cd backend && python -m pytest tests -q
uvicorn app.main:app --reload --port 8000
```

`http://localhost:8000/api/health` 로 상태 확인.

## 이 저장소를 읽는 순서

| 파일 | 무엇 |
|---|---|
| `CLAUDE.md` | **프로젝트 헌법.** 아키텍처 계약, 절대 원칙, 금지 목록 |
| `ROADMAP.md` | 1일 완성 계획, 게이트, 잘라낸 범위 |
| `HANDOFF.md` | **Claude Code에 그대로 붙여넣을 지시문 모음** |
| `data/rules/dialysis_rules_v1.json` | **유일한 수치 저장소.** 모든 설계 규칙 + 출처 + 확실도 |
| `backend/app/model/space.py` | `SpaceModel` — 모든 데이터의 계약 |
| `.claude/agents/` | 3인 에이전트 정의 (서치·구현·검증) |

## 3인 에이전트 체계

| 에이전트 | 역할 | 코드 수정 |
|---|---|---|
| `reference-scout` | 설계기준·도면 레퍼런스 수집 → 정량 수치화 | ✗ (규칙 JSON만) |
| `builder` | 백엔드·프런트 구현 | ✓ |
| `validator` | 적대적 검증, 결함 발견 | ✗ (보고만) |

발견과 수정을 분리한 것이 핵심이다. validator가 스스로 고치면 판단이 사라진다.

## 현재 상태

```
✓ SpaceModel 데이터 계약
✓ 규칙 엔진 (17개 규칙 정의, 4개 검증기 구현)
✓ 자동배치 엔진 골격 (직사각형 + perimeter 전략)
✓ DXF 내보내기
✓ FastAPI 라우팅 골격
✓ 스모크 테스트 7건 통과

☐ DXF/PDF/이미지 입력 파서
☐ 검증기 13개
☐ 프런트엔드
☐ PDF 도면 출력
```

## 알려진 한계

`data/rules/dialysis_rules_v1.json`의 `known_gaps` 참조. 요약:

- 국내 손위생·수처리실 정량 기준 미확인 (FGI/VA 참고치로 대체 중)
- 대한신장학회 인증평가 조사표 비공개
- 장비 외형 치수가 계획용 표준값 (`confidence: planning`) — 실측 교체 필요
- 배치 엔진이 목표 대수를 못 채우는 경우 있음 (16×11m에 24대 요청 → 14대)
