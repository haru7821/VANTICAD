"""출력(DXF·PDF·근거리포트) 테스트.

핵심 확인 사항
--------------
1. PDF의 한글이 깨지지 않는다 — 실제로 텍스트를 추출해서 대조한다.
2. DXF를 다시 읽었을 때 아이템 수가 모델과 일치하고 DIMENSION이 들어 있다.
3. 고정 면책 문구가 산출물에 그대로 들어 있다.
4. 산출물에 '법정/법적 필수'로 오인될 문구가 없다.
"""
import re
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import pytest
from fastapi.testclient import TestClient

from app.design.autolayout import autolayout
from app.design.rules import load_rules, validate
from app.export import dxf_writer, pdf_writer, report
from app.main import app
from app.model.space import (
    Boundary, ItemKind, Opening, PlacedItem, ProjectBrief, SpaceModel, Zone,
    ZoneKind,
)

FOOTER_KO = (
    "본 도면은 설계 검토용 참고자료이며 인허가 근거로 사용할 수 없습니다. "
    "2026년 현재 국내에는 인공신장실 전용 법정 시설기준이 없습니다."
)
# grade(규범적 강도) × origin(출처 국적)에서 나오는 라벨 전부
_GRADE_LABELS = ("국내 권고", "국내 참고", "해외 참고", "기하 불변식(출처 아님)")


# ---------------------------------------------------------------- 픽스처
def _model(name="한빛병원 인공신장실", w=16000, d=11000, n=24) -> SpaceModel:
    m = SpaceModel(brief=ProjectBrief(name=name, target_station_count=n))
    m.boundary = Boundary(
        outline=[(0, 0), (w, 0), (w, d), (0, d)],
        holes=[[(7000, 5000), (7600, 5000), (7600, 5600), (7000, 5600)]],
    )
    m.openings = [Opening(id="d1", kind="door", start=(1000, 0), end=(2200, 0),
                          swing_mm=1200, is_entrance=True)]
    m.zones = [
        Zone(id="z-iso", kind=ZoneKind.ISOLATION,
             polygon=[(12000, 8000), (w, 8000), (w, d), (12000, d)],
             label_ko="격리 투석실"),
        Zone(id="z-ro", kind=ZoneKind.WATER_TREATMENT,
             polygon=[(0, 8500), (4000, 8500), (4000, d), (0, d)],
             label_ko="수처리실"),
    ]
    m.source_kind = "manual"
    m.source_name = "현장 실측"
    m.scale_note = "직접 치수 입력(실측 16.0 x 11.0 m)"
    return m


@pytest.fixture(scope="module")
def laid_out() -> SpaceModel:
    m = autolayout(_model())
    m.violations = validate(m)
    return m


def _pdf_text(path) -> str:
    import pdfplumber
    with pdfplumber.open(str(path)) as pdf:
        return "\n".join((p.extract_text() or "") for p in pdf.pages)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s)


# ---------------------------------------------------------------- 실측
def test_measure_layout_matches_placement(laid_out):
    meas = report.measure_layout(laid_out)
    assert meas["station_count"] == len(laid_out.stations())
    assert meas["overall_w_mm"] == 16000
    assert meas["overall_d_mm"] == 11000
    assert meas["row_count"] >= 1
    assert meas["counts"]["dialysis_machine"] == sum(
        1 for i in laid_out.items if i.kind is ItemKind.DIALYSIS_MACHINE)


def test_main_aisle_is_measured_not_assumed(laid_out):
    """주통로 폭은 규칙 요구값이 아니라 실제 좌표에서 나와야 한다."""
    meas = report.measure_layout(laid_out)
    aisle = meas["main_aisle"]
    assert aisle is not None
    assert aisle["mm"] > 0
    p1, p2 = aisle["p1"], aisle["p2"]
    assert abs(p2[0] - p1[0]) + abs(p2[1] - p1[1]) == aisle["mm"]


