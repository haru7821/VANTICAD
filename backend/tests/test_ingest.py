"""입력 파이프라인 테스트 — 성공 경로 + 실패 경로.

샘플은 samples/make_samples.py의 빌더를 tmp_path에 직접 호출해 만든다
(커밋된 samples/ 파일에 의존하지 않도록).
"""
import json
import pathlib
import sys

import pytest

_BACKEND = pathlib.Path(__file__).resolve().parents[1]
_ROOT = _BACKEND.parent
sys.path.insert(0, str(_BACKEND))
sys.path.insert(0, str(_ROOT / "samples"))

import make_samples as ms  # noqa: E402

from app.ingest.dxf_reader import (  # noqa: E402
    DxfReadError, read_dxf, read_dxf_strict,
)
from app.ingest.image_reader import (  # noqa: E402
    ImageReadError, calibrate_quad, read_image,
)
from app.ingest.pdf_reader import PdfReadError, rasterize_pdf, read_pdf  # noqa: E402
from app.ingest import dwg as dwg_mod  # noqa: E402
from app.model.space import SpaceModel  # noqa: E402


# ============================================================ DXF — 성공

def test_dxf_rect_gives_integer_mm_boundary(tmp_path):
    p = ms.build_rect_dxf(tmp_path / "rect.dxf")
    m = read_dxf_strict(p)
    assert m.source_kind == "dxf" and m.source_name == "rect.dxf"
    assert set(m.boundary.outline) == {(0, 0), (12000, 0), (12000, 9000), (0, 9000)}
    assert all(isinstance(c, int) for pt in m.boundary.outline for c in pt)
    assert m.usable_area_mm2() == 12000 * 9000
    assert m.boundary.holes == []


def test_dxf_columns_become_holes(tmp_path):
    p = ms.build_with_columns_dxf(tmp_path / "cols.dxf")
    m = read_dxf_strict(p)
    assert len(m.boundary.holes) == 4
    col = ms.COLUMN_MM
    assert m.usable_area_mm2() == 12000 * 9000 - 4 * col * col
    for h in m.boundary.holes:
        assert len(h) == 4


def test_dxf_lshape_keeps_six_vertices(tmp_path):
    p = ms.build_lshape_dxf(tmp_path / "l.dxf")
    m = read_dxf_strict(p)
    assert len(m.boundary.outline) == 6
    expected = 12000 * 9000 - ms.LSHAPE_NOTCH_W_MM * ms.LSHAPE_NOTCH_D_MM
    assert m.usable_area_mm2() == expected


def test_dxf_inches_converted_to_mm(tmp_path):
    p = ms.build_inch_dxf(tmp_path / "in.dxf", w=120.0, d=90.0)
    m = read_dxf_strict(p)
    xs = [x for x, _ in m.boundary.outline]
    ys = [y for _, y in m.boundary.outline]
    assert max(xs) == round(120 * 25.4) and max(ys) == round(90 * 25.4)


@pytest.mark.parametrize("insunits,factor", [(4, 1.0), (5, 10.0), (6, 1000.0), (1, 25.4), (2, 304.8)])
def test_dxf_all_supported_units(tmp_path, insunits, factor):
    p = ms.build_rect_dxf(tmp_path / f"u{insunits}.dxf", w=10, d=10, insunits=insunits)
    m = read_dxf_strict(p)
    assert max(x for x, _ in m.boundary.outline) == round(10 * factor)


def test_dxf_wall_layer_beats_larger_polygon(tmp_path):
    """WALL 레이어 폴리곤이 더 작아도 도면틀보다 우선한다."""
    p = ms.build_wall_layer_priority_dxf(tmp_path / "w.dxf")
    m = read_dxf_strict(p)
    assert m.usable_area_mm2() == 12000 * 9000
    assert "WALL" in m.scale_note


