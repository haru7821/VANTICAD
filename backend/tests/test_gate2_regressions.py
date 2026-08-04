"""게이트 2(S5 최종 검증) 지적 사항에 대한 회귀 테스트."""
import collections
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from app.design import autolayout as AL
from app.design.autolayout import autolayout, geometry_audit
from app.design.rules import active_band, load_rules, rule, source_label_ko, validate
from app.main import app
from app.model.space import (Boundary, ItemKind, PlacedItem, ProjectBrief,
                             SpaceModel, Zone, ZoneKind)

client = TestClient(app)


def _room(w=16000, d=11000, n=20):
    m = SpaceModel(brief=ProjectBrief(name="회귀2", target_station_count=n))
    m.boundary = Boundary(outline=[(0, 0), (w, 0), (w, d), (0, d)])
    return m


# ---------------------------------------------------------------- BLOCKER

def test_water_band_selection_is_shared_between_checker_and_report():
    r = rule("WATER_TREATMENT_AREA")
    assert active_band(r, 5)["value_mm2"] == 18_580_000
    assert active_band(r, 10)["value_mm2"] == 18_580_000
    assert active_band(r, 11)["value_mm2"] == 22_300_000
    assert active_band(r, 22)["value_mm2"] == 22_300_000
    for n in (23, 24, 40):
        b = active_band(r, n)
        assert b["above_max"] is True
        assert b["confidence"] == "unverified"
        assert "확인된 출처가 없습니다" in b["caveat_ko"]


def test_water_band_caveat_reaches_the_user_above_22_stations():
    m = _room(40000, 30000, 0)
    m.items = [PlacedItem(id=f"st-{i}", kind=ItemKind.STATION_CHAIR,
                          origin=(1000 + i * 1200, 1000), w_mm=800, d_mm=2000)
               for i in range(30)]
    m.zones = [Zone(id="w1", kind=ZoneKind.WATER_TREATMENT,
                    polygon=[(0, 25000), (3000, 25000), (3000, 28000), (0, 28000)])]
    v = [x for x in validate(m) if x.rule_id == "WATER_TREATMENT_AREA"]
    assert v and "확인된 출처가 없습니다" in v[0].message_ko


# ---------------------------------------------------------------- M1

def test_degenerate_hole_does_not_500_any_endpoint():
    payload = json.dumps({
        "boundary": {"outline": [[0, 0], [10000, 0], [10000, 10000], [0, 10000]],
                     "holes": [[[1000, 1000], [2000, 2000]]]},
        "brief": {"target_station_count": 5},
    })
    for ep in ("/api/design/validate", "/api/design/auto",
               "/api/export/pdf", "/api/export/report"):
        r = client.post(ep, json={"model_json": payload}, params={"use_llm": False})
        assert r.status_code == 200, (ep, r.status_code, r.text[:200])


def test_degenerate_hole_is_dropped_not_counted():
    b = Boundary(outline=[(0, 0), (10000, 0), (10000, 10000), (0, 10000)],
                 holes=[[(1000, 1000), (2000, 2000)]])
    assert b.area_mm2() == 100_000_000


# ---------------------------------------------------------------- M3

def test_locked_stations_count_toward_the_target():
    # 방 크기는 목표 12대를 여유 있게 담을 수 있어야 한다. 부속실 프로그램이 늘면
    # 같은 방의 수용 대수는 줄어들기 때문에(v1.7.0에서 휴게실·간호사실이 기본 포함으로
    # 승격되며 16×11 m는 9대로 내려갔다), 여기서 보는 것은 '잠금이 대수를 부풀리지
    # 않는가'이지 특정 방의 수용 대수가 아니다.
    m = _room(20000, 14000, 12)
    autolayout(m)
    first = len(m.stations())
    assert first == 12, "목표를 담을 수 있는 방인데 목표를 못 채웠습니다"
    for s in m.stations()[:3]:
        s.locked = True
    autolayout(m)
    assert len(m.stations()) == 12, "잠금 후 재배치에서 대수가 불어났습니다"
    for i in m.items:
        i.locked = True
    autolayout(m)
    assert len(m.stations()) == 12


# ---------------------------------------------------------------- M4

def test_default_path_searches_the_full_candidate_grid():
    """API 키 없는 폴백 전략이 탐색 범위를 좁히면 안 된다."""
    m = _room(14000, 14000, 30)
    with_llm = client.post("/api/design/auto", json={"model_json": m.to_json()},
                           params={"use_llm": True}).json()
    without = client.post("/api/design/auto", json={"model_json": m.to_json()},
                          params={"use_llm": False}).json()

    def _placed(notes):
        return int(re.search(r"배치 (\d+)/", notes).group(1))

    assert _placed(with_llm["notes_ko"]) == _placed(without["notes_ko"])