def test_station_pitch_measured(laid_out):
    pitch = report.measure_layout(laid_out)["station_pitch"]
    assert pitch is not None
    assert pitch["mm"] >= 0
    assert pitch["sample_count"] >= 1


def test_measure_empty_model_is_safe():
    meas = report.measure_layout(SpaceModel())
    assert meas["bbox"] is None
    assert meas["station_count"] == 0
    assert meas["main_aisle"] is None


# ---------------------------------------------------------------- PDF
def test_pdf_written(tmp_path, laid_out):
    p = pdf_writer.write(laid_out, tmp_path / "plan.pdf")
    assert p.exists()
    assert p.stat().st_size > 5000
    assert p.read_bytes()[:5] == b"%PDF-"


def test_pdf_korean_survives_extraction(tmp_path, laid_out):
    """한글이 깨지면(tofu) 추출 텍스트에 남지 않는다. 실제로 뽑아서 대조한다."""
    p = pdf_writer.write(laid_out, tmp_path / "plan.pdf")
    text = _norm(_pdf_text(p))
    for needle in ("한빛병원 인공신장실", "적용 규칙 검증표", "범례",
                   "전체 폭", "규칙명", "요구값", "실제값", "판정", "확실도",
                   "투석 스테이션 1개당 최소 바닥면적", "국내 권고", "해외 참고"):
        assert needle in text, f"PDF에서 한글 누락: {needle}"
    hangul = re.findall(r"[가-힣]", text)
    assert len(hangul) > 400, "한글 글자 수가 비정상적으로 적다 — 폰트 깨짐 의심"


def test_pdf_has_verbatim_footer(tmp_path, laid_out):
    p = pdf_writer.write(laid_out, tmp_path / "plan.pdf")
    assert FOOTER_KO in _norm(_pdf_text(p))


def test_pdf_header_has_provenance_and_scale(tmp_path, laid_out):
    p = pdf_writer.write(laid_out, tmp_path / "plan.pdf")
    text = _norm(_pdf_text(p))
    assert "입력 출처" in text
    assert "현장 실측" in text
    assert "축척 근거" in text
    assert re.search(r"축척 1:\d+", text), "축척 표기가 없다"
    assert "작성일" in text


def test_pdf_lists_rules_with_source_and_confidence(tmp_path, laid_out):
    p = pdf_writer.write(laid_out, tmp_path / "plan.pdf")
    text = _norm(_pdf_text(p))
    ids = {r["source_id"] for r in load_rules()["rules"]}
    assert len(ids & set(re.findall(r"[A-Z][A-Z0-9_]{3,}", text))) >= 5
    assert "확인" in text and "추정" in text


def test_pdf_never_claims_legal_requirement(tmp_path, laid_out):
    """등급은 '국내 권고'/'해외 참고' 두 가지뿐이며 법정기준 표기가 없어야 한다."""
    text = _norm(_pdf_text(pdf_writer.write(laid_out, tmp_path / "plan.pdf")))
    for banned in ("법적 필수", "법정 기준", "법적 근거", "의무 사항", "강제 기준",
                   "인허가 가능"):
        assert banned not in text, f"법정기준으로 오인될 문구: {banned}"
    assert "[국내 권고]" in text or "[해외 참고]" in text
    assert not re.search(r"\[(법정|필수|의무)", text)


def test_pdf_scale_ladder_fits():
    """축척은 사다리 값 중 하나이며 실제로 종이에 들어가야 한다."""
    from reportlab.lib.units import mm as MM
    denom = pdf_writer.pick_scale(16000, 11000, 300 * MM, 120 * MM)
    assert denom in pdf_writer.SCALE_STEPS
    assert (16000 / denom) * MM <= 300 * MM
    assert (11000 / denom) * MM <= 120 * MM
    # 더 작은 축척 분모는 들어가지 않아야 한다(가장 큰 축척을 골랐는가)
    smaller = [d for d in pdf_writer.SCALE_STEPS if d < denom]
    for d in smaller:
        assert (16000 / d) * MM > 300 * MM or (11000 / d) * MM > 120 * MM


