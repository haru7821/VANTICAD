"""입력: DXF / PDF / 이미지 / 수기 치수 → SpaceModel.

상태 저장 없음(CLAUDE.md 3절): DB를 쓰지 않는다. 캘리브레이션이 필요한 입력만
OUT_DIR/staged/<id>/ 아래에 원본 + meta.json 으로 잠깐 둔다.

흐름
----
POST /ingest/manual                     직사각형 치수 직접입력 (기존 동작 유지)
POST /ingest/file                       확장자 분기
    .dxf  → 모델 반환, 단위 불명이면 needs_input
    .pdf  → 1페이지 래스터화 후 calibration_required
    .png/.jpg → 원본 그대로 calibration_required
    .dwg  → 변환기(LibreDWG·ODA)가 있으면 DXF로 변환해 처리, 없으면 400 + 안내
POST /ingest/unit                       needs_input(unit) 응답에 대한 사용자 답
POST /ingest/calibrate                  staged 이미지 + 4점 + 기준변 → 모델
GET  /ingest/staged/{id}/image          프런트 배경 표시용 래스터
"""
from __future__ import annotations

import json
import re
import shutil
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.core.config import OUT_DIR, STAGED_TTL_SEC, ensure_out_dir
from app.ingest import dwg as dwg_mod
from app.ingest.dxf_reader import DxfReadError, UNIT_LABELS_KO, read_dxf
from app.ingest.image_reader import ImageReadError, read_image
from app.ingest.pdf_reader import DEFAULT_DPI, PdfReadError, rasterize_pdf
from app.model.space import Boundary, ProjectBrief, SpaceModel

router = APIRouter(tags=["ingest"])

STAGE_DIR = OUT_DIR / "staged"
IMAGE_EXTS = {"png", "jpg", "jpeg"}
SUPPORTED_EXTS = {"dxf", "dwg", "pdf"} | IMAGE_EXTS
_ID_RE = re.compile(r"^[0-9a-f]{32}$")


# ---- staging (파일시스템만 사용, DB 없음) -------------------------------

def sweep_staged(ttl_sec: int | None = None, now: float | None = None) -> int:
    """보존 시간이 지난 업로드 임시폴더를 지운다. 지운 개수를 돌려준다.

    스케줄러를 두지 않는다(CLAUDE.md 3절 — 상태 저장 없음, 서비스 하나). 대신
    새 업로드가 들어올 때 함께 치운다. 업로드가 없으면 쌓일 것도 없다.
    지우다 실패해도 업로드는 계속되어야 하므로 예외를 삼킨다.
    """
    ttl = STAGED_TTL_SEC if ttl_sec is None else ttl_sec
    if ttl <= 0 or not STAGE_DIR.is_dir():
        return 0
    cutoff = (time.time() if now is None else now) - ttl
    removed = 0
    for d in STAGE_DIR.iterdir():
        try:
            if not d.is_dir() or not _ID_RE.match(d.name):
                continue
            if d.stat().st_mtime >= cutoff:
                continue
            shutil.rmtree(d, ignore_errors=True)
            removed += not d.exists()
        except OSError:
            continue
    return removed


def _new_stage() -> tuple[str, Path]:
    ensure_out_dir()
    sweep_staged()
    sid = uuid.uuid4().hex
    d = STAGE_DIR / sid
    d.mkdir(parents=True, exist_ok=True)
    return sid, d


def _stage_dir(staged_id: str) -> Path:
    if not _ID_RE.match(staged_id or ""):
        raise HTTPException(400, "잘못된 업로드 식별자입니다.")
    d = STAGE_DIR / staged_id
    if not d.is_dir():
        raise HTTPException(404, "업로드한 파일을 찾을 수 없습니다. 다시 올려주세요.")
    return d


def _meta(staged_id: str) -> dict:
    d = _stage_dir(staged_id)
    f = d / "meta.json"
    if not f.exists():
        raise HTTPException(404, "업로드 정보를 찾을 수 없습니다. 다시 올려주세요.")
    return json.loads(f.read_text(encoding="utf-8"))


def _write_meta(d: Path, meta: dict) -> None:
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


# ---- 요청 바디 ----------------------------------------------------------

class UnitAnswer(BaseModel):
    staged_id: str
    unit: str = Field(..., description="mm | cm | m | in | ft")
    name: str | None = None


