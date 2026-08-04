"""2026-08-04 도면·치수 딥리서치(v1.5.0) 반영분에 대한 테스트.

근거 문서: docs/06-floorplan-research-2026-08-04.md
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.design.autolayout import autolayout, geometry_audit
from app.design.rules import active_band, footprint, load_rules, rule, validate
from app.model.space import Boundary, ItemKind, ProjectBrief, SpaceModel


def _room(w, d, n, station_type="chair"):
    m = SpaceModel(brief=ProjectBrief(target_station_count=n, station_type=station_type))
    m.boundary = Boundary(outline=[(0, 0), (w, 0), (w, d), (0, d)])
    return m


# ---------------------------------------------------------------- 장비 치수

def test_no_planning_placeholders_remain():
    """조사 결과로 planning 플레이스홀더가 전부 해소되어야 한다."""
    fps = load_rules()["equipment_footprints"]
    left = [k for k, v in fps.items()
            if isinstance(v, dict) and v.get("confidence") == "planning"]
    assert left == [], left


def test_dialysis_bed_is_derived_from_measured_models():
    bed = footprint("dialysis_bed")
    assert bed["confidence"] == "estimated"
    assert bed["w_mm"] == 1000 and bed["d_mm"] == 2150
    # 포락값은 실측 최대치를 덮어야 한다
    assert bed["w_mm_envelope"] >= 1020 and bed["d_mm_envelope"] >= 2180
    fps = load_rules()["equipment_footprints"]
    for key in bed["derived_from"]:
        assert key in fps, key
        assert fps[key]["w_mm"] <= bed["w_mm_envelope"]
        assert fps[key]["d_mm"] <= bed["d_mm_envelope"]


def test_every_footprint_has_a_source_and_confidence():
    fps = load_rules()["equipment_footprints"]
    srcs = set(load_rules()["sources"])
    for key, v in fps.items():
        if key.startswith("_") or not isinstance(v, dict):
            continue
        assert v.get("confidence") in ("confirmed", "estimated", "unverified"), key
        if v["confidence"] != "unverified":
            assert v.get("source_id") in srcs, key


def test_unverified_footprint_carries_no_dimensions():
    """치수를 모르면 치수를 적지 않는다. 빈칸이 지어낸 값보다 낫다."""
    kb = footprint("dialysis_bed_kr_koreabed_kb1122")
    assert kb["confidence"] == "unverified"
    assert "w_mm" not in kb and "d_mm" not in kb


def test_bed_layout_still_works_with_new_footprint():
    m = autolayout(_room(20000, 14000, 16, station_type="bed"))
    assert all(i.kind is ItemKind.STATION_BED for i in m.stations())
    assert len(m.stations()) > 0
    assert geometry_audit(m) == []


# ---------------------------------------------------------------- 국제 기준 병기

def test_side_gap_records_that_no_national_standard_allows_800mm():
    r = rule("STATION_SIDE_GAP")
    alts = {a["value_mm"] for a in r["alternatives"]}
    assert 900 in alts, "NHS·일본 후생노동성 900 mm가 빠졌습니다"
    assert 1219 in alts, "FGI 4 ft가 빠졌습니다"
    assert min(alts) > r["value_mm"], "기본값보다 낮은 국제 기준은 없어야 합니다"


def test_area_per_station_records_international_minimums():
    r = rule("AREA_PER_STATION")
    alts = {a["value_mm2"] for a in r["alternatives"]}
    assert 9_000_000 in alts, "호주·국제 지침 9.00 ㎡가 빠졌습니다"
    assert min(alts) > r["value_mm2"], "기본값이 확인된 국제 최저치보다 작다는 사실이 유지되어야 합니다"


def test_alternatives_all_cite_a_defined_source():
    doc = load_rules()
    srcs = set(doc["sources"])
    for r in doc["rules"]:
        for a in r.get("alternatives", []):
            if "source_id" in a:
                assert a["source_id"] in srcs, (r["id"], a["source_id"])


# ---------------------------------------------------------------- 수처리실 밴드

def test_water_treatment_above_22_now_points_at_a_real_alternative():
    r = rule("WATER_TREATMENT_AREA")
    band = active_band(r, 24)
    assert band["above_max"] is True
    # 22대 초과 안내가 호주·국제 지침이라는 대안을 실제로 제시해야 한다
    assert "24" in band["caveat_ko"] or "호주" in band["caveat_ko"]
    sets = {s["source_id"] for s in r["alternative_band_sets"]}
    assert {"AUSHFG_RDU", "IHFG_RDU"} <= sets


# ---------------------------------------------------------------- 도면이 확인해 준 것

def test_headwall_machine_position_has_drawing_evidence():
    ld = load_rules()["layout_defaults"]
    assert ld["machine_position"] == "headwall"
    assert "AusHFG" in ld["machine_position_note"] or "도면 근거" in ld["machine_position_note"]
    assert ld["bay_back_clear_width_mm"] == 3000


def test_arrangement_default_still_declares_it_has_no_standard_backing():
    ld = load_rules()["layout_defaults"]
    note = ld["preferred_arrangement_note"]
    assert "국내 실증 근거" in note
    assert "기하학적" in note


# ---------------------------------------------------------------- 정직성

def test_known_gaps_still_lists_the_missing_korean_plans():
    gaps = " ".join(load_rules()["known_gaps"])
    assert "평면도" in gaps
    assert "800 mm" in gaps or "0.8" in gaps


def test_sources_added_by_research_declare_origin():
    srcs = load_rules()["sources"]
    for key in ("AUSHFG_RDU", "IHFG_RDU", "NHS_HBN0701", "NBHC_SMARTCARE",
                "NIKKISO_DBB100NX_PMDA"):
        assert key in srcs, key
        assert srcs[key]["origin"] in ("kr", "intl", "none")
        assert srcs[key]["urls"]


def test_layout_stays_valid_as_the_rulebook_grows():
    """규칙·부속실이 늘어도 기하 불변식과 등급 계약은 유지되어야 한다.

    (부속실 서비스 밴드가 도입되면서 같은 방의 수용 대수는 줄어든다. 그건 정상이다 —
     투석실은 스테이션만으로 성립하지 않는다. 여기서 보는 것은 '깨지지 않는가'다.)
    """
    for w, d, n in ((20000, 11000, 24), (25000, 16000, 40), (30000, 20000, 40)):
        m = autolayout(_room(w, d, n))
        assert len(m.stations()) > 0
        assert len(m.stations()) <= n
        assert geometry_audit(m) == []
        assert all(v.grade in ("recommended", "reference") for v in validate(m))
    # 충분히 큰 방에서는 목표를 그대로 채워야 한다
    big = autolayout(_room(30000, 20000, 36))
    assert len(big.stations()) == 36