def test_dxf_no_wall_layer_falls_back_to_largest_area(tmp_path):
    p = ms.build_rect_dxf(tmp_path / "plain.dxf", layer="0")
    m = read_dxf_strict(p)
    assert m.usable_area_mm2() == 12000 * 9000
    assert "폴백" in m.scale_note


def test_dxf_origin_moved_to_lower_left(tmp_path):
    """도면 원점이 어디든 SpaceModel 좌표는 좌하단 (0,0)에서 시작한다."""
    p = ms.build_rect_dxf(tmp_path / "off.dxf", origin=(-5000.0, 250000.0))
    m = read_dxf_strict(p)
    assert min(x for x, _ in m.boundary.outline) == 0
    assert min(y for _, y in m.boundary.outline) == 0


def test_dxf_old_style_polyline_supported(tmp_path):
    """LWPOLYLINE뿐 아니라 구형 POLYLINE 엔티티도 경계로 인식해야 한다."""
    import ezdxf
    doc = ezdxf.new(setup=True)
    doc.header["$INSUNITS"] = 4
    doc.layers.add("A-WALL")
    doc.modelspace().add_polyline2d(
        [(0, 0), (8000, 0), (8000, 5000), (0, 5000)],
        close=True, dxfattribs={"layer": "A-WALL"})
    p = tmp_path / "poly.dxf"
    doc.saveas(str(p))
    m = read_dxf_strict(p)
    assert m.usable_area_mm2() == 8000 * 5000


def test_dxf_model_roundtrips_through_json(tmp_path):
    p = ms.build_with_columns_dxf(tmp_path / "cols.dxf")
    m = read_dxf_strict(p)
    m2 = SpaceModel.from_json(m.to_json())
    assert m2.boundary.outline == m.boundary.outline
    assert m2.boundary.holes == m.boundary.holes
    assert m2.source_kind == "dxf"


# ============================================================ DXF — 실패

def test_dxf_unknown_units_asks_user_instead_of_guessing(tmp_path):
    p = ms.build_no_units_dxf(tmp_path / "nounit.dxf")
    r = read_dxf(p)
    assert isinstance(r, dict)
    assert r["needs_input"] == "unit"
    assert r["message_ko"]
    assert {o["code"] for o in r["options"]} == {"mm", "cm", "m", "in", "ft"}


def test_dxf_unit_hint_resolves_needs_input(tmp_path):
    p = ms.build_no_units_dxf(tmp_path / "nounit.dxf")
    m = read_dxf(p, unit_hint="cm")
    assert isinstance(m, SpaceModel)
    assert max(x for x, _ in m.boundary.outline) == 12000 * 10


def test_dxf_bad_unit_hint_raises_korean(tmp_path):
    p = ms.build_no_units_dxf(tmp_path / "nounit.dxf")
    with pytest.raises(DxfReadError) as e:
        read_dxf(p, unit_hint="furlong")
    assert "단위" in str(e.value)


def test_dxf_strict_raises_when_unit_unknown(tmp_path):
    p = ms.build_no_units_dxf(tmp_path / "nounit.dxf")
    with pytest.raises(DxfReadError):
        read_dxf_strict(p)


def test_dxf_without_closed_polyline_raises_korean(tmp_path):
    """경계를 못 찾으면 추측하지 않고 실패한다. 문구는 '무엇을 하라'까지 말해야 한다."""
    p = ms.build_open_polyline_dxf(tmp_path / "open.dxf")
    with pytest.raises(DxfReadError) as e:
        read_dxf(p)
    msg = str(e.value)
    assert "외곽 경계를 찾지 못했습니다" in msg
    assert "닫힌 LWPOLYLINE" in msg          # 다음 행동을 알려주는가
    assert "치수 직접 입력" in msg            # 우회로도 알려주는가


def test_dxf_corrupt_file_raises_korean_not_traceback(tmp_path):
    p = tmp_path / "broken.dxf"
    p.write_text("이건 DXF가 아니다\n0\nGARBAGE\n", encoding="utf-8")
    with pytest.raises(DxfReadError) as e:
        read_dxf(p)
    assert str(e.value).strip()


