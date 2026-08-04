"""입력: DXF / PDF / 이미지 / 수기 치수 → SpaceModel."""
from fastapi import APIRouter, HTTPException, UploadFile, File
from app.model.space import SpaceModel, Boundary, ProjectBrief

router = APIRouter(tags=["ingest"])


@router.post("/ingest/manual")
def ingest_manual(width_mm: int, depth_mm: int, name: str = "무제 프로젝트") -> dict:
    """가장 단순한 입구: 직사각형 치수만 입력받는다. 이것부터 반드시 동작해야 한다."""
    m = SpaceModel(brief=ProjectBrief(name=name))
    m.boundary = Boundary(outline=[(0, 0), (width_mm, 0), (width_mm, depth_mm), (0, depth_mm)])
    m.source_kind = "manual"
    m.source_name = f"{width_mm}×{depth_mm} mm 직접입력"
    return {"model": m.to_json()}


@router.post("/ingest/file")
async def ingest_file(f: UploadFile = File(...)) -> dict:
    """TODO(Claude Code): 확장자별로 ingest/*_reader.py 로 분기."""
    ext = (f.filename or "").lower().rsplit(".", 1)[-1]
    if ext == "dwg":
        raise HTTPException(400, "DWG는 직접 읽지 못합니다. CAD에서 DXF로 저장 후 올려주세요.")
    if ext not in {"dxf", "pdf", "png", "jpg", "jpeg"}:
        raise HTTPException(400, f"지원하지 않는 형식입니다: .{ext}")
    raise HTTPException(501, f".{ext} 파서가 아직 구현되지 않았습니다. (ingest/{ext}_reader.py)")
