"""자동배치 엔진 (결정론적 기하 알고리즘).

설계 의도
---------
LLM은 좌표를 만들지 않는다. LLM은 strategy.py에서 아래 파라미터만 고른다:
  arrangement, main_aisle_w_mm, machine_position, station_type
그 파라미터를 받아 실제 좌표를 찍는 것은 이 파일의 순수 함수다.

알고리즘 개요
-------------
1. 경계 폴리곤(구멍 포함)을 shapely로 만들고 perimeter_offset만큼 안쪽으로 축소한다.
   → 구멍(기둥)은 자동으로 offset만큼 부풀어 회피 영역이 된다.
2. 문(Opening) 앞 스윙/전면 유효거리 영역을 배치가능영역에서 뺀다.
3. 전략(arrangement) × 방향(orientation) × 장비위치(machine_position) 조합을 모두 돌려
   후보 배치를 만들고, validate() 결과와 배치 대수로 점수를 매겨 최선을 고른다.
4. 최선 후보에 위반이 남아 있으면 파라미터를 조정해 최대 refine_max_passes회 재시도한다.

치수 매직넘버 금지: 모든 설계 수치는 app.design.rules의 rule()/footprint()/defaults()에서 온다.
이 파일에 등장하는 숫자 상수는 기하 알고리즘의 해상도(스캔 간격 등)뿐이다.
"""
from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field, replace

from shapely.geometry import MultiPolygon, Polygon, box
from shapely.ops import unary_union

from app.design.rules import defaults, footprint, rule
from app.model.space import (Boundary, ItemKind, PlacedItem, SpaceModel, Zone,
                             ZoneKind)

# --- 기하 알고리즘 해상도 상수 (설계 치수가 아님) ------------------------------
_SCAN_STEP_MM = 100      # 장애물을 만났을 때 옆으로 밀어보는 간격
_EPS_MM = 1              # 폴리곤 포함 판정 여유
_MAX_ROWS = 200          # 무한루프 방지 상한
_TOP_K = 4               # 부속시설까지 넣어 다시 채점할 상위 후보 수
# _POD_SIZE는 layout_defaults["pod_size"]에서 온다 (배치 프로그램 결정값)


# =============================================================== 파라미터

@dataclass(frozen=True)
class LayoutParams:
    """배치 1회 실행에 필요한 모든 파라미터. 전부 규칙 JSON에서 유래한다."""
    arrangement: str
    orientation: str            # "x": 행이 X축을 따라 늘어섬 / "y": 90도 전치
    machine_position: str       # "headwall" | "side"
    station_kind: ItemKind
    main_aisle_mm: int
    secondary_aisle_mm: int
    perimeter_offset_mm: int
    side_gap_mm: int


@dataclass
class ModuleSpec:
    """스테이션 1개 모듈(체어/베드 + 인공신장기)의 기하."""
    mod_w: int
    mod_d: int
    pitch: int
    chair_w: int
    chair_d: int
    machine_w: int
    machine_d: int
    machine_position: str

    def parts(self, x: int, y: int, face: int) -> list[tuple[str, int, int, int, int]]:
        """모듈 좌하단 (x, y)에서 체어/장비의 (역할, x, y, w, d)를 만든다.

        face=+1 이면 발치(足)가 +방향(통로 쪽), face=-1 이면 -방향을 향한다.
        """
        cw, cd, mw, md = self.chair_w, self.chair_d, self.machine_w, self.machine_d
        if self.machine_position == "headwall":
            mx = x + (self.mod_w - mw) // 2
            if face > 0:   # 머리가 아래(벽) → 장비가 아래
                return [("machine", mx, y, mw, md), ("chair", x, y + md, cw, cd)]
            return [("chair", x, y, cw, cd), ("machine", mx, y + cd, mw, md)]
        # side: 체어 옆에 장비
        if face > 0:
            return [("chair", x, y, cw, cd), ("machine", x + cw, y, mw, md)]
        return [("chair", x, y, cw, cd), ("machine", x + cw, y + cd - md, mw, md)]


def _module_spec(p: LayoutParams) -> ModuleSpec:
    chair_key = "dialysis_bed" if p.station_kind is ItemKind.STATION_BED else "dialysis_chair"
    chair = footprint(chair_key)
    machine = footprint("dialysis_machine")
    cw, cd = int(chair["w_mm"]), int(chair["d_mm"])
    mw, md = int(machine["w_mm"]), int(machine["d_mm"])
    if p.machine_position == "headwall":
        mod_w, mod_d = max(cw, mw), cd + md
    else:
        mod_w, mod_d = cw + mw, max(cd, md)
    return ModuleSpec(mod_w=mod_w, mod_d=mod_d, pitch=mod_w + p.side_gap_mm,
                      chair_w=cw, chair_d=cd, machine_w=mw, machine_d=md,
                      machine_position=p.machine_position)


# =============================================================== 기하 유틸

def _boundary_polygon(b: Boundary) -> Polygon:
    # 꼭짓점 3개 미만인 구멍은 링이 될 수 없다(shapely가 500으로 터진다). 버린다.
    holes = [h for h in b.holes if len(h) >= 3]
    poly = Polygon(b.outline, holes)
    if not poly.is_valid:
        poly = poly.buffer(0)
    return poly


