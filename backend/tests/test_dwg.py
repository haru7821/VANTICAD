"""DWG 지원 테스트 (CLAUDE.md §4, 2026-08-05 개정).

DWG 바이너리를 직접 파싱하지 않는다. 변환기(LibreDWG·ODA)로 DXF를 만들어 읽는다.
변환기가 없는 환경에서도 이 테스트는 전부 돌아야 하므로, 변환기 유무를 흉내 내
계약을 검증한다. 실제 변환기가 있는 환경에서만 도는 테스트는 따로 표시했다.
"""
import pathlib
import shutil
import sys

import ezdxf
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.ingest import dwg as dwg_mod
from app.ingest.dxf_reader import DxfReadError
from app.model.space import ItemKind


def _tiny_dxf(path):
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (20000, 0), (20000, 14000), (0, 14000)],
                       close=True, dxfattribs={"layer": "A-WALL"})
    name = "2D Bed(2000_900)&Machine(800_600)"
    blk = doc.blocks.new(name=name)
    blk.add_lwpolyline([(-2000, -900), (0, -900), (0, 0), (-2000, 0)], close=True)
    blk.add_lwpolyline([(-600, -1700), (0, -1700), (0, -900), (-600, -900)], close=True)
    for i in range(3):
        msp.add_blockref(name, (6000, 2000 + i * 1700))
    doc.saveas(str(path))
    return path


# ---------------------------------------------------------------- 변환기 없음

def test_without_a_converter_we_say_so_in_korean(monkeypatch):
    monkeypatch.setattr(dwg_mod, "available_converter", lambda: None)
    g = dwg_mod.guidance()
    assert g["supported"] is False
    assert "DXF로 저장" in g["message_ko"]
    assert g["install_hint_ko"]          # 서버 담당자에게 해결책도 알려준다


def test_without_a_converter_conversion_raises_guidance(monkeypatch, tmp_path):
    monkeypatch.setattr(dwg_mod, "available_converter", lambda: None)
    p = tmp_path / "plan.dwg"
    p.write_bytes(b"AC1027")
    with pytest.raises(dwg_mod.DwgNotSupported) as e:
        dwg_mod.convert_to_dxf(p)
    assert "DXF로 저장" in str(e.value)


def test_missing_file_is_reported_before_the_converter(tmp_path):
    with pytest.raises(dwg_mod.DwgNotSupported) as e:
        dwg_mod.convert_to_dxf(tmp_path / "nope.dwg")
    assert "찾을 수 없습니다" in str(e.value)


# ---------------------------------------------------------------- 변환기 있음

def test_with_a_converter_the_guidance_flips(monkeypatch):
    monkeypatch.setattr(dwg_mod, "available_converter", lambda: ("libredwg", "/x/dwg2dxf"))
    g = dwg_mod.guidance()
    assert g["supported"] is True
    assert "그대로 올리셔도" in g["message_ko"]
    assert g["converter"] == "libredwg"


def test_read_dwg_goes_through_the_dxf_reader(monkeypatch, tmp_path):
    """변환 결과는 DXF 판독기와 **같은 계약**을 돌려줘야 한다 — 배치 인식까지 포함해서."""
    dxf = _tiny_dxf(tmp_path / "converted.dxf")
    monkeypatch.setattr(dwg_mod, "available_converter", lambda: ("libredwg", "/x/dwg2dxf"))
    monkeypatch.setattr(dwg_mod, "convert_to_dxf", lambda p, out_dir=None: dxf)

    src = tmp_path / "우리병원 3층.dwg"
    src.write_bytes(b"AC1027")
    m = dwg_mod.read_dwg(src, unit_hint="mm")

    assert m.source_kind == "dwg"
    assert m.source_name == "우리병원 3층.dwg", "사용자가 올린 파일 이름이 남아야 한다"
    assert "DWG를" in m.scale_note and "변환" in m.scale_note
    assert m.usable_area_mm2() == 20000 * 14000
    assert len([i for i in m.items if i.kind is ItemKind.STATION_BED]) == 3


def test_failure_message_names_the_file_the_user_uploaded(monkeypatch, tmp_path):
    """변환 중간산물(.dxf) 이름을 보여주면 사용자는 무슨 파일인지 모른다."""
    bad = tmp_path / "converted.dxf"
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4
    doc.modelspace().add_line((0, 0), (1000, 0))
    doc.saveas(str(bad))
    monkeypatch.setattr(dwg_mod, "available_converter", lambda: ("libredwg", "/x/dwg2dxf"))
    monkeypatch.setattr(dwg_mod, "convert_to_dxf", lambda p, out_dir=None: bad)

    src = tmp_path / "원본도면.dwg"
    src.write_bytes(b"AC1027")
    with pytest.raises(DxfReadError) as e:
        dwg_mod.read_dwg(src, unit_hint="mm")
    assert "원본도면.dwg" in str(e.value)
    assert "converted.dxf" not in str(e.value)


def test_unit_is_not_guessed_just_because_it_is_a_dwg(monkeypatch, tmp_path):
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 0            # 단위 미상
    doc.modelspace().add_lwpolyline([(0, 0), (100, 0), (100, 90), (0, 90)],
                                    close=True, dxfattribs={"layer": "A-WALL"})
    conv = tmp_path / "c.dxf"
    doc.saveas(str(conv))
    monkeypatch.setattr(dwg_mod, "available_converter", lambda: ("libredwg", "/x/dwg2dxf"))
    monkeypatch.setattr(dwg_mod, "convert_to_dxf", lambda p, out_dir=None: conv)

    src = tmp_path / "u.dwg"
    src.write_bytes(b"AC1027")
    r = dwg_mod.read_dwg(src)
    assert isinstance(r, dict) and r["needs_input"] == "unit"
    assert r["source_name"] == "u.dwg"


# ---------------------------------------------------------------- 실제 변환기

@pytest.mark.skipif(shutil.which("dwg2dxf") is None,
                    reason="LibreDWG(dwg2dxf)가 설치돼 있지 않은 환경")
def test_real_converter_is_detected():
    conv = dwg_mod.available_converter()
    assert conv is not None
    assert conv[0] == "libredwg"
    assert dwg_mod.guidance()["supported"] is True


@pytest.mark.skipif(shutil.which("dwg2dxf") is None,
                    reason="LibreDWG(dwg2dxf)가 설치돼 있지 않은 환경")
def test_real_converter_rejects_a_non_dwg_clearly(tmp_path):
    p = tmp_path / "fake.dwg"
    p.write_bytes(b"this is not a dwg file")
    with pytest.raises(dwg_mod.DwgNotSupported) as e:
        dwg_mod.convert_to_dxf(p)
    assert "변환에 실패" in str(e.value)
    assert "DXF로 저장" in str(e.value)
