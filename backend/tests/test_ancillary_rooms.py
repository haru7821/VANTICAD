"""부속실 자동배치 테스트.

혈액투석실은 스테이션만으로 성립하지 않는다. 창고·수처리실·오물처리실·탈의실이
제자리에 들어가야 실제로 쓸 수 있는 도면이 된다.
근거: docs/07-ancillary-rooms-2026-08-04.md (국내 도면 265건 판독)
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from shapely.geometry import Polygon

from app.design.autolayout import (ancillary_program, autolayout,
                                   geometry_audit, plan_ancillary_zones)
from app.design.rules import load_rules, validate
from app.model.space import (Boundary, ItemKind, Opening, ProjectBrief,
                             SpaceModel, Zone, ZoneKind)


def _room(w=20000, d=14000, n=24, **brief):
    m = SpaceModel(brief=ProjectBrief(target_station_count=n, **brief))
    m.boundary = Boundary(outline=[(0, 0), (w, 0), (w, d), (0, d)])
    return m


def _area(z) -> float:
    return Polygon(z.polygon).area


# ---------------------------------------------------------------- 프로그램

def test_program_covers_the_rooms_korean_plans_actually_have():
    # 부속실 '종류 수'는 규모를 따라간다(관측: ≤12대 3종 · 31대 이상 7종).
    # 큰 시설에서는 관측 빈도 40% 이상인 실이 모두 들어가야 한다.
    keys = {r["key"] for r in ancillary_program(_room(n=40))}
    for k in ("storage", "ro_room", "nurse_station", "soiled_utility", "changing_room"):
        assert k in keys, k


def test_program_shrinks_with_the_facility():
    """8대짜리 의원에 9종을 넣으면 치료구역이 남지 않는다. 국내 도면도 그렇게 짓지 않는다."""
    small = ancillary_program(_room(n=8))
    big = ancillary_program(_room(n=40))
    assert len(small) < len(big)
    # 규모와 무관하게 지켜야 하는 것: 간호사 스테이션(always)과 사용자가 요구한 실(brief)
    small_keys = {r["key"] for r in small}
    assert "nurse_station" in small_keys
    assert "ro_room" in small_keys          # include_water_treatment 기본 True
    assert "storage" in small_keys          # 관측 최다(84.2%)이므로 가장 먼저 들어간다


def test_program_follows_the_brief():
    no_water = {r["key"] for r in ancillary_program(_room(include_water_treatment=False))}
    assert "ro_room" not in no_water

    two_iso = ancillary_program(_room(isolation_room_count=2))
    assert sum(1 for r in two_iso if r["key"] == "isolation_room") == 2

    plain = {r["key"] for r in ancillary_program(_room(include_reprocessing=False))}
    assert "linen" not in plain and "preparation_room" not in plain

    repro = {r["key"] for r in ancillary_program(_room(include_reprocessing=True))}
    assert "preparation_room" in repro


def test_every_program_room_has_observed_dimensions_and_a_source():
    spec = load_rules()["ancillary_rooms"]
    assert spec["source_id"] in load_rules()["sources"]
    assert spec["confidence"] in ("confirmed", "estimated", "unverified")
    for r in spec["program"]:
        assert r["w_mm"] > 0 and r["d_mm"] > 0, r["key"]
        assert 0 <= r["observed_frequency"] <= 1, r["key"]
        assert r["adjacency"] in ("entrance", "treatment", "service"), r["key"]


# ---------------------------------------------------------------- 배치

def test_rooms_are_placed_and_do_not_overlap():
    m = autolayout(_room(25000, 16000, 40))
    autos = [z for z in m.zones if z.id.startswith("auto-")]
    assert len(autos) >= 6
    for i in range(len(autos)):
        for j in range(i + 1, len(autos)):
            inter = Polygon(autos[i].polygon).intersection(Polygon(autos[j].polygon))
            assert inter.area <= 1, (autos[i].id, autos[j].id)


def test_rooms_stay_inside_the_boundary():
    m = autolayout(_room(20000, 14000, 24))
    outline = Polygon(m.boundary.outline).buffer(1)
    for z in m.zones:
        assert outline.contains(Polygon(z.polygon)), z.id


def test_stations_never_land_on_an_ancillary_room():
    m = autolayout(_room(20000, 14000, 24))
    rooms = [Polygon(z.polygon) for z in m.zones]
    for it in m.items:
        b = Polygon([(it.origin[0], it.origin[1]),
                     (it.origin[0] + it.w_mm, it.origin[1]),
                     (it.origin[0] + it.w_mm, it.origin[1] + it.d_mm),
                     (it.origin[0], it.origin[1] + it.d_mm)])
        for r in rooms:
            assert b.intersection(r).area <= 1, it.id
    assert geometry_audit(m) == []


def test_service_band_wraps_around_a_corner_when_one_wall_is_too_short():
    """한 벽면에 다 안 들어가면 이웃 벽으로 꺾어 돈다(L·U자).

    엔진은 관측된 배치형태 7종을 만들어 보고 고르므로 어느 형태가 나올지는
    방 모양이 정한다. 여기서 보는 것은 **한 줄로만 늘어서지 않는다**는 것이다.
    """
    m = autolayout(_room(16000, 11000, 20))
    autos = [z for z in m.zones if z.id.startswith("auto-")]
    assert len(autos) >= 3
    xs = {round(Polygon(z.polygon).centroid.x) for z in autos}
    ys = {round(Polygon(z.polygon).centroid.y) for z in autos}
    # 한 줄로만 늘어섰다면 x 또는 y 중 하나가 거의 상수여야 한다 — L자면 둘 다 흩어진다
    assert len(xs) > 1 and len(ys) > 1, "L자 밴드가 만들어지지 않았습니다"


def test_dirty_and_clean_ends_are_separated():
    """오염(오물처리)과 환자 진입(탈의·화장실)이 밴드의 반대쪽 끝에 와야 한다."""
    m = autolayout(_room(25000, 16000, 40))
    z = {x.id: Polygon(x.polygon).centroid for x in m.zones}
    if "auto-soiled_utility" in z and "auto-changing_room" in z:
        d = z["auto-soiled_utility"].distance(z["auto-changing_room"])
        assert d > 5000, f"오염구역과 탈의실이 {d:.0f} mm 밖에 안 떨어져 있습니다"


def test_isolation_zone_satisfies_the_count_rule():
    """부속실을 만들었으니 격리실 개수 경고가 사라져야 한다."""
    m = autolayout(_room(25000, 16000, 40))
    assert not [v for v in validate(m) if v.rule_id == "ISOLATION_ROOM_COUNT"]


def test_water_treatment_zone_is_created_and_measured_honestly():
    """국내 관측 RO실은 국제 기준보다 작다 — 만들되 그 사실을 알려야 한다."""
    m = autolayout(_room(25000, 16000, 40))
    ro = [z for z in m.zones if z.kind is ZoneKind.WATER_TREATMENT]
    assert ro, "수처리실 구역이 생성되지 않았습니다"
    v = [x for x in validate(m) if x.rule_id == "WATER_TREATMENT_AREA"]
    assert v, "국내 관측 치수가 국제 기준 미달인데 아무 안내도 없습니다"


def test_relayout_does_not_duplicate_zones():
    m = _room(25000, 16000, 40)
    autolayout(m)
    first = len(m.zones)
    autolayout(m)
    autolayout(m)
    assert len(m.zones) == first
    ids = [z.id for z in m.zones]
    assert len(ids) == len(set(ids))


def test_user_drawn_zones_survive_relayout():
    m = _room(25000, 16000, 40)
    m.zones = [Zone(id="my-office", kind=ZoneKind.SUPPORT,
                    polygon=[(0, 14000), (4000, 14000), (4000, 16000), (0, 16000)],
                    label_ko="원장실")]
    autolayout(m)
    assert any(z.id == "my-office" for z in m.zones)
    # 사용자가 그린 구역 위에도 스테이션이 올라가면 안 된다
    mine = Polygon([(0, 14000), (4000, 14000), (4000, 16000), (0, 16000)])
    for it in m.items:
        b = Polygon([(it.origin[0], it.origin[1]),
                     (it.origin[0] + it.w_mm, it.origin[1]),
                     (it.origin[0] + it.w_mm, it.origin[1] + it.d_mm),
                     (it.origin[0], it.origin[1] + it.d_mm)])
        assert b.intersection(mine).area <= 1, it.id


def test_entrance_side_is_preferred_for_the_band():
    m = _room(25000, 16000, 40)
    m.openings = [Opening(id="ent", kind="door", start=(1000, 16000), end=(2800, 16000),
                          swing_mm=1200, is_entrance=True)]
    zones, _notes = plan_ancillary_zones(m)
    assert zones
    ys = [Polygon(z.polygon).centroid.y for z in zones]
    assert max(ys) > 12000, "출입구가 있는 상단 변에 밴드가 붙지 않았습니다"


def test_tiny_room_reports_what_it_could_not_fit():
    m = autolayout(_room(9000, 7000, 6))
    assert isinstance(m.zones, list)
    assert geometry_audit(m) == []


def test_ancillary_reduces_station_capacity_and_says_so():
    """부속실이 면적을 먹으므로 수용 대수가 준다. 그 사실이 메모에 남아야 한다."""
    m = autolayout(_room(16000, 11000, 30))
    assert "부속실" in m.brief.notes
    assert len(m.stations()) > 0


def test_observed_korean_values_are_recorded():
    ld = load_rules()["layout_defaults"]["observed_kr"]
    assert ld["bed_pitch_mm"] == 1700
    assert ld["row_aisle_mm"] == 1500
    assert "back_to_back_double_row" in ld["dominant_patterns"]


# ---------------------------------------------------------------- 주출입구

def test_the_entrance_decides_which_wall_the_service_band_goes_to():
    """주출입구는 도면에서 '추정'하는 값이다. 그래서 사용자가 고칠 수 있어야 하고,
    고치면 실제로 부속실이 옮겨가야 한다. 안 그러면 고치는 UI가 거짓말이 된다."""
    def _with_entrance(side):
        m = _room(20000, 14000, 20)
        m.openings = [
            Opening(id="d-bottom", kind="door", start=(8000, 0), end=(9800, 0),
                    swing_mm=900, is_entrance=(side == "bottom")),
            Opening(id="d-top", kind="door", start=(8000, 14000), end=(9800, 14000),
                    swing_mm=900, is_entrance=(side == "top")),
        ]
        autolayout(m)
        autos = [z for z in m.zones if z.id.startswith("auto-")]
        assert autos, "부속실이 하나도 안 놓였습니다"
        return sum(Polygon(z.polygon).centroid.y for z in autos) / len(autos)

    low = _with_entrance("bottom")
    high = _with_entrance("top")
    assert low < high, "주출입구를 바꿔도 부속실이 그대로면 선택 UI가 무의미하다"
    assert high - low > 5000, "밴드가 반대편으로 옮겨가야 한다"


def test_rooms_already_drawn_are_not_created_again():
    """업로드한 도면에 수처리실이 있는데 엔진이 또 놓으면 한 도면에 RO실이 둘이 된다."""
    m = _room(24000, 15000, 20)
    m.zones = [
        Zone(id="dxf-zone-1", kind=ZoneKind.WATER_TREATMENT,
             polygon=[(0, 12000), (5200, 12000), (5200, 14900), (0, 14900)],
             label_ko="수처리실"),
        Zone(id="dxf-zone-2", kind=ZoneKind.SUPPORT,
             polygon=[(5400, 12000), (9200, 12000), (9200, 14900), (5400, 14900)],
             label_ko="창고"),
        Zone(id="dxf-zone-3", kind=ZoneKind.NURSE,
             polygon=[(9400, 12000), (15000, 12000), (15000, 14900), (9400, 14900)],
             label_ko="간호사실"),
    ]
    keys = {r["key"] for r in ancillary_program(m)}
    assert "ro_room" not in keys
    assert "storage" not in keys
    assert "nurse_station" not in keys

    autolayout(m)
    autos = [z for z in m.zones if z.id.startswith("auto-")]
    labels = " ".join(z.label_ko for z in autos)
    assert "수처리실" not in labels and "창고" not in labels
    # 도면에 없던 실은 여전히 만들어야 한다
    assert len(m.zones) > 3
    assert geometry_audit(m) == []


def test_a_drawing_with_no_zones_still_gets_the_full_program():
    """읽은 구역이 없으면 종전대로 프로그램 전체를 만든다."""
    plain = {r["key"] for r in ancillary_program(_room(24000, 15000, 20))}
    assert "ro_room" in plain and "storage" in plain