def test_dxf_missing_file_raises_korean(tmp_path):
    with pytest.raises(DxfReadError) as e:
        read_dxf(tmp_path / "nope.dxf")
    assert "찾을 수 없습니다" in str(e.value)


# ============================================================ 이미지

def _plan(tmp_path, perspective=True):
    meta = ms.build_floorplan_png(tmp_path / "floorplan.png", perspective=perspective)
    return tmp_path / "floorplan.png", meta


def test_image_orthographic_calibration_is_exact(tmp_path):
    """정투영 이미지에서는 기준변 실측치로 정확한 치수가 나와야 한다."""
    img, meta = _plan(tmp_path, perspective=False)
    m = read_image(img, meta["points_px"], meta["ref_edge_index"], meta["ref_length_mm"])
    w = max(x for x, _ in m.boundary.outline)
    h = max(y for _, y in m.boundary.outline)
    assert (w, h) == tuple(meta["expected_mm"])
    assert m.source_kind == "image"


def test_image_perspective_calibration_within_tolerance(tmp_path):
    img, meta = _plan(tmp_path, perspective=True)
    m = read_image(img, meta["points_px"], meta["ref_edge_index"], meta["ref_length_mm"])
    w = max(x for x, _ in m.boundary.outline)
    h = max(y for _, y in m.boundary.outline)
    exp_w, exp_h = meta["expected_mm"]
    assert abs(w - exp_w) / exp_w < 0.10
    assert abs(h - exp_h) / exp_h < 0.10
    assert "※" in m.scale_note  # 원근 왜곡 경고가 붙는다


def test_image_scale_note_records_derivation(tmp_path):
    img, meta = _plan(tmp_path, perspective=False)
    m = read_image(img, meta["points_px"], meta["ref_edge_index"], meta["ref_length_mm"])
    for token in ("기준변", "px", "mm/px", "원근보정 결과"):
        assert token in m.scale_note


def test_image_other_reference_edge_gives_same_result(tmp_path):
    """왼쪽 변(#3)을 기준으로 잡아도 같은 치수가 나와야 한다."""
    img, meta = _plan(tmp_path, perspective=False)
    m = read_image(img, meta["points_px"], 3, meta["expected_mm"][1])
    w = max(x for x, _ in m.boundary.outline)
    h = max(y for _, y in m.boundary.outline)
    assert (w, h) == tuple(meta["expected_mm"])


def test_image_rectified_png_written(tmp_path):
    img, meta = _plan(tmp_path)
    out = tmp_path / "rect.png"
    read_image(img, meta["points_px"], meta["ref_edge_index"], meta["ref_length_mm"],
               rectified_out=out)
    assert out.exists() and out.stat().st_size > 0


def test_image_requires_exactly_four_points(tmp_path):
    img, meta = _plan(tmp_path)
    with pytest.raises(ImageReadError) as e:
        read_image(img, meta["points_px"][:3], 0, 12000)
    assert "4개" in str(e.value)


def test_image_degenerate_collinear_quad_rejected(tmp_path):
    img, _ = _plan(tmp_path)
    with pytest.raises(ImageReadError) as e:
        read_image(img, [[10, 10], [100, 10], [200, 10], [300, 10]], 0, 12000)
    assert "직선" in str(e.value)


def test_image_self_intersecting_quad_rejected(tmp_path):
    img, _ = _plan(tmp_path)
    with pytest.raises(ImageReadError) as e:
        read_image(img, [[10, 10], [300, 300], [300, 10], [10, 300]], 0, 12000)
    assert "교차" in str(e.value)


def test_image_zero_length_edge_rejected(tmp_path):
    img, _ = _plan(tmp_path)
    with pytest.raises(ImageReadError):
        read_image(img, [[10, 10], [10, 10], [300, 10], [300, 300]], 0, 12000)


