"""게이트 1(validator) 지적 사항에 대한 회귀 테스트.

각 테스트는 실제로 재현된 결함 1건에 대응한다. 결함 번호는 검증 보고서 기준이다.
"""
import collections
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from app.design.autolayout import autolayout, geometry_audit
from app.design.rules import load_rules, rule, validate
from app.main import app
from app.model.space import (Boundary, ItemKind, PlacedItem, ProjectBrief,
                             SpaceModel, Zone, ZoneKind)

client = TestClient(app)


def _room(w=16000, d=11000, n=20):
    m = SpaceModel(brief=ProjectBrief(name="회귀", target_station_count=n))
    m.boundary = Boundary(outline=[(0, 0), (w, 0), (w, d), (0, d)])
    return m


# ---------------------------------------------------------------- B1

def test_b1_locked_item_is_not_overlapped():
    m = _room()
    m.items = [PlacedItem(id="LOCKED-1", kind=ItemKind.STATION_CHAIR,
                          origin=(6000, 4000), w_mm=832, d_mm=1905, locked=True)]
    autolayout(m)
    assert geometry_audit(m) == [], geometry_audit(m)[:5]


def test_b1_no_duplicate_ids_after_relayout():
    m = _room()
    m.items = [PlacedItem(id="st-001", kind=ItemKind.STATION_CHAIR,
                          origin=(6000, 4000), w_mm=832, d_mm=1905, locked=True)]
    autolayout(m)
    dupes = [k for k, v in collections.Counter(i.id for i in m.items).items() if v > 1]
    assert dupes == [], dupes


def test_b1_locked_item_survives_and_stays_put():
    m = _room()
    m.items = [PlacedItem(id="LOCKED-1", kind=ItemKind.NURSE_COUNTER,
                          origin=(1200, 1200), w_mm=1800, d_mm=900, locked=True)]
    autolayout(m)
    kept = [i for i in m.items if i.id == "LOCKED-1"]
    assert len(kept) == 1 and kept[0].origin == (1200, 1200)


# ---------------------------------------------------------------- B2

def _hourglass():
    m = SpaceModel(brief=ProjectBrief(target_station_count=8))
    m.boundary = Boundary(outline=[(0, 0), (8000, 0), (4000, 6000),
                                   (8000, 12000), (0, 12000), (4000, 6000)])
    return m


def test_b2_self_touching_boundary_does_not_crash_validate():
    assert isinstance(validate(_hourglass()), list)


def test_b2_self_touching_boundary_does_not_crash_autolayout():
    m = autolayout(_hourglass())
    assert isinstance(m.items, list)


def test_b2_self_touching_boundary_returns_200_not_500():
    m = _hourglass()
    r = client.post("/api/design/validate", json={"model_json": m.to_json()})
    assert r.status_code == 200, r.text
    r = client.post("/api/design/auto", json={"model_json": m.to_json()},
                    params={"use_llm": False})
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- B3

def test_b3_sightline_matches_its_cited_source():
    """인용한 FGI2018 출처(mass.gov OP14)는 3'-8"(1,118 mm)를 말한다."""
    r = rule("SIGHTLINE_OBSTRUCTION_HEIGHT")
    assert r["value_mm"] == 1118
    assert r["source_id"] == "FGI2018"
    assert any(a["value_mm"] == 1066 for a in r.get("alternatives", []))


# ---------------------------------------------------------------- B4

def test_b4_geometry_errors_are_warnings_not_grey_notes():
    m = _room(n=0)
    m.items = [
        PlacedItem(id="a", kind=ItemKind.STATION_CHAIR, origin=(1000, 1000), w_mm=800, d_mm=2000),
        PlacedItem(id="b", kind=ItemKind.STATION_CHAIR, origin=(1000, 1000), w_mm=800, d_mm=2000),
        PlacedItem(id="c", kind=ItemKind.STATION_CHAIR, origin=(15800, 1000), w_mm=800, d_mm=2000),
    ]
    geo = [v for v in validate(m) if v.rule_id.startswith("GEOM_")]
    assert geo, "기하 위반이 검출되지 않았습니다"
    assert all(v.severity == "warn" for v in geo)
    # warn 먼저 정렬되므로 패널 상단에 온다
    assert validate(m)[0].severity == "warn"