def _door_keepout(m: SpaceModel, poly: Polygon) -> list[Polygon]:
    """문 앞 스윙/전면 유효거리 영역. 배치가능영역에서 뺀다."""
    depth_rule = rule("KR_DOOR_FRONT_CLEARANCE")["value_mm"]
    out: list[Polygon] = []
    cx, cy = poly.centroid.x, poly.centroid.y
    for o in m.openings:
        if o.kind == "window":
            continue
        depth = max(int(o.swing_mm), int(depth_rule))
        (x0, y0), (x1, y1) = o.start, o.end
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy)
        if length <= 0:
            continue
        # 문 선분에 수직인 두 방향 중 실내(중심) 쪽으로 밀어낸 사각형
        nx, ny = -dy / length, dx / length
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        if (cx - mx) * nx + (cy - my) * ny < 0:
            nx, ny = -nx, -ny
        quad = Polygon([(x0, y0), (x1, y1),
                        (x1 + nx * depth, y1 + ny * depth),
                        (x0 + nx * depth, y0 + ny * depth)])
        if quad.is_valid and quad.area > 0:
            out.append(quad)
    return out


def _locked_boxes(m: SpaceModel) -> list[Polygon]:
    """사용자가 고정한 아이템. 재배치 시 이 위에 아무것도 놓으면 안 된다."""
    return [box(i.origin[0], i.origin[1], i.origin[0] + i.w_mm, i.origin[1] + i.d_mm)
            for i in m.items if i.locked]


_ZONE_KEEPOUT_KINDS = (
    ZoneKind.ISOLATION, ZoneKind.WATER_TREATMENT, ZoneKind.REPROCESSING_SOILED,
    ZoneKind.REPROCESSING_CLEAN, ZoneKind.NURSE, ZoneKind.SUPPORT, ZoneKind.EXCLUDED,
)


def _zone_keepout(m: SpaceModel) -> list[Polygon]:
    """부속실·격리실 등 스테이션을 놓으면 안 되는 구역."""
    out = []
    for z in m.zones:
        if z.kind not in _ZONE_KEEPOUT_KINDS or len(z.polygon) < 3:
            continue
        poly = Polygon(z.polygon)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if not poly.is_empty:
            out.append(poly)
    return out


def _placement_region(m: SpaceModel, p: LayoutParams):
    """배치가능영역 = (경계 - 구멍) 안쪽으로 offset 축소 - 문 회피영역 - 잠긴 아이템 - 부속실."""
    poly = _boundary_polygon(m.boundary)
    region = poly.buffer(-p.perimeter_offset_mm, join_style=2)
    if region.is_empty:
        return region, poly
    blockers = _door_keepout(m, poly) + _locked_boxes(m) + _zone_keepout(m)
    if blockers:
        region = region.difference(unary_union(blockers))
    return region, poly


def _transpose_polygon(geom):
    """(x, y) → (y, x). 90도 방향 배치를 같은 패커로 처리하기 위한 전치."""
    def _t(g):
        ext = [(y, x) for x, y in g.exterior.coords]
        ints = [[(y, x) for x, y in r.coords] for r in g.interiors]
        return Polygon(ext, ints)
    if geom.is_empty:
        return geom
    if isinstance(geom, MultiPolygon):
        return MultiPolygon([_t(g) for g in geom.geoms])
    return _t(geom)


# =============================================================== 행 계획

def _row_plan(y0: float, y1: float, mod_d: int, p: LayoutParams) -> list[tuple[int, int]]:
    """(행 시작 y, face) 목록. 전략마다 통로를 쓰는 방식이 다르다."""
    rows: list[tuple[int, int]] = []
    y = y0
    guard = 0
    if p.arrangement == "single_row":
        # 모든 행이 각자 통로를 하나씩 가진다 (가장 여유롭고 가장 적게 들어간다)
        while y + mod_d <= y1 + _EPS_MM and guard < _MAX_ROWS:
            rows.append((int(y), +1))
            y += mod_d + p.main_aisle_mm
            guard += 1
        return rows

    # double_row_facing / pod_cluster / perimeter_then_island 는 통로를 두 행이 공유한다
    while y + mod_d <= y1 + _EPS_MM and guard < _MAX_ROWS:
        rows.append((int(y), +1))
        guard += 1
        y_second = y + mod_d + p.main_aisle_mm
        if y_second + mod_d <= y1 + _EPS_MM:
            rows.append((int(y_second), -1))
            guard += 1
            y = y_second + mod_d          # 등을 맞댄 다음 쌍이 바로 붙는다(공용 헤드월)
        else:
            break

    if p.arrangement == "perimeter_then_island" and rows:
        # 남은 상단 띠를 벽에 붙여 한 행 더 회수한다
        used_top = max(r[0] for r in rows) + mod_d
        if y1 - used_top >= mod_d + p.main_aisle_mm:
            rows.append((int(y1 - mod_d), -1))
    return rows