@pytest.mark.parametrize("bad", [0, -1, -12000.0])
def test_image_reference_length_must_be_positive(tmp_path, bad):
    img, meta = _plan(tmp_path)
    with pytest.raises(ImageReadError) as e:
        read_image(img, meta["points_px"], 0, bad)
    assert "0보다" in str(e.value)


@pytest.mark.parametrize("idx", [-1, 4, 99])
def test_image_reference_edge_index_range(tmp_path, idx):
    img, meta = _plan(tmp_path)
    with pytest.raises(ImageReadError) as e:
        read_image(img, meta["points_px"], idx, 12000)
    assert "0~3" in str(e.value)


def test_image_points_outside_image_rejected(tmp_path):
    img, _ = _plan(tmp_path)
    with pytest.raises(ImageReadError) as e:
        read_image(img, [[0, 0], [99999, 0], [99999, 500], [0, 500]], 0, 12000)
    assert "이미지 밖" in str(e.value)


def test_image_missing_file_rejected(tmp_path):
    with pytest.raises(ImageReadError) as e:
        read_image(tmp_path / "none.png", [[0, 0], [1, 0], [1, 1], [0, 1]], 0, 1000)
    assert "찾을 수 없습니다" in str(e.value)


def test_image_no_automatic_scale_estimation_api():
    """자동 축척 추정 함수가 존재하지 않아야 한다 (CLAUDE.md 8절)."""
    import app.ingest.image_reader as ir
    assert not [n for n in dir(ir) if "auto" in n.lower() and "scale" in n.lower()]


def test_calibrate_quad_math_is_pure():
    cal = calibrate_quad([[0, 0], [100, 0], [100, 50], [0, 50]], 0, 10000)
    assert cal["mm_per_px"] == 100.0
    assert (cal["width_mm"], cal["height_mm"]) == (10000, 5000)


# ============================================================ PDF

def test_pdf_rasterizes_page_one(tmp_path):
    pdf = ms.build_plan_pdf(tmp_path / "plan.pdf")
    r = rasterize_pdf(pdf, out_png=tmp_path / "r.png", dpi=100)
    assert pathlib.Path(r["png_path"]).exists()
    assert r["dpi"] == 100 and r["page_count"] == 1
    assert r["width_px"] > 0 and r["height_px"] > 0


def test_pdf_dpi_changes_raster_size(tmp_path):
    pdf = ms.build_plan_pdf(tmp_path / "plan.pdf")
    lo = rasterize_pdf(pdf, out_png=tmp_path / "lo.png", dpi=72)
    hi = rasterize_pdf(pdf, out_png=tmp_path / "hi.png", dpi=144)
    assert hi["width_px"] > lo["width_px"]


def test_pdf_full_calibration_path(tmp_path):
    """PDF → 래스터 → 4점 보정 → SpaceModel (image_reader와 동일 경로)."""
    pdf = ms.build_plan_pdf(tmp_path / "plan.pdf")
    r = rasterize_pdf(pdf, out_png=tmp_path / "r.png", dpi=100)
    w, h = r["width_px"], r["height_px"]
    # 페이지 전체를 12,000 mm 폭으로 보정한다고 가정
    pts = [[0, 0], [w, 0], [w, h], [0, h]]
    m = read_pdf(pdf, pts, 0, 12000, png_path=r["png_path"])
    assert m.source_kind == "pdf" and m.source_name == "plan.pdf"
    assert max(x for x, _ in m.boundary.outline) == 12000
    assert "PDF" in m.scale_note and "래스터" in m.scale_note


def test_pdf_missing_file_raises_korean(tmp_path):
    with pytest.raises(PdfReadError) as e:
        rasterize_pdf(tmp_path / "none.pdf")
    assert "찾을 수 없습니다" in str(e.value)


def test_pdf_corrupt_file_raises_korean(tmp_path):
    p = tmp_path / "bad.pdf"
    p.write_bytes(b"not a pdf at all")
    with pytest.raises(PdfReadError):
        rasterize_pdf(p, out_png=tmp_path / "x.png")


