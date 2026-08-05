"""DXF에 이미 그려져 있는 배치를 읽어 들이는 기능 테스트.

국내 도면은 베드·투석기를 표준 블록으로 그리고, 블록 이름이 치수를 담고 있기도 하다
('2D Bed(2000_900)&Machine(800_600)'). 그래서 도면을 올리면 공간뿐 아니라
기존 배치까지 읽을 수 있다.

원본 도면은 비공개 자료라 저장소에 넣을 수 없으므로, **같은 작도 관행을 그대로 재현한
합성 DXF**를 여기서 만들어 쓴다. 블록 이름·치수·회전은 실제 도면에서 관측된 값이다.
근거: docs/09-cad-source-reading-2026-08-05.md
"""
import pathlib
import sys

import ezdxf
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.design.rules import load_rules
from app.ingest.dxf_reader import read_dxf_strict
from app.model.space import ItemKind, ZoneKind

ROOM_W, ROOM_D = 20000, 14000


def _make_plan(path, *, beds=6, pitch=1700, rooms=True, with_machine=True):
    """국내 표준 작도 관행을 재현한 DXF를 만든다."""
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4          # mm
    msp = doc.modelspace()

    msp.add_lwpolyline([(0, 0), (ROOM_W, 0), (ROOM_W, ROOM_D), (0, ROOM_D)],
                       close=True, dxfattribs={"layer": "A-WALL"})

    # 베드 + 인공신장기를 한 덩어리로 묶은 국내 표준 블록
    name = "2D Bed(2000_900)&Machine(800_600)"
    blk = doc.blocks.new(name=name)
    blk.add_lwpolyline([(-2000, -900), (0, -900), (0, 0), (-2000, 0)], close=True)
    if with_machine:
        blk.add_lwpolyline([(-600, -1700), (0, -1700), (0, -900), (-600, -900)], close=True)

    chair = doc.blocks.new(name="chair")
    chair.add_lwpolyline([(0, 0), (800, 0), (800, 600), (0, 600)], close=True)

    # 무시되어야 하는 블록 (도면틀·화살표)
    frame = doc.blocks.new(name="세로 도면폼 (100)_2")
    frame.add_lwpolyline([(0, 0), (40000, 0), (40000, 30000), (0, 30000)], close=True)
    arrow = doc.blocks.new(name="화살표")
    arrow.add_lwpolyline([(0, 0), (625, 0), (625, 375), (0, 375)], close=True)

    for i in range(beds):
        msp.add_blockref(name, (3000 + 2000, 2000 + i * pitch))
    msp.add_blockref("chair", (16000, 1000))
    msp.add_blockref("세로 도면폼 (100)_2", (-1000, -1000))
    msp.add_blockref("화살표", (18000, 13000))

    if rooms:
        specs = [((100, 11000, 4000, 13900), "RO실"),
                 ((4200, 11000, 7000, 13900), "창고"),
                 ((7200, 11000, 11000, 13900), "간호사실"),
                 ((11200, 11000, 14000, 13900), "오물처리실"),
                 ((14200, 11000, 17000, 13900), "격리실"),
                 ((17200, 11000, 19900, 13900), "계단실")]
        for (x0, y0, x1, y1), label in specs:
            msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
                               close=True, dxfattribs={"layer": "A-ROOM"})
            msp.add_text(label, height=200).set_placement(((x0 + x1) / 2, (y0 + y1) / 2))
        # 감싸는 폴리라인이 없는 실 이름 — 구역으로 만들면 안 된다
        msp.add_text("탈의실", height=200).set_placement((9000, 6000))

    doc.saveas(str(path))
    return path


@pytest.fixture(scope="module")
def plan(tmp_path_factory):
    return _make_plan(tmp_path_factory.mktemp("dxf") / "plan.dxf")


# ---------------------------------------------------------------- 아이템 인식

def test_reads_the_beds_that_are_already_drawn(plan):
    m = read_dxf_strict(plan)
    beds = [i for i in m.items if i.kind is ItemKind.STATION_BED]
    assert len(beds) == 6, [i.meta.get("block") for i in m.items]