# ---------------------------------------------------------------- B5

def test_b5_no_rule_claims_legal_obligation():
    """CLAUDE.md §2.3 — 어떤 규칙도 '법적 필수'로 표시하지 않는다."""
    banned = ("법정 최소", "법적 필수", "법정 기준을 충족", "의무적으로", "반드시 준수")
    # 부인 문구 자체는 금지어를 담고 있어야 한다 ("… 법적 필수로 표시하지 않는다")
    disclaimers = ("본 도구는 어떤 규칙도 법적 필수로 표시하지 않는다",
                   "어떤 규칙도 '법적 필수'로 표시하지 않는다")

    def _strip(text: str) -> str:
        for phrase in disclaimers:
            text = text.replace(phrase, "")
        return text

    doc = load_rules()
    for r in doc["rules"]:
        blob = _strip(" ".join(str(r.get(k, ""))
                               for k in ("name_ko", "value_display", "note")))
        for word in banned:
            assert word not in blob, f"{r['id']}: '{word}'"
    for v in validate(autolayout(_room())):
        for word in banned:
            assert word not in _strip(v.message_ko), f"{v.rule_id}: '{word}'"


def test_b5_all_grades_are_two_valued():
    assert {r["grade"] for r in load_rules()["rules"]} <= {"recommended", "reference"}


# ---------------------------------------------------------------- M1

def test_m1_violations_survive_json_roundtrip():
    m = autolayout(_room())
    m.violations = validate(m)
    assert m.violations
    back = SpaceModel.from_json(m.to_json())
    assert len(back.violations) == len(m.violations)
    assert back.violations[0].rule_id == m.violations[0].rule_id
    assert back.violations[0].severity == m.violations[0].severity


# ---------------------------------------------------------------- M2

def test_m2_overlapping_holes_never_produce_negative_area():
    hole = [(1000, 1000), (6000, 1000), (6000, 6000), (1000, 6000)]
    b = Boundary(outline=[(0, 0), (10000, 0), (10000, 10000), (0, 10000)],
                 holes=[hole, hole, hole])
    assert b.area_mm2() == 75_000_000


def test_m2_overlapping_holes_still_allow_a_layout():
    hole = [(1000, 1000), (6000, 1000), (6000, 6000), (1000, 6000)]
    m = _room(20000, 14000, 12)
    m.boundary.holes = [hole, hole]
    m = autolayout(m)
    assert m.usable_area_mm2() > 0
    assert len(m.stations()) > 0
    # 음수 수용 대수가 다시 새어나오지 않는지 — 메모 전체에서 '-N대'를 찾는다
    import re
    assert not re.search(r"-\d+\s*대", m.brief.notes), m.brief.notes


# ---------------------------------------------------------------- M3

def test_m3_refine_metric_sees_geometry_violations():
    """배치로 고칠 수 있는 위반은 severity가 info여도 점수에 잡혀야 한다."""
    from app.design.autolayout import _LAYOUT_CONTROLLABLE
    assert "GEOM_NO_OVERLAP" in _LAYOUT_CONTROLLABLE
    assert "AISLE_WIDTH_GENERAL" in _LAYOUT_CONTROLLABLE
    # 사용자가 구역을 그려야만 풀리는 규칙은 refine 목표가 될 수 없다
    assert "ISOLATION_ROOM_COUNT" not in _LAYOUT_CONTROLLABLE
    assert "WATER_TREATMENT_AREA" not in _LAYOUT_CONTROLLABLE


def test_m3_refine_note_reports_what_actually_happened():
    """refine이 돌았다면 결과를 숫자로 말해야 한다. 안 돌았다면 메모도 없어야 한다.

    (이 테스트는 한때 `if "[refine]" in notes:` 가드가 항상 거짓이라 아무것도
     단언하지 않았다. 이제 두 갈래를 모두 강제한다.)
    """
    # refine이 반드시 도는 상황: 통로가 모자라 배치 관련 위반이 남는 좁고 긴 방
    tight = autolayout(_room(9000, 24000, 12))
    roomy = autolayout(_room(30000, 24000, 8))
    for m in (tight, roomy):
        notes = m.brief.notes
        if "[refine]" in notes:
            assert ("줄였습니다" in notes) or ("줄이지 못했습니다" in notes), notes
    # 최소한 한쪽에서는 refine 판단이 기록되거나, 양쪽 모두 위반 0으로 깨끗해야 한다
    from app.design.autolayout import _LAYOUT_CONTROLLABLE
    clean = all(not validate(m, only=list(_LAYOUT_CONTROLLABLE)) for m in (tight, roomy))
    assert clean or any("[refine]" in m.brief.notes for m in (tight, roomy))