class CalibrateRequest(BaseModel):
    staged_id: str
    points: list[list[float]] = Field(..., description="이미지 픽셀좌표 4점, 순서대로")
    ref_edge_index: int = Field(..., description="기준변 번호 0~3 (점 i → 점 i+1)")
    ref_length_mm: float = Field(..., description="기준변의 실제 길이 (mm)")
    name: str | None = None


# ---- 엔드포인트 ---------------------------------------------------------

@router.post("/ingest/manual")
def ingest_manual(width_mm: int, depth_mm: int, name: str = "무제 프로젝트") -> dict:
    """가장 단순한 입구: 직사각형 치수만 입력받는다. 이것부터 반드시 동작해야 한다."""
    if width_mm <= 0 or depth_mm <= 0:
        raise HTTPException(
            400, "공간 치수는 0보다 커야 합니다. 폭과 깊이를 mm 단위로 입력해 주세요.")
    m = SpaceModel(brief=ProjectBrief(name=name))
    m.boundary = Boundary(outline=[(0, 0), (width_mm, 0), (width_mm, depth_mm), (0, depth_mm)])
    m.source_kind = "manual"
    m.source_name = f"{width_mm}×{depth_mm} mm 직접입력"
    return {"model": m.to_json()}


@router.post("/ingest/file")
async def ingest_file(f: UploadFile = File(...),
                      unit: str | None = Form(default=None),
                      dpi: int = Form(default=DEFAULT_DPI)) -> dict:
    """확장자별로 ingest/*_reader.py 로 분기한다."""
    filename = f.filename or "upload"
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if ext == "dwg" and dwg_mod.available_converter() is None:
        # 변환기가 없으면 종전대로 DXF 저장을 안내한다 (CLAUDE.md §4).
        raise HTTPException(400, dwg_mod.GUIDE_KO + " " + dwg_mod.INSTALL_HINT_KO)
    if ext not in SUPPORTED_EXTS:
        raise HTTPException(400, f"지원하지 않는 형식입니다: .{ext}")

    sid, d = _new_stage()
    src = d / f"source.{ext}"
    try:
        with src.open("wb") as fh:
            shutil.copyfileobj(f.file, fh)
    finally:
        await f.close()
    if src.stat().st_size == 0:
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(400, "빈 파일입니다. 파일을 다시 확인해 주세요.")

    meta = {"staged_id": sid, "ext": ext, "source_name": filename, "path": str(src)}

    if ext in ("dxf", "dwg"):
        _write_meta(d, meta)
        return _dxf_response(sid, src, filename, unit, is_dwg=(ext == "dwg"))

    if ext == "pdf":
        try:
            raster = rasterize_pdf(src, out_png=d / "raster.png", dpi=dpi)
        except PdfReadError as exc:
            raise HTTPException(400, str(exc)) from exc
        meta.update({"image_path": raster["png_path"], "dpi": raster["dpi"],
                     "width_px": raster["width_px"], "height_px": raster["height_px"]})
        _write_meta(d, meta)
        return _calibration_response(sid, meta, raster["message_ko"])

    # 이미지
    try:
        from app.ingest.image_reader import load_image
        img = load_image(src)
    except ImageReadError as exc:
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(400, str(exc)) from exc
    h_px, w_px = img.shape[:2]
    meta.update({"image_path": str(src), "dpi": None, "width_px": int(w_px), "height_px": int(h_px)})
    _write_meta(d, meta)
    return _calibration_response(
        sid, meta,
        f"이미지({w_px}×{h_px} px)를 올렸습니다. 이미지 위에서 4점을 찍고 "
        "한 변의 실제 길이(mm)를 입력해 주세요. 자동 축척 추정은 하지 않습니다.",
    )


def _dxf_response(staged_id: str, path: Path, filename: str, unit: str | None,
                  is_dwg: bool = False) -> dict:
    try:
        r = (dwg_mod.read_dwg(path, unit_hint=unit, name=None) if is_dwg
             else read_dxf(path, unit_hint=unit, name=None))
    except dwg_mod.DwgNotSupported as exc:
        raise HTTPException(400, str(exc)) from exc
    except DxfReadError as exc:
        raise HTTPException(400, str(exc)) from exc
    if isinstance(r, dict):
        return {"state": "needs_input", "staged_id": staged_id, **r}
    return {"state": "ready", "staged_id": staged_id, "source_kind": r.source_kind,
            "source_name": r.source_name, "scale_note": r.scale_note,
            "area_mm2": r.usable_area_mm2(), "model": r.to_json()}


