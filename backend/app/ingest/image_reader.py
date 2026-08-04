"""image_reader — 이미지(사진/스캔) → SpaceModel.

**자동 스케일 추정은 하지 않는다** (CLAUDE.md 8절: 오차 폭탄).
지원하는 유일한 경로:

    사용자가 이미지 위에서 4점을 찍는다 → 그중 한 변의 실제 길이(mm)를 입력한다
    → 원근보정(getPerspectiveTransform) → 직사각형 경계를 가진 SpaceModel

산출 근거(픽셀 길이, mm/px, 결과 치수)는 전부 scale_note에 한국어로 남긴다.
설계 치수 상수는 이 파일에 없다.
"""
from __future__ import annotations

from pathlib import Path
from typing import Sequence

import cv2
import numpy as np
from shapely.geometry import MultiPoint
from shapely.geometry import Polygon as ShapelyPolygon

from app.model.space import Boundary, ProjectBrief, SpaceModel

PointPx = tuple[float, float]

# 기하 퇴화 판정용 임계값 (픽셀). 설계 치수가 아니다.
_MIN_EDGE_PX = 1.0
_MIN_QUAD_AREA_PX2 = 1.0
# 마주보는 변의 픽셀길이 비가 이 값을 넘으면 원근이 심하다고 보고 경고를 붙인다.
_SKEW_WARN_RATIO = 1.05


class ImageReadError(Exception):
    """이미지 캘리브레이션 실패. message는 한국어 사용자 문구."""


def _validate_points(points: Sequence[Sequence[float]]) -> list[PointPx]:
    if points is None:
        raise ImageReadError("기준점이 없습니다. 이미지 위에서 4점을 찍어 주세요.")
    pts = list(points)
    if len(pts) != 4:
        raise ImageReadError(f"기준점은 정확히 4개여야 합니다. (현재 {len(pts)}개)")
    out: list[PointPx] = []
    for i, p in enumerate(pts):
        try:
            x, y = float(p[0]), float(p[1])
        except (TypeError, ValueError, IndexError) as exc:
            raise ImageReadError(f"{i + 1}번째 기준점의 좌표 형식이 올바르지 않습니다.") from exc
        if not (np.isfinite(x) and np.isfinite(y)):
            raise ImageReadError(f"{i + 1}번째 기준점 좌표가 유효하지 않습니다.")
        out.append((x, y))
    return out


def _edge_lengths(pts: list[PointPx]) -> list[float]:
    lens = []
    for i in range(4):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % 4]
        lens.append(float(np.hypot(x2 - x1, y2 - y1)))
    return lens


def _check_quad(pts: list[PointPx]) -> list[float]:
    lens = _edge_lengths(pts)
    for i, L in enumerate(lens):
        if L < _MIN_EDGE_PX:
            raise ImageReadError(
                f"{i + 1}번 변의 길이가 0에 가깝습니다. 4점이 서로 떨어지도록 다시 찍어 주세요."
            )
    # 4점이 한 직선 위에 있으면 볼록껍질 면적이 0이 된다 (자기교차와 구분된다)
    if MultiPoint(pts).convex_hull.area < _MIN_QUAD_AREA_PX2:
        raise ImageReadError("4점이 한 직선 위에 있습니다. 사각형이 되도록 다시 찍어 주세요.")
    poly = ShapelyPolygon(pts)
    if not poly.is_valid:
        raise ImageReadError(
            "선택한 4점이 서로 교차합니다. 사각형의 꼭짓점을 시계(또는 반시계) 순서로 찍어 주세요."
        )
    if poly.area < _MIN_QUAD_AREA_PX2:
        raise ImageReadError("4점이 한 직선 위에 있습니다. 사각형이 되도록 다시 찍어 주세요.")
    return lens


def calibrate_quad(points: Sequence[Sequence[float]], ref_edge_index: int,
                   ref_length_mm: float) -> dict:
    """4점 + 기준변 → 스케일 산출. 이미지 파일 없이도 검증 가능한 순수 계산부."""
    pts = _validate_points(points)
    lens = _check_quad(pts)

    try:
        idx = int(ref_edge_index)
    except (TypeError, ValueError) as exc:
        raise ImageReadError("기준변 번호가 올바르지 않습니다. 0~3 중에서 고르세요.") from exc
    if idx not in (0, 1, 2, 3):
        raise ImageReadError(f"기준변 번호는 0~3이어야 합니다. (입력값 {ref_edge_index})")

    try:
        ref_mm = float(ref_length_mm)
    except (TypeError, ValueError) as exc:
        raise ImageReadError("기준 실측 길이가 숫자가 아닙니다.") from exc
    if not np.isfinite(ref_mm) or ref_mm <= 0:
        raise ImageReadError(f"기준 실측 길이는 0보다 커야 합니다. (입력값 {ref_length_mm})")

    mm_per_px = ref_mm / lens[idx]
    # 마주보는 두 변의 평균으로 직사각형 비율을 잡는다 (원근 왜곡 평균화)
    width_px = (lens[0] + lens[2]) / 2.0
    height_px = (lens[1] + lens[3]) / 2.0
    width_mm = int(round(width_px * mm_per_px))
    height_mm = int(round(height_px * mm_per_px))
    if width_mm <= 0 or height_mm <= 0:
        raise ImageReadError("보정 결과 크기가 0입니다. 기준 길이와 기준점을 확인해 주세요.")

    skew = max(max(lens[0], lens[2]) / min(lens[0], lens[2]),
               max(lens[1], lens[3]) / min(lens[1], lens[3]))

    return {
        "points": pts,
        "edge_lengths_px": lens,
        "skew_ratio": skew,
        "ref_edge_index": idx,
        "ref_length_mm": ref_mm,
        "ref_edge_px": lens[idx],
        "mm_per_px": mm_per_px,
        "width_mm": width_mm,
        "height_mm": height_mm,
        "width_px": width_px,
        "height_px": height_px,
    }