def test_pdf_handles_boundaryless_model(tmp_path):
    m = SpaceModel(brief=ProjectBrief(name="경계 없음"))
    p = pdf_writer.write(m, tmp_path / "empty.pdf")
    assert p.exists()
    assert FOOTER_KO in _norm(_pdf_text(p))


def test_korean_font_registered():
    f = pdf_writer.register_korean_font()
    assert f["kind"] in ("ttf", "cid")
    assert f["regular"]


# ---------------------------------------------------------------- DXF
def test_dxf_roundtrip_item_count(tmp_path, laid_out):
    """생성한 DXF를 ezdxf로 다시 읽어 아이템 수가 일치하는지."""
    p = dxf_writer.write(laid_out, tmp_path / "plan.dxf")
    info = dxf_writer.read_back(p)
    assert info["item_polylines"] == len(laid_out.items)
    assert info["polylines_per_layer"]["STATION"] == len(laid_out.stations())
    assert info["polylines_per_layer"]["BOUNDARY"] == 1 + len(laid_out.boundary.holes)
    assert info["insunits"] == 4


def test_dxf_has_real_dimension_entities(tmp_path, laid_out):
    p = dxf_writer.write(laid_out, tmp_path / "plan.dxf")
    info = dxf_writer.read_back(p)
    assert info["dimensions"] >= 2, "DIMENSION 엔티티가 없다"

    import ezdxf
    doc = ezdxf.readfile(str(p))
    measured = sorted(round(d.get_measurement())
                      for d in doc.modelspace().query("DIMENSION"))
    assert 16000 in measured and 11000 in measured
    meas = report.measure_layout(laid_out)
    if meas["main_aisle"]:
        assert meas["main_aisle"]["mm"] in measured


def test_dxf_layers_have_korean_descriptions(tmp_path, laid_out):
    p = dxf_writer.write(laid_out, tmp_path / "plan.dxf")
    info = dxf_writer.read_back(p)
    desc = info["layer_descriptions"]
    assert desc["STATION"] and re.search(r"[가-힣]", desc["STATION"])
    assert desc["BOUNDARY"] and re.search(r"[가-힣]", desc["BOUNDARY"])
    assert set(dxf_writer.LAYERS) <= set(info["layers"])


def test_dxf_has_legend_block(tmp_path, laid_out):
    p = dxf_writer.write(laid_out, tmp_path / "plan.dxf")
    info = dxf_writer.read_back(p)
    assert info["has_legend_block"]
    assert info["inserts"] >= 1

    import ezdxf
    doc = ezdxf.readfile(str(p))
    blk = doc.blocks.get(dxf_writer.LEGEND_BLOCK)
    texts = [e.dxf.text for e in blk if e.dxftype() == "TEXT"]
    assert any("범례" in t for t in texts)
    assert any("STATION" in t for t in texts)


def test_dxf_disclaimer_present(tmp_path, laid_out):
    import ezdxf
    p = dxf_writer.write(laid_out, tmp_path / "plan.dxf")
    doc = ezdxf.readfile(str(p))
    texts = " ".join(e.dxf.text for e in doc.modelspace().query("TEXT"))
    assert "설계 검토용 참고자료" in texts
    assert "법적 필수" not in texts


def test_dxf_empty_model(tmp_path):
    m = SpaceModel(brief=ProjectBrief(name="빈 모델"))
    p = dxf_writer.write(m, tmp_path / "empty.dxf")
    info = dxf_writer.read_back(p)
    assert info["item_polylines"] == 0


# ---------------------------------------------------------------- 리포트
def test_report_markdown_structure(laid_out):
    md = report.build_report(laid_out)
    assert md.startswith("# 배치 근거 리포트")
    for section in ("## 1. 배치 요약", "## 2. 배치 결정 ↔ 근거 규칙",
                    "## 3. 규칙 전수 검증표", "## 4. 위반 상세",
                    "## 5. 출처 목록", "## 6. 알려진 공백"):
        assert section in md, f"리포트 섹션 누락: {section}"
    assert FOOTER_KO in md