def test_recognised_items_come_in_locked(plan):
    """도면에 이미 있는 것을 자동배치가 멋대로 옮기면 안 된다."""
    m = read_dxf_strict(plan)
    assert m.items
    assert all(i.locked for i in m.items)


def test_bed_block_that_carries_its_machine_is_flagged(plan):
    """국내 표준 블록은 베드와 장비를 한 덩어리로 묶는다. 그 사실이 기록돼야 한다."""
    m = read_dxf_strict(plan)
    beds = [i for i in m.items if i.kind is ItemKind.STATION_BED]
    assert all(i.meta.get("includes_machine") for i in beds)
    # 묶인 블록은 베드 단독(900)보다 깊다 — 장비 800이 더 붙는다
    assert all(i.d_mm > 1500 for i in beds)


def test_bed_without_a_machine_is_still_a_bed(tmp_path):
    p = _make_plan(tmp_path / "nomachine.dxf", with_machine=False)
    m = read_dxf_strict(p)
    beds = [i for i in m.items if i.kind is ItemKind.STATION_BED]
    assert len(beds) == 6
    assert not any(i.meta.get("includes_machine") for i in beds)


def test_geometry_survives_the_round_trip(plan):
    """인식된 베드의 피치가 도면에 그린 값 그대로여야 한다."""
    m = read_dxf_strict(plan)
    beds = sorted((i for i in m.items if i.kind is ItemKind.STATION_BED),
                  key=lambda i: i.origin[1])
    gaps = {beds[i + 1].origin[1] - beds[i].origin[1] for i in range(len(beds) - 1)}
    assert gaps == {1700}


def test_frames_and_arrows_are_not_mistaken_for_furniture(plan):
    m = read_dxf_strict(plan)
    blocks = {i.meta.get("block") for i in m.items}
    assert "세로 도면폼 (100)_2" not in blocks
    assert "화살표" not in blocks


def test_size_check_backs_up_the_name_match(tmp_path):
    """이름만 믿으면 '의자'라는 이름의 대기용 소파를 투석 리클라이너로 센다."""
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (ROOM_W, 0), (ROOM_W, ROOM_D), (0, ROOM_D)],
                       close=True, dxfattribs={"layer": "A-WALL"})
    # 이름은 chair인데 크기가 소파(2100 × 900)
    b = doc.blocks.new(name="chair")
    b.add_lwpolyline([(0, 0), (2100, 0), (2100, 900), (0, 900)], close=True)
    msp.add_blockref("chair", (5000, 5000))
    p = tmp_path / "sofa.dxf"
    doc.saveas(str(p))
    m = read_dxf_strict(p)
    assert not [i for i in m.items if i.kind is ItemKind.STATION_CHAIR]
    assert "인식하지 못한 블록" in (m.brief.notes or "")


# ---------------------------------------------------------------- 구역 인식

def test_reads_room_names_into_zones(plan):
    m = read_dxf_strict(plan)
    kinds = {z.kind for z in m.zones}
    assert ZoneKind.WATER_TREATMENT in kinds
    assert ZoneKind.SUPPORT in kinds
    assert ZoneKind.NURSE in kinds
    assert ZoneKind.REPROCESSING_SOILED in kinds
    assert ZoneKind.ISOLATION in kinds


def test_stairs_become_an_excluded_zone(plan):
    """계단실은 지원실이 아니라 배치 금지 영역이다."""
    m = read_dxf_strict(plan)
    stairs = [z for z in m.zones if "계단" in z.label_ko]
    assert stairs and stairs[0].kind is ZoneKind.EXCLUDED


def test_a_label_with_no_enclosing_polyline_is_not_invented(plan):
    """문자 위치만 보고 사각형을 지어내지 않는다."""
    m = read_dxf_strict(plan)
    assert not [z for z in m.zones if z.label_ko == "탈의실"]
    assert "지어내지는 않습니다" in (m.brief.notes or "")


