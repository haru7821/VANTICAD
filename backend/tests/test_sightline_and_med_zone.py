"""마지막까지 미구현이던 검증기 2건.

두 규칙은 `SpaceModel` 계약이 부족해서 못 만들고 있었다 —
아이템에 높이가 없었고, 약품구역이라는 구역 종류가 없었다. 둘 다 채웠다.

  SIGHTLINE_OBSTRUCTION_HEIGHT  간호스테이션에서 환자가 보이는가
  MED_SAFETY_ZONE_GAP           약품 조제구역과 스테이션 이격
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.design.autolayout import autolayout
from app.design.rules import load_rules, rule, validate
from app.model.space import (Boundary, ItemKind, PlacedItem, ProjectBrief,
                             SpaceModel, Zone, ZoneKind)


def _room(w=24000, d=15000, n=12):
    m = SpaceModel(brief=ProjectBrief(target_station_count=n))
    m.boundary = Boundary(outline=[(0, 0), (w, 0), (w, d), (0, d)])
    return m


def _only(m, rid):
    return [v for v in validate(m) if v.rule_id == rid]


# ---------------------------------------------------------------- 계약

def test_every_defined_rule_now_has_a_checker():
    """23개 규칙 전부에 검증기가 붙었다. 정의만 해두고 검사 안 하는 규칙은 없다."""
    from app.design.rules import _CHECKS

    defined = {r["id"] for r in load_rules()["rules"]}
    assert defined - set(_CHECKS) == set()


def test_layout_engine_attaches_heights_it_actually_knows():
    m = _room(n=8)
    autolayout(m)
    machines = [i for i in m.items if i.kind is ItemKind.DIALYSIS_MACHINE]
    assert machines and all(i.h_mm == 1680 for i in machines)
    chairs = [i for i in m.items if i.kind is ItemKind.STATION_CHAIR]
    assert chairs and all(i.h_mm == 1232 for i in chairs)


def test_height_is_left_empty_when_the_rulebook_does_not_know_it():
    """모르는 높이를 지어내지 않는다. 침대는 규칙집에 h_mm이 없다."""
    m = _room(n=8)
    m.brief.station_type = "bed"
    autolayout(m)
    beds = [i for i in m.items if i.kind is ItemKind.STATION_BED]
    assert beds and all(i.h_mm is None for i in beds)


# ---------------------------------------------------------------- 시야

def test_sightline_is_not_checked_without_a_nurse_station():
    """볼 사람이 없으면 시야를 따질 일도 없다."""
    m = _room(n=6)
    m.items = [PlacedItem(id="st-1", kind=ItemKind.STATION_CHAIR, origin=(2000, 2000),
                          w_mm=1905, d_mm=832, h_mm=1232)]
    assert _only(m, "SIGHTLINE_OBSTRUCTION_HEIGHT") == []


def test_a_tall_object_across_the_line_of_sight_is_flagged():
    limit = int(rule("SIGHTLINE_OBSTRUCTION_HEIGHT")["value_mm"])
    m = _room(n=2)
    m.items = [
        PlacedItem(id="nurse-01", kind=ItemKind.NURSE_COUNTER, origin=(1000, 1000),
                   w_mm=1800, d_mm=914, h_mm=1067),
        PlacedItem(id="st-1", kind=ItemKind.STATION_CHAIR, origin=(18000, 1000),
                   w_mm=1905, d_mm=832, h_mm=1232),
        PlacedItem(id="wall-1", kind=ItemKind.WHEELCHAIR_BAY, origin=(9000, 900),
                   w_mm=1200, d_mm=1200, h_mm=limit + 500),
    ]
    v = _only(m, "SIGHTLINE_OBSTRUCTION_HEIGHT")
    assert len(v) == 1
    assert "wall-1" in v[0].item_ids and "st-1" in v[0].item_ids


def test_a_low_object_across_the_line_of_sight_is_fine():
    limit = int(rule("SIGHTLINE_OBSTRUCTION_HEIGHT")["value_mm"])
    m = _room(n=2)
    m.items = [
        PlacedItem(id="nurse-01", kind=ItemKind.NURSE_COUNTER, origin=(1000, 1000),
                   w_mm=1800, d_mm=914, h_mm=1067),
        PlacedItem(id="st-1", kind=ItemKind.STATION_CHAIR, origin=(18000, 1000),
                   w_mm=1905, d_mm=832, h_mm=1232),
        PlacedItem(id="low-1", kind=ItemKind.WHEELCHAIR_BAY, origin=(9000, 900),
                   w_mm=1200, d_mm=1200, h_mm=limit - 200),
    ]
    assert _only(m, "SIGHTLINE_OBSTRUCTION_HEIGHT") == []


def test_the_chair_itself_never_blocks_its_own_view():
    """리클라이너 등받이는 기립 시 기준을 넘는다. 규칙 원문이 체어·침대를 제외한다."""
    m = _room(n=2)
    m.items = [
        PlacedItem(id="nurse-01", kind=ItemKind.NURSE_COUNTER, origin=(1000, 1000),
                   w_mm=1800, d_mm=914, h_mm=1067),
        PlacedItem(id="st-1", kind=ItemKind.STATION_CHAIR, origin=(9000, 900),
                   w_mm=1905, d_mm=832, h_mm=1232),
        PlacedItem(id="st-2", kind=ItemKind.STATION_CHAIR, origin=(18000, 1000),
                   w_mm=1905, d_mm=832, h_mm=1232),
    ]
    assert _only(m, "SIGHTLINE_OBSTRUCTION_HEIGHT") == []


def test_unknown_heights_are_reported_not_silently_passed():
    """높이를 몰라서 판정 못 한 것을 '문제 없음'으로 넘기면 검증기가 거짓말을 한다."""
    m = _room(n=2)
    m.items = [
        PlacedItem(id="nurse-01", kind=ItemKind.NURSE_COUNTER, origin=(1000, 1000),
                   w_mm=1800, d_mm=914, h_mm=1067),
        PlacedItem(id="st-1", kind=ItemKind.STATION_CHAIR, origin=(18000, 1000),
                   w_mm=1905, d_mm=832, h_mm=1232),
        PlacedItem(id="mystery", kind=ItemKind.WHEELCHAIR_BAY, origin=(9000, 900),
                   w_mm=1200, d_mm=1200, h_mm=None),
    ]
    v = _only(m, "SIGHTLINE_OBSTRUCTION_HEIGHT")
    assert len(v) == 1 and "판정하지 못했습니다" in v[0].message_ko


# ---------------------------------------------------------------- 약품구역

def test_no_medication_zone_means_no_finding():
    """없는 것을 위반이라고 하지 않는다."""
    m = _room(n=8)
    autolayout(m)
    assert _only(m, "MED_SAFETY_ZONE_GAP") == []


def test_a_station_too_close_to_the_medication_zone_is_flagged():
    need = int(rule("MED_SAFETY_ZONE_GAP")["value_mm"])
    m = _room(n=2)
    m.zones = [Zone(id="med-1", kind=ZoneKind.MEDICATION,
                    polygon=[(10000, 7000), (12000, 7000), (12000, 9000), (10000, 9000)],
                    label_ko="약품조제구역")]
    near = 12000 + need // 2
    far = 12000 + need * 2
    m.items = [
        PlacedItem(id="st-near", kind=ItemKind.STATION_CHAIR, origin=(near, 7500),
                   w_mm=1905, d_mm=832, h_mm=1232),
        PlacedItem(id="st-far", kind=ItemKind.STATION_CHAIR, origin=(far, 7500),
                   w_mm=1905, d_mm=832, h_mm=1232),
    ]
    v = _only(m, "MED_SAFETY_ZONE_GAP")
    assert [x.item_ids for x in v] == [["st-near"]]
    assert "약품조제구역" in v[0].message_ko


def test_medication_is_a_real_zone_kind():
    assert ZoneKind("medication") is ZoneKind.MEDICATION


# ---------------------------------------------------------------- 구역 침범

def test_an_item_inside_a_storage_room_is_flagged():
    """창고 안에 베드가 놓인 도면은 지을 수 없다.

    자동배치는 부속실을 회피영역으로 빼서 이런 일이 없지만, 도면을 읽어 들인
    배치는 아무도 확인하지 않고 있었다. 사용자가 화면에서 먼저 찾아냈다.
    """
    m = _room(n=2)
    m.zones = [Zone(id="z-storage", kind=ZoneKind.SUPPORT,
                    polygon=[(10000, 10000), (14000, 10000), (14000, 13000), (10000, 13000)],
                    label_ko="창고")]
    m.items = [
        PlacedItem(id="st-in", kind=ItemKind.STATION_BED, origin=(11000, 11000),
                   w_mm=2000, d_mm=900),
        PlacedItem(id="st-out", kind=ItemKind.STATION_BED, origin=(2000, 2000),
                   w_mm=2000, d_mm=900),
    ]
    v = _only(m, "GEOM_ZONE_CONFLICT")
    assert [x.item_ids for x in v] == [["st-in"]]
    assert "창고" in v[0].message_ko
    assert v[0].severity == "warn", "지을 수 없는 도면은 참고가 아니라 경고다"


def test_treatment_and_circulation_zones_are_not_intrusions():
    """치료구역 안에 베드가 있는 것은 당연하다."""
    m = _room(n=2)
    m.zones = [
        Zone(id="z-tx", kind=ZoneKind.TREATMENT,
             polygon=[(0, 0), (20000, 0), (20000, 8000), (0, 8000)], label_ko="치료구역"),
        Zone(id="z-hall", kind=ZoneKind.CIRCULATION,
             polygon=[(0, 8000), (20000, 8000), (20000, 10000), (0, 10000)], label_ko="통로"),
    ]
    m.items = [PlacedItem(id="st-1", kind=ItemKind.STATION_BED, origin=(2000, 2000),
                          w_mm=2000, d_mm=900)]
    assert _only(m, "GEOM_ZONE_CONFLICT") == []


def test_autolayout_never_produces_a_zone_conflict():
    """엔진이 만드는 배치에는 이 위반이 나오면 안 된다 — 회피영역으로 빼고 있으므로."""
    m = _room(n=16)
    autolayout(m)
    assert _only(m, "GEOM_ZONE_CONFLICT") == []


def test_the_shipped_sample_plan_is_buildable():
    """샘플 도면은 '지을 수 있는' 도면이어야 한다. 경고 0건."""
    import pathlib

    from app.ingest.dxf_reader import read_dxf_strict

    root = pathlib.Path(__file__).resolve().parents[2]
    m = read_dxf_strict(root / "samples" / "korean_dialysis_plan.dxf")
    warns = [v for v in validate(m) if v.severity == "warn"]
    assert warns == [], [(v.rule_id, v.message_ko) for v in warns]


def test_ancillary_rooms_never_land_on_locked_items():
    """잠긴 베드 위에 화장실을 얹으면 안 된다.

    실제로 벌어진 일이다 — 도면에서 읽은 베드(잠금) 위에 엔진이 화장실을 놓았고,
    GEOM_ZONE_CONFLICT가 그것을 잡아냈다. 부속실 배치가 잠긴 아이템을 피해야 한다.
    """
    m = _room(24000, 15000, 20)
    m.items = [
        PlacedItem(id=f"locked-{i}", kind=ItemKind.STATION_BED,
                   origin=(1000, 1000 + i * 1700), w_mm=2000, d_mm=900, locked=True)
        for i in range(5)
    ]
    autolayout(m)
    assert _only(m, "GEOM_ZONE_CONFLICT") == []
    autos = [z for z in m.zones if z.id.startswith("auto-")]
    assert autos, "부속실이 아예 안 놓이면 이 테스트는 의미가 없다"
    # 잠긴 아이템이 그대로 살아 있어야 한다
    assert len([i for i in m.items if i.locked]) == 5
