# 인공신장실 배치설계 (dialysis-cad)

혈액투석실·인공신장실 전용 배치설계 웹앱.
공간을 넣으면 스테이션 배치를 자동 생성하고, 설계 기준으로 검증한 뒤, DXF·PDF 도면으로 내보냅니다.

![화면](docs/screenshot-app.png)

> ### ⚠️ 먼저 읽어주세요
> **이 프로그램의 산출물은 설계 검토용 참고자료입니다.**
> 2026년 현재 한국에는 인공신장실 전용 **법정** 시설기준이 존재하지 않습니다
> (2021년 보건복지부 권고안이 미법제화 상태). 따라서 이 도구는 어떤 규칙도 "법적 필수"로
> 표시하지 않으며, **인허가·심의·인증의 근거로 사용할 수 없고 건축사의 판단을 대체하지 않습니다.**
>
> 수록된 설계 수치는 국내 권고안과 해외 기준(FGI·VA·ADA)에서 왔고, **각 수치마다 출처와
> 확실도를 함께 표시합니다.** 확인하지 못한 값은 `unverified`로 남겨두고 지어내지 않습니다.

---

## 무엇을 하는가

```
공간 입력 ──▶ 자동배치 ──▶ 규칙 검증 ──▶ 드래그 수정 ──▶ 도면 출력
직접치수        스테이션      21개 검증기      즉시 재검증      DXF · PDF
DXF 업로드      인공신장기    위반 위치        잠금·회전·삭제    근거 리포트
이미지·PDF      세면대·간호   출처·확실도 배지
+4점 축척보정   휠체어 파킹
```

- **입력 3종** — 직접 치수 / DXF 업로드(단위 자동 정규화, 기둥 인식) / 이미지·PDF 배경 + 4점 축척 보정
- **자동배치** — 4가지 전략 × 2방향 × 2가지 장비위치를 모두 돌려보고 가장 많이 들어가는 안을 고릅니다.
  기둥·문 스윙 영역·사용자가 잠근 아이템을 피해서 배치합니다.
- **부속실 자동배치** — 창고·수처리실(RO)·오물처리실·탈의실·화장실·휴게실·간호사실·격리실을
  서비스 밴드로 묶어 **스테이션보다 먼저** 배치합니다. 국내 도면에서 관측된 **배치형태 7종**
  (단일·L자·U자·양끝단·중앙코어·출입구교차·별동)을 전부 만들어 보고 결과가 가장 좋은 것을 고릅니다.
  부속실 종류 수는 시설 규모를 따릅니다(관측: 12대 이하 3종 · 31대 이상 7종). 출입구 쪽에 대기·탈의,
  반대쪽에 오염 처리를 두어 동선이 한 방향으로 흐릅니다.
  국내 도면 **45개소 · 파일 181건 전수 판독**에서 관측된 프로그램입니다.
- **검증** — 정의된 규칙 23개 중 21개에 검증기가 붙어 있고, 각 위반은 규칙명·실제값·요구값·출처·확실도와
  캔버스상 위치를 함께 알려줍니다.
- **출력** — DXF(치수선·레이어·범례), A3 가로 PDF 도면(치수·범례·근거표), 마크다운 근거 리포트

목표 대수를 못 채워도 실패하지 않습니다. **"이 공간의 최대 수용 대수: N대"** 를 한국어로 알려줍니다.

---

## 빠른 시작

```bash
git clone <repo> && cd dialysis-cad

python -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements.txt
cd backend && python -m pytest tests -q          # 247 passed

cd ../frontend && npm install && npm run build   # backend가 / 로 서빙
cd ../backend && uvicorn app.main:app --port 8000
```

브라우저에서 `http://localhost:8000` 을 엽니다.
규칙집 상태는 `http://localhost:8000/api/health` 에서 볼 수 있습니다.

사내 서버에 올릴 때는 `--host 0.0.0.0` 을 붙이고 직원에게 `http://<서버IP>:8000` 을 알려주면 됩니다.
DB도, 계정도, 설정 화면도 없습니다.