def test_report_maps_every_decision_to_a_source(laid_out):
    rows = report.decisions(laid_out)
    assert len(rows) >= 10
    sources = load_rules()["sources"]
    for r in rows:
        assert r["source_id"] in sources, f"출처 미정의: {r['basis']}"
        assert r["confidence"] in ("confirmed", "estimated", "unverified", "planning")
        assert r["decision_ko"]
        assert r["verdict"]


def test_report_includes_source_urls(laid_out):
    md = report.build_report(laid_out)
    urls = [u for s in load_rules()["sources"].values() for u in s.get("urls", [])]
    assert urls
    assert sum(1 for u in urls if u in md) >= len(urls) // 2


def test_report_rule_table_covers_all_rules(laid_out):
    rows = report.rule_table(laid_out)
    assert {r["id"] for r in rows} == {r["id"] for r in load_rules()["rules"]}
    assert all(r["grade_ko"] in _GRADE_LABELS for r in rows)
    assert any(r["implemented"] for r in rows)


def test_report_without_model_is_rules_only():
    md = report.build_report(None)
    assert "규칙집 참고본" in md
    assert "## 1. 규칙 전수 검증표" in md
    assert "배치 요약" not in md
    assert FOOTER_KO in md


def test_report_never_claims_legal_requirement(laid_out):
    md = report.build_report(laid_out)
    for banned in ("법적 의무", "법정 필수", "준수 의무", "인허가 가능"):
        assert banned not in md, f"법정기준으로 오인될 문구: {banned}"
    # '법적 필수'는 규칙집 면책문(부정문) 안에서만 등장할 수 있다.
    for hit in re.finditer("법적 필수", md):
        tail = md[hit.end():hit.end() + 40]
        assert "않는다" in tail, "법적 필수를 긍정문으로 쓰고 있다"
    assert all(g in _GRADE_LABELS
               for g in {r["grade_ko"] for r in report.rule_table(laid_out)})


# ---------------------------------------------------------------- API
@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def test_api_export_pdf(client, laid_out):
    r = client.post("/api/export/pdf", json={"model_json": laid_out.to_json()})
    assert r.status_code == 200
    assert r.content[:5] == b"%PDF-"
    assert len(r.content) > 5000


def test_api_export_dxf(client, laid_out):
    r = client.post("/api/export/dxf", json={"model_json": laid_out.to_json()})
    assert r.status_code == 200
    assert b"SECTION" in r.content


def test_api_export_report_post(client, laid_out):
    r = client.post("/api/export/report", json={"model_json": laid_out.to_json()})
    assert r.status_code == 200
    assert "markdown" in r.headers["content-type"]
    assert "배치 결정" in r.text
    assert FOOTER_KO in r.text


def test_api_export_report_get(client):
    r = client.get("/api/export/report")
    assert r.status_code == 200
    assert "규칙 전수 검증표" in r.text


def test_api_export_rejects_bad_json(client):
    r = client.post("/api/export/pdf", json={"model_json": "{not json"})
    assert r.status_code == 400
    assert "프로젝트 데이터를 읽지 못했습니다" in r.json()["detail"]


def test_api_outputs_land_in_out_dir(client, laid_out):
    from app.core.config import OUT_DIR
    client.post("/api/export/pdf", json={"model_json": laid_out.to_json()})
    client.post("/api/export/dxf", json={"model_json": laid_out.to_json()})
    client.post("/api/export/report", json={"model_json": laid_out.to_json()})
    for name in ("layout.pdf", "layout.dxf", "report.md"):
        assert (OUT_DIR / name).exists(), f"산출물 누락: {name}"


