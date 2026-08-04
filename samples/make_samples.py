"""테스트용 샘플 입력 생성기.

    python samples/make_samples.py

여기 나오는 숫자는 **입력 도면의 기하(테스트 픽스처)** 이지 설계 기준 수치가 아니다.
설계 치수는 전부 data/rules/dialysis_rules_v1.json에서만 온다(CLAUDE.md 2절).
각 함수는 테스트에서 임시 디렉터리에 직접 호출할 수 있도록 경로를 인자로 받는다.
"""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import ezdxf
import numpy as np

SAMPLES_DIR = Path(__file__).resolve().parent

# ---- 픽스처 기하 (mm) — 설계 기준 아님 ---------------------------------
ROOM_W_MM = 12_000
ROOM_D_MM = 9_000
COLUMN_MM = 400
COLUMN_INSET_MM = 2_500
LSHAPE_NOTCH_W_MM = 4_000
LSHAPE_NOTCH_D_MM = 3_000

INSUNITS_MM = 4
INSUNITS_UNSET = 0
WALL_LAYER = "A-WALL"
COLUMN_LAYER = "S-COLS"


def _new_doc(insunits: int):
    doc = ezdxf.new(setup=True)
    doc.header["$INSUNITS"] = insunits
    return doc


def _ensure_layer(doc, name: str, color: int = 7):
    if name not in doc.layers:
        doc.layers.add(name, color=color)


def _add_closed(msp, pts, layer: str):
    msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer})


def build_rect_dxf(path: Path, w: int = ROOM_W_MM, d: int = ROOM_D_MM,
                   insunits: int = INSUNITS_MM, layer: str = WALL_LAYER,
                   origin: tuple[float, float] = (0.0, 0.0)) -> Path:
    """단순 직사각형 1개."""
    doc = _new_doc(insunits)
    _ensure_layer(doc, layer)
    ox, oy = origin
    _add_closed(doc.modelspace(),
                [(ox, oy), (ox + w, oy), (ox + w, oy + d), (ox, oy + d)], layer)
    doc.saveas(str(path))
    return Path(path)


def build_with_columns_dxf(path: Path, w: int = ROOM_W_MM, d: int = ROOM_D_MM,
                           col: int = COLUMN_MM, inset: int = COLUMN_INSET_MM) -> Path:
    """직사각형 + 기둥 4개(holes)."""
    doc = _new_doc(INSUNITS_MM)
    _ensure_layer(doc, WALL_LAYER)
    _ensure_layer(doc, COLUMN_LAYER, color=1)
    msp = doc.modelspace()
    _add_closed(msp, [(0, 0), (w, 0), (w, d), (0, d)], WALL_LAYER)
    for cx in (inset, w - inset):
        for cy in (inset, d - inset):
            _add_closed(msp, [(cx, cy), (cx + col, cy), (cx + col, cy + col), (cx, cy + col)],
                        COLUMN_LAYER)
    doc.saveas(str(path))
    return Path(path)


def build_lshape_dxf(path: Path, w: int = ROOM_W_MM, d: int = ROOM_D_MM,
                     nw: int = LSHAPE_NOTCH_W_MM, nd: int = LSHAPE_NOTCH_D_MM) -> Path:
    """우상단이 잘린 L자 경계 (배치엔진 한계 테스트용)."""
    doc = _new_doc(INSUNITS_MM)
    _ensure_layer(doc, WALL_LAYER)
    pts = [(0, 0), (w, 0), (w, d - nd), (w - nw, d - nd), (w - nw, d), (0, d)]
    _add_closed(doc.modelspace(), pts, WALL_LAYER)
    doc.saveas(str(path))
    return Path(path)


def build_no_units_dxf(path: Path, w: int = ROOM_W_MM, d: int = ROOM_D_MM) -> Path:
    """$INSUNITS = 0 — needs_input(unit) 경로 테스트용."""
    return build_rect_dxf(path, w=w, d=d, insunits=INSUNITS_UNSET)


def build_inch_dxf(path: Path, w: float = 120.0, d: float = 90.0) -> Path:
    """$INSUNITS = 1(inch) — 단위 환산 테스트용."""
    return build_rect_dxf(path, w=w, d=d, insunits=1)