> **LLM은 선택 사항입니다.** `ANTHROPIC_API_KEY`가 있으면 배치 전략 파라미터를 고르고 근거문을 씁니다.
> 없으면 규칙집 기본값으로 **완전히 동일하게 동작**합니다. LLM은 좌표를 절대 만들지 않습니다.

샘플 도면은 `python samples/make_samples.py` 로 만들 수 있습니다.

### 변경사항 올리기

```powershell
.\scripts\update.ps1                       # Windows
```
```bash
./scripts/update.sh                        # macOS · Linux · Git Bash
```

변경 확인 → 테스트 → 커밋 → 푸시를 한 번에 합니다.
**테스트가 깨지면 커밋하지 않습니다.** 문서만 고쳤다면 `-SkipTests` / `--skip-tests`,
무엇을 할지 미리 보려면 `-DryRun` / `--dry-run`.

의존성 업데이트는 [Dependabot](.github/dependabot.yml)이 매주 PR로 올립니다.
기하·도면 라이브러리(shapely·ezdxf·reportlab)는 배치 결과에 직접 영향을 주므로
자동 merge를 켜지 않았습니다 — CI가 초록인지 보고 사람이 누르세요.

---

## 이 저장소를 읽는 순서

| 파일 | 무엇 |
|---|---|
| [`CLAUDE.md`](CLAUDE.md) | **프로젝트 헌법.** 아키텍처 계약, 절대 원칙, 금지 목록 |
| [`data/rules/dialysis_rules_v1.json`](data/rules/dialysis_rules_v1.json) | **유일한 수치 저장소.** 설계 규칙 23개 + 출처 38개 + 장비 치수 30건 + 부속실 14종 + 배치형태 7종 + 확실도 + `known_gaps` |
| [`backend/app/model/space.py`](backend/app/model/space.py) | `SpaceModel` — 모든 데이터의 계약 |
| [`backend/app/design/autolayout.py`](backend/app/design/autolayout.py) | 결정론적 배치 엔진 |
| [`backend/app/design/rules.py`](backend/app/design/rules.py) | 규칙 로더 + 검증기 21개 |
| [`data/observations/kr_corpus_2026-08-04.json`](data/observations/kr_corpus_2026-08-04.json) | **판독 원자료.** 국내 도면 181건을 1매씩 읽은 기록(익명화). 규칙집 수치의 근거를 파일 단위로 되짚을 수 있습니다 |
| [`docs/09-cad-source-reading`](docs/09-cad-source-reading-2026-08-05.md) | **원본 CAD 재판독**과 배치형태 7종 구현 — 1,700 mm가 무엇인지 |
| [`docs/08-corpus-reading`](docs/08-corpus-reading-2026-08-04.md) | **전수 판독 결과** — 무엇이 확정되고 무엇이 뒤집혔는가 |
| [`docs/07-ancillary-rooms`](docs/07-ancillary-rooms-2026-08-04.md) | **부속실 프로그램**과 자동배치 설계 |
| [`docs/05-reference-scout`](docs/05-reference-scout-2026-08-04.md) · [`06-floorplan-research`](docs/06-floorplan-research-2026-08-04.md) | 수치·도면 조사 기록 — 무엇을 확인했고 무엇을 못 했는지 |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | 기여 규칙. **수치를 지어내지 않는 법** |
| [`ROADMAP.md`](ROADMAP.md) · [`HANDOFF.md`](HANDOFF.md) | 개발 계획과 스프린트 지시문 |

---

## 설계 원칙

**1. 수치를 지어내지 않는다.**
모든 설계 수치는 `data/rules/dialysis_rules_v1.json`에만 있고, 각각 `source_id`와 `confidence`를 답니다.
코드에 치수를 하드코딩하면 그 PR은 반려됩니다. 확인 못 한 값은 `unverified`로 남기고 `known_gaps`에 적습니다.

**2. 등급은 두 가지뿐이다.**
`recommended`(국내 권고안) / `reference`(해외·타기관 참고). **`mandatory`는 없습니다.**
어떤 규칙도 법적 의무처럼 표시할 수 없고, 이는 테스트로 강제됩니다.

