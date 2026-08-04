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

여기에는 설계 치수 상수가 없다. 등장하는 숫자는 단위 환산계수(물리 상수)와
기하 위상 판정용 비율뿐이다.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

import ezdxf
from shapely.geometry import Polygon as ShapelyPolygon

from app.model.space import Boundary, ProjectBrief, SpaceModel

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

_WALL_LAYER_TOKENS = ("WALL", "벽")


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


def _collect_candidates(msp) -> list[_Candidate]:
    out: list[_Candidate] = []
    for e in msp:
        try:
            pts = _entity_points(e)
        except Exception:  # 손상된 엔티티 1개 때문에 전체가 죽지 않도록
            continue
        if not pts:
            continue
        pts = _dedupe(pts)
        if len(pts) < 3:
            continue
        c = _Candidate(pts, str(getattr(e.dxf, "layer", "")), str(getattr(e.dxf, "handle", "")))
        if c.area <= 0:
            continue
        out.append(c)
    return out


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


# ---- 공개 API -----------------------------------------------------------

def read_dxf(path: str | Path, unit_hint: str | None = None,
             name: str | None = None) -> SpaceModel | dict:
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

    cands = _collect_candidates(doc.modelspace())
    if not cands:
        raise DxfReadError(
            f"닫힌 폴리라인을 찾지 못했습니다: {p.name} "
            "외벽을 닫힌 LWPOLYLINE/POLYLINE으로 그린 뒤 다시 올려주세요."
        )

    walls = [c for c in cands if _is_wall_layer(c.layer)]
    pool = walls if walls else cands
    outer = max(pool, key=lambda c: c.area)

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

    holes: list[list[Point]] = []
    oversized = 0
    for c in cands:
        if c is outer:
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
        + (" (WALL 계열 우선 적용)" if walls else " (WALL 레이어 없음 → 최대면적 폴백)")
        + f", 기둥 {len(holes)}개."
    )
    if oversized:
        m.brief.notes = (
            f"외곽 안에 면적이 큰 닫힌 폴리곤 {oversized}개가 있어 기둥에서 제외했습니다. "
            "이중선 벽이면 안쪽 선을 별도 레이어로 분리해 주세요."
        )
    return m


def read_dxf_strict(path: str | Path, unit_hint: str | None = None,
                    name: str | None = None) -> SpaceModel:
    """needs_input을 허용하지 않는 버전. 단위 불명이면 DxfReadError."""
    r = read_dxf(path, unit_hint=unit_hint, name=name)
    if isinstance(r, dict):
        raise DxfReadError(r["message_ko"])
    return r