def build_open_polyline_dxf(path: Path) -> Path:
    """닫힌 폴리라인이 하나도 없는 DXF — 실패 경로 테스트용."""
    doc = _new_doc(INSUNITS_MM)
    _ensure_layer(doc, WALL_LAYER)
    doc.modelspace().add_lwpolyline(
        [(0, 0), (ROOM_W_MM, 0), (ROOM_W_MM, ROOM_D_MM)],
        close=False, dxfattribs={"layer": WALL_LAYER})
    doc.saveas(str(path))
    return Path(path)


def build_wall_layer_priority_dxf(path: Path) -> Path:
    """WALL 레이어 폴리곤보다 더 큰 비-WALL 폴리곤이 있는 DXF.

    레이어 우선 규칙이 면적 규칙을 이기는지 확인한다.
    """
    doc = _new_doc(INSUNITS_MM)
    _ensure_layer(doc, WALL_LAYER)
    _ensure_layer(doc, "A-ANNO-TTLB", color=2)
    msp = doc.modelspace()
    big = ROOM_W_MM * 2
    _add_closed(msp, [(0, 0), (big, 0), (big, big), (0, big)], "A-ANNO-TTLB")  # 도면틀
    _add_closed(msp, [(0, 0), (ROOM_W_MM, 0), (ROOM_W_MM, ROOM_D_MM), (0, ROOM_D_MM)], WALL_LAYER)
    doc.saveas(str(path))
    return Path(path)


# ---- 이미지 ------------------------------------------------------------

