"""출력: DXF / PDF / 근거 리포트(마크다운).

산출물은 전부 app.core.config.OUT_DIR 아래에 쓴다.
사용자 대면 문구는 한국어, 파일명도 한국어로 내려준다.
"""
from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse

from app.core.config import OUT_DIR, ensure_out_dir
from app.export import dxf_writer, pdf_writer, report
from app.model.space import SpaceModel

router = APIRouter(tags=["export"])

_MARKDOWN = "text/markdown; charset=utf-8"


def _load(model_json: str) -> SpaceModel:
    try:
        return SpaceModel.from_json(model_json)
    except Exception as e:  # noqa: BLE001 — 사용자 입력 파싱 실패는 400으로
        raise HTTPException(400, f"프로젝트 데이터를 읽지 못했습니다: {e}") from e


@router.post("/export/dxf")
def export_dxf(model_json: str = Body(..., embed=True)) -> FileResponse:
    """DXF 도면. 치수선·범례 블록·한글 레이어 설명 포함."""
    m = _load(model_json)
    ensure_out_dir()
    path = OUT_DIR / "layout.dxf"
    dxf_writer.write(m, path)
    return FileResponse(path, media_type="application/dxf",
                        filename="투석실_배치도.dxf")


@router.post("/export/pdf")
def export_pdf(model_json: str = Body(..., embed=True)) -> FileResponse:
    """A3 가로 배치도 PDF. 표제란·치수선·범례·규칙표·면책문구 포함."""
    m = _load(model_json)
    ensure_out_dir()
    path = OUT_DIR / "layout.pdf"
    pdf_writer.write(m, path)
    return FileResponse(path, media_type="application/pdf",
                        filename="투석실_배치도.pdf")


@router.post("/export/report")
def export_report(model_json: str = Body(..., embed=True)) -> PlainTextResponse:
    """근거 리포트(마크다운). 배치 결정 ↔ 규칙 ↔ 출처 ↔ 확실도."""
    m = _load(model_json)
    ensure_out_dir()
    path = OUT_DIR / "report.md"
    report.write(m, path)
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type=_MARKDOWN)


@router.get("/export/report")
def export_report_rules_only() -> PlainTextResponse:
    """배치 없이 규칙집만으로 만든 참고본. 프로젝트를 열기 전에도 볼 수 있다."""
    ensure_out_dir()
    path = OUT_DIR / "report_rules.md"
    report.write(None, path)
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type=_MARKDOWN)
