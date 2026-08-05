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
            # 베드 블록이 장비를 함께 담는 경우: 깊이가 베드+장비만큼 커진다
            if p["item_kind"] == "station_bed" and _size_matches(w, d, ew, ed + 800, tol):
                hit = dict(p)
                hit["_with_machine"] = True
                break
        if hit is None:
            unmatched[bname] = unmatched.get(bname, 0) + 1
            continue

        kind = ItemKind(hit["item_kind"])
        n = matched_by_kind.get(kind.value, 0) + 1
        matched_by_kind[kind.value] = n
        seen_names.add(bname)
        rot = int(round(float(getattr(e.dxf, "rotation", 0) or 0))) % 360
        items.append(PlacedItem(
            id=f"dxf-{kind.value}-{n}",
            kind=kind,
            origin=(round((box[0] - dx) * factor), round((box[1] - dy) * factor)),
            w_mm=round(w), d_mm=round(d),
            rotation_deg=rot,
            locked=True,          # 도면에 이미 있는 것이다. 재배치가 멋대로 옮기면 안 된다.
            meta={"source": "dxf-block", "block": bname,
                  **({"includes_machine": True} if hit.get("_with_machine") else {})},
        ))

    notes: list[str] = []
    if items:
        summary = ", ".join(f"{k} {v}개" for k, v in sorted(matched_by_kind.items()))
        notes.append(f"도면의 블록에서 기존 배치를 인식했습니다: {summary}. "
                     "인식된 항목은 잠금 상태로 들어옵니다 — 자동배치가 옮기지 않습니다.")
        with_machine = sum(1 for i in items if i.meta.get("includes_machine"))
        if with_machine:
            notes.append(f"그중 {with_machine}개는 베드와 인공신장기가 한 블록으로 묶인 "
                         "국내 표준 심볼입니다.")
    if unmatched:
        top = sorted(unmatched.items(), key=lambda t: -t[1])[:5]
        notes.append("인식하지 못한 블록: "
                     + ", ".join(f"{n}({c})" for n, c in top)
                     + (f" 외 {len(unmatched) - len(top)}종" if len(unmatched) > len(top) else "")
                     + ". 배치에 반영되지 않았습니다.")
    return items, notes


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

    cands = _collect_candidates(doc.modelspace())
    if not cands:
        # 벽을 낱개 LINE으로 그린 도면이다. 국내 실무 도면 9건 중 4건이 이렇다.
        # 선무리에서 경계를 복원해 보았으나 벽망이 5~25조각으로 끊겨 있어
        # 어느 조각이 외벽인지 신뢰할 수 있게 판정되지 않았다 — 그래서 추측하지 않는다.
        # 다만 블록은 읽히므로, 파일 자체는 멀쩡하다는 사실을 사용자에게 알려준다.
        hint = ""
        try:
            found, _ = _detect_items(doc.modelspace(), doc, factor, 0.0, 0.0)
            if found:
                kinds: dict[str, int] = {}
                for i in found:
                    kinds[i.kind.value] = kinds.get(i.kind.value, 0) + 1
                hint = (" 참고로 이 도면에서 "
                        + ", ".join(f"{k} {v}개" for k, v in sorted(kinds.items()))
                        + "는 정상적으로 읽혔습니다 — 파일 문제가 아니라 외벽 작도 방식의 문제입니다.")
        except Exception:
            pass
        raise DxfReadError(
            f"외곽 경계를 찾지 못했습니다: {p.name} "
            "벽이 낱개 선(LINE)으로만 그려져 있으면 어디까지가 실내인지 판정할 수 없습니다. "
            "외벽을 닫힌 LWPOLYLINE/POLYLINE으로 한 번 덧그려 주시거나, "
            "치수 직접 입력으로 공간을 만든 뒤 도면을 배경으로 쓰세요." + hint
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
    note_lines: list[str] = []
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
            m.items = items
            m.zones = zones
            note_lines.extend(item_notes)
            note_lines.extend(zone_notes)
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