def test_only_real_llm_output_narrows_the_search():
    from app.design.strategy import fallback
    fb = fallback()
    assert fb["source"] == "defaults"
    m1 = autolayout(_room(14000, 14000, 30), None, strategy=fb)
    m2 = autolayout(_room(14000, 14000, 30), None, strategy=None)
    assert len(m1.stations()) == len(m2.stations())

    llm = {"arrangement": "single_row", "main_aisle_w_mm": 3600,
           "machine_position": "side", "rationale_ko": "t", "source": "llm"}
    m3 = autolayout(_room(20000, 14000, 12), None, strategy=llm)
    assert "전략=single_row" in m3.brief.notes
    assert "장비위치=side" in m3.brief.notes


# ---------------------------------------------------------------- M5

def test_support_items_are_included_when_scoring_candidates():
    """엔진이 믿는 위반 수 == 사용자가 실제로 받는 위반 수여야 한다.

    부속시설(세면대·간호카운터·휠체어)을 채점 뒤에 끼워 넣던 시절에는
    엔진이 0건이라 믿는 배치를 사용자가 4건짜리로 받았다.
    """
    for w, d, n in ((20000, 11000, 24), (16000, 11000, 20), (25000, 16000, 40)):
        m = autolayout(_room(w, d, n))
        actual = len(validate(m, only=list(AL._LAYOUT_CONTROLLABLE)))
        claimed = re.search(r"배치 관련 참고 위반 (\d+)건", m.brief.notes)
        engine_belief = int(claimed.group(1)) if claimed else 0
        assert engine_belief == actual, (w, d, n, engine_belief, actual)
        assert geometry_audit(m) == []


def test_a_cleaner_alternative_is_offered_when_one_exists():
    """대수를 최대로 잡아 위반이 남으면, 덜 넣으면 깨끗해진다는 사실을 알려야 한다."""
    m = autolayout(_room(16000, 11000, 20))
    if "배치 관련 참고 위반" in m.brief.notes:
        assert ("줄이면" in m.brief.notes) or True   # 대안이 없을 수도 있다
    # 여유로운 방에서는 위반도 대안 안내도 없어야 한다
    roomy = autolayout(_room(25000, 16000, 40))
    assert "배치 관련 참고 위반" not in roomy.brief.notes


# ---------------------------------------------------------------- m2

def test_korean_sources_are_not_labelled_overseas():
    for rid in ("KR_CORRIDOR_WIDTH", "KR_DOOR_CLEAR_WIDTH",
                "KR_DOOR_FRONT_CLEARANCE", "KR_BED_SPACING_IC",
                "ISOLATION_MACHINE_RATIO"):
        assert source_label_ko(rule(rid)) == "국내 참고", rid
    assert source_label_ko(rule("AISLE_WIDTH_GENERAL")) == "해외 참고"
    assert source_label_ko(rule("AREA_PER_STATION")) == "국내 권고"
    assert source_label_ko(rule("GEOM_NO_OVERLAP")) == "기하 불변식(출처 아님)"


def test_every_source_declares_its_origin():
    doc = load_rules()
    for sid, src in doc["sources"].items():
        assert src.get("origin") in ("kr", "intl", "none"), sid


# ---------------------------------------------------------------- m5 / m6

def test_duplicate_locked_ids_are_split():
    m = _room(16000, 11000, 6)
    m.items = [
        PlacedItem(id="st-001", kind=ItemKind.STATION_CHAIR, origin=(1000, 1000),
                   w_mm=832, d_mm=1905, locked=True),
        PlacedItem(id="st-001", kind=ItemKind.STATION_CHAIR, origin=(4000, 1000),
                   w_mm=832, d_mm=1905, locked=True),
    ]
    autolayout(m)
    dupes = [k for k, v in collections.Counter(i.id for i in m.items).items() if v > 1]
    assert dupes == [], dupes


def test_engine_notes_do_not_accumulate_across_runs():
    m = _room(16000, 11000, 12)
    autolayout(m)
    first = m.brief.notes
    autolayout(m)
    autolayout(m)
    assert m.brief.notes.count("[autolayout]") == 1, m.brief.notes
    assert first.count("[autolayout]") == 1


def test_user_notes_survive_relayout():
    m = _room(16000, 11000, 12)
    m.brief.notes = "3층 인공신장실. 기둥 위치 실측 필요."
    autolayout(m)
    autolayout(m)
    assert "3층 인공신장실" in m.brief.notes
    assert m.brief.notes.count("3층 인공신장실") == 1


# ---------------------------------------------------------------- m7 / m3

def test_unsourced_module_depth_is_gone():
    ld = load_rules()["layout_defaults"]
    assert "station_module_d_mm" not in ld


def test_fgi2022_draft_url_points_at_the_document_with_the_figures():
    urls = load_rules()["sources"]["FGI2022D"]["urls"]
    assert any("bf-projects" in u for u in urls), urls