def test_pdf_bad_dpi_rejected(tmp_path):
    pdf = ms.build_plan_pdf(tmp_path / "plan.pdf")
    with pytest.raises(PdfReadError) as e:
        rasterize_pdf(pdf, out_png=tmp_path / "x.png", dpi=0)
    assert "DPI" in str(e.value)


def test_pdf_calibration_error_surfaces_as_pdf_error(tmp_path):
    pdf = ms.build_plan_pdf(tmp_path / "plan.pdf")
    with pytest.raises(PdfReadError):
        read_pdf(pdf, [[0, 0], [10, 0], [10, 10]], 0, 1000, dpi=72,
                 png_path=tmp_path / "r.png")


# ============================================================ DWG

def test_dwg_gives_guidance_not_parser():
    """변환기 유무에 따라 안내가 갈린다. 어느 쪽이든 한국어로 다음 행동을 알려준다.

    (CLAUDE.md §4는 2026-08-05에 개정되어 변환기가 있으면 DWG를 그대로 받는다.
     CI에는 변환기가 없고 운영 서버에는 있을 수 있으므로 양쪽 다 검사한다.)
    """
    g = dwg_mod.guidance()
    assert g["message_ko"] and any("가" <= ch <= "힣" for ch in g["message_ko"])
    if g["supported"]:
        assert g["converter"] in ("libredwg", "oda")
        assert "변환" in g["message_ko"]
    else:
        assert "DXF" in g["message_ko"]
        assert g["install_hint_ko"]


def test_dwg_convert_without_converter_raises_guidance(tmp_path, monkeypatch):
    monkeypatch.setattr(dwg_mod, "available_converter", lambda: None)
    p = tmp_path / "x.dwg"
    p.write_bytes(b"AC1027")
    with pytest.raises(dwg_mod.DwgNotSupported) as e:
        dwg_mod.convert_to_dxf(p)
    assert "DXF" in str(e.value)


# ============================================================ API 라우트

@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def test_route_manual_still_works(client):
    r = client.post("/api/ingest/manual", params={"width_mm": 12000, "depth_mm": 9000})
    assert r.status_code == 200
    m = SpaceModel.from_json(r.json()["model"])
    assert m.source_kind == "manual"
    assert m.usable_area_mm2() == 12000 * 9000