def _pack_row(region, y: int, face: int, spec: ModuleSpec, x0: float, x1: float,
              p: LayoutParams, budget: int) -> list[tuple[int, int, int]]:
    """한 행을 좌→우로 채운다. 장애물(기둥·문)을 만나면 옆으로 밀어 다시 시도한다."""
    slots: list[tuple[int, int, int]] = []
    x = x0
    guard = 0
    max_guard = int((x1 - x0) / _SCAN_STEP_MM) + 2 * spec.mod_w
    while x + spec.mod_w <= x1 + _EPS_MM and len(slots) < budget and guard < max_guard:
        guard += 1
        rect = box(x, y, x + spec.mod_w, y + spec.mod_d)
        if region.contains(rect):
            slots.append((int(x), int(y), face))
            step = spec.pitch
            if p.arrangement == "pod_cluster" and len(slots) % int(defaults().get("pod_size", 4)) == 0:
                step += p.secondary_aisle_mm
            x += step
        else:
            x += _SCAN_STEP_MM
    return slots


# =============================================================== 후보 생성

@dataclass
class Candidate:
    params: LayoutParams
    items: list[PlacedItem] = field(default_factory=list)
    station_count: int = 0
    aisle_bands: list[tuple[float, float, float, float]] = field(default_factory=list)
    violation_count: int = 0


def _build(m: SpaceModel, p: LayoutParams, budget: int) -> Candidate:
    """파라미터 1조합으로 스테이션+장비를 배치한다(부속물 제외)."""
    spec = _module_spec(p)
    region, _poly = _placement_region(m, p)
    cand = Candidate(params=p)
    if region.is_empty or budget <= 0:
        return cand

    work = _transpose_polygon(region) if p.orientation == "y" else region
    x0, y0, x1, y1 = work.bounds
    rows = _row_plan(y0, y1, spec.mod_d, p)

    slots: list[tuple[int, int, int]] = []
    bands: list[tuple[float, float, float, float]] = []
    for ry, face in rows:
        if len(slots) >= budget:
            break
        row_slots = _pack_row(work, ry, face, spec, x0, x1, p, budget - len(slots))
        slots.extend(row_slots)
        if not row_slots:
            continue
        # 통로 띠는 그 행이 실제로 쓴 X 구간에만 잡는다.
        # (행 끝의 남는 공간까지 예약해버리면 부속시설을 놓을 자리가 사라진다)
        bx0 = min(s[0] for s in row_slots)
        bx1 = max(s[0] for s in row_slots) + spec.mod_w
        band_y0 = ry + spec.mod_d if face > 0 else ry - p.main_aisle_mm
        band_y1 = band_y0 + p.main_aisle_mm
        if band_y0 >= y0 and band_y1 <= y1:
            bands.append((bx0, band_y0, bx1, band_y1))

    items: list[PlacedItem] = []
    for n, (sx, sy, face) in enumerate(slots, start=1):
        for role, px, py, pw, pd in spec.parts(sx, sy, face):
            if p.orientation == "y":
                px, py, pw, pd = py, px, pd, pw
                rot = 90
            else:
                rot = 0
            if role == "chair":
                items.append(PlacedItem(
                    id=f"st-{n:03d}", kind=p.station_kind, origin=(int(px), int(py)),
                    w_mm=int(pw), d_mm=int(pd), rotation_deg=rot,
                    meta={"slot": n, "face": face, "arrangement": p.arrangement},
                ))
            else:
                items.append(PlacedItem(
                    id=f"mc-{n:03d}", kind=ItemKind.DIALYSIS_MACHINE,
                    origin=(int(px), int(py)), w_mm=int(pw), d_mm=int(pd),
                    rotation_deg=rot, meta={"serves": f"st-{n:03d}"},
                ))

    if p.orientation == "y":
        bands = [(by0, bx0, by1, bx1) for bx0, by0, bx1, by1 in bands]

    cand.items = items
    cand.station_count = len(slots)
    cand.aisle_bands = bands
    return cand


# =============================================================== 부속물 배치

def _item_boxes(items: list[PlacedItem]) -> list[Polygon]:
    return [box(i.origin[0], i.origin[1], i.origin[0] + i.w_mm, i.origin[1] + i.d_mm)
            for i in items]


_AUX_SCAN_STEP_MM = 250   # 부속물 자리 탐색 격자 (설계 치수가 아님)


def _place_aux(free, w: int, d: int, anchor: tuple[float, float]):
    """빈 공간에서 w×d(또는 90도 회전한 d×w)가 들어가는 자리를 찾는다.

    앵커에서 가까운 순으로 격자를 훑어 처음 들어가는 곳을 쓴다.
    반환값은 (좌하단 x, 좌하단 y, 실제 폭, 실제 깊이, 회전각).
    """
    if free.is_empty:
        return None
    short = min(w, d)
    core = free.buffer(-short / 2.0)
    if core.is_empty:
        return None
    cx0, cy0, cx1, cy1 = core.bounds
    ax, ay = anchor

    xs = _grid(cx0, cx1, _AUX_SCAN_STEP_MM)
    ys = _grid(cy0, cy1, _AUX_SCAN_STEP_MM)
    cands = sorted(((x, y) for x in xs for y in ys),
                   key=lambda pt: (pt[0] - ax) ** 2 + (pt[1] - ay) ** 2)
    for x, y in cands:
        for ww, dd, rot in ((w, d, 0), (d, w, 90)):
            rect = box(x - ww / 2, y - dd / 2, x + ww / 2, y + dd / 2)
            if free.contains(rect):
                return int(x - ww / 2), int(y - dd / 2), int(ww), int(dd), rot
    return None