# ---------------------------------------------------------------- 규모별 완주
@pytest.mark.parametrize("name,w,d,n", [
    ("소형 8대", 9000, 9000, 8),
    ("중형 24대", 16000, 14000, 24),
    ("대형 40대", 24000, 17000, 40),
])
def test_end_to_end_sizes(tmp_path, name, w, d, n):
    m = autolayout(_model(name=name, w=w, d=d, n=n))
    m.violations = validate(m)
    pdf = pdf_writer.write(m, tmp_path / f"{n}.pdf")
    dxf = dxf_writer.write(m, tmp_path / f"{n}.dxf")
    md = report.build_report(m)
    assert pdf.stat().st_size > 5000
    assert dxf_writer.read_back(dxf)["item_polylines"] == len(m.items)
    assert FOOTER_KO in md
    assert FOOTER_KO in _norm(_pdf_text(pdf))


# ---------------------------------------------------------------- 밴드·출처 국적
def _stub(n_stations: int, water_area_mm2: int | None) -> SpaceModel:
    """스테이션 수와 수처리실 면적만 정확히 통제한 모델.

    autolayout은 대수를 스스로 정하므로 밴드 경계 테스트에는 쓸 수 없다.
    """
    from app.design.rules import footprint
    fp = footprint("dialysis_chair")
    w, dd = int(fp["w_mm"]), int(fp["d_mm"])
    m = SpaceModel(brief=ProjectBrief(name="밴드 시험",
                                      target_station_count=n_stations,
                                      include_water_treatment=True))
    m.boundary = Boundary(outline=[(0, 0), (120000, 0), (120000, 60000), (0, 60000)])
    pitch = w * 3
    m.items = [
        PlacedItem(id=f"st-{i + 1:03d}", kind=ItemKind.STATION_CHAIR,
                   origin=(1000 + i * pitch, 1000), w_mm=w, d_mm=dd)
        for i in range(n_stations)
    ]
    if water_area_mm2 is not None:
        side = 5000
        depth = max(1, water_area_mm2 // side)
        m.zones = [Zone(id="z-ro", kind=ZoneKind.WATER_TREATMENT,
                        polygon=[(0, 40000), (side, 40000),
                                 (side, 40000 + depth), (0, 40000 + depth)],
                        label_ko="수처리실")]
    return m


def test_active_band_picks_band_by_station_count():
    from app.design.rules import rule
    r = rule("WATER_TREATMENT_AREA")
    bands = r["bands"]
    lo, hi = bands[0], bands[-1]
    assert report.active_band(r, int(lo["max_stations"]))["value_mm2"] == lo["value_mm2"]
    assert report.active_band(r, int(hi["min_stations"]))["value_mm2"] == hi["value_mm2"]
    assert report.active_band(r, int(hi["max_stations"]))["value_mm2"] == hi["value_mm2"]


def test_active_band_above_max_downgrades_confidence_and_carries_caveat():
    """BLOCKER 재발 방지: 밴드 밖 규모를 '확인'으로 인쇄하면 안 된다."""
    from app.design.rules import rule
    r = rule("WATER_TREATMENT_AREA")
    over = int(r["bands"][-1]["max_stations"]) + 2
    b = report.active_band(r, over)
    assert b["above_max"] is True
    assert b["confidence"] == r["above_max_band"]["confidence"] == "unverified"
    assert b["caveat_ko"] == r["above_max_band"]["message_ko"]
    # 밴드 라벨(스테이션 N~M개)을 그대로 붙이면 안 된다
    assert "스테이션 11~22개" not in b["value_display"]
    assert not re.search(r"스테이션\s*\d+\s*[~\-–]\s*\d+\s*개", b["value_display"])


def test_active_band_threshold_matches_validator():
    """export의 밴드 선택이 rules.py 검증기와 같은 수치를 쓰는지 행동으로 대조."""
    from app.design.rules import rule
    r = rule("WATER_TREATMENT_AREA")
    for n in (5, 11, 22, 24, 40):
        need = report.active_band(r, n)["value_mm2"]
        short = validate(_stub(n, need - 1_000_000), only=["WATER_TREATMENT_AREA"])
        ok = validate(_stub(n, need + 1_000_000), only=["WATER_TREATMENT_AREA"])
        assert short, f"n={n}: 기준 미달인데 검증기가 통과시켰다 (밴드 불일치)"
        assert not ok, f"n={n}: 기준 충족인데 검증기가 위반을 냈다 (밴드 불일치)"


def test_rule_table_water_row_is_band_aware():
    from app.design.rules import rule
    r = rule("WATER_TREATMENT_AREA")
    over = int(r["bands"][-1]["max_stations"]) + 2
    row = next(x for x in report.rule_table(_stub(over, 10_000_000))
               if x["id"] == "WATER_TREATMENT_AREA")
    assert row["confidence_ko"] == "미확인"
    assert row["above_max_band"] is True
    assert row["caveat_ko"] == r["above_max_band"]["message_ko"]
    assert r["bands"][0]["value_display"] not in row["required"]

    inside = next(x for x in report.rule_table(_stub(5, 10_000_000))
                  if x["id"] == "WATER_TREATMENT_AREA")
    assert inside["above_max_band"] is False
    assert inside["required"] == r["bands"][0]["value_display"]


def test_pdf_prints_above_max_band_caveat(tmp_path):
    """핵심: 밴드 밖 경고가 PDF 텍스트에 실제로 실리는가."""
    from app.design.rules import rule
    r = rule("WATER_TREATMENT_AREA")
    over = int(r["bands"][-1]["max_stations"]) + 2
    m = _stub(over, 10_000_000)
    text = _norm(_pdf_text(pdf_writer.write(m, tmp_path / "band.pdf")))
    assert _norm(r["above_max_band"]["message_ko"]) in text, "PDF에 밴드 경고가 없다"
    assert "미확인" in text
    assert "스테이션 11~22개" not in text


def test_report_prints_above_max_band_caveat():
    from app.design.rules import rule
    r = rule("WATER_TREATMENT_AREA")
    over = int(r["bands"][-1]["max_stations"]) + 2
    md = report.build_report(_stub(over, 10_000_000))
    assert r["above_max_band"]["message_ko"] in md


def test_origin_labels_split_domestic_reference():
    """국내 출처 기반 reference 규칙이 '해외 참고'로 찍히면 안 된다."""
    from app.design.rules import rule
    for rid in ("KR_CORRIDOR_WIDTH", "KR_DOOR_CLEAR_WIDTH",
                "KR_DOOR_FRONT_CLEARANCE", "KR_BED_SPACING_IC"):
        r = rule(rid)
        assert report.grade_label(r["grade"], r["source_id"]) == "국내 참고", rid
    assert report.grade_label("reference", "FGI2018") == "해외 참고"
    assert report.grade_label("recommended", "MOHW2021") == "국내 권고"
    assert report.grade_label("reference", "SELF_EVIDENT") == "기하 불변식(출처 아님)"


def test_origin_labels_reach_the_pdf(tmp_path, laid_out):
    text = _norm(_pdf_text(pdf_writer.write(laid_out, tmp_path / "origin.pdf")))
    assert "[국내 참고] 복도 유효폭" in text
    assert "[해외 참고]" in text
    assert "[해외 참고] 복도 유효폭" not in text


def test_export_does_not_cache_retired_values():
    """폐기된 수치(1,066 mm / station_module_d_mm)를 export가 들고 있지 않은지."""
    import inspect
    from app.export import dxf_writer as dw
    for mod in (report, pdf_writer, dw):
        src = inspect.getsource(mod)
        assert "1066" not in src and "1,066" not in src, mod.__name__
        assert "station_module_d_mm" not in src, mod.__name__
    row = next(r for r in report.rule_table(None)
               if r["id"] == "SIGHTLINE_OBSTRUCTION_HEIGHT")
    assert row["required"] == load_rules()["rules"][
        [x["id"] for x in load_rules()["rules"]].index(
            "SIGHTLINE_OBSTRUCTION_HEIGHT")]["value_display"]
    assert "1,118" in row["required"]
