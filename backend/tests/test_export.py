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
    Boundary, ItemKind, Opening, ProjectBrief, SpaceModel, Zone, ZoneKind,
)

FOOTER_KO = (
    "본 도면은 설계 검토용 참고자료이며 인허가 근거로 사용할 수 없습니다. "
    "2026년 현재 국내에는 인공신장실 전용 법정 시설기준이 없습니다."
)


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
    assert all(r["grade_ko"] in ("국내 권고", "해외 참고") for r in rows)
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
    assert all(g in ("국내 권고", "해외 참고")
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