def test_route_file_dxf_returns_model(client, tmp_path):
    p = ms.build_rect_dxf(tmp_path / "rect.dxf")
    with p.open("rb") as fh:
        r = client.post("/api/ingest/file", files={"f": ("rect.dxf", fh, "application/dxf")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == "ready"
    assert SpaceModel.from_json(body["model"]).usable_area_mm2() == 12000 * 9000


def test_route_file_dxf_no_units_asks_for_unit(client, tmp_path):
    p = ms.build_no_units_dxf(tmp_path / "nounit.dxf")
    with p.open("rb") as fh:
        r = client.post("/api/ingest/file", files={"f": ("nounit.dxf", fh, "application/dxf")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == "needs_input" and body["needs_input"] == "unit"

    r2 = client.post("/api/ingest/unit", json={"staged_id": body["staged_id"], "unit": "mm"})
    assert r2.status_code == 200, r2.text
    assert SpaceModel.from_json(r2.json()["model"]).usable_area_mm2() == 12000 * 9000


def test_route_file_dwg_returns_guidance_400(client, tmp_path):
    p = tmp_path / "plan.dwg"
    p.write_bytes(b"AC1027")
    with p.open("rb") as fh:
        r = client.post("/api/ingest/file", files={"f": ("plan.dwg", fh, "image/vnd.dwg")})
    assert r.status_code == 400
    assert "DXF" in r.json()["detail"]


def test_route_file_unsupported_extension(client, tmp_path):
    p = tmp_path / "note.txt"
    p.write_text("hello", encoding="utf-8")
    with p.open("rb") as fh:
        r = client.post("/api/ingest/file", files={"f": ("note.txt", fh, "text/plain")})
    assert r.status_code == 400
    assert "지원하지 않는" in r.json()["detail"]


def test_route_image_calibrate_flow(client, tmp_path):
    img, meta = _plan(tmp_path, perspective=False)
    with img.open("rb") as fh:
        r = client.post("/api/ingest/file", files={"f": ("floorplan.png", fh, "image/png")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == "calibration_required"
    sid = body["staged_id"]

    img_r = client.get(body["image_url"])
    assert img_r.status_code == 200 and len(img_r.content) > 0

    r2 = client.post("/api/ingest/calibrate", json={
        "staged_id": sid, "points": meta["points_px"],
        "ref_edge_index": meta["ref_edge_index"], "ref_length_mm": meta["ref_length_mm"]})
    assert r2.status_code == 200, r2.text
    m = SpaceModel.from_json(r2.json()["model"])
    assert m.source_kind == "image"
    assert max(x for x, _ in m.boundary.outline) == meta["expected_mm"][0]
    assert client.get(r2.json()["rectified_url"]).status_code == 200


def test_route_pdf_calibrate_flow(client, tmp_path):
    pdf = ms.build_plan_pdf(tmp_path / "plan.pdf")
    with pdf.open("rb") as fh:
        r = client.post("/api/ingest/file", files={"f": ("plan.pdf", fh, "application/pdf")},
                        data={"dpi": "72"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == "calibration_required" and body["dpi"] == 72
    w, h = body["width_px"], body["height_px"]

    r2 = client.post("/api/ingest/calibrate", json={
        "staged_id": body["staged_id"],
        "points": [[0, 0], [w, 0], [w, h], [0, h]],
        "ref_edge_index": 0, "ref_length_mm": 12000})
    assert r2.status_code == 200, r2.text
    m = SpaceModel.from_json(r2.json()["model"])
    assert m.source_kind == "pdf"
    assert "래스터" in m.scale_note


def test_route_calibrate_bad_points_returns_400(client, tmp_path):
    img, meta = _plan(tmp_path, perspective=False)
    with img.open("rb") as fh:
        body = client.post("/api/ingest/file",
                           files={"f": ("floorplan.png", fh, "image/png")}).json()
    r = client.post("/api/ingest/calibrate", json={
        "staged_id": body["staged_id"],
        "points": [[0, 0], [10, 0], [20, 0], [30, 0]],
        "ref_edge_index": 0, "ref_length_mm": 12000})
    assert r.status_code == 400
    assert "직선" in r.json()["detail"]


def test_route_calibrate_unknown_staged_id(client):
    r = client.post("/api/ingest/calibrate", json={
        "staged_id": "0" * 32, "points": [[0, 0], [1, 0], [1, 1], [0, 1]],
        "ref_edge_index": 0, "ref_length_mm": 1000})
    assert r.status_code == 404

    r2 = client.post("/api/ingest/calibrate", json={
        "staged_id": "../../etc", "points": [[0, 0], [1, 0], [1, 1], [0, 1]],
        "ref_edge_index": 0, "ref_length_mm": 1000})
    assert r2.status_code == 400


def test_route_calibrate_rejects_dxf_upload(client, tmp_path):
    p = ms.build_no_units_dxf(tmp_path / "nounit.dxf")
    with p.open("rb") as fh:
        body = client.post("/api/ingest/file",
                           files={"f": ("nounit.dxf", fh, "application/dxf")}).json()
    r = client.post("/api/ingest/calibrate", json={
        "staged_id": body["staged_id"], "points": [[0, 0], [1, 0], [1, 1], [0, 1]],
        "ref_edge_index": 0, "ref_length_mm": 1000})
    assert r.status_code == 400
    assert "보정" in r.json()["detail"]


def test_route_empty_upload_rejected(client):
    r = client.post("/api/ingest/file", files={"f": ("empty.dxf", b"", "application/dxf")})
    assert r.status_code == 400
    assert "빈 파일" in r.json()["detail"]


def test_route_dwg_guide_endpoint(client):
    r = client.get("/api/ingest/dwg-guide")
    assert r.status_code == 200
    body = r.json()
    assert isinstance(body["supported"], bool)
    assert body["message_ko"]


# ============================================================ 헌법 준수

def test_all_user_facing_messages_are_korean(tmp_path):
    """에러 메시지에 한글이 들어있는지 표본 검사."""
    def has_hangul(s):
        return any("가" <= ch <= "힣" for ch in s)

    with pytest.raises(DxfReadError) as e1:
        read_dxf(tmp_path / "none.dxf")
    with pytest.raises(ImageReadError) as e2:
        read_image(tmp_path / "none.png", [[0, 0]], 0, 1)
    with pytest.raises(PdfReadError) as e3:
        rasterize_pdf(tmp_path / "none.pdf")
    for e in (e1, e2, e3):
        assert has_hangul(str(e.value))


def test_ingest_modules_have_no_design_dimension_constants():
    """설계 치수 매직넘버 금지 — ingest 모듈은 rules에서 수치를 가져오지도 않는다.

    입력 파서는 설계 수치를 쓸 일이 없어야 한다(단위 환산계수만 허용).
    주석·문서화 문자열이 아니라 **실제 코드의 숫자 리터럴**만 본다 —
    문서에 적힌 연도('2026-08-05 개정')를 치수로 잡으면 테스트가 거짓말을 한다.
    """
    import ast
    # 단위 환산계수(물리상수)와 운영 상수만 허용한다.
    # 이름 붙은 상수 정의(_FOO = 200)는 코드가 아니라 설정이므로 통과시킨다.
    # 여기서 잡으려는 것은 식 한가운데 박힌 익명의 치수다.
    allowed = {
        150, 600,   # 기본 DPI · 최대 DPI (래스터 해상도)
        180,        # 변환기 실행 제한시간(초)
        360,        # 원 한 바퀴의 도(度). 단위 상수이지 설계 치수가 아니다
    }
    # 100 이하는 보지 않는다 — 백분율·비율·인덱스다. 설계 치수는 mm 단위라
    # 항상 수백 이상이므로(800·914·1700·2000 …) 이 문턱으로도 충분히 잡힌다.
    named: set[int] = set()
    src_dir = _BACKEND / "app" / "ingest"
    for f in sorted(src_dir.glob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"), filename=str(f))
        for node in ast.walk(tree):
            # X = ... 와 X: dict[...] = ... 를 모두 본다
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                targets, value = [node.target], node.value
            else:
                continue
            names = [t.id for t in targets if isinstance(t, ast.Name)]
            if not names or not all(n.upper() == n for n in names):
                continue
            for sub in ast.walk(value):          # 딕셔너리·튜플 안의 값까지
                if isinstance(sub, ast.Constant) and isinstance(sub.value, (int, float)) \
                        and not isinstance(sub.value, bool):
                    named.add(abs(sub.value))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, (int, float)):
                continue
            if isinstance(node.value, bool):
                continue
            v = abs(node.value)
            if v <= 100:                     # 비율·백분율·인덱스 수준
                continue
            assert v in allowed or v in named, (
                f"{f.name}:{node.lineno} 설계 치수로 보이는 상수 {node.value} — "
                "치수는 data/rules/dialysis_rules_v1.json에만 있어야 합니다.")

def test_ingest_json_sample_metadata_is_consistent(tmp_path):
    meta = ms.build_floorplan_png(tmp_path / "fp.png", perspective=False)
    reloaded = json.loads((tmp_path / "fp_calibration.json").read_text(encoding="utf-8"))
    assert reloaded["points_px"] == meta["points_px"]
    assert len(reloaded["points_px"]) == 4