def _draw_plan(w_px: int, h_px: int, margin: int,
               aspect: float) -> tuple[np.ndarray, list[tuple[int, int]]]:
    """정투영 평면도를 그린다. 방 네 모서리의 픽셀좌표를 함께 돌려준다.

    그려지는 사각형은 실제 방의 가로세로비(aspect = 가로/세로)를 지킨다.
    지키지 않으면 캘리브레이션 결과가 실제 치수와 달라져 테스트가 무의미해진다.
    """
    img = np.full((h_px, w_px, 3), 245, dtype=np.uint8)
    avail_w, avail_h = w_px - 2 * margin, h_px - 2 * margin
    if avail_w / avail_h > aspect:
        box_h = avail_h
        box_w = int(round(box_h * aspect))
    else:
        box_w = avail_w
        box_h = int(round(box_w / aspect))
    x0 = (w_px - box_w) // 2
    y0 = (h_px - box_h) // 2
    x1, y1 = x0 + box_w, y0 + box_h
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    cv2.rectangle(img, (x0, y0), (x1, y1), (30, 30, 30), 6)
    # 내부 기둥 4개
    span_x, span_y = x1 - x0, y1 - y0
    for fx in (0.25, 0.75):
        for fy in (0.3, 0.7):
            cx, cy = int(x0 + span_x * fx), int(y0 + span_y * fy)
            s = max(span_x // 40, 4)
            cv2.rectangle(img, (cx - s, cy - s), (cx + s, cy + s), (60, 60, 60), -1)
    # 상단 벽의 출입구 표시
    door_x = int(x0 + span_x * 0.45)
    cv2.line(img, (door_x, y0), (door_x + span_x // 10, y0), (245, 245, 245), 8)
    return img, corners


def build_floorplan_png(path: Path, w_px: int = 1200, h_px: int = 900,
                        perspective: bool = True,
                        room_w_mm: int = ROOM_W_MM, room_d_mm: int = ROOM_D_MM) -> dict:
    """4점 캘리브레이션 테스트용 합성 평면 이미지.

    perspective=True면 사진처럼 원근 왜곡을 준다. 방 모서리 4점의 픽셀좌표와
    윗변의 실제 길이(mm)를 사이드카 JSON으로 남겨 테스트가 그대로 쓰게 한다.
    """
    margin = min(w_px, h_px) // 10
    img, corners = _draw_plan(w_px, h_px, margin, aspect=room_w_mm / room_d_mm)

    if perspective:
        src = np.array([(0, 0), (w_px, 0), (w_px, h_px), (0, h_px)], dtype=np.float32)
        dx, dy = w_px * 0.06, h_px * 0.03
        dst = np.array([(dx, dy * 0.5), (w_px - dx * 0.4, 0.0),
                        (float(w_px), h_px - dy), (dx * 0.3, float(h_px))], dtype=np.float32)
        mat = cv2.getPerspectiveTransform(src, dst)
        img = cv2.warpPerspective(img, mat, (w_px, h_px), borderValue=(255, 255, 255))
        pts = cv2.perspectiveTransform(
            np.array([corners], dtype=np.float32), mat)[0]
        corners = [(float(x), float(y)) for x, y in pts]
    else:
        corners = [(float(x), float(y)) for x, y in corners]

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(path), img):
        raise RuntimeError(f"이미지 저장 실패: {path}")

    meta = {
        "image": path.name,
        "points_px": [[round(x, 2), round(y, 2)] for x, y in corners],
        "point_order_note": "좌상 → 우상 → 우하 → 좌하 (변 0 = 윗변)",
        "ref_edge_index": 0,
        "ref_length_mm": room_w_mm,
        "expected_mm": [room_w_mm, room_d_mm],
        "note_ko": "합성 평면 이미지. 자동 축척 추정은 하지 않으며 이 4점으로만 보정한다.",
    }
    (path.parent / (path.stem + "_calibration.json")).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def build_plan_pdf(path: Path, room_w_mm: int = ROOM_W_MM, room_d_mm: int = ROOM_D_MM) -> Path:
    """PDF 래스터화 경로 테스트용 A3 가로 평면 PDF."""
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.lib.units import mm as MM
    from reportlab.pdfgen import canvas as rl_canvas

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    page_w, page_h = landscape(A3)
    c = rl_canvas.Canvas(str(path), pagesize=(page_w, page_h))
    scale = 1 / 100.0                      # 축척 1:100 (도면 축척, 설계 기준 아님)
    w_pt = room_w_mm * scale * MM
    d_pt = room_d_mm * scale * MM
    x0 = (page_w - w_pt) / 2
    y0 = (page_h - d_pt) / 2
    c.setLineWidth(2)
    c.rect(x0, y0, w_pt, d_pt)
    c.setLineWidth(1)
    for fx in (0.25, 0.75):
        for fy in (0.3, 0.7):
            s = 4 * MM * scale * 100 / 100
            c.rect(x0 + w_pt * fx, y0 + d_pt * fy, s, s, fill=1)
    c.setFont("Helvetica", 9)
    c.drawString(x0, y0 - 14, f"PLAN 1:100  {room_w_mm} x {room_d_mm} mm")
    c.showPage()
    c.save()
    return path


# ---- 엔트리포인트 -------------------------------------------------------

def main(out_dir: Path = SAMPLES_DIR) -> list[Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    made: list[Path] = []
    made.append(build_rect_dxf(out_dir / "rect_12x9.dxf"))
    made.append(build_with_columns_dxf(out_dir / "with_columns.dxf"))
    made.append(build_lshape_dxf(out_dir / "lshape.dxf"))
    made.append(build_no_units_dxf(out_dir / "no_units.dxf"))
    made.append(build_inch_dxf(out_dir / "rect_inches.dxf"))
    made.append(build_wall_layer_priority_dxf(out_dir / "wall_layer_priority.dxf"))
    made.append(build_open_polyline_dxf(out_dir / "open_polyline.dxf"))

    meta = build_floorplan_png(out_dir / "floorplan.png")
    made.append(out_dir / "floorplan.png")
    made.append(out_dir / "floorplan_calibration.json")
    made.append(build_plan_pdf(out_dir / "plan_a3.pdf"))

    print(f"샘플 생성 위치: {out_dir}")
    for p in made:
        print(f"  {p.name:<28} {p.stat().st_size:>8,} bytes")
    print("floorplan.png 캘리브레이션 기준점:",
          json.dumps(meta["points_px"], ensure_ascii=False),
          f"기준변 #{meta['ref_edge_index']} = {meta['ref_length_mm']} mm")
    return made


if __name__ == "__main__":
    main()