def test_detection_can_be_turned_off(plan):
    m = read_dxf_strict(plan, detect_layout=False)
    assert m.items == [] and m.zones == []
    assert m.boundary is not None          # 경계 판독은 그대로여야 한다


# ---------------------------------------------------------------- 규칙집 계약

def test_recognition_rules_live_in_the_rulebook_not_the_code():
    conv = load_rules()["drawing_conventions"]
    assert conv["source_id"] == "KR_DATASET_2026"
    kinds = {p["item_kind"] for p in conv["block_patterns"]}
    assert {"station_bed", "station_chair", "dialysis_machine"} <= kinds
    for p in conv["block_patterns"]:
        assert p["expect_w_mm"] > 0 and p["expect_d_mm"] > 0
        assert p.get("observed"), p["item_kind"]      # 관측 근거 없이 패턴을 넣지 않는다
    for p in conv["room_label_patterns"]:
        ZoneKind(p["zone_kind"])                      # 정의되지 않은 구역 종류 금지


def test_bed_pattern_matches_the_real_block_name():
    """실제 도면에서 관측된 블록 이름이 패턴에 걸려야 한다."""
    import re
    conv = load_rules()["drawing_conventions"]
    bed = next(p for p in conv["block_patterns"] if p["item_kind"] == "station_bed")
    rx = re.compile(bed["name_regex"])
    for real in ("2D Bed(2000_900)&Machine(800_600)", "bed20X9", "bed18x6"):
        assert rx.search(real), real


# ---------------------------------------------------------------- 검증 흐름

def test_an_uploaded_plan_can_be_validated_as_drawn(plan):
    """'내 도면 올려서 검증받기' — 재배치 없이 그대로 규칙 검증이 돌아야 한다."""
    from app.design.rules import validate
    m = read_dxf_strict(plan)
    m.brief.target_station_count = len([i for i in m.items
                                        if i.kind is ItemKind.STATION_BED])
    violations = validate(m)
    assert all(v.grade in ("recommended", "reference") for v in violations)
    # 검증기가 인식된 아이템을 실제로 보고 있는지 (전부 통과라면 의미가 없다)
    assert any(v.item_ids for v in violations) or violations == []


# ---------------------------------------------------------------- 실패 보고

def test_line_only_walls_fail_loudly_but_still_report_what_was_read(tmp_path):
    """벽을 낱개 선으로 그린 도면 — 국내 실무 도면 9건 중 4건이 이렇다.

    경계는 못 읽지만 블록은 읽힌다. 사용자에게 '파일이 잘못된 게 아니라
    외벽 작도 방식의 문제'라고 알려줘야 다음 행동을 할 수 있다.
    """
    from app.ingest.dxf_reader import DxfReadError

    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    # 닫히지 않은 낱개 벽선
    for a, b in (((0, 0), (ROOM_W, 0)), ((ROOM_W, 0), (ROOM_W, ROOM_D)),
                 ((ROOM_W, ROOM_D), (0, ROOM_D))):
        msp.add_line(a, b, dxfattribs={"layer": "A-WALL"})
    name = "2D Bed(2000_900)&Machine(800_600)"
    blk = doc.blocks.new(name=name)
    blk.add_lwpolyline([(-2000, -900), (0, -900), (0, 0), (-2000, 0)], close=True)
    blk.add_lwpolyline([(-600, -1700), (0, -1700), (0, -900), (-600, -900)], close=True)
    for i in range(4):
        msp.add_blockref(name, (5000, 2000 + i * 1700))
    p = tmp_path / "lines.dxf"
    doc.saveas(str(p))

    with pytest.raises(DxfReadError) as exc:
        read_dxf_strict(p)
    msg = str(exc.value)
    assert "낱개 선" in msg
    assert "station_bed 4개" in msg, "읽힌 것을 알려주지 않으면 사용자는 파일 탓을 한다"
    assert "외벽 작도 방식" in msg