**3. LLM은 좌표를 만들지 않는다.**
배치 알고리즘은 결정론적 기하 알고리즘입니다. LLM은 전략 파라미터
(`arrangement`·`main_aisle_w_mm`·`machine_position`) 선택과 한국어 근거문 생성에만 씁니다.
호출이 실패하면 규칙집 기본값으로 폴백합니다.

**4. 상태를 저장하지 않는다.**
DB 없음. 프로젝트는 `SpaceModel` JSON 파일 하나로 저장/불러오기 합니다.

---

## 현재 상태

```
✓ 입력 3종 (DXF · 이미지/PDF 4점 캘리브레이션 · 직접 치수)
✓ 배치 엔진 — 4전략 × 2방향 × 2장비위치 탐색, 기둥·문·잠금 회피, refine 루프
✓ 부속실 자동배치 — 14종 프로그램, **배치형태 7종 전부 구현**, 규모별 프로그램 축소, 오염→청결 동선 분리
✓ 검증기 21/23 — 위반마다 위치·출처·확실도·출처 국적(국내 권고/국내 참고/해외 참고)
✓ 프런트엔드 — 캔버스 드래그 편집 + 즉시 재검증 + 위반 패널
✓ 출력 — DXF(치수·범례) · A3 PDF 도면(근거표) · 마크다운 근거 리포트
✓ 국내 도면 전수 판독 — 45개소 · 파일 181건 중 175건 판독(DWG는 DXF 변환해 원본 CAD에서 직접)
✓ 원자료를 저장소에 보존하고 테스트가 규칙집 수치를 원자료에서 재계산해 대조
✓ 테스트 247건 · CI(pytest + 규칙 무결성 + 프런트 빌드)
```

**알려진 한계** — 자세한 것은 규칙집의 `known_gaps` 참조

| 항목 | 상태 |
|---|---|
| **스테이션 간 이격 800 mm** | 확인된 **어떤 국가 기준도 800 mm를 허용하지 않습니다** — 최저가 NHS·일본 900 mm, FGI·VA 1,219 mm. 국내 권고안의 근거도 언론 1건뿐입니다 |
| **스테이션당 6.00 ㎡** | 확인된 모든 해외 기준의 최저치(7.43 ㎡)보다 작습니다. 국내 권고를 만족해도 국제 기준으로는 미달일 수 있습니다 |
| 2021 권고안 [붙임1] 원문 | 미확보(HWP). 수처리실·세면대 정량 기준과 침상 간 0.8 m의 근거가 여기에 있습니다 |
| 부속실 치수 | 국내 도면 **판독** 기반(`estimated`). 원본 DWG 대조로 `confirmed` 승격 필요. 표본이 부산·경남권에 치우침 |
| 미판독 도면 6건 | 변환 후에도 베드가 블록이 아니라 선으로 작도돼 대수 판독이 불가한 골조 도면입니다 |
| 축척 환산 수치 | 치수의 절반 이상이 도면에 적혀 있지 않아 환산으로 읽었습니다. 원자료의 `annotated_dims`로 구분됩니다 |
| 반도(peninsula)형 배치 | 관측 2건. 엔진 미구현 |
| 미구현 검증기 2건 | `SIGHTLINE_OBSTRUCTION_HEIGHT`(아이템 높이 정보 없음), `MED_SAFETY_ZONE_GAP`(약품구역 `ZoneKind` 없음) |
| 비직사각형 경계 | L·U자까지 동작하지만 곡선 경계는 미지원 |
| 업로드 임시파일 | `out/staged/` 자동 삭제 없음 — 공용 서버라면 주기적으로 비우세요 |

범위 밖(계획 없음): DWG 직접 파싱, 3D, 배관·전기·HVAC, 다층, 계정·협업, 자동 축척 추정.

---

## 기여

수치 조사가 가장 도움이 됩니다. [`CONTRIBUTING.md`](CONTRIBUTING.md)를 읽고,
규칙집의 `known_gaps`에서 하나를 골라 **출처 URL과 원문 인용문**을 함께 보내주세요.
찾지 못했다면 그 사실을 적어주세요 — 빈칸이 잘못된 수치보다 낫습니다.

## 라이선스

[MIT](LICENSE). 라이선스 파일 하단의 추가 고지(산출물의 성격)를 함께 확인해 주세요.
