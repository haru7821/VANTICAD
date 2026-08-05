"""pdf_reader — PDF 1페이지를 래스터화만 한다.

벡터 선분 파싱은 오늘 범위 밖(CLAUDE.md 8절). pypdfium2로 PNG를 만든 뒤에는
image_reader와 완전히 같은 경로(4점 수동 캘리브레이션)를 탄다.

프런트가 배경으로 깔 수 있도록 PNG 경로와 사용한 DPI를 함께 돌려준다.
설계 치수 상수는 이 파일에 없다. DPI는 래스터 해상도이지 설계 수치가 아니다.
"""
from __future__ import annotations

from pathlib import Path
from typing import Sequence

import pypdfium2 as pdfium

from app.core.config import OUT_DIR, ensure_out_dir
from app.ingest.image_reader import ImageReadError, read_image
from app.model.space import SpaceModel

DEFAULT_DPI = 150          # 화면 표시·클릭 정밀도 절충값 (래스터 해상도)
PDF_POINTS_PER_INCH = 72.0  # PDF 사용자 단위 정의 (물리 상수)
_MAX_DPI = 600


class PdfReadError(Exception):
    """PDF 처리 실패. message는 한국어 사용자 문구."""


def rasterize_pdf(pdf_path: str | Path, out_png: str | Path | None = None,
                  dpi: int = DEFAULT_DPI, page_index: int = 0) -> dict:
    """PDF 1페이지를 PNG로 래스터화.

    반환: {"png_path", "dpi", "width_px", "height_px", "page_count",
           "page_width_pt", "page_height_pt", "message_ko"}
    """
    p = Path(pdf_path)
    if not p.exists():
        raise PdfReadError(f"PDF 파일을 찾을 수 없습니다: {p.name}")
    try:
        dpi_i = int(dpi)
    except (TypeError, ValueError) as exc:
        raise PdfReadError(f"DPI 값이 올바르지 않습니다: {dpi}") from exc
    if not (1 <= dpi_i <= _MAX_DPI):
        raise PdfReadError(f"DPI는 1~{_MAX_DPI} 범위여야 합니다. (입력값 {dpi})")

    try:
        doc = pdfium.PdfDocument(str(p))
    except Exception as exc:
        raise PdfReadError(
            f"PDF를 열지 못했습니다: {p.name} ({exc}) 암호가 걸려 있지 않은지 확인해 주세요."
        ) from exc

    try:
        n_pages = len(doc)
        if n_pages == 0:
            raise PdfReadError(f"페이지가 없는 PDF입니다: {p.name}")
        if not (0 <= page_index < n_pages):
            raise PdfReadError(f"{page_index + 1}페이지가 없습니다. (총 {n_pages}페이지)")
        page = doc[page_index]
        pw, ph = float(page.get_width()), float(page.get_height())
        try:
            bitmap = page.render(scale=dpi_i / PDF_POINTS_PER_INCH)
            pil = bitmap.to_pil()
        except Exception as exc:
            raise PdfReadError(f"PDF 페이지를 이미지로 변환하지 못했습니다: {p.name} ({exc})") from exc

        out = Path(out_png) if out_png else (
            ensure_out_dir() / f"{p.stem}_p{page_index + 1}_{dpi_i}dpi.png")
        out.parent.mkdir(parents=True, exist_ok=True)
        pil.convert("RGB").save(str(out))
    finally:
        doc.close()

    return {
        "png_path": str(out),
        "dpi": dpi_i,
        "width_px": pil.width,
        "height_px": pil.height,
        "page_count": n_pages,
        "page_width_pt": pw,
        "page_height_pt": ph,
        "message_ko": (
            f"PDF 1페이지를 {dpi_i} DPI로 이미지화했습니다 "
            f"({pil.width}×{pil.height} px). "
            "이미지 위에서 4점을 찍고 한 변의 실제 길이(mm)를 입력해 주세요."
        ),
    }


def read_pdf(pdf_path: str | Path,
             points: Sequence[Sequence[float]],
             ref_edge_index: int,
             ref_length_mm: float,
             dpi: int = DEFAULT_DPI,
             name: str | None = None,
             png_path: str | Path | None = None,
             rectified_out: str | Path | None = None) -> SpaceModel:
    """PDF → 래스터 → 4점 캘리브레이션 → SpaceModel (image_reader와 동일 경로).

    이미 래스터화한 PNG가 있으면 png_path로 넘겨 재래스터화를 건너뛴다.
    """
    p = Path(pdf_path)
    if png_path is not None and Path(png_path).exists():
        png = Path(png_path)
        note = f"입력: PDF '{p.name}' 1페이지 래스터."
    else:
        raster = rasterize_pdf(p, out_png=png_path, dpi=dpi)
        png = Path(raster["png_path"])
        note = f"입력: PDF '{p.name}' 1페이지를 {raster['dpi']} DPI로 래스터화."

    try:
        return read_image(
            png, points, ref_edge_index, ref_length_mm,
            name=name or p.stem,
            source_kind="pdf",
            source_name=p.name,
            extra_note=note,
            rectified_out=rectified_out,
        )
    except ImageReadError as exc:
        raise PdfReadError(str(exc)) from exc