# ---------------------------------------------------------------- M4

def test_m4_strategy_parameters_reach_the_engine():
    m = _room(20000, 14000, 12)
    strat = {"arrangement": "single_row", "main_aisle_w_mm": 3600,
             "machine_position": "side", "rationale_ko": "테스트", "source": "llm"}
    m = autolayout(m, None, strategy=strat)
    head = m.brief.notes
    assert "전략=single_row" in head
    assert "장비위치=side" in head


# ---------------------------------------------------------------- M5

def test_m5_water_treatment_bands_come_from_json():
    r = rule("WATER_TREATMENT_AREA")
    assert r["bands"][0]["max_stations"] == 10
    assert r["bands"][1]["min_stations"] == 11 and r["bands"][1]["max_stations"] == 22


def test_m5_above_22_stations_says_unverified():
    m = _room(40000, 30000, 0)
    m.items = [PlacedItem(id=f"st-{i}", kind=ItemKind.STATION_CHAIR,
                          origin=(1000 + i * 1200, 1000), w_mm=800, d_mm=2000)
               for i in range(30)]
    m.zones = [Zone(id="w1", kind=ZoneKind.WATER_TREATMENT,
                    polygon=[(0, 25000), (2000, 25000), (2000, 27000), (0, 27000)])]
    v = [x for x in validate(m) if x.rule_id == "WATER_TREATMENT_AREA"]
    assert v and "확인된 출처가 없습니다" in v[0].message_ko


# ---------------------------------------------------------------- M6

def test_m6_broken_project_json_is_a_korean_400():
    for bad in ("", "not json", '{"brief":{"bogus":1}}',
                '{"items":[{"id":"x","kind":"nope","origin":[0,0],"w_mm":1,"d_mm":1}]}'):
        r = client.post("/api/design/validate", json={"model_json": bad})
        assert r.status_code == 400, (bad, r.status_code)
        assert "프로젝트 파일을 읽지 못했습니다" in r.json()["detail"]


def test_m6_missing_boundary_is_a_korean_400():
    r = client.post("/api/design/auto", json={"model_json": "{}"},
                    params={"use_llm": False})
    assert r.status_code == 400
    assert "경계" in r.json()["detail"]


# ---------------------------------------------------------------- M7 / 출처 무결성

def test_m7_every_source_referenced_by_a_rule_has_at_least_one_url():
    doc = load_rules()
    used = {r["source_id"] for r in doc["rules"]}
    for sid in used:
        src = doc["sources"][sid]
        assert "title" in src
        if sid != "SELF_EVIDENT":
            assert src["urls"], sid


def test_m7_fgi2022_draft_caveat_is_recorded():
    src = load_rules()["sources"]["FGI2022D"]
    assert len(src["urls"]) >= 2
    assert "caveat" in src


# ---------------------------------------------------------------- MINOR

def test_minor_degenerate_manual_dimensions_are_rejected():
    for w, d in ((0, 9000), (-12000, 9000), (12000, 0)):
        r = client.post("/api/ingest/manual", params={"width_mm": w, "depth_mm": d})
        assert r.status_code == 400, (w, d, r.status_code)


def test_minor_pod_size_and_refine_steps_live_in_json():
    ld = load_rules()["layout_defaults"]
    for key in ("pod_size", "refine_side_gap_step_ratio", "refine_aisle_step_ratio"):
        assert key in ld


def test_minor_bed_spacing_noise_is_collapsed():
    """차단막으로 대체 가능한 권고가 패널을 20줄로 채우면 안 된다."""
    m = autolayout(_room(20000, 14000, 24))
    ic = [v for v in validate(m) if v.rule_id == "KR_BED_SPACING_IC"]
    assert len(ic) <= 1