def _calibration_response(staged_id: str, meta: dict, message_ko: str) -> dict:
    return {
        "state": "calibration_required",
        "staged_id": staged_id,
        "source_kind": "pdf" if meta["ext"] == "pdf" else "image",
        "source_name": meta["source_name"],
        "image_url": f"/api/ingest/staged/{staged_id}/image",
        "dpi": meta.get("dpi"),
        "width_px": meta.get("width_px"),
        "height_px": meta.get("height_px"),
        "message_ko": message_ko,
    }


@router.post("/ingest/unit")
def ingest_unit(body: UnitAnswer) -> dict:
    """단위 불명 DXF에 사용자가 단위를 지정한 뒤 다시 읽는다."""
    meta = _meta(body.staged_id)
    if meta.get("ext") not in ("dxf", "dwg"):
        raise HTTPException(400, "단위 지정은 DXF·DWG 업로드에만 적용됩니다.")
    if body.unit not in UNIT_LABELS_KO:
        raise HTTPException(400, f"지원하지 않는 단위입니다: {body.unit}")
    try:
        if meta["ext"] == "dwg":
            r = dwg_mod.read_dwg(meta["path"], unit_hint=body.unit, name=body.name)
        else:
            r = read_dxf(meta["path"], unit_hint=body.unit, name=body.name)
    except dwg_mod.DwgNotSupported as exc:
        raise HTTPException(400, str(exc)) from exc
    except DxfReadError as exc:
        raise HTTPException(400, str(exc)) from exc
    if isinstance(r, dict):  # 방어적 — unit_hint가 있으면 도달하지 않는다
        raise HTTPException(400, r["message_ko"])
    return {"state": "ready", "staged_id": body.staged_id, "source_kind": r.source_kind,
            "source_name": r.source_name, "scale_note": r.scale_note,
            "area_mm2": r.usable_area_mm2(), "model": r.to_json()}


@router.post("/ingest/calibrate")
def ingest_calibrate(body: CalibrateRequest) -> dict:
    """staged 이미지/PDF 래스터 + 4점 + 기준변 실측치 → SpaceModel."""
    meta = _meta(body.staged_id)
    image_path = meta.get("image_path")
    if not image_path or not Path(image_path).exists():
        raise HTTPException(400, "이 업로드는 4점 보정 대상이 아닙니다. (DXF는 보정이 필요 없습니다)")

    d = _stage_dir(body.staged_id)
    extra = ""
    if meta["ext"] == "pdf":
        extra = f"입력: PDF '{meta['source_name']}' 1페이지를 {meta.get('dpi')} DPI로 래스터화."
    try:
        m = read_image(
            image_path, body.points, body.ref_edge_index, body.ref_length_mm,
            name=body.name,
            source_kind="pdf" if meta["ext"] == "pdf" else "image",
            source_name=meta["source_name"],
            extra_note=extra,
            rectified_out=d / "rectified.png",
        )
    except ImageReadError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"state": "ready", "staged_id": body.staged_id, "source_kind": m.source_kind,
            "source_name": m.source_name, "scale_note": m.scale_note,
            "area_mm2": m.usable_area_mm2(),
            "rectified_url": f"/api/ingest/staged/{body.staged_id}/rectified",
            "model": m.to_json()}


@router.get("/ingest/staged/{staged_id}/image")
def staged_image(staged_id: str) -> FileResponse:
    """캔버스 배경으로 깔 원본/래스터 이미지."""
    meta = _meta(staged_id)
    path = meta.get("image_path")
    if not path or not Path(path).exists():
        raise HTTPException(404, "표시할 이미지가 없습니다.")
    return FileResponse(path)


@router.get("/ingest/staged/{staged_id}/rectified")
def staged_rectified(staged_id: str) -> FileResponse:
    """원근보정된 이미지."""
    d = _stage_dir(staged_id)
    path = d / "rectified.png"
    if not path.exists():
        raise HTTPException(404, "보정된 이미지가 없습니다. 먼저 4점 보정을 실행해 주세요.")
    return FileResponse(str(path))


@router.get("/ingest/dwg-guide")
def dwg_guide() -> dict:
    """DWG 안내 문구 (프런트에서 미리 보여줄 때)."""
    return dwg_mod.guidance()
