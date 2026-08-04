"""출력: DXF / PDF."""
from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import FileResponse
from app.core.config import OUT_DIR
from app.export import dxf_writer
from app.model.space import SpaceModel

router = APIRouter(tags=["export"])


@router.post("/export/dxf")
def export_dxf(model_json: str = Body(..., embed=True)) -> FileResponse:
    m = SpaceModel.from_json(model_json)
    path = OUT_DIR / "layout.dxf"
    dxf_writer.write(m, path)
    return FileResponse(path, filename="투석실_배치도.dxf")


@router.post("/export/pdf")
def export_pdf(model_json: str = Body(..., embed=True)):
    raise HTTPException(501, "PDF 내보내기 미구현 (export/pdf_writer.py)")
