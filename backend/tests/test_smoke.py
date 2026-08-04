"""스모크 테스트: 골격이 실제로 끝까지 도는지 확인."""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.design.autolayout import autolayout
from app.design.rules import coverage, load_rules, validate
from app.model.space import Boundary, ProjectBrief, SpaceModel


def _room(w=12000, d=9000, n=16):
    m = SpaceModel(brief=ProjectBrief(name="테스트", target_station_count=n))
    m.boundary = Boundary(outline=[(0, 0), (w, 0), (w, d), (0, d)])
    return m


def test_rules_load():
    r = load_rules()
    assert r["unit"] == "mm"
    for rule in r["rules"]:
        assert rule["source_id"] in r["sources"], f"출처 미정의: {rule['id']}"
        assert rule["grade"] in ("recommended", "reference"), "mandatory 등급 금지"


def test_area_shoelace():
    assert Boundary(outline=[(0, 0), (1000, 0), (1000, 2000), (0, 2000)]).area_mm2() == 2_000_000


def test_autolayout_places_stations():
    m = autolayout(_room())
    assert len(m.stations()) > 0
    x0, y0 = 0, 0
    for it in m.items:
        assert it.origin[0] >= -1000 and it.origin[1] >= -1000


def test_validate_runs():
    m = autolayout(_room())
    vs = validate(m)
    assert all(v.grade in ("recommended", "reference") for v in vs)


def test_roundtrip_json():
    m = autolayout(_room())
    m2 = SpaceModel.from_json(m.to_json())
    assert len(m2.items) == len(m.items)


def test_tiny_room_does_not_crash():
    m = autolayout(_room(w=2000, d=2000, n=10))
    assert isinstance(m.items, list)


def test_coverage_reports_missing():
    c = coverage()
    assert set(c["implemented"]) <= set(c["defined"])
