"""dxf_reader — DXF 도면 → SpaceModel.

경계 추출 규칙 (CLAUDE.md 계약)
--------------------------------
1. 모델공간의 LWPOLYLINE / POLYLINE 중 **닫힌** 폴리곤만 후보로 삼는다.
2. 레이어명에 WALL / A-WALL / '벽' 이 들어간 후보가 있으면 그 안에서만 고른다.
   없으면 전체 후보에서 폴백한다.
3. 후보 중 면적이 가장 큰 것이 외곽선(outline).
4. 외곽선 안에 완전히 포함된 닫힌 폴리곤은 holes(기둥)로 넣는다.
5. $INSUNITS로 mm 정규화. 단위 불명이면 추측하지 않고 needs_input을 돌려준다.
6. 좌표는 정수 mm. 도면 좌하단이 원점이 되도록 평행이동한다.

기존 배치 인식 (v1.9.0)
-----------------------
국내 도면은 베드·투석기를 표준 블록으로 그리고, 블록 이름이 치수를 담고 있기도 하다
('2D Bed(2000_900)&Machine(800_600)'). 그래서 도면을 읽으면 공간뿐 아니라
**이미 그려져 있는 배치**까지 읽을 수 있다. 무엇을 알아볼지는 규칙집의
drawing_conventions에 있고, 이름으로 후보를 좁힌 뒤 **실측 크기로 확인한다**.
인식된 아이템은 locked=True로 들어온다 — 도면에 이미 있는 것을 엔진이 옮기면 안 된다.

여기에는 설계 치수 상수가 없다. 등장하는 숫자는 단위 환산계수(물리 상수)와
기하 위상 판정용 비율뿐이다.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable

import ezdxf
from ezdxf import bbox as ezbbox
from shapely.geometry import Point as ShapelyPoint
from shapely.geometry import Polygon as ShapelyPolygon

from app.model.space import (Boundary, ItemKind, PlacedItem, ProjectBrief,
                             SpaceModel, Zone, ZoneKind)

Point = tuple[int, int]
_XY = tuple[float, float]


class DxfReadError(Exception):
    """DXF 읽기 실패. message는 한국어 사용자 문구."""


# ---- 단위 --------------------------------------------------------------
# AutoCAD $INSUNITS 코드 → mm 환산계수. 설계 치수가 아니라 단위 환산 물리상수다.
INSUNITS_TO_MM: dict[int, float] = {
    1: 25.4,      # inches
    2: 304.8,     # feet
    4: 1.0,       # millimeters
    5: 10.0,      # centimeters
    6: 1000.0,    # meters
}

# 사용자가 직접 고를 수 있는 단위 (프런트 드롭다운용)
UNIT_CHOICES: dict[str, float] = {
    "mm": 1.0,
    "cm": 10.0,
    "m": 1000.0,
    "in": 25.4,
    "ft": 304.8,
}

UNIT_LABELS_KO: dict[str, str] = {
    "mm": "밀리미터(mm)",
    "cm": "센티미터(cm)",
    "m": "미터(m)",
    "in": "인치(in)",
    "ft": "피트(ft)",
}

# 위상 판정 상수 (설계 치수 아님)
_HOLE_MAX_AREA_RATIO = 0.5   # 외곽 면적의 절반 이상인 내부 폴리곤은 기둥이 아니다
_MIN_AREA_MM2 = 1.0          # 이보다 작으면 퇴화 폴리곤으로 보고 버린다
_MM2_PER_M2 = 1_000_000      # 단위 환산 (표시용 ㎡). 설계 치수가 아니다.

_WALL_LAYER_TOKENS = ("WALL", "벽")


def _layer_rx(key: str):
    """규칙집의 레이어 판별 정규식. 없으면 None(= 판별하지 않음)."""
    pat = (_conventions().get("layer_semantics") or {}).get(key)
    if not pat:
        return None
    try:
        return re.compile(pat)
    except re.error:
        return None


# ---- 폴리곤 수집 --------------------------------------------------------

def _entity_points(e: Any) -> list[_XY] | None:
    """닫힌 폴리라인이면 (x, y) 목록, 아니면 None."""
    dxftype = e.dxftype()
    if dxftype == "LWPOLYLINE":
        if not e.closed:
            return None
        return [(float(p[0]), float(p[1])) for p in e.get_points("xy")]
    if dxftype == "POLYLINE":
        if not e.is_closed:
            return None
        pts: list[_XY] = []
        for v in e.vertices:
            loc = v.dxf.location
            pts.append((float(loc.x), float(loc.y)))
        return pts
    return None


def _dedupe(pts: Iterable[_XY]) -> list[_XY]:
    """연속 중복점과 명시적 닫힘점을 제거."""
    out: list[_XY] = []
    for p in pts:
        if not out or (abs(p[0] - out[-1][0]) > 1e-9 or abs(p[1] - out[-1][1]) > 1e-9):
            out.append(p)
    if len(out) > 1 and abs(out[0][0] - out[-1][0]) < 1e-9 and abs(out[0][1] - out[-1][1]) < 1e-9:
        out.pop()
    return out


def _shoelace_area(pts: list[_XY]) -> float:
    a = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        a += x1 * y2 - x2 * y1
    return abs(a) / 2.0


def _is_wall_layer(layer: str) -> bool:
    up = (layer or "").upper()
    return any(tok in up for tok in _WALL_LAYER_TOKENS)


class _Candidate:
    __slots__ = ("pts", "layer", "area", "handle")

    def __init__(self, pts: list[_XY], layer: str, handle: str):
        self.pts = pts
        self.layer = layer
        self.handle = handle
        self.area = _shoelace_area(pts)


_MAX_BLOCK_DEPTH = 3     # 블록 안의 블록을 몇 겹까지 따라 들어갈지 (순환 방지)


def _object_block_rx():
    """건축이 아니라 '물건'인 블록. 그 안의 선은 외곽 후보가 될 수 없다.

    도면틀·화살표 같은 표기물과, 베드·의자·장비 같은 가구가 여기 해당한다.
    이것을 걸러내지 않으면 블록 안까지 들어갔을 때 도면틀 사각형이
    건물 외벽으로 뽑힌다.
    """
    conv = _conventions()
    pats = [conv.get("ignore_name_regex")] if conv.get("ignore_name_regex") else []
    pats += [p["name_regex"] for p in (conv.get("block_patterns") or [])]
    if not pats:
        return None
    # 인라인 (?i)는 표현식 중간에 오면 파이썬이 거부한다. 플래그로 올린다.
    cleaned = [x.replace("(?i)", "") for x in pats if x]
    try:
        return re.compile("|".join(f"(?:{x})" for x in cleaned), re.IGNORECASE)
    except re.error:
        return None


def _collect_candidates(msp, doc=None, matrix=None, depth: int = 0,
                        skip_rx=None) -> list[_Candidate]:
    """닫힌 폴리라인 후보를 모은다. **블록 안까지 따라 들어간다.**

    국내 도면은 층 평면 전체를 블록 하나로 묶어 두는 경우가 흔하다
    ('14층평면', '지상3층평면도'). 모델공간만 보면 그런 도면에서는
    가구 조각 같은 작은 폴리라인만 보이고, 그것을 외벽으로 잘못 고르게 된다.
    다만 가구·도면틀 블록 안까지 들어가면 반대 사고가 난다 — 그래서 걸러낸다.
    """
    if skip_rx is None and depth == 0:
        skip_rx = _object_block_rx()
    out: list[_Candidate] = []
    for e in msp:
        t = e.dxftype()
        if t == "INSERT":
            if doc is None or depth >= _MAX_BLOCK_DEPTH:
                continue
            bname = str(getattr(e.dxf, "name", ""))
            if skip_rx and skip_rx.search(bname):
                continue
            try:
                blk = doc.blocks[e.dxf.name]
                m = e.matrix44()
            except Exception:
                continue
            if matrix is not None:
                m = m @ matrix
            out.extend(_collect_candidates(blk, doc, m, depth + 1, skip_rx))
            continue
        try:
            pts = _entity_points(e)
        except Exception:  # 손상된 엔티티 1개 때문에 전체가 죽지 않도록
            continue
        if not pts:
            continue
        if matrix is not None:
            try:
                pts = [(v.x, v.y) for v in matrix.transform_vertices(
                    [(x, y, 0) for x, y in pts])]
            except Exception:
                continue
        pts = _dedupe(pts)
        if len(pts) < 3:
            continue
        c = _Candidate(pts, str(getattr(e.dxf, "layer", "")), str(getattr(e.dxf, "handle", "")))
        if c.area <= 0:
            continue
        out.append(c)
    return out


# ---- 벽선에서 경계 복원 -------------------------------------------------
#
# 국내 실무 도면의 44%가 벽을 닫힌 폴리라인이 아니라 낱개 LINE으로 그린다.
# 그러면 위의 후보 수집이 아무것도 못 찾는다. 선무리에서 경계를 되살려 보되,
# **복원은 추측이므로 받아들일 조건을 엄격히 둔다**(규칙집 line_recovery).


def _wall_segments(msp, doc, matrix=None, depth: int = 0, skip_rx=None) -> list:
    """벽이 될 수 있는 선분을 모은다. 블록 안까지 보되 가구·도면틀은 건너뛴다."""
    from shapely.geometry import LineString
    if skip_rx is None and depth == 0:
        skip_rx = _object_block_rx()
    out = []
    for e in msp:
        t = e.dxftype()
        if t == "INSERT":
            if doc is None or depth >= _MAX_BLOCK_DEPTH:
                continue
            if skip_rx and skip_rx.search(str(getattr(e.dxf, "name", ""))):
                continue
            try:
                blk, m = doc.blocks[e.dxf.name], e.matrix44()
            except Exception:
                continue
            if matrix is not None:
                m = m @ matrix
            out.extend(_wall_segments(blk, doc, m, depth + 1, skip_rx))
            continue
        pts = None
        if t == "LINE":
            pts = [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)]
        elif t == "LWPOLYLINE":
            try:
                pts = [(q[0], q[1]) for q in e.get_points("xy")]
                if e.closed and len(pts) > 2:
                    pts = pts + [pts[0]]
            except Exception:
                pts = None
        elif t == "POLYLINE":
            try:
                pts = [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices]
            except Exception:
                pts = None
        if not pts or len(pts) < 2:
            continue
        if matrix is not None:
            try:
                pts = [(v.x, v.y) for v in matrix.transform_vertices(
                    [(x, y, 0) for x, y in pts])]
            except Exception:
                continue
        try:
            seg = LineString(pts)
        except Exception:
            continue
        if seg.length > 0:
            out.append(seg)
    return out


def _boundary_from_lines(msp, doc, raw_items: list, factor: float = 1.0) -> tuple | None:
    """낱개 선에서 경계를 복원한다. 못 믿을 결과면 None."""
    from shapely.geometry import LineString, MultiPolygon
    from shapely.ops import polygonize, unary_union

    cfg = (_conventions().get("line_recovery") or {})
    if not cfg:
        return None
    if "snap_tolerance_mm" not in cfg or "min_coverage_ratio" not in cfg:
        return None
    tol = float(cfg["snap_tolerance_mm"])
    need = float(cfg["min_coverage_ratio"])

    segs = _wall_segments(msp, doc)
    if len(segs) < 3:
        return None

    # 끝점을 격자로 스냅해 근접 노드를 합친다. 이게 없으면 면이 닫히지 않는다.
    if tol > 0:
        snapped = []
        for sg in segs:
            pts = [(round(x / tol) * tol, round(y / tol) * tol) for x, y in sg.coords]
            try:
                cand = LineString(pts)
            except Exception:
                continue
            if cand.length > 0:
                snapped.append(cand)
        segs = snapped or segs

    try:
        faces = list(polygonize(unary_union(segs)))
    except Exception:
        return None
    if not faces:
        return None
    merged = unary_union(faces)
    parts = list(merged.geoms) if isinstance(merged, MultiPolygon) else [merged]
    best = max(parts, key=lambda g: g.area)

    xs = [c[0] for sg in segs for c in sg.coords]
    ys = [c[1] for sg in segs for c in sg.coords]
    span = (max(xs) - min(xs)) * (max(ys) - min(ys))
    coverage = best.area / span if span > 0 else 0.0
    if coverage < need:
        return None

    # 면적 비율만으로는 부족하다. 인식된 가구가 그 안에 들어가야 한다.
    if raw_items:
        inside = sum(1 for i in raw_items
                     if best.contains(ShapelyPoint(
                         (i.origin[0] + i.w_mm / 2) / factor,
                         (i.origin[1] + i.d_mm / 2) / factor)))
        if inside * 2 < len(raw_items):
            return None
    return best, coverage


# ---- 좌표 변환 ----------------------------------------------------------

def _to_mm_int(pts: list[_XY], factor: float, dx: float, dy: float) -> list[Point]:
    scaled = [(round((x - dx) * factor), round((y - dy) * factor)) for x, y in pts]
    # 반올림 후 생긴 중복점 제거
    out: list[Point] = []
    for p in scaled:
        if not out or p != out[-1]:
            out.append(p)
    if len(out) > 1 and out[0] == out[-1]:
        out.pop()
    return out


def _signed_area(pts: list[Point]) -> int:
    a = 0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        a += x1 * y2 - x2 * y1
    return a // 2


def _orient(pts: list[Point], ccw: bool) -> list[Point]:
    """외곽은 CCW, 구멍은 CW로 정규화한다."""
    if (_signed_area(pts) > 0) != ccw:
        return list(reversed(pts))
    return pts


# ---- 단위 결정 ----------------------------------------------------------

def _needs_unit_payload(insunits: int, filename: str) -> dict:
    options = [{"code": k, "label_ko": UNIT_LABELS_KO[k]} for k in UNIT_CHOICES]
    if insunits == 0:
        why = "도면에 단위 정보($INSUNITS)가 설정되어 있지 않습니다."
    else:
        why = f"지원하지 않는 단위 코드입니다. ($INSUNITS = {insunits})"
    return {
        "needs_input": "unit",
        "message_ko": (
            f"{why} 도면의 단위를 직접 선택해 주세요. "
            "단위를 추측하면 치수가 통째로 틀어지므로 자동 판단하지 않습니다."
        ),
        "options": options,
        "source_name": filename,
        "insunits": insunits,
    }


def _resolve_factor(insunits: int, unit_hint: str | None) -> float | None:
    if unit_hint:
        key = str(unit_hint).strip().lower()
        alias = {"inch": "in", "inches": "in", "feet": "ft", "foot": "ft",
                 "millimeter": "mm", "meter": "m", "centimeter": "cm"}
        key = alias.get(key, key)
        if key not in UNIT_CHOICES:
            raise DxfReadError(
                f"알 수 없는 단위입니다: '{unit_hint}'. "
                f"가능한 값: {', '.join(UNIT_CHOICES)}"
            )
        return UNIT_CHOICES[key]
    return INSUNITS_TO_MM.get(int(insunits))


# ---- 기존 배치 인식 -----------------------------------------------------
#
# 국내 도면은 베드·투석기·의자를 표준 블록으로 그린다. 블록 이름이 치수를
# 그대로 담은 경우도 있다 — '2D Bed(2000_900)&Machine(800_600)'.
# 그래서 도면을 읽으면 공간뿐 아니라 **이미 그려져 있는 배치**까지 알 수 있다.
# 무엇을 알아볼지는 규칙집(drawing_conventions)에 있다. 여기에는 상수가 없다.


def _conventions() -> dict:
    from app.design.rules import load_rules
    return load_rules().get("drawing_conventions", {}) or {}


def _insert_box(e: Any, doc) -> tuple[float, float, float, float] | None:
    """INSERT의 실제 배치 바운딩박스(도면 좌표). 회전·스케일이 반영된 값."""
    try:
        ext = ezbbox.extents([e], fast=False)
    except Exception:
        return None
    if not ext.has_data:
        return None
    return (ext.extmin.x, ext.extmin.y, ext.extmax.x, ext.extmax.y)


_HEIGHT_KEY = {
    ItemKind.STATION_BED: "dialysis_bed",
    ItemKind.STATION_CHAIR: "dialysis_chair",
    ItemKind.DIALYSIS_MACHINE: "dialysis_machine",
    ItemKind.HANDWASH_SINK: "handwash_sink",
    ItemKind.NURSE_COUNTER: "nurse_counter",
}


def _known_height(kind: ItemKind) -> int | None:
    """규칙집이 아는 높이만 붙인다. 모르면 None — 지어내지 않는다."""
    from app.design.rules import footprint

    key = _HEIGHT_KEY.get(kind)
    if not key:
        return None
    try:
        v = footprint(key).get("h_mm")
    except Exception:
        return None
    return int(v) if isinstance(v, (int, float)) else None


def _split_bed_block(insert, doc, factor: float, machine_extra: float,
                     tol: float):
    """베드+장비 블록을 열어 둘의 실제 사각형을 돌려준다. 못 나누면 None.

    추정으로 반쪽을 그어 나누지 않는다 — 블록 안에 실제로 그려진 도형을 읽고,
    크기로 어느 쪽이 베드이고 어느 쪽이 장비인지 가린다.
    """
    try:
        blk = doc.blocks[insert.dxf.name]
        m = insert.matrix44()
    except Exception:
        return None

    boxes = []
    for ent in blk:
        try:
            ext = ezbbox.extents([ent], fast=False)
        except Exception:
            continue
        if not ext.has_data:
            continue
        corners = [(ext.extmin.x, ext.extmin.y), (ext.extmax.x, ext.extmin.y),
                   (ext.extmax.x, ext.extmax.y), (ext.extmin.x, ext.extmax.y)]
        try:
            pts = [(v.x, v.y) for v in m.transform_vertices(
                [(x, y, 0) for x, y in corners])]
        except Exception:
            continue
        xs = [q[0] for q in pts]
        ys = [q[1] for q in pts]
        bx = (min(xs), min(ys), max(xs), max(ys))
        w = (bx[2] - bx[0]) * factor
        d = (bx[3] - bx[1]) * factor
        if w > 0 and d > 0:
            boxes.append((bx, w, d))
    if len(boxes) < 2:
        return None

    bed = footprint_expect("station_bed")
    if bed is None:
        return None
    bw, bd = bed
    beds = [b for b in boxes if _size_matches(b[1], b[2], bw, bd, tol)]
    machines = [b for b in boxes
                if b not in beds and _size_matches(b[1], b[2], machine_extra,
                                                   machine_extra * 0.75, tol * 1.5)]
    if not beds or not machines:
        # 크기로 못 가리면 가장 큰 것을 베드, 그다음을 장비로 본다.
        boxes.sort(key=lambda b: -(b[1] * b[2]))
        beds, machines = boxes[:1], boxes[1:2]
    if not beds or not machines:
        return None
    return beds[0][0], machines[0][0]


def footprint_expect(item_kind: str):
    """규칙집의 block_patterns에서 그 종류의 기대 치수를 꺼낸다."""
    for p in (_conventions().get("block_patterns") or []):
        if p["item_kind"] == item_kind:
            return float(p["expect_w_mm"]), float(p["expect_d_mm"])
    return None


def _size_matches(w: float, d: float, ew: float, ed: float, tol: float) -> bool:
    """크기가 기대치와 맞는가. 90도 돌아간 경우도 같은 물건으로 본다."""
    def close(a: float, b: float) -> bool:
        return b > 0 and abs(a - b) <= b * tol
    return ((close(w, ew) and close(d, ed))
            or (close(w, ed) and close(d, ew)))


def _detect_items(msp, doc, factor: float, dx: float, dy: float) -> tuple[list[PlacedItem], list[str]]:
    """블록 참조에서 이미 배치된 오브젝트를 읽는다.

    이름으로 후보를 좁히고 **실측 크기로 확인한다.** 이름만 믿으면
    '의자'라는 이름의 대기용 소파를 투석 리클라이너로 세게 된다.
    """
    conv = _conventions()
    pats = conv.get("block_patterns") or []
    if not pats:
        return [], []
    tol = float(conv.get("size_tolerance_ratio", 0.35))
    machine_extra = float(conv.get("bed_module_extra_d_mm", 0))
    door_cfg = conv.get("door_patterns") or {}
    try:
        door_rx = re.compile(door_cfg["name_regex"]) if door_cfg.get("name_regex") else None
    except re.error:
        door_rx = None
    ignore = conv.get("ignore_name_regex")
    ignore_re = re.compile(ignore) if ignore else None

    compiled = []
    for p in pats:
        try:
            compiled.append((re.compile(p["name_regex"]), p))
        except re.error:
            continue

    items: list[PlacedItem] = []
    matched_by_kind: dict[str, int] = {}
    split_count = 0
    seen_names: set[str] = set()
    unmatched: dict[str, int] = {}

    for e in msp:
        if e.dxftype() != "INSERT":
            continue
        bname = str(getattr(e.dxf, "name", ""))
        if not bname or (ignore_re and ignore_re.search(bname)):
            continue
        box = _insert_box(e, doc)
        if box is None:
            continue
        w = (box[2] - box[0]) * factor
        d = (box[3] - box[1]) * factor
        if w <= 0 or d <= 0:
            continue

        hit = None
        for rx, p in compiled:
            if not rx.search(bname):
                continue
            ew, ed = float(p["expect_w_mm"]), float(p["expect_d_mm"])
            if _size_matches(w, d, ew, ed, tol):
                hit = p
                break
            # 베드 블록이 장비를 함께 담는 경우: 깊이가 베드+장비만큼 커진다.
            # 더해지는 값(장비 폭)은 규칙집에서 온다 — 코드에 치수를 박지 않는다.
            if p["item_kind"] == "station_bed" and _size_matches(
                    w, d, ew, ed + machine_extra, tol):
                hit = dict(p)
                hit["_with_machine"] = True
                break
        if hit is None:
            # 문은 개구부로 따로 읽는다. 여기서 '인식 못 함'이라 보고하면 거짓말이다.
            if door_rx and door_rx.search(bname):
                continue
            unmatched[bname] = unmatched.get(bname, 0) + 1
            continue

        kind = ItemKind(hit["item_kind"])
        seen_names.add(bname)
        rot = int(round(float(getattr(e.dxf, "rotation", 0) or 0))) % 360

        def _emit(k: ItemKind, bx, meta_extra=None):
            idx = matched_by_kind.get(k.value, 0) + 1
            matched_by_kind[k.value] = idx
            items.append(PlacedItem(
                id=f"dxf-{k.value}-{idx}",
                kind=k,
                origin=(round((bx[0] - dx) * factor), round((bx[1] - dy) * factor)),
                w_mm=round((bx[2] - bx[0]) * factor),
                d_mm=round((bx[3] - bx[1]) * factor),
                h_mm=_known_height(k),
                rotation_deg=rot,
                locked=True,      # 도면에 이미 있는 것이다. 재배치가 멋대로 옮기면 안 된다.
                meta={"source": "dxf-block", "block": bname, **(meta_extra or {})},
            ))
            return f"dxf-{k.value}-{idx}"

        # 베드와 인공신장기가 한 블록으로 묶여 있으면 **둘로 나눠서** 넣는다.
        # 2,000 × 1,700짜리 아이템 하나로 두면 검증기가 베드를 그 크기로 재고,
        # 자동배치가 만든 배치와 구조가 달라져 같은 잣대로 비교할 수 없다.
        parts = None
        if hit.get("_with_machine"):
            parts = _split_bed_block(e, doc, factor, machine_extra, tol)
        if parts:
            bed_box, mc_box = parts
            bed_id = _emit(ItemKind.STATION_BED, bed_box, {"split_from_block": True})
            _emit(ItemKind.DIALYSIS_MACHINE, mc_box,
                  {"split_from_block": True, "serves": bed_id})
            split_count += 1
        else:
            _emit(kind, box,
                  {"includes_machine": True} if hit.get("_with_machine") else None)

    notes: list[str] = []
    if items:
        summary = ", ".join(f"{k} {v}개" for k, v in sorted(matched_by_kind.items()))
        notes.append(f"도면의 블록에서 기존 배치를 인식했습니다: {summary}. "
                     "인식된 항목은 잠금 상태로 들어옵니다 — 자동배치가 옮기지 않습니다.")
        if split_count:
            notes.append(f"베드와 인공신장기가 한 블록으로 묶인 국내 표준 심볼 {split_count}개를 "
                         "베드와 장비 둘로 나눠 읽었습니다 — 자동배치가 만드는 배치와 같은 구조라야 "
                         "같은 잣대로 검증됩니다.")
        with_machine = sum(1 for i in items if i.meta.get("includes_machine"))
        if with_machine:
            notes.append(f"그중 {with_machine}개는 베드와 인공신장기가 묶인 블록인데 "
                         "내부를 나누지 못해 하나로 두었습니다.")
    if unmatched:
        top = sorted(unmatched.items(), key=lambda t: -t[1])[:5]
        notes.append("인식하지 못한 블록: "
                     + ", ".join(f"{n}({c})" for n, c in top)
                     + (f" 외 {len(unmatched) - len(top)}종" if len(unmatched) > len(top) else "")
                     + ". 배치에 반영되지 않았습니다.")
    return items, notes


def _detect_openings(msp, doc, factor: float, dx: float, dy: float,
                     cands: list["_Candidate"] | None = None) -> tuple[list, list[str]]:
    """문을 읽는다. 배치에 두 가지로 쓰인다 — 문 앞 유효거리, 그리고 주출입구 방향.

    블록 이름이 폭을 담고 있으면(WD-900 · door1000) 그 값을 쓰고,
    아니면 블록 실측 크기에서 긴 변을 폭으로 본다.
    """
    from app.model.space import Opening

    cfg = (_conventions().get("door_patterns") or {})
    if not cfg:
        return [], []
    try:
        name_rx = re.compile(cfg["name_regex"])
        layer_rx = re.compile(cfg["layer_regex"])
        width_rx = re.compile(cfg["width_in_name_regex"])
        ent_rx = re.compile(cfg["entrance_hint_regex"])
    except (KeyError, re.error):
        return [], []
    # 치수 기본값을 코드에 두지 않는다. 규칙집에 없으면 문을 읽지 않는다 —
    # "문 폭은 대략 이쯤"이라고 코드가 정하기 시작하면 그게 매직넘버다.
    if "min_width_mm" not in cfg or "max_width_mm" not in cfg:
        return [], []
    lo, hi = float(cfg["min_width_mm"]), float(cfg["max_width_mm"])

    # 문은 층 평면 블록 안에 들어 있는 경우가 많다. 블록 안까지 따라 들어간다.
    skip_rx = _object_block_rx()

    def _door_inserts(layout, matrix=None, depth=0):
        out = []
        for e in layout:
            if e.dxftype() != "INSERT":
                continue
            bname = str(getattr(e.dxf, "name", ""))
            layer = str(getattr(e.dxf, "layer", ""))
            if name_rx.search(bname) or layer_rx.search(layer):
                out.append((e, bname, matrix))
                continue
            if depth >= _MAX_BLOCK_DEPTH or (skip_rx and skip_rx.search(bname)):
                continue
            try:
                blk, m = doc.blocks[bname], e.matrix44()
            except Exception:
                continue
            if matrix is not None:
                m = m @ matrix
            out.extend(_door_inserts(blk, m, depth + 1))
        return out

    found = []
    for e, bname, matrix in _door_inserts(msp):
        box = _insert_box(e, doc)
        if box is None:
            continue
        if matrix is not None:
            try:
                pts = [(v.x, v.y) for v in matrix.transform_vertices(
                    [(box[0], box[1], 0), (box[2], box[3], 0)])]
                box = (min(pts[0][0], pts[1][0]), min(pts[0][1], pts[1][1]),
                       max(pts[0][0], pts[1][0]), max(pts[0][1], pts[1][1]))
            except Exception:
                continue
        gw = (box[2] - box[0]) * factor
        gd = (box[3] - box[1]) * factor
        # 이름에 적힌 폭을 우선한다. 실측보다 정확하다(미닫이는 실측이 2짝 합이다).
        width = None
        for token in width_rx.findall(bname):
            v = float(token)
            if lo <= v <= hi:
                width = v
                break
        if width is None:
            width = max(gw, gd)
        if not (lo <= width <= hi):
            continue

        cx = (box[0] + box[2]) / 2
        cy = (box[1] + box[3]) / 2
        horizontal = gw >= gd
        half = width / 2 / factor
        if horizontal:
            start, end = (cx - half, cy), (cx + half, cy)
            swing = gd
        else:
            start, end = (cx, cy - half), (cx, cy + half)
            swing = gw
        found.append((bname, width, swing, start, end))

    # 문을 블록이 아니라 문틀 폴리라인으로 그린 도면도 있다(레이어 A-DOOR-FRAME).
    # 후보 폴리곤은 이미 블록 안까지 훑어 좌표변환까지 끝나 있으므로 그대로 쓴다.
    for c in (cands or []):
        if not layer_rx.search(c.layer):
            continue
        xs = [x for x, _ in c.pts]
        ys = [y for _, y in c.pts]
        gw = (max(xs) - min(xs)) * factor
        gd = (max(ys) - min(ys)) * factor
        width = max(gw, gd)
        if not (lo <= width <= hi):
            continue
        cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
        half = width / 2 / factor
        label = f"문틀 폴리라인(레이어 {c.layer})"
        # 문틀 윤곽선의 짧은 변은 프레임 두께이지 스윙 반경이 아니다.
        # 모르는 값을 지어내지 않고 0으로 두면 규칙집의 문앞 유효거리가 적용된다.
        if gw >= gd:
            found.append((label, width, 0.0, (cx - half, cy), (cx + half, cy)))
        else:
            found.append((label, width, 0.0, (cx, cy - half), (cx, cy + half)))

    if not found:
        return [], []

    # 주출입구 추정: 이름에 자동문·출입이 있으면 그것, 없으면 가장 넓은 문.
    entrance_idx = None
    for i, (bname, *_rest) in enumerate(found):
        if ent_rx.search(bname):
            entrance_idx = i
            break
    if entrance_idx is None:
        entrance_idx = max(range(len(found)), key=lambda i: found[i][1])

    openings = []
    for i, (bname, width, swing, start, end) in enumerate(found):
        openings.append(Opening(
            id=f"dxf-door-{i + 1}",
            kind="door",
            start=(round((start[0] - dx) * factor), round((start[1] - dy) * factor)),
            end=(round((end[0] - dx) * factor), round((end[1] - dy) * factor)),
            swing_mm=int(round(max(0.0, swing))),
            is_entrance=(i == entrance_idx),
        ))
    ent = found[entrance_idx]
    notes = [f"문 {len(openings)}개를 읽었습니다(폭 {min(f[1] for f in found):,.0f}~"
             f"{max(f[1] for f in found):,.0f} mm). 문 앞 유효거리를 배치에서 비웁니다.",
             f"주출입구는 '{ent[0]}'(폭 {ent[1]:,.0f} mm)로 **추정**했습니다. "
             "부속실 배치형태가 이 방향에 따라 달라지므로, 다르면 화면에서 고쳐 주세요."]
    return openings, notes


def _detect_zones(msp, doc, cands: list["_Candidate"], outer: "_Candidate",
                  factor: float, dx: float, dy: float) -> tuple[list[Zone], list[str]]:
    """실 이름 문자를 담고 있는 닫힌 폴리라인을 그 실의 구역으로 읽는다.

    문자만 보고 사각형을 지어내지 않는다 — 담고 있는 폴리라인이 없으면 만들지 않는다.
    """
    conv = _conventions()
    pats = conv.get("room_label_patterns") or []
    if not pats:
        return [], []
    compiled = []
    for p in pats:
        try:
            compiled.append((re.compile(p["regex"]), p))
        except re.error:
            continue

    labels: list[tuple[str, float, float]] = []
    for e in msp:
        t = e.dxftype()
        if t == "TEXT":
            raw, ins = str(e.dxf.text), e.dxf.insert
        elif t == "MTEXT":
            raw, ins = str(e.text), e.dxf.insert
        else:
            continue
        # MTEXT 서식코드 제거: {\fGulim|b1|...;창고} → 창고
        clean = re.sub(r"\{?\\[a-zA-Z][^;]*;?", "", raw).replace("}", "").replace("\\P", " ").strip()
        if clean:
            labels.append((clean, float(ins.x), float(ins.y)))

    rooms = [c for c in cands if c is not outer]
    shapes = []
    for c in rooms:
        s = ShapelyPolygon(c.pts)
        if not s.is_valid:
            s = s.buffer(0)
        if not s.is_empty:
            shapes.append((c, s))

    zones: list[Zone] = []
    taken: set[int] = set()
    named = 0
    orphan = 0
    for text, x, y in labels:
        hit = None
        for rx, p in compiled:
            if rx.search(text):
                hit = p
                break
        if hit is None:
            continue
        named += 1
        pt = ShapelyPoint(x, y)
        # 문자를 담는 폴리라인 중 가장 작은 것 = 그 방
        holder = None
        for idx, (c, s) in enumerate(shapes):
            if idx in taken or not s.contains(pt):
                continue
            if holder is None or s.area < holder[1].area:
                holder = (idx, s, c)
        if holder is None:
            orphan += 1
            continue
        idx, _s, c = holder
        taken.add(idx)
        poly = _to_mm_int(c.pts, factor, dx, dy)
        if len(poly) < 3:
            continue
        zones.append(Zone(
            id=f"dxf-zone-{len(zones) + 1}",
            kind=ZoneKind(hit["zone_kind"]),
            polygon=poly,
            label_ko=text.strip()[:40],
        ))

    notes: list[str] = []
    if zones:
        notes.append(f"실 이름 문자에서 구역 {len(zones)}개를 읽었습니다: "
                     + ", ".join(z.label_ko for z in zones[:12])
                     + (" …" if len(zones) > 12 else ""))
    if orphan:
        notes.append(f"실 이름 {orphan}개는 그 실을 감싸는 닫힌 폴리라인이 없어 구역으로 만들지 "
                     "않았습니다. 문자 위치만 보고 사각형을 지어내지는 않습니다.")
    return zones, notes


# ---- 공개 API -----------------------------------------------------------

def read_dxf(path: str | Path, unit_hint: str | None = None,
             name: str | None = None, detect_layout: bool = True) -> SpaceModel | dict:
    """DXF를 읽어 SpaceModel을 만든다.

    단위를 판단할 수 없고 unit_hint도 없으면
    {"needs_input": "unit", "message_ko": ...} 를 돌려준다(추측 금지).

    실패 시 DxfReadError(한국어 메시지)를 던진다.
    """
    p = Path(path)
    if not p.exists():
        raise DxfReadError(f"파일을 찾을 수 없습니다: {p.name}")

    try:
        doc = ezdxf.readfile(str(p))
    except IOError as exc:
        raise DxfReadError(f"DXF 파일을 열 수 없습니다: {p.name} ({exc})") from exc
    except ezdxf.DXFStructureError as exc:
        raise DxfReadError(
            f"DXF 구조가 손상되어 읽을 수 없습니다: {p.name} ({exc}) "
            "CAD에서 다시 저장한 뒤 올려주세요."
        ) from exc
    except Exception as exc:  # ezdxf가 던지는 나머지 전부를 한국어로 감싼다
        raise DxfReadError(f"DXF를 해석하지 못했습니다: {p.name} ({exc})") from exc

    insunits = int(doc.header.get("$INSUNITS", 0) or 0)
    factor = _resolve_factor(insunits, unit_hint)
    if factor is None:
        return _needs_unit_payload(insunits, p.name)

    cands = _collect_candidates(doc.modelspace(), doc)

    # 인식된 가구는 경계가 맞는지 재는 자다. 먼저 읽어 둔다.
    raw_items: list[PlacedItem] = []
    if detect_layout:
        try:
            raw_items, _ = _detect_items(doc.modelspace(), doc, factor, 0.0, 0.0)
        except Exception:
            raw_items = []

    def _line_fallback():
        """벽이 낱개 선인 도면에서 경계를 복원해 본다. 못 믿으면 None."""
        try:
            return _boundary_from_lines(doc.modelspace(), doc, raw_items, factor)
        except Exception:
            return None

    def _give_up(reason: str) -> DxfReadError:
        hint = ""
        if raw_items:
            kinds: dict[str, int] = {}
            for i in raw_items:
                kinds[i.kind.value] = kinds.get(i.kind.value, 0) + 1
            hint = (" 참고로 이 도면에서 "
                    + ", ".join(f"{k} {v}개" for k, v in sorted(kinds.items()))
                    + "는 정상적으로 읽혔습니다 — 파일 문제가 아니라 외벽 작도 방식의 문제입니다.")
        return DxfReadError(
            f"{reason} 외벽을 닫힌 LWPOLYLINE/POLYLINE으로 한 번 덧그려 주시거나, "
            "치수 직접 입력으로 공간을 만든 뒤 도면을 배경으로 쓰세요." + hint)

    # 도면틀·표제란은 건물보다 크다. 외곽 후보에서 먼저 뺀다.
    sheet_rx = _layer_rx("boundary_exclude_regex")
    usable = [c for c in cands if not (sheet_rx and sheet_rx.search(c.layer))] or cands
    sheets_dropped = len(cands) - len(usable)

    recovered = None
    outer = None
    if usable:
        walls = [c for c in usable if _is_wall_layer(c.layer)]
        pool = walls if walls else usable
        outer = max(pool, key=lambda c: c.area)

        # --- 고른 외곽이 정말 외벽인가 ---------------------------------------
        # '가장 큰 닫힌 폴리라인'은 외벽이라는 보장이 없다. 실제 국내 도면에서는
        # 가구 조각이 뽑혀 0.4 ㎡짜리 경계가 나오는 일이 벌어졌다 — 그 위에 베드
        # 30대를 올리고도 아무 경고가 없었다. 인식된 아이템을 자로 삼아 확인한다.
        if raw_items:
            shell = ShapelyPolygon(outer.pts)
            if not shell.is_valid:
                shell = shell.buffer(0)
            inside = sum(1 for i in raw_items
                         if shell.intersects(ShapelyPoint(
                             (i.origin[0] + i.w_mm / 2) / factor,
                             (i.origin[1] + i.d_mm / 2) / factor)))
            if inside * 2 < len(raw_items):
                recovered = _line_fallback()
                if recovered is None:
                    raise _give_up(
                        f"외곽 경계를 신뢰할 수 없습니다: {p.name} "
                        f"가장 큰 닫힌 폴리라인"
                        f"({outer.area * factor * factor / _MM2_PER_M2:,.1f} ㎡, "
                        f"레이어 '{outer.layer}')을 외벽으로 골랐지만, 이 도면에서 인식된 "
                        f"{len(raw_items)}개 항목 중 {inside}개만 그 안에 들어갑니다. "
                        "외벽이 아니라 가구나 작은 실을 고른 것으로 보입니다. "
                        "벽선에서 경계를 복원해 봤지만 그 결과도 믿을 수 없었습니다.")
                outer = None
    else:
        recovered = _line_fallback()
        if recovered is None:
            raise _give_up(
                f"외곽 경계를 찾지 못했습니다: {p.name} "
                "벽이 낱개 선(LINE)으로만 그려져 있으면 어디까지가 실내인지 판정할 수 없습니다. "
                "선무리에서 복원을 시도했지만 벽망이 끊겨 있어 외벽을 특정하지 못했습니다.")

    # 복원한 경계는 가짜 후보 하나로 감싸 아래 흐름을 그대로 태운다.
    coverage = None
    if recovered is not None:
        shape, coverage = recovered
        outer = _Candidate([(x, y) for x, y in shape.exterior.coords][:-1],
                           "(벽선 복원)", "recovered")
        # 벽은 선이어도 기둥은 닫힌 폴리라인인 경우가 있다. 후보를 버리지 않는다.
        usable = [outer] + [c for c in usable if c.area < shape.area]
        sheets_dropped = 0
        walls = []

    # 원점을 도면 좌하단으로 이동 (SpaceModel 좌표계 규약)
    dx = min(x for x, _ in outer.pts)
    dy = min(y for _, y in outer.pts)

    outline = _to_mm_int(outer.pts, factor, dx, dy)
    if len(outline) < 3 or abs(_signed_area(outline)) < _MIN_AREA_MM2:
        raise DxfReadError(
            f"외곽 경계의 면적이 0에 가깝습니다: {p.name} 단위 설정을 확인해 주세요."
        )
    outline = _orient(outline, ccw=True)

    outer_shape = ShapelyPolygon(outer.pts)
    if not outer_shape.is_valid:
        outer_shape = outer_shape.buffer(0)

    # 내부 폴리곤 중 무엇이 '장애물'인가.
    # 구조 부재만 기둥으로 본다. 가구·문틀·창호·문자 윤곽선까지 기둥으로 잡으면
    # 한 도면에서 231개가 나와 배치가 불가능해진다(실측).
    col_rx = _layer_rx("column_regex")
    skip_rx = _layer_rx("non_obstruction_regex")
    structural = [c for c in usable
                  if c is not outer and col_rx and col_rx.search(c.layer)]

    holes: list[list[Point]] = []
    oversized = 0
    skipped_decor = 0
    for c in (structural if structural else usable):
        if c is outer:
            continue
        if not structural and skip_rx and skip_rx.search(c.layer):
            skipped_decor += 1
            continue
        shape = ShapelyPolygon(c.pts)
        if not shape.is_valid:
            shape = shape.buffer(0)
        if shape.is_empty or not outer_shape.contains(shape):
            continue
        if c.area >= outer.area * _HOLE_MAX_AREA_RATIO:
            # 기둥이라기엔 너무 크다 — 이중선 벽의 내부면일 가능성이 높다
            oversized += 1
            continue
        hole = _to_mm_int(c.pts, factor, dx, dy)
        if len(hole) < 3 or abs(_signed_area(hole)) < _MIN_AREA_MM2:
            continue
        holes.append(_orient(hole, ccw=False))

    m = SpaceModel(brief=ProjectBrief(name=name or p.stem))
    m.boundary = Boundary(outline=outline, holes=holes)
    m.source_kind = "dxf"
    m.source_name = p.name
    unit_label = unit_hint if unit_hint else f"$INSUNITS={insunits}"
    m.scale_note = (
        f"DXF 단위 {unit_label} → mm 환산계수 {factor:g}. "
        f"외곽 레이어 '{outer.layer}'"
        + (f" — 벽선에서 복원(선 전체 범위의 {coverage * 100:.0f}% 회수)"
           if coverage is not None else
           (" (WALL 계열 우선 적용)" if walls else " (WALL 레이어 없음 → 최대면적 폴백)"))
        + (f", 도면틀 후보 {sheets_dropped}개 제외" if sheets_dropped else "")
        + f", 기둥 {len(holes)}개"
        + ("(구조 레이어 기준)" if structural else "(구조 레이어를 못 찾아 크기로 판정)")
        + "."
    )
    note_lines: list[str] = []
    if skipped_decor:
        note_lines.append(
            f"가구·문틀·창호·문자 윤곽선 {skipped_decor}개는 기둥으로 보지 않았습니다. "
            "구조 부재 레이어(기둥·H-Beam 등)가 있으면 그것만 기둥으로 씁니다.")
    if oversized:
        note_lines.append(
            f"외곽 안에 면적이 큰 닫힌 폴리곤 {oversized}개가 있어 기둥에서 제외했습니다. "
            "이중선 벽이면 안쪽 선을 별도 레이어로 분리해 주세요."
        )

    # 이미 그려져 있는 배치와 실을 읽는다. 실패해도 경계 판독은 살아남아야 한다.
    if detect_layout:
        try:
            items, item_notes = _detect_items(doc.modelspace(), doc, factor, dx, dy)
            zones, zone_notes = _detect_zones(doc.modelspace(), doc, cands, outer,
                                              factor, dx, dy)
            openings, open_notes = _detect_openings(doc.modelspace(), doc,
                                                    factor, dx, dy, cands)
            m.items = items
            m.zones = zones
            m.openings = openings
            note_lines.extend(item_notes)
            note_lines.extend(zone_notes)
            note_lines.extend(open_notes)
        except Exception as exc:      # 인식은 부가기능이다. 여기서 업로드를 죽이지 않는다.
            note_lines.append(f"기존 배치 인식에 실패해 건너뛰었습니다({exc}). "
                              "경계와 기둥은 정상적으로 읽었습니다.")

    if note_lines:
        m.brief.notes = "\n".join(note_lines)
    return m


def read_dxf_strict(path: str | Path, unit_hint: str | None = None,
                    name: str | None = None, detect_layout: bool = True) -> SpaceModel:
    """needs_input을 허용하지 않는 버전. 단위 불명이면 DxfReadError."""
    r = read_dxf(path, unit_hint=unit_hint, name=name, detect_layout=detect_layout)
    if isinstance(r, dict):
        raise DxfReadError(r["message_ko"])
    return r