def _grid(lo: float, hi: float, step: int) -> list[float]:
    if hi <= lo:
        return [lo]
    n = max(1, int((hi - lo) / step))
    return [lo + (hi - lo) * k / n for k in range(n + 1)]


def _add_support_items(m: SpaceModel, cand: Candidate) -> list[str]:
    """세면대·간호카운터·휠체어 파킹을 빈 공간에 배치한다. 실패는 한국어로 기록."""
    notes: list[str] = []
    n = cand.station_count
    if n == 0:
        return notes

    # 부속시설(세면대·간호카운터·휠체어 파킹)은 벽에 붙어도 된다.
    # 따라서 스테이션용 offset 영역이 아니라 경계 전체에서 자리를 찾는다.
    poly = _boundary_polygon(m.boundary)
    keepout = _door_keepout(m, poly)
    base = poly.difference(unary_union(keepout)) if keepout else poly
    if base.is_empty:
        return ["배치가능영역이 없어 부속시설을 놓지 못했습니다."]

    reserved = [box(*b) for b in cand.aisle_bands]
    # 부속실도 빼야 한다 — 안 그러면 세면대가 탈의실 안에 들어간다.
    blockers = (_item_boxes(cand.items) + reserved + _locked_boxes(m) + _zone_keepout(m))
    free = base.difference(unary_union(blockers)) if blockers else base
    rx0, ry0, rx1, ry1 = base.bounds

    def _drop(kind: ItemKind, key: str, prefix: str, count: int, anchor_fn) -> int:
        nonlocal free
        placed = 0
        fp = footprint(key)
        w, d = int(fp["w_mm"]), int(fp["d_mm"])
        for k in range(count):
            spot = _place_aux(free, w, d, anchor_fn(k, count))
            if spot is None:
                break
            px, py, pw, pd, rot = spot
            cand.items.append(PlacedItem(
                id=f"{prefix}-{k + 1:02d}", kind=kind, origin=(px, py),
                w_mm=pw, d_mm=pd, rotation_deg=rot, meta={"auto": True},
            ))
            free = free.difference(box(px, py, px + pw, py + pd))
            placed += 1
        return placed

    # 손위생 세면대 — 규칙 비율만큼, 치료구역에 고르게
    ratio = int(rule("HANDWASH_RATIO")["value"])
    need_sink = -(-n // ratio)
    got = _drop(ItemKind.HANDWASH_SINK, "handwash_sink", "sink", need_sink,
                lambda k, c: (rx0 + (rx1 - rx0) * (k + 0.5) / c, ry0))
    if got < need_sink:
        notes.append(f"세면대 {need_sink}개 중 {got}개만 놓을 자리가 있었습니다.")

    # 간호스테이션 — 관찰 커버리지 규칙만큼
    cover = int(rule("NURSE_STATION_COVERAGE")["value"])
    need_nurse = -(-n // cover)
    got = _drop(ItemKind.NURSE_COUNTER, "nurse_counter", "nurse", need_nurse,
                lambda k, c: (rx0 + (rx1 - rx0) * (k + 0.5) / c, (ry0 + ry1) / 2))
    if got < need_nurse:
        notes.append(f"간호스테이션 {need_nurse}개소 중 {got}개소만 놓을 자리가 있었습니다.")

    # 휠체어 파킹
    wc_ratio = int(rule("WHEELCHAIR_PARKING_RATIO")["value"])
    need_wc = -(-n // wc_ratio)
    got = _drop(ItemKind.WHEELCHAIR_BAY, "wheelchair_bay", "wc", need_wc,
                lambda k, c: (rx1, ry0 + (ry1 - ry0) * (k + 0.5) / c))
    if got < need_wc:
        notes.append(f"휠체어 파킹 {need_wc}면 중 {got}면만 놓을 자리가 있었습니다.")
    return notes


# =============================================================== 부속실(서비스 밴드)

_AUTO_ZONE_PREFIX = "auto-"
_MIN_ROOM_W_MM = 1200      # 서비스 밴드에서 실 하나의 최소 폭 (기하 하한, 설계 치수 아님)

_ZONE_KIND_BY_KEY = {
    "nurse": ZoneKind.NURSE,
    "water": ZoneKind.WATER_TREATMENT,
    "isolation": ZoneKind.ISOLATION,
    "soiled": ZoneKind.REPROCESSING_SOILED,
    "clean": ZoneKind.REPROCESSING_CLEAN,
    "support": ZoneKind.SUPPORT,
}


def ancillary_program(m: SpaceModel) -> list[dict]:
    """이 프로젝트에 필요한 부속실 목록을 규칙집에서 뽑는다.

    혈액투석실은 스테이션만으로 성립하지 않는다. 국내 도면 265건에서 관측된
    프로그램(창고 70.6% · RO실 61.9% · 간호사 스테이션 51.3% · 오물처리 48.3% …)을
    요구조건에 맞춰 골라낸다.
    """
    spec = load_ancillary_spec()
    if not spec:
        return []
    out: list[dict] = []
    for room in spec["program"]:
        key = room["key"]
        need = room.get("required", "optional")

        if need == "always":
            count = 1
        elif need == "common":
            count = 1
        elif need == "brief":
            if key == "ro_room":
                count = 1 if m.brief.include_water_treatment else 0
            elif key == "isolation_room":
                count = max(0, int(m.brief.isolation_room_count))
            elif key == "preparation_room":
                count = 1 if m.brief.include_reprocessing else 0
            else:
                count = 1
        else:                                   # optional
            count = 0

        # 재처리를 하지 않는 시설에는 린넨실·준비실을 만들지 않는다.
        if key in ("linen", "preparation_room") and not m.brief.include_reprocessing:
            count = 0

        for i in range(count):
            item = dict(room)
            item["index"] = i + 1
            out.append(item)
    out.sort(key=lambda r: r["priority"])
    return out


def load_ancillary_spec() -> dict:
    from app.design.rules import load_rules
    return load_rules().get("ancillary_rooms", {})


def _band_candidates(poly: Polygon, depth: int) -> list[tuple[str, Polygon, float]]:
    """경계의 네 변을 따라 깊이 depth의 서비스 밴드 후보를 만든다."""
    x0, y0, x1, y1 = poly.bounds
    return [
        ("bottom", box(x0, y0, x1, y0 + depth), x1 - x0),
        ("top", box(x0, y1 - depth, x1, y1), x1 - x0),
        ("left", box(x0, y0, x0 + depth, y1), y1 - y0),
        ("right", box(x1 - depth, y0, x1, y1), y1 - y0),
    ]


def _entrance_side(m: SpaceModel, poly: Polygon) -> str | None:
    """주출입구가 어느 변에 있는지. 대기·탈의·화장실을 그쪽에 모으기 위해 쓴다."""
    x0, y0, x1, y1 = poly.bounds
    for o in m.openings:
        if o.kind != "door":
            continue
        mx = (o.start[0] + o.end[0]) / 2
        my = (o.start[1] + o.end[1]) / 2
        d = {"bottom": abs(my - y0), "top": abs(my - y1),
             "left": abs(mx - x0), "right": abs(mx - x1)}
        side = min(d, key=d.get)
        if o.is_entrance:
            return side
    return None


def plan_ancillary_zones(m: SpaceModel) -> tuple[list[Zone], list[str]]:
    """부속실을 치료구역 한쪽 벽면의 서비스 밴드로 묶어 배치한다.

    국내 도면의 지배적 형태다 — 부속실을 흩뿌리지 않고 한 벽면에 띠로 모아
    치료구역을 통째로 남긴다. 출입구 쪽에는 대기·탈의·화장실을, 반대쪽에는
    RO실·오물처리·창고를 모아 오염→청결 동선을 한 방향으로 만든다.
    """
    notes: list[str] = []
    program = ancillary_program(m)
    if not program or m.boundary is None:
        return [], notes

    spec = load_ancillary_spec()
    depth = int(spec.get("band_depth_mm", 3000))
    poly = _boundary_polygon(m.boundary)

    # 실을 밴드 깊이에 맞춰 폭으로 환산한다(면적 보존).
    sized = []
    for r in program:
        area = int(r["w_mm"]) * int(r["d_mm"])
        w = max(_MIN_ROOM_W_MM, int(round(area / depth)))
        sized.append((r, w))
    total_w = sum(w for _, w in sized)

    entrance = _entrance_side(m, poly)
    cands = {side: (band, length) for side, band, length in _band_candidates(poly, depth)
             if poly.contains(band.buffer(-_EPS_MM))}
    if not cands:
        return [], ["[배치] 부속실을 놓을 벽면 띠를 확보하지 못했습니다. 공간이 너무 좁습니다."]

    def rank(side: str) -> tuple[int, int, float]:
        length = cands[side][1]
        return (0 if side == entrance else 1,          # 출입구가 있는 변 우선
                0 if length >= total_w else 1,         # 프로그램이 한 변에 다 들어가면 우선
                length)                                # 그다음 짧은 변(치료구역을 덜 깎는다)
    first = sorted(cands, key=rank)[0]

    # 한 변에 다 안 들어가면 이웃 변으로 꺾어 L자 서비스 밴드를 만든다.
    # 국내 도면에서도 부속실이 두 벽면에 걸쳐 L자로 도는 사례가 흔하다.
    chain = [first]
    if cands[first][1] < total_w:
        for nxt in _ADJACENT_SIDES[first]:
            if nxt in cands:
                chain.append(nxt)
                if sum(cands[s][1] for s in chain) >= total_w:
                    break

    # 출입구 쪽 → 치료구역 쪽 → 서비스 쪽 순으로 늘어놓는다.
    # 오물처리(service)가 대기·탈의(entrance)에서 최대한 멀어져 동선이 한 방향으로 흐른다.
    order = {"entrance": 0, "treatment": 1, "service": 2}
    sized.sort(key=lambda t: (order.get(t[0].get("adjacency", "service"), 3), t[0]["priority"]))

    zones: list[Zone] = []
    dropped: list[str] = []
    queue = list(sized)
    used_sides: list[str] = []

    for si, side in enumerate(chain):
        band, _length = cands[side]
        bx0, by0, bx1, by1 = band.bounds
        horizontal = side in ("bottom", "top")
        lo = (bx0 if horizontal else by0)
        hi = (bx1 if horizontal else by1)
        if si > 0:                      # 앞 변과 만나는 모서리는 비운다(중복 방지)
            lo += depth
        cursor = lo
        placed_here = 0
        while queue:
            r, w = queue[0]
            if cursor + w > hi + _EPS_MM:
                break
            queue.pop(0)
            if horizontal:
                rect = (cursor, by0, cursor + w, by1)
            else:
                rect = (bx0, cursor, bx1, cursor + w)
            rx0, ry0, rx1, ry1 = (int(v) for v in rect)
            suffix = f"-{r['index']}" if r.get("index", 1) > 1 else ""
            zones.append(Zone(
                id=f"{_AUTO_ZONE_PREFIX}{r['key']}{suffix}",
                kind=_ZONE_KIND_BY_KEY.get(r["zone_kind"], ZoneKind.SUPPORT),
                polygon=[(rx0, ry0), (rx1, ry0), (rx1, ry1), (rx0, ry1)],
                label_ko=r["label_ko"] + (f" {r['index']}" if r.get("index", 1) > 1 else ""),
            ))
            cursor += w
            placed_here += 1
        if placed_here:
            used_sides.append(side)
    dropped = [r["label_ko"] for r, _w in queue]

    if zones:
        where = "·".join(_SIDE_KO[s] for s in used_sides)
        notes.append(f"[배치] 부속실 {len(zones)}실을 {where} 벽면 서비스 밴드"
                     f"(깊이 {depth:,} mm)에 배치했습니다: "
                     + ", ".join(z.label_ko for z in zones))
    if dropped:
        notes.append(f"[배치] 자리가 모자라 넣지 못한 부속실: {', '.join(dropped)}. "
                     "공간을 넓히거나 목표 스테이션 수를 줄여야 합니다.")
    return zones, notes


_SIDE_KO = {"bottom": "하단", "top": "상단", "left": "좌측", "right": "우측"}
_ADJACENT_SIDES = {"bottom": ("left", "right"), "top": ("left", "right"),
                   "left": ("bottom", "top"), "right": ("bottom", "top")}


# =============================================================== 평가·정제

def _area_capacity(m: SpaceModel) -> int:
    """면적 규칙이 허용하는 최대 스테이션 수."""
    per = int(rule("AREA_PER_STATION")["value_mm2"])
    if per <= 0:
        return 0
    return int(m.usable_area_mm2() // per)


# 배치를 바꿔서 해소할 수 있는 규칙들. 후보 점수와 refine 루프는 이것만 본다.
# ISOLATION_ROOM_COUNT·WATER_TREATMENT_AREA처럼 사용자가 구역을 그려야 풀리는 규칙을
# 넣으면 refine 루프가 절대 만족될 수 없는 목표를 쫓게 된다.
_LAYOUT_CONTROLLABLE = (
    "GEOM_NO_OVERLAP", "GEOM_INSIDE_BOUNDARY",
    "STATION_SIDE_GAP", "STATION_WALL_GAP", "STATION_FOOT_CLEARANCE",
    "AISLE_WIDTH_GENERAL", "AISLE_WIDTH_STRETCHER", "KR_CORRIDOR_WIDTH",
    "ADA_ROUTE_WIDTH", "KR_DOOR_FRONT_CLEARANCE", "AREA_PER_STATION",
)


def _count_violations(m: SpaceModel, cand: Candidate) -> int:
    """후보 점수용 위반 수. severity가 아니라 '배치로 고칠 수 있는가'로 고른다.

    기하·이격·통로 위반은 대부분 grade가 reference라 severity=info다.
    severity로 세면 정작 배치가 고쳐야 할 문제가 점수에 안 잡힌다.
    """
    from app.design.rules import validate
    probe = SpaceModel(brief=m.brief, boundary=m.boundary, zones=m.zones,
                       openings=m.openings,
                       items=[i for i in m.items if i.locked] + cand.items)
    return sum(1 for v in validate(probe, only=list(_LAYOUT_CONTROLLABLE)))


def _param_grid(d: dict, station_kind: ItemKind, arrangement: str | None,
                main_aisle_mm: int | None = None,
                machine_position: str | None = None) -> list[LayoutParams]:
    side_gap = int(rule("STATION_SIDE_GAP")["value_mm"])
    arrangements = [arrangement] if arrangement else list(d["arrangement_options"])
    aisle = int(main_aisle_mm if main_aisle_mm else d["main_aisle_w_mm"])
    positions = [machine_position] if machine_position else ["headwall", "side"]
    grid = []
    for arr in arrangements:
        for orient in ("x", "y"):
            for mpos in positions:
                grid.append(LayoutParams(
                    arrangement=arr, orientation=orient, machine_position=mpos,
                    station_kind=station_kind,
                    main_aisle_mm=aisle,
                    secondary_aisle_mm=int(d["secondary_aisle_w_mm"]),
                    perimeter_offset_mm=int(d["perimeter_offset_mm"]),
                    side_gap_mm=side_gap,
                ))
    return grid


_ENGINE_NOTE_PREFIXES = ("[autolayout]", "[refine]", "[배치]")


def _strip_engine_notes(text: str | None) -> str:
    """이전 실행이 남긴 엔진 메모를 지운다. 사용자가 쓴 메모는 남긴다."""
    if not text:
        return ""
    keep = [ln for ln in text.splitlines()
            if not ln.lstrip().startswith(_ENGINE_NOTE_PREFIXES)]
    return "\n".join(keep).rstrip()


def _dedupe_ids(items: list[PlacedItem]) -> list[PlacedItem]:
    """잠긴 아이템끼리 ID가 겹치는 경우(손으로 고친 JSON)도 갈라놓는다."""
    seen: set[str] = set()
    for it in items:
        if it.id not in seen:
            seen.add(it.id)
            continue
        k = 2
        while f"{it.id}-{k}" in seen:
            k += 1
        it.id = f"{it.id}-{k}"
        seen.add(it.id)
    return items


def _uniquify(items: list[PlacedItem], taken: set[str]) -> list[PlacedItem]:
    """잠긴 아이템과 ID가 겹치면 접미사를 붙여 갈라놓는다.

    같은 ID가 둘이면 위반의 item_ids·캔버스 선택·DXF 내보내기가 전부 모호해진다.
    """
    for it in items:
        if it.id not in taken:
            taken.add(it.id)
            continue
        k = 2
        while f"{it.id}-{k}" in taken:
            k += 1
        it.id = f"{it.id}-{k}"
        taken.add(it.id)
    return items


def _score(cand: Candidate, target: int) -> tuple[int, int, int]:
    return (min(cand.station_count, target), -cand.violation_count, cand.station_count)


# =============================================================== 공개 API

def autolayout(m: SpaceModel, arrangement: str | None = None,
               strategy: dict | None = None) -> SpaceModel:
    """SpaceModel의 boundary를 읽어 items를 채워 반환한다.

    locked=True인 기존 아이템은 그대로 두고, 그 자리를 피해서 나머지를 재배치한다.
    strategy가 주어지면 arrangement·main_aisle_w_mm·machine_position을 그대로 따른다
    (LLM이 고른 파라미터. 좌표는 여전히 이 함수가 만든다).
    목표 대수를 못 채워도 예외를 던지지 않는다 — brief.notes에 한국어로 기록한다.
    """
    if m.boundary is None:
        raise ValueError("경계(boundary)가 없습니다. 먼저 도면을 불러오거나 치수를 입력하세요.")

    d = defaults()
    strategy = strategy or {}
    # 전략 파라미터로 탐색을 좁히는 것은 LLM이 실제로 고른 경우뿐이다.
    # 폴백(source="defaults")까지 따르면 16개 후보 중 2개만 돌게 되어
    # "이 공간의 최대 수용 대수"를 실제보다 적게 보고하게 된다.
    from_llm = strategy.get("source") == "llm"
    arrangement = arrangement or (strategy.get("arrangement") if from_llm else None)
    forced_aisle = strategy.get("main_aisle_w_mm") if from_llm else None
    forced_mpos = strategy.get("machine_position") if from_llm else None

    station_kind = ItemKind.STATION_BED if m.brief.station_type == "bed" else ItemKind.STATION_CHAIR
    requested = max(0, int(m.brief.target_station_count))

    cap = _area_capacity(m)
    target = min(requested, cap) if cap > 0 else 0
    notes: list[str] = []
    if cap < requested:
        notes.append(
            f"[배치] 면적 규칙({rule('AREA_PER_STATION')['value_display']}/대) 기준 이 공간의 "
            f"상한은 {cap}대입니다. 요청 {requested}대는 면적상 불가합니다."
        )

    kept = [i for i in m.items if i.locked]
    # 잠긴 스테이션도 목표 대수에 포함된다. 빼지 않으면 재배치할 때마다 대수가 불어난다.
    kept_stations = sum(
        1 for i in kept if i.kind in (ItemKind.STATION_CHAIR, ItemKind.STATION_BED))
    target = max(0, target - kept_stations)

    # --- 부속실 먼저 --------------------------------------------------------
    # 스테이션을 다 채운 뒤 남는 자리에 부속실을 끼워 넣으면 창고·RO실이 들어갈 곳이 없어진다.
    # 국내 도면이 그러듯 서비스 밴드를 먼저 떼어내고, 남은 면적에 스테이션을 채운다.
    user_zones = [z for z in m.zones if not z.id.startswith(_AUTO_ZONE_PREFIX)]
    auto_zones, zone_notes = plan_ancillary_zones(
        SpaceModel(brief=m.brief, boundary=m.boundary, zones=user_zones,
                   openings=m.openings, items=m.items))
    m.zones = user_zones + auto_zones
    notes.extend(zone_notes)

    grid = _param_grid(d, station_kind, arrangement, forced_aisle, forced_mpos)
    pool: list[Candidate] = []
    best: Candidate | None = None
    if target > 0:
        for p in grid:
            cand = _build(m, p, target)
            if cand.station_count == 0:
                continue
            cand.violation_count = _count_violations(m, cand)
            pool.append(cand)
            if best is None or _score(cand, target) > _score(best, target):
                best = cand

    # --- refine 루프: 배치로 고칠 수 있는 위반이 남으면 이격/통로를 넓혀 재시도 ----
    passes = int(d.get("refine_max_passes", 2))
    gap_step = float(d.get("refine_side_gap_step_ratio", 0.25))
    aisle_step = float(d.get("refine_aisle_step_ratio", 0.10))
    if best is not None and best.violation_count > 0 and passes > 0:
        base = best
        before = best.violation_count
        ran = 0
        for step in range(1, passes + 1):
            p = replace(
                base.params,
                side_gap_mm=int(base.params.side_gap_mm * (1 + gap_step * step)),
                main_aisle_mm=int(base.params.main_aisle_mm * (1 + aisle_step * step)),
            )
            cand = _build(m, p, target)
            ran += 1
            if cand.station_count == 0:
                continue
            cand.violation_count = _count_violations(m, cand)
            pool.append(cand)
            if _score(cand, target) > _score(best, target):
                best = cand
            if best.violation_count == 0:
                break
        if best.violation_count < before:
            notes.append(f"[refine] 재조정 {ran}회로 배치 관련 위반을 "
                         f"{before}건 → {best.violation_count}건으로 줄였습니다.")
        else:
            notes.append(f"[refine] 재조정 {ran}회를 시도했지만 배치 관련 위반 "
                         f"{before}건을 더 줄이지 못했습니다.")

    # --- 부속시설까지 넣은 상태로 상위 후보를 다시 채점한다 --------------------
    # 세면대·간호카운터·휠체어를 나중에 끼워 넣으면 그것이 만드는 통로 위반이
    # 점수에 안 잡힌다. 엔진은 0건이라 믿는데 사용자는 4건을 받는 일이 생긴다.
    final_notes: list[str] = []
    if pool:
        ranked = sorted(pool, key=lambda c: _score(c, target), reverse=True)[:_TOP_K]
        scored: list[tuple[Candidate, list[str]]] = []
        for c in ranked:
            trial = Candidate(params=c.params, items=copy.deepcopy(c.items),
                              station_count=c.station_count,
                              aisle_bands=list(c.aisle_bands))
            trial_notes = _add_support_items(m, trial)
            trial.violation_count = _count_violations(m, trial)
            scored.append((trial, trial_notes))
        best, final_notes = max(scored, key=lambda t: _score(t[0], target))
        # 대수를 최대로 잡은 안에 배치 관련 위반이 남았고, 조금 덜 넣으면
        # 깨끗해지는 안이 있다면 그 선택지를 사용자에게 알려준다.
        if best.violation_count > 0:
            final_notes.append(
                f"[배치] 이 안에는 배치 관련 참고 위반 {best.violation_count}건이 남아 있습니다.")
            clean = [c for c, _ in scored
                     if c.violation_count == 0 and c.station_count > 0]
            if clean:
                alt = max(clean, key=lambda c: c.station_count)
                if alt.station_count < best.station_count:
                    final_notes.append(
                        f"[배치] 목표를 {alt.station_count + kept_stations}대로 줄이면 "
                        f"그 위반이 사라지는 배치안이 있습니다.")
    else:
        best = Candidate(params=grid[0])
        final_notes = _add_support_items(m, best)
    notes.extend(final_notes)

    placed_n = best.station_count + kept_stations
    if placed_n < requested:
        notes.append(f"[배치] 이 공간의 최대 수용 대수: {placed_n}대 (요청 {requested}대)")

    m.items = _dedupe_ids(kept) + _uniquify(best.items, {i.id for i in kept})
    bp = best.params
    head = (f"[autolayout] 전략={bp.arrangement}, 방향={bp.orientation}, "
            f"장비위치={bp.machine_position}, 배치 {placed_n}/{requested}대")
    # 이전 실행이 남긴 엔진 메모는 지운다. 안 그러면 모순된 줄이 쌓인다.
    m.brief.notes = "\n".join(
        [_strip_engine_notes(m.brief.notes), head, *notes]).strip()
    return m


# =============================================================== 기하 감사

def geometry_audit(m: SpaceModel) -> list[str]:
    """엔진 불변식 점검. 설계 규칙이 아니라 '절대 일어나면 안 되는 일' 목록이다.

    테스트가 쓴다. 사용자 대면 위반(Violation)과는 별개다.
    """
    problems: list[str] = []
    if m.boundary is None:
        return ["경계가 없습니다."]
    poly = _boundary_polygon(m.boundary).buffer(_EPS_MM)
    boxes = {i.id: box(i.origin[0], i.origin[1],
                       i.origin[0] + i.w_mm, i.origin[1] + i.d_mm) for i in m.items}
    for iid, b in boxes.items():
        if not poly.contains(b):
            problems.append(f"{iid}: 아이템이 경계를 벗어나거나 기둥과 겹칩니다.")
    ids = list(boxes)
    for a in range(len(ids)):
        for c in range(a + 1, len(ids)):
            if boxes[ids[a]].intersection(boxes[ids[c]]).area > _EPS_MM:
                problems.append(f"{ids[a]} × {ids[c]}: 아이템이 서로 겹칩니다.")
    return problems
