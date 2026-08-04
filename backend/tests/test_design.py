"""S2 배치엔진 + 검증기 테스트.

반례 위주로 짠다. "돌아간다"가 아니라 "깨져야 할 때 깨지고, 깨지면 안 될 때 안 깨진다"를 본다.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import pytest

from app.design.autolayout import autolayout, geometry_audit
from app.design.rules import coverage, defaults, rule, validate
from app.design.strategy import choose, fallback
from app.model.space import (Boundary, ItemKind, Opening, PlacedItem,
                             ProjectBrief, SpaceModel, Zone, ZoneKind)


# ---------------------------------------------------------------- 헬퍼

def room(w=12000, d=9000, n=16, holes=None, station_type="chair", **brief):
    m = SpaceModel(brief=ProjectBrief(name="테스트", target_station_count=n,
                                      station_type=station_type, **brief))
    m.boundary = Boundary(outline=[(0, 0), (w, 0), (w, d), (0, d)], holes=holes or [])
    return m


def lshape(n=16):
    """오목(concave) 경계. 직사각형 가정이 깨지는지 본다."""
    m = SpaceModel(brief=ProjectBrief(name="L자", target_station_count=n))
    m.boundary = Boundary(outline=[(0, 0), (16000, 0), (16000, 6000),
                                   (8000, 6000), (8000, 14000), (0, 14000)])
    return m


def square_hole(cx, cy, size=600):
    h = size // 2
    return [(cx - h, cy - h), (cx + h, cy - h), (cx + h, cy + h), (cx - h, cy + h)]


def rect_zone(zid, kind, x0, y0, x1, y1, label=""):
    return Zone(id=zid, kind=kind,
                polygon=[(x0, y0), (x1, y0), (x1, y1), (x0, y1)], label_ko=label)


# ---------------------------------------------------------------- 기하 불변식

def test_no_overlap_and_inside_boundary():
    m = autolayout(room(16000, 11000, 24))
    assert geometry_audit(m) == [], geometry_audit(m)[:5]


def test_columns_are_avoided():
    """기둥 4개를 정확히 배치 격자 위에 놓고, 아무것도 기둥을 뚫지 않는지 본다."""
    holes = [square_hole(x, y) for x in (5000, 11000) for y in (3500, 7500)]
    m = autolayout(room(16000, 11000, 24, holes=holes))
    assert geometry_audit(m) == [], geometry_audit(m)[:5]
    assert len(m.stations()) > 0


def test_columns_reduce_capacity():
    plain = autolayout(room(16000, 11000, 40))
    holes = [square_hole(x, y, 800) for x in range(3000, 15000, 2500)
             for y in range(2500, 10000, 2500)]
    blocked = autolayout(room(16000, 11000, 40, holes=holes))
    assert len(blocked.stations()) < len(plain.stations())


def test_concave_boundary_is_supported():
    m = autolayout(lshape(20))
    assert len(m.stations()) > 0
    assert geometry_audit(m) == []


def test_door_swing_is_avoided():
    m = room(16000, 11000, 24)
    m.openings = [Opening(id="d1", kind="door", start=(6000, 0), end=(7200, 0),
                          swing_mm=1200, is_entrance=True)]
    m = autolayout(m)
    door_hits = [v for v in validate(m) if v.rule_id == "KR_DOOR_FRONT_CLEARANCE"]
    assert door_hits == [], door_hits


# ---------------------------------------------------------------- 반례·경계조건

@pytest.mark.parametrize("n", [0, 1, 200])
def test_station_count_extremes_do_not_crash(n):
    m = autolayout(room(16000, 11000, n))
    assert isinstance(m.items, list)
    assert len(m.stations()) <= max(n, 0)
    assert geometry_audit(m) == []


def test_tiny_room_places_nothing_and_says_so():
    m = autolayout(room(2000, 2000, 10))
    assert len(m.stations()) == 0
    assert "최대 수용 대수" in m.brief.notes


def test_target_shortfall_is_recorded_not_raised():
    m = autolayout(room(12000, 9000, 40))
    assert len(m.stations()) < 40
    assert "이 공간의 최대 수용 대수" in m.brief.notes


def test_no_boundary_raises_korean_error():
    m = SpaceModel(brief=ProjectBrief())
    with pytest.raises(ValueError) as e:
        autolayout(m)
    assert "경계" in str(e.value)


def test_locked_items_are_kept():
    m = room(16000, 11000, 12)
    m.items = [PlacedItem(id="fixed-1", kind=ItemKind.NURSE_COUNTER, origin=(500, 500),
                          w_mm=1800, d_mm=900, locked=True)]
    m = autolayout(m)
    assert any(i.id == "fixed-1" for i in m.items)


def test_area_rule_caps_target():
    """면적 규칙이 허용하는 것보다 많이 요청하면 상한을 알려준다."""
    m = autolayout(room(8000, 6000, 50))
    per = rule("AREA_PER_STATION")["value_mm2"]
    cap = (8000 * 6000) // per
    assert len(m.stations()) <= cap
    assert "면적 규칙" in m.brief.notes


def test_bed_type_uses_bed_footprint():
    m = autolayout(room(20000, 14000, 12, station_type="bed"))
    assert all(i.kind is ItemKind.STATION_BED for i in m.stations())


# ---------------------------------------------------------------- 배치 품질

def test_double_row_beats_single_row_capacity():
    single = autolayout(room(20000, 14000, 60), arrangement="single_row")
    double = autolayout(room(20000, 14000, 60), arrangement="double_row_facing")
    assert len(double.stations()) >= len(single.stations())


def test_auto_choice_is_at_least_as_good_as_any_fixed_strategy():
    auto = autolayout(room(16000, 11000, 24))
    for arr in defaults()["arrangement_options"]:
        fixed = autolayout(room(16000, 11000, 24), arrangement=arr)
        assert len(auto.stations()) >= len(fixed.stations()), arr


def test_every_station_gets_a_machine():
    m = autolayout(room(16000, 11000, 20))
    served = {i.meta.get("serves") for i in m.items if i.kind is ItemKind.DIALYSIS_MACHINE}
    assert {s.id for s in m.stations()} <= served


def test_support_items_are_placed():
    m = autolayout(room(20000, 14000, 16))
    kinds = {i.kind for i in m.items}
    assert ItemKind.HANDWASH_SINK in kinds
    assert ItemKind.NURSE_COUNTER in kinds


# ---------------------------------------------------------------- 검증기

def test_coverage_meets_gate():
    """ROADMAP 게이트: 미구현 검증기 5개 이하."""
    c = coverage()
    assert len(c["missing"]) <= 5, c["missing"]
    assert len(c["implemented"]) >= 12


def test_every_violation_has_source_and_grade():
    m = autolayout(room(16000, 11000, 24))
    for v in validate(m):
        assert v.grade in ("recommended", "reference")
        assert v.source_id
        assert v.message_ko


def test_violations_sorted_warn_first():
    m = autolayout(room(16000, 11000, 24))
    sev = [v.severity for v in validate(m)]
    assert sev == sorted(sev, key=lambda s: 0 if s == "warn" else 1)


def test_overlap_is_detected():
    m = room(16000, 11000, 0)
    m.items = [
        PlacedItem(id="a", kind=ItemKind.STATION_CHAIR, origin=(1000, 1000), w_mm=800, d_mm=2000),
        PlacedItem(id="b", kind=ItemKind.STATION_CHAIR, origin=(1400, 1000), w_mm=800, d_mm=2000),
    ]
    ids = {v.rule_id for v in validate(m)}
    assert "GEOM_NO_OVERLAP" in ids
    assert "STATION_SIDE_GAP" in ids


def test_item_outside_boundary_is_detected():
    m = room(12000, 9000, 0)
    m.items = [PlacedItem(id="out", kind=ItemKind.STATION_CHAIR,
                          origin=(11800, 1000), w_mm=800, d_mm=2000)]
    v = [x for x in validate(m) if x.rule_id == "GEOM_INSIDE_BOUNDARY"]
    assert v and v[0].location is not None


def test_column_collision_is_detected_as_boundary_violation():
    m = room(12000, 9000, 0, holes=[square_hole(6000, 4500, 1000)])
    m.items = [PlacedItem(id="onpillar", kind=ItemKind.STATION_CHAIR,
                          origin=(5800, 4200), w_mm=800, d_mm=800)]
    assert any(v.rule_id == "GEOM_INSIDE_BOUNDARY" for v in validate(m))


def test_isolation_area_violation():
    m = room(20000, 14000, 8)
    m.zones = [rect_zone("iso1", ZoneKind.ISOLATION, 0, 0, 2000, 2000, "격리실 1")]
    v = [x for x in validate(m) if x.rule_id == "ISOLATION_ROOM_AREA"]
    assert v and "격리" in v[0].message_ko


def test_isolation_area_ok_when_large_enough():
    need = rule("ISOLATION_ROOM_AREA")["value_mm2"]
    side = int(need ** 0.5) + 100
    m = room(20000, 14000, 8)
    m.zones = [rect_zone("iso1", ZoneKind.ISOLATION, 0, 0, side, side)]
    assert not [x for x in validate(m) if x.rule_id == "ISOLATION_ROOM_AREA"]


def test_water_treatment_missing_zone_is_reported():
    m = room(20000, 14000, 8, include_water_treatment=True)
    assert any(v.rule_id == "WATER_TREATMENT_AREA" for v in validate(m))


def test_water_treatment_skipped_when_not_requested():
    m = room(20000, 14000, 8, include_water_treatment=False)
    assert not [v for v in validate(m) if v.rule_id == "WATER_TREATMENT_AREA"]


def test_nurse_coverage_violation():
    m = room(30000, 24000, 0)
    per = int(rule("NURSE_STATION_COVERAGE")["value"])
    m.items = [PlacedItem(id=f"st-{i}", kind=ItemKind.STATION_CHAIR,
                          origin=(1000 + i * 1500, 1000), w_mm=800, d_mm=2000)
               for i in range(per + 5)]
    m.items.append(PlacedItem(id="nurse-1", kind=ItemKind.NURSE_COUNTER,
                              origin=(1000, 20000), w_mm=1800, d_mm=900))
    assert any(v.rule_id == "NURSE_STATION_COVERAGE" for v in validate(m))


def test_door_clear_width_violation():
    m = room(12000, 9000, 0)
    need = int(rule("KR_DOOR_CLEAR_WIDTH")["value_mm"])
    m.openings = [Opening(id="narrow", kind="door", start=(1000, 0),
                          end=(1000 + need - 100, 0))]
    assert any(v.rule_id == "KR_DOOR_CLEAR_WIDTH" for v in validate(m))


def test_reprocessing_flow_requires_both_zones():
    m = room(20000, 14000, 8, include_reprocessing=True)
    m.zones = [rect_zone("s1", ZoneKind.REPROCESSING_SOILED, 0, 0, 3000, 3000)]
    assert any(v.rule_id == "REPROCESSING_FLOW" for v in validate(m))


def test_isolation_machine_ratio():
    m = room(20000, 14000, 0, hbsag_positive_patients=8)
    assert any(v.rule_id == "ISOLATION_MACHINE_RATIO" for v in validate(m))


def test_violation_cap_keeps_panel_readable():
    """위반이 폭주해도 패널이 터지지 않도록 상한이 걸려야 한다."""
    m = room(40000, 30000, 0)
    m.items = [PlacedItem(id=f"x-{i}", kind=ItemKind.STATION_CHAIR,
                          origin=(1000 + i * 100, 1000), w_mm=800, d_mm=2000)
               for i in range(40)]
    side = [v for v in validate(m) if v.rule_id == "STATION_SIDE_GAP"]
    assert len(side) <= 21   # 상한 20건 + 요약 1건


def test_only_filter_runs_single_rule():
    m = autolayout(room(16000, 11000, 12))
    out = validate(m, only=["AREA_PER_STATION"])
    assert {v.rule_id for v in out} <= {"AREA_PER_STATION"}


# ---------------------------------------------------------------- 전략(LLM)

def test_strategy_falls_back_without_api_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    m = room()
    out = choose(m.brief, m.boundary)
    assert out["source"] == "defaults"
    assert out["arrangement"] in defaults()["arrangement_options"]
    assert out["rationale_ko"]


def test_strategy_falls_back_on_api_error(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-invalid-for-test")
    import httpx

    def boom(*a, **k):
        raise httpx.ConnectError("no network in test")

    monkeypatch.setattr(httpx, "post", boom)
    m = room()
    out = choose(m.brief, m.boundary)
    assert out["source"] == "defaults"


def test_strategy_rejects_out_of_range_llm_output(monkeypatch):
    """LLM이 이상한 값을 뱉으면 폐기하고 기본값으로 간다 — 좌표는 절대 LLM이 만들지 않는다."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    import httpx

    class FakeResp:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"content": [{"type": "text", "text":
                    '{"arrangement":"teleport","main_aisle_w_mm":99999,'
                    '"machine_position":"ceiling","rationale_ko":"x"}'}]}

    monkeypatch.setattr(httpx, "post", lambda *a, **k: FakeResp())
    m = room()
    out = choose(m.brief, m.boundary)
    assert out["source"] == "defaults"


def test_fallback_shape():
    out = fallback()
    for key in ("arrangement", "main_aisle_w_mm", "machine_position", "rationale_ko"):
        assert key in out