def _scale_note(cal: dict, extra: str = "") -> str:
    i = cal["ref_edge_index"]
    note = (
        f"4점 수동 캘리브레이션: 기준변 #{i} (P{i}→P{(i + 1) % 4}) "
        f"픽셀길이 {cal['ref_edge_px']:.1f} px = 실측 {cal['ref_length_mm']:,.0f} mm "
        f"→ {cal['mm_per_px']:.4f} mm/px. "
        f"원근보정 결과 {cal['width_mm']:,} × {cal['height_mm']:,} mm."
    )
    if cal.get("skew_ratio", 1.0) > _SKEW_WARN_RATIO:
        note += (
            f" ※ 마주보는 변의 픽셀길이 차이가 {(cal['skew_ratio'] - 1) * 100:.0f}%로 큽니다. "
            "기울어진 사진에서는 보정 치수에 오차가 생기므로, 가능하면 정면에서 찍은 "
            "이미지나 DXF 도면을 사용하고 결과 치수를 실측과 대조해 주세요."
        )
    return note + (" " + extra if extra else "")


def rectify_image(image_path: str | Path, cal: dict,
                  out_path: str | Path | None = None) -> Path | None:
    """getPerspectiveTransform으로 원근보정한 래스터를 저장한다(배경 표시용)."""
    if out_path is None:
        return None
    img = load_image(image_path)
    src = np.array(cal["points"], dtype=np.float32)
    w = max(int(round(cal["width_px"])), 1)
    h = max(int(round(cal["height_px"])), 1)
    dst = np.array([(0, 0), (w, 0), (w, h), (0, h)], dtype=np.float32)
    mat = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(img, mat, (w, h))
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(out), warped):
        raise ImageReadError(f"보정 이미지를 저장하지 못했습니다: {out.name}")
    return out


def load_image(image_path: str | Path) -> np.ndarray:
    p = Path(image_path)
    if not p.exists():
        raise ImageReadError(f"이미지 파일을 찾을 수 없습니다: {p.name}")
    img = cv2.imread(str(p), cv2.IMREAD_COLOR)
    if img is None:
        raise ImageReadError(
            f"이미지를 읽지 못했습니다: {p.name} PNG 또는 JPG 파일인지 확인해 주세요."
        )
    return img


def read_image(image_path: str | Path,
               points: Sequence[Sequence[float]],
               ref_edge_index: int,
               ref_length_mm: float,
               name: str | None = None,
               source_kind: str = "image",
               source_name: str | None = None,
               extra_note: str = "",
               rectified_out: str | Path | None = None) -> SpaceModel:
    """이미지 + 4점 + 기준변 실측치 → SpaceModel.

    실패 시 ImageReadError(한국어 메시지).
    """
    p = Path(image_path)
    img = load_image(p)           # 파일 유효성부터 확인
    h_px, w_px = img.shape[:2]

    cal = calibrate_quad(points, ref_edge_index, ref_length_mm)
    for i, (x, y) in enumerate(cal["points"]):
        if not (-1 <= x <= w_px + 1 and -1 <= y <= h_px + 1):
            raise ImageReadError(
                f"{i + 1}번째 기준점이 이미지 밖에 있습니다. "
                f"(이미지 크기 {w_px}×{h_px} px)"
            )

    if rectified_out is not None:
        rectify_image(p, cal, rectified_out)

    W, H = cal["width_mm"], cal["height_mm"]
    m = SpaceModel(brief=ProjectBrief(name=name or p.stem))
    m.boundary = Boundary(outline=[(0, 0), (W, 0), (W, H), (0, H)])
    m.source_kind = source_kind          # "image" 또는 PDF 래스터 경유 시 "pdf"
    m.source_name = source_name or p.name
    m.scale_note = _scale_note(cal, extra_note)
    return m
