"""규칙 로더 + 검증 엔진.

원칙: 수치는 전부 data/rules/dialysis_rules_v1.json에서 온다.
이 파일에 치수 매직넘버를 쓰지 마라.

검증기 작성 규칙
----------------
* `@check("RULE_ID")` 로 등록한다. 함수는 `list[Violation]`을 반환한다.
* 수치는 반드시 `rule(...)` / `footprint(...)` / `defaults(...)` 로 가져온다.
* 각 Violation에 `location`을 채운다. 프런트엔드가 그 지점을 하이라이트한다.
* 같은 규칙에서 위반이 쏟아지면 `_cap()` 으로 잘라 상위 N건만 보고한다.
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union

from app.model.space import ItemKind, SpaceModel, Violation, ZoneKind

RULES_PATH = Path(__file__).resolve().parents[3] / "data" / "rules" / "dialysis_rules_v1.json"

# 보고 상한 — 설계 치수가 아니라 UI 가독성을 위한 값이다.
_MAX_REPORTED_PER_RULE = 20
_MAX_STATION_ROWS_PER_RULE = 6   # 스테이션마다 반복되는 규칙은 패널이 길어지지 않게 더 짧게 자른다
_EPS_MM = 1.0


@lru_cache(maxsize=1)
def load_rules(path: str | None = None) -> dict:
    p = Path(path) if path else RULES_PATH
    return json.loads(p.read_text(encoding="utf-8"))


def rule(rule_id: str) -> dict:
    """규칙 1건 조회. 없으면 KeyError — 조용히 넘어가지 않는다."""
    for r in load_rules()["rules"]:
        if r["id"] == rule_id:
            return r
    raise KeyError(f"규칙 미정의: {rule_id}. dialysis_rules_v1.json에 먼저 추가할 것.")


def footprint(kind: str) -> dict:
    return load_rules()["equipment_footprints"][kind]


def defaults() -> dict:
    return load_rules()["layout_defaults"]


def active_band(r: dict, n_stations: int) -> dict:
    """규모 밴드가 있는 규칙에서 현재 스테이션 수에 해당하는 밴드를 고른다.

    출처가 규정한 밴드 범위를 벗어나면 마지막 밴드를 하한으로 쓰되
    `above_max=True`와 `confidence: unverified`, caveat 문구를 함께 돌려준다.
    검증기와 PDF·리포트가 같은 값을 쓰도록 계산은 여기 한 군데에만 둔다.

    반환: {value_mm2, value_display, confidence, above_max, caveat_ko}
    """
    bands = r.get("bands")
    if not bands:
        return {"value_mm2": r.get("value_mm2"), "value_display": r.get("value_display", ""),
                "confidence": r.get("confidence", "unverified"),
                "above_max": False, "caveat_ko": ""}
    for b in bands:
        if int(b["min_stations"]) <= n_stations <= int(b["max_stations"]):
            return {"value_mm2": int(b["value_mm2"]), "value_display": b["value_display"],
                    "confidence": b.get("confidence", r.get("confidence", "unverified")),
                    "above_max": False, "caveat_ko": ""}
    last = bands[-1]
    above = r.get("above_max_band", {})
    return {"value_mm2": int(last["value_mm2"]), "value_display": last["value_display"],
            "confidence": above.get("confidence", "unverified"),
            "above_max": True, "caveat_ko": above.get("message_ko", "")}


def source_label_ko(r: dict) -> str:
    """UI·도면에 붙일 출처 배지 문구.

    grade는 규범적 강도(권고/참고)이고 origin은 출처의 국적이다.
    국내 학회지 근거를 '해외 참고'로 표시하던 문제를 막기 위해 둘을 분리한다.
    """
    doc = load_rules()
    if r["grade"] == "recommended":
        return "국내 권고"
    origin = doc["sources"].get(r["source_id"], {}).get("origin", "intl")
    return doc.get("origin_labels", {}).get(origin, "해외 참고")


# ---------------------------------------------------------------- 검증기 등록

CheckFn = "callable"
_CHECKS: dict[str, CheckFn] = {}
_AREA_EPS_MM2 = 1.0   # 이보다 작은 겹침은 반올림 오차로 본다 (설계 치수 아님)


def check(rule_id: str):
    """검증 함수 등록 데코레이터. 함수는 list[Violation]을 반환한다."""
    def deco(fn):
        _CHECKS[rule_id] = fn
        return fn
    return deco


def _severity(r: dict) -> str:
    """규칙 JSON이 severity를 명시하면 그것을 쓰고, 없으면 등급에서 유도한다.

    기하 불변식(아이템이 벽을 뚫음·서로 겹침)은 출처 성격상 grade가 reference지만
    참고사항이 아니라 즉시 고쳐야 할 오류다. 그런 규칙은 JSON에서 severity=warn을 명시한다.
    """
    explicit = r.get("severity")
    if explicit in ("warn", "info"):
        return explicit
    return "warn" if r["grade"] == "recommended" else "info"


def _violation(r: dict, message: str, actual: str, required: str, **kw) -> Violation:
    return Violation(
        rule_id=r["id"],
        grade=r["grade"],
        severity=_severity(r),
        message_ko=message,
        actual=actual,
        required=required,
        source_id=r["source_id"],
        **kw,
    )


def _cap(r: dict, out: list[Violation], limit: int | None = None) -> list[Violation]:
    """위반이 너무 많으면 잘라내고 마지막에 요약 1건을 붙인다."""
    limit = _MAX_REPORTED_PER_RULE if limit is None else limit
    if len(out) <= limit:
        return out
    rest = len(out) - limit
    trimmed = out[:limit]
    trimmed.append(_violation(
        r, f"같은 유형의 위반 {rest}건을 더 생략했습니다.",
        f"총 {len(out)}건", "0건",
    ))
    return trimmed


def _polygons(geom) -> list[Polygon]:
    """Polygon | MultiPolygon | 빈 도형을 항상 Polygon 리스트로 만든다.

    자기교차 폴리라인(CAD에서 흔한 실수)은 buffer(0) 후 MultiPolygon이 되고,
    그 상태에서 .exterior에 접근하면 AttributeError로 500이 난다. 여기서 흡수한다.
    """
    if geom is None or geom.is_empty:
        return []
    if hasattr(geom, "geoms"):
        return [g for g in geom.geoms if isinstance(g, Polygon) and not g.is_empty]
    return [geom] if isinstance(geom, Polygon) else []


# ---------------------------------------------------------------- 기하 헬퍼

def _item_box(i) -> Polygon:
    return box(i.origin[0], i.origin[1], i.origin[0] + i.w_mm, i.origin[1] + i.d_mm)


def _center(i) -> tuple[int, int]:
    return (int(i.origin[0] + i.w_mm // 2), int(i.origin[1] + i.d_mm // 2))


def _boundary_polygon(m: SpaceModel):
    """경계 도형. 자기교차 경계는 MultiPolygon이 될 수 있으므로 그대로 돌려준다."""
    if m.boundary is None or len(m.boundary.outline) < 3:
        return None
    # 꼭짓점 2개짜리 '구멍'은 링이 될 수 없다. shapely에 그대로 넘기면
    # "A linearring requires at least 4 coordinates" 로 500이 난다.
    holes = [h for h in m.boundary.holes if len(h) >= 3]
    poly = Polygon(m.boundary.outline, holes)
    if not poly.is_valid:
        poly = poly.buffer(0)
    return None if poly.is_empty else poly


def _free_space(m: SpaceModel):
    """경계에서 배치된 아이템을 뺀 빈 공간. 통로 폭 판정의 기준면이다."""
    poly = _boundary_polygon(m)
    if poly is None:
        return None
    if not m.items:
        return poly
    return poly.difference(unary_union([_item_box(i) for i in m.items]))


def _side_edges(i) -> list[LineString]:
    """스테이션의 '측면' 두 변. 회전각으로 어느 축이 측면인지 정한다."""
    x0, y0 = i.origin
    x1, y1 = x0 + i.w_mm, y0 + i.d_mm
    if int(i.rotation_deg) % 180 == 0:
        return [LineString([(x0, y0), (x0, y1)]), LineString([(x1, y0), (x1, y1)])]
    return [LineString([(x0, y0), (x1, y0)]), LineString([(x0, y1), (x1, y1)])]


def _access_bands(i, depth: float) -> list[Polygon]:
    """아이템의 네 면 앞에 깊이 depth의 접근 띠를 만든다."""
    x0, y0 = i.origin
    x1, y1 = x0 + i.w_mm, y0 + i.d_mm
    return [
        box(x0, y1, x1, y1 + depth),          # 위
        box(x0, y0 - depth, x1, y0),          # 아래
        box(x1, y0, x1 + depth, y1),          # 오른쪽
        box(x0 - depth, y0, x0, y1),          # 왼쪽
    ]


def _has_clear_access(free, i, depth: float) -> bool:
    """네 면 중 최소 한 면에 깊이 depth의 빈 띠가 확보되어 있는가."""
    if free is None or free.is_empty:
        return False
    return any(free.contains(b.buffer(-_EPS_MM)) for b in _access_bands(i, depth))


def _zone_polygon(z) -> Polygon | None:
    if len(z.polygon) < 3:
        return None
    p = Polygon(z.polygon)
    return p if p.is_valid else p.buffer(0)


# ================================================================ 면적·프로그램

@check("AREA_PER_STATION")
def _check_area_per_station(m: SpaceModel) -> list[Violation]:
    r = rule("AREA_PER_STATION")
    n = len(m.stations())
    if n == 0:
        return []
    per = m.usable_area_mm2() // n
    if per < r["value_mm2"]:
        return [_violation(
            r,
            f"스테이션 1개당 면적이 부족합니다. ({n}대 배치 기준)",
            f"{per / 1_000_000:.2f} ㎡/대",
            r["value_display"] + " 이상",
        )]
    return []


@check("ISOLATION_ROOM_COUNT")
def _check_isolation_count(m: SpaceModel) -> list[Violation]:
    r = rule("ISOLATION_ROOM_COUNT")
    have = sum(1 for z in m.zones if z.kind == ZoneKind.ISOLATION)
    need = max(r["value"], m.brief.isolation_room_count)
    if have < need:
        return [_violation(r, "격리 투석실이 부족합니다.", f"{have}실", f"{need}실 이상")]
    return []


@check("ISOLATION_ROOM_AREA")
def _check_isolation_area(m: SpaceModel) -> list[Violation]:
    r = rule("ISOLATION_ROOM_AREA")
    need = int(r["value_mm2"])
    out: list[Violation] = []
    for z in m.zones:
        if z.kind != ZoneKind.ISOLATION:
            continue
        p = _zone_polygon(z)
        if p is None:
            continue
        if p.area < need:
            out.append(_violation(
                r, f"격리 투석실 '{z.label_ko or z.id}' 면적이 부족합니다.",
                f"{p.area / 1_000_000:.2f} ㎡", r["value_display"] + " 이상",
                location=(int(p.centroid.x), int(p.centroid.y)),
            ))
    return _cap(r, out)


@check("WATER_TREATMENT_AREA")
def _check_water_area(m: SpaceModel) -> list[Violation]:
    r = rule("WATER_TREATMENT_AREA")
    if not m.brief.include_water_treatment:
        return []
    zones = [z for z in m.zones if z.kind == ZoneKind.WATER_TREATMENT]
    n = len(m.stations())

    # 밴드 경계값은 코드가 아니라 규칙 JSON에 있다 (VA PG-18 Ch.316은 1~10 / 11~22만 제시).
    # 계산은 active_band() 한 군데에서만 한다 — PDF·리포트도 같은 함수를 쓴다.
    band = active_band(r, n)
    need = int(band["value_mm2"])
    display = band["value_display"]
    suffix = (" ※ " + band["caveat_ko"]) if band["above_max"] and band["caveat_ko"] else ""

    if not zones:
        return [_violation(
            r, "수처리실(RO실) 구역이 지정되지 않았습니다." + suffix,
            "0 ㎡", display + " 이상")]
    out: list[Violation] = []
    for z in zones:
        p = _zone_polygon(z)
        if p is None:
            continue
        if p.area < need:
            out.append(_violation(
                r, f"수처리실 '{z.label_ko or z.id}' 면적이 부족합니다." + suffix,
                f"{p.area / 1_000_000:.2f} ㎡", display + " 이상",
                location=(int(p.centroid.x), int(p.centroid.y)),
            ))
    return _cap(r, out)


@check("HANDWASH_RATIO")
def _check_handwash(m: SpaceModel) -> list[Violation]:
    r = rule("HANDWASH_RATIO")
    n_station = len(m.stations())
    if n_station == 0:
        return []
    n_sink = sum(1 for i in m.items if i.kind == ItemKind.HANDWASH_SINK)
    need = -(-n_station // r["value"])  # ceil
    if n_sink < need:
        return [_violation(
            r, "손위생 세면대 수가 부족합니다.",
            f"{n_sink}개 (스테이션 {n_station}대)", f"{need}개 이상",
        )]
    return []


@check("NURSE_STATION_COVERAGE")
def _check_nurse_coverage(m: SpaceModel) -> list[Violation]:
    r = rule("NURSE_STATION_COVERAGE")
    n = len(m.stations())
    if n == 0:
        return []
    counters = [i for i in m.items if i.kind == ItemKind.NURSE_COUNTER]
    if not counters:
        return [_violation(
            r, "간호스테이션이 없습니다. 전 스테이션을 관찰할 수 없습니다.",
            f"간호스테이션 0개소 / 스테이션 {n}대", f"1개소당 {r['value']}대 이하",
        )]
    per = math.ceil(n / len(counters))
    if per > int(r["value"]):
        return [_violation(
            r, "간호스테이션 1개소가 담당하는 스테이션이 너무 많습니다.",
            f"1개소당 {per}대", f"{r['value']}대 이하",
            location=_center(counters[0]),
        )]
    return []


# 아이템을 놓으면 안 되는 구역. 치료구역과 통로는 제외한다.
_FOREIGN_ZONE_KINDS = tuple(k for k in ZoneKind
                            if k not in (ZoneKind.TREATMENT, ZoneKind.CIRCULATION))


@check("GEOM_ZONE_CONFLICT")
def _check_zone_conflict(m: SpaceModel) -> list[Violation]:
    """창고나 오물처리실 안에 베드가 놓인 도면은 지을 수 없다.

    자동배치는 부속실을 회피영역으로 빼므로 이런 일이 없다. 그런데 **도면을 읽어
    들인 배치는 아무도 확인하지 않고 있었다.** 읽은 도면을 그대로 검증하는 것이
    이 도구의 쓰임 중 하나이므로, 그 경로에도 같은 눈이 있어야 한다.
    """
    r = rule("GEOM_ZONE_CONFLICT")
    zones = [(z, _zone_polygon(z)) for z in m.zones if z.kind in _FOREIGN_ZONE_KINDS]
    zones = [(z, p) for z, p in zones if p is not None and not p.is_empty]
    if not zones or not m.items:
        return []

    out: list[Violation] = []
    for it in m.items:
        bx = _item_box(it)
        for z, poly in zones:
            inter = bx.intersection(poly)
            if inter.is_empty or inter.area <= _AREA_EPS_MM2:
                continue
            out.append(_violation(
                r, f"'{it.id}'이(가) '{z.label_ko or z.id}' 구역을 침범합니다.",
                f"{inter.area / 1_000_000:.2f} \u33a1 침범", "침범 없음",
                item_ids=[it.id],
                location=(int(inter.centroid.x), int(inter.centroid.y)),
            ))
    return _cap(r, out)


@check("SIGHTLINE_OBSTRUCTION_HEIGHT")
def _check_sightline(m: SpaceModel) -> list[Violation]:
    """간호스테이션에서 각 스테이션까지의 시선이 높은 물체에 막히는가.

    규칙이 말하는 것은 '높은 물건이 있으면 안 된다'가 아니라 **시야를 막으면 안 된다**이다.
    그래서 간호 카운터에서 각 스테이션으로 선을 긋고, 그 선을 가로지르는 물체 중
    기준 높이를 넘는 것만 본다. 투석 체어·침대 자체는 규칙 원문이 제외한다
    (리클라이너 등받이가 기립 시 기준을 넘어 오탐이 된다).

    높이를 모르는 아이템(h_mm=None)은 판정에서 빼고, 그 사실을 보고한다 —
    모르는 것을 '문제 없음'으로 넘기지 않는다.
    """
    r = rule("SIGHTLINE_OBSTRUCTION_HEIGHT")
    stations = m.stations()
    counters = [i for i in m.items if i.kind == ItemKind.NURSE_COUNTER]
    if not stations or not counters:
        return []

    limit = int(r["value_mm"])
    station_ids = {i.id for i in stations}
    blockers = [i for i in m.items
                if i.id not in station_ids
                and i.kind not in (ItemKind.STATION_CHAIR, ItemKind.STATION_BED)
                and isinstance(i.h_mm, int) and i.h_mm > limit]
    unknown = [i for i in m.items
               if i.id not in station_ids
               and i.kind not in (ItemKind.STATION_CHAIR, ItemKind.STATION_BED)
               and i.h_mm is None]

    out: list[Violation] = []
    if blockers:
        boxes = [(i, _item_box(i)) for i in blockers]
        for st in stations:
            sx, sy = _center(st)
            best: tuple[int, PlacedItem] | None = None
            for c in counters:
                ray = LineString([_center(c), (sx, sy)])
                hits = [i for i, bx in boxes
                        if i.meta.get("serves") != st.id and ray.intersects(bx)]
                if not hits:
                    best = None
                    break                      # 이 카운터에서는 보인다 — 통과
                tallest = max(hits, key=lambda i: i.h_mm or 0)
                if best is None or (tallest.h_mm or 0) > best[0]:
                    best = ((tallest.h_mm or 0), tallest)
            if best is not None:
                h, obj = best
                out.append(_violation(
                    r, "간호스테이션에서 이 스테이션이 보이지 않습니다. "
                       "시선을 가로지르는 물체가 기준 높이를 넘습니다.",
                    f"방해물 높이 {h:,} mm ({obj.id})", f"{r['value_display']} 이하",
                    item_ids=[st.id, obj.id], location=(sx, sy),
                ))
    if not blockers and unknown:
        out.append(_violation(
            r, "시야 방해물을 판정하지 못했습니다. 배치된 물체에 높이 정보가 없습니다.",
            f"높이 미상 {len(unknown)}개", f"{r['value_display']} 이하",
        ))
    return _cap(r, out)


@check("MED_SAFETY_ZONE_GAP")
def _check_med_zone_gap(m: SpaceModel) -> list[Violation]:
    """약품 조제구역과 환자 스테이션 사이 이격.

    약품구역(ZoneKind.MEDICATION)이 없으면 검사하지 않는다 — 없는 것을 위반이라고
    하지 않는다. 도면에서 '약품·조제·투약' 실명을 읽으면 이 구역이 생긴다.
    """
    r = rule("MED_SAFETY_ZONE_GAP")
    zones = [z for z in m.zones if z.kind == ZoneKind.MEDICATION]
    stations = m.stations()
    if not zones or not stations:
        return []

    need = int(r["value_mm"])
    out: list[Violation] = []
    for z in zones:
        poly = _zone_polygon(z)
        if poly is None or poly.is_empty:
            continue
        for st in stations:
            gap = poly.distance(_item_box(st))
            if gap < need:
                out.append(_violation(
                    r, f"약품구역 '{z.label_ko or z.id}'과(와) 스테이션이 너무 가깝습니다.",
                    f"{gap:,.0f} mm", f"{r['value_display']} 이상",
                    item_ids=[st.id], location=_center(st),
                ))
    return _cap(r, out)


@check("WHEELCHAIR_PARKING_RATIO")
def _check_wheelchair(m: SpaceModel) -> list[Violation]:
    r = rule("WHEELCHAIR_PARKING_RATIO")
    n = len(m.stations())
    if n == 0:
        return []
    have = sum(1 for i in m.items if i.kind == ItemKind.WHEELCHAIR_BAY)
    need = -(-n // int(r["value"]))
    if have < need:
        return [_violation(
            r, "휠체어 보관·대기 공간이 부족합니다.",
            f"{have}면 (스테이션 {n}대)", f"{need}면 이상",
        )]
    return []


@check("ISOLATION_MACHINE_RATIO")
def _check_isolation_machines(m: SpaceModel) -> list[Violation]:
    r = rule("ISOLATION_MACHINE_RATIO")
    pos = int(m.brief.hbsag_positive_patients)
    if pos <= 0:
        return []
    need = -(-pos // int(r["value"]))
    iso_ids = {z.id for z in m.zones if z.kind == ZoneKind.ISOLATION}
    iso_polys = [p for p in (_zone_polygon(z) for z in m.zones
                             if z.kind == ZoneKind.ISOLATION) if p is not None]
    have = 0
    for i in m.items:
        if i.kind != ItemKind.DIALYSIS_MACHINE:
            continue
        if i.zone_id in iso_ids:
            have += 1
            continue
        c = _item_box(i).centroid
        if any(p.contains(c) for p in iso_polys):
            have += 1
    if have < need:
        return [_violation(
            r, "격리 투석기 대수가 부족합니다.",
            f"{have}대 (HBsAg 양성 {pos}명)", f"{need}대 이상",
        )]
    return []


@check("REPROCESSING_FLOW")
def _check_reprocessing_flow(m: SpaceModel) -> list[Violation]:
    """오염→청결 일방향 동선. 두 구역이 모두 있어야 하고 서로 겹치면 안 된다."""
    r = rule("REPROCESSING_FLOW")
    if not m.brief.include_reprocessing:
        return []
    soiled = [z for z in m.zones if z.kind == ZoneKind.REPROCESSING_SOILED]
    clean = [z for z in m.zones if z.kind == ZoneKind.REPROCESSING_CLEAN]
    if not soiled or not clean:
        return [_violation(
            r, "재처리 구역이 오염/청결로 분리되어 있지 않습니다.",
            f"오염 {len(soiled)}실 / 청결 {len(clean)}실", "각 1실 이상, 분리",
        )]
    out: list[Violation] = []
    for zs in soiled:
        ps = _zone_polygon(zs)
        for zc in clean:
            pc = _zone_polygon(zc)
            if ps is None or pc is None:
                continue
            inter = ps.intersection(pc)
            if inter.area > _EPS_MM:
                out.append(_violation(
                    r, f"오염구역 '{zs.label_ko or zs.id}'과 청결구역 "
                       f"'{zc.label_ko or zc.id}'이 겹칩니다. 일방향 동선이 깨집니다.",
                    f"겹침 {inter.area / 1_000_000:.2f} ㎡", "겹침 없음",
                    location=(int(inter.centroid.x), int(inter.centroid.y)),
                ))
    return _cap(r, out)


# ================================================================ 이격거리

def _side_axis(i) -> str:
    """스테이션의 '측면'이 향한 축. 회전 0/180이면 X, 90/270이면 Y."""
    return "x" if int(i.rotation_deg) % 180 == 0 else "y"


def _pairwise_side_gap(m: SpaceModel, r: dict, msg: str) -> list[Violation]:
    """같은 열에 나란한 스테이션 쌍의 측면 이격을 AABB로 검사한다.

    '측면'은 회전각에 따라 달라진다. 90도 돌아간 스테이션은 Y축이 측면이다.
    두 스테이션의 측면 축이 다르면(서로 직교) 나란하다고 보지 않는다.
    """
    need = int(r["value_mm"])
    out: list[Violation] = []
    st = m.stations()
    for a_i in range(len(st)):
        for b_i in range(a_i + 1, len(st)):
            a, b = st[a_i], st[b_i]
            axis = _side_axis(a)
            if axis != _side_axis(b):
                continue
            ax0, ay0 = a.origin; ax1, ay1 = ax0 + a.w_mm, ay0 + a.d_mm
            bx0, by0 = b.origin; bx1, by1 = bx0 + b.w_mm, by0 + b.d_mm
            if axis == "x":
                if min(ay1, by1) - max(ay0, by0) <= 0:   # 같은 열이 아니다
                    continue
                gap = max(bx0 - ax1, ax0 - bx1)
            else:
                if min(ax1, bx1) - max(ax0, bx0) <= 0:
                    continue
                gap = max(by0 - ay1, ay0 - by1)
            if gap < need:
                out.append(_violation(
                    r, msg, f"{max(gap, 0):,} mm", f"{need:,} mm 이상",
                    item_ids=[a.id, b.id],
                    location=(int((ax0 + ax1 + bx0 + bx1) // 4),
                              int((ay0 + ay1 + by0 + by1) // 4)),
                ))
    return _cap(r, out)


@check("STATION_SIDE_GAP")
def _check_side_gap(m: SpaceModel) -> list[Violation]:
    return _pairwise_side_gap(m, rule("STATION_SIDE_GAP"),
                              "스테이션 간 측면 이격이 부족합니다.")


@check("KR_BED_SPACING_IC")
def _check_bed_spacing_ic(m: SpaceModel) -> list[Violation]:
    """차단막으로 대체 가능한 권고라 쌍마다 알리지 않고 1건으로 묶어 보고한다."""
    r = rule("KR_BED_SPACING_IC")
    hits = _pairwise_side_gap(m, r, "")
    if not hits:
        return []
    gaps = []
    for v in hits:
        try:
            gaps.append(int(v.actual.replace(",", "").replace(" mm", "")))
        except ValueError:
            continue
    worst = min(gaps) if gaps else 0
    return [_violation(
        r,
        f"감염관리 관점의 침상 간 간격(2 m)에 못 미치는 조합이 {len(hits)}쌍 있습니다. "
        "커튼·스크린 등 물리적 차단막을 설치하면 이 권고는 대체할 수 있습니다.",
        f"최소 {worst:,} mm ({len(hits)}쌍)", r["value_display"],
        item_ids=hits[0].item_ids, location=hits[0].location,
    )]


@check("STATION_WALL_GAP")
def _check_wall_gap(m: SpaceModel) -> list[Violation]:
    """스테이션 '측면'과 벽/기둥 사이 이격. 머리맡(헤드월) 쪽은 대상이 아니다."""
    r = rule("STATION_WALL_GAP")
    poly = _boundary_polygon(m)
    if poly is None:
        return []
    need = int(r["value_mm"])
    rings = []
    for g in _polygons(poly):
        rings.append(g.exterior)
        rings.extend(g.interiors)
    if not rings:
        return []
    walls = unary_union(rings)
    out: list[Violation] = []
    for st in m.stations():
        for edge in _side_edges(st):
            dist = edge.distance(walls)
            if dist < need - _EPS_MM:
                out.append(_violation(
                    r, "스테이션 측면과 벽·기둥 사이 이격이 부족합니다.",
                    f"{int(dist):,} mm", f"{need:,} mm 이상",
                    item_ids=[st.id], location=_center(st),
                ))
                break
    return _cap(r, out)


@check("STATION_FOOT_CLEARANCE")
def _check_foot_clearance(m: SpaceModel) -> list[Violation]:
    """체어 완전 전개 시 발치 여유. 네 면 중 한 면이라도 확보되면 통과."""
    r = rule("STATION_FOOT_CLEARANCE")
    free = _free_space(m)
    if free is None:
        return []
    need = int(r["value_mm"])
    out: list[Violation] = []
    for st in m.stations():
        if not _has_clear_access(free, st, need):
            out.append(_violation(
                r, "스테이션 발치(足) 여유거리가 확보되지 않았습니다.",
                "확보된 면 없음", f"{need:,} mm 이상 (1개 면 이상)",
                item_ids=[st.id], location=_center(st),
            ))
    return _cap(r, out)


@check("KR_DOOR_FRONT_CLEARANCE")
def _check_door_front(m: SpaceModel) -> list[Violation]:
    """문 앞 전면 유효거리 안에 아이템이 들어와 있으면 위반."""
    r = rule("KR_DOOR_FRONT_CLEARANCE")
    poly = _boundary_polygon(m)
    if poly is None or not m.openings:
        return []
    need = int(r["value_mm"])
    cx, cy = poly.centroid.x, poly.centroid.y
    out: list[Violation] = []
    for o in m.openings:
        if o.kind == "window":
            continue
        (x0, y0), (x1, y1) = o.start, o.end
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy)
        if length <= 0:
            continue
        nx, ny = -dy / length, dx / length
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        if (cx - mx) * nx + (cy - my) * ny < 0:
            nx, ny = -nx, -ny
        quad = Polygon([(x0, y0), (x1, y1),
                        (x1 + nx * need, y1 + ny * need),
                        (x0 + nx * need, y0 + ny * need)])
        if not quad.is_valid or quad.area <= 0:
            continue
        hit = [i for i in m.items if _item_box(i).intersection(quad).area > _EPS_MM]
        if hit:
            out.append(_violation(
                r, f"문 '{o.id}' 앞 전면 유효거리 안에 {len(hit)}개 아이템이 있습니다.",
                f"{len(hit)}개 침범", f"{need:,} mm 비워둘 것",
                item_ids=[i.id for i in hit][:8], location=(int(mx), int(my)),
            ))
    return _cap(r, out)


@check("KR_DOOR_CLEAR_WIDTH")
def _check_door_width(m: SpaceModel) -> list[Violation]:
    r = rule("KR_DOOR_CLEAR_WIDTH")
    need = int(r["value_mm"])
    out: list[Violation] = []
    for o in m.openings:
        if o.kind != "door":
            continue
        (x0, y0), (x1, y1) = o.start, o.end
        w = int(math.hypot(x1 - x0, y1 - y0))
        if w < need:
            out.append(_violation(
                r, f"문 '{o.id}'의 통과 유효폭이 부족합니다.",
                f"{w:,} mm", f"{need:,} mm 이상",
                location=(int((x0 + x1) // 2), int((y0 + y1) // 2)),
            ))
    return _cap(r, out)


# ================================================================ 통로

def _station_access_rule(m: SpaceModel, r: dict, msg: str) -> list[Violation]:
    """각 스테이션이 요구 폭의 통로에 면해 있는지 검사한다."""
    free = _free_space(m)
    if free is None:
        return []
    need = int(r["value_mm"])
    out: list[Violation] = []
    for st in m.stations():
        if not _has_clear_access(free, st, need):
            out.append(_violation(
                r, msg, "요구 폭의 통로에 면하지 않음", f"{need:,} mm 이상",
                item_ids=[st.id], location=_center(st),
            ))
    return _cap(r, out, limit=_MAX_STATION_ROWS_PER_RULE)


@check("AISLE_WIDTH_GENERAL")
def _check_aisle_general(m: SpaceModel) -> list[Violation]:
    return _station_access_rule(
        m, rule("AISLE_WIDTH_GENERAL"),
        "이 스테이션에 접한 통로 폭이 일반 통로 최소 유효폭에 못 미칩니다.")


@check("KR_CORRIDOR_WIDTH")
def _check_corridor_kr(m: SpaceModel) -> list[Violation]:
    return _station_access_rule(
        m, rule("KR_CORRIDOR_WIDTH"),
        "이 스테이션에 접한 통로 폭이 「장애인등편의법」 시행규칙 [별표1]의 복도 유효폭 참고치에 못 미칩니다.")


def _global_corridor(m: SpaceModel, r: dict, msg: str) -> list[Violation]:
    """공간 전체에 요구 폭의 연속 통로가 존재하는지 검사한다."""
    free = _free_space(m)
    if free is None or free.is_empty:
        return []
    need = int(r["value_mm"])
    core = free.buffer(-need / 2.0)
    if core.is_empty:
        widest = 0
        # 이분탐색으로 실제 확보된 최대 폭을 추정해 사용자에게 숫자로 보여준다
        lo, hi = 0, need
        for _ in range(8):
            mid = (lo + hi) / 2
            if free.buffer(-mid / 2.0).is_empty:
                hi = mid
            else:
                lo = mid
        widest = int(lo)
        return [_violation(
            r, msg, f"약 {widest:,} mm", f"{need:,} mm 이상",
            location=(int(free.centroid.x), int(free.centroid.y)),
        )]
    return []


@check("AISLE_WIDTH_STRETCHER")
def _check_aisle_stretcher(m: SpaceModel) -> list[Violation]:
    return _global_corridor(
        m, rule("AISLE_WIDTH_STRETCHER"),
        "스트레처가 통과할 수 있는 주 통로가 확보되지 않았습니다.")


@check("ADA_ROUTE_WIDTH")
def _check_ada_route(m: SpaceModel) -> list[Violation]:
    return _global_corridor(
        m, rule("ADA_ROUTE_WIDTH"),
        "휠체어가 통과할 수 있는 연속 접근로가 확보되지 않았습니다.")


# ================================================================ 기하 자명성

@check("GEOM_INSIDE_BOUNDARY")
def _check_inside_boundary(m: SpaceModel) -> list[Violation]:
    r = rule("GEOM_INSIDE_BOUNDARY")
    poly = _boundary_polygon(m)
    if poly is None:
        return []
    grown = poly.buffer(_EPS_MM)
    out: list[Violation] = []
    for i in m.items:
        if not grown.contains(_item_box(i)):
            out.append(_violation(
                r, f"'{i.id}'이(가) 경계 밖으로 나가거나 기둥과 겹칩니다.",
                "경계 밖", "경계 안", item_ids=[i.id], location=_center(i),
            ))
    return _cap(r, out)


@check("GEOM_NO_OVERLAP")
def _check_no_overlap(m: SpaceModel) -> list[Violation]:
    r = rule("GEOM_NO_OVERLAP")
    boxes = [(i, _item_box(i)) for i in m.items]
    out: list[Violation] = []
    for a in range(len(boxes)):
        ia, ba = boxes[a]
        for b in range(a + 1, len(boxes)):
            ib, bb = boxes[b]
            inter = ba.intersection(bb)
            if inter.area > _EPS_MM:
                out.append(_violation(
                    r, f"'{ia.id}'과(와) '{ib.id}'이(가) 서로 겹칩니다.",
                    f"{inter.area / 1_000_000:.2f} ㎡ 겹침", "겹침 없음",
                    item_ids=[ia.id, ib.id],
                    location=(int(inter.centroid.x), int(inter.centroid.y)),
                ))
    return _cap(r, out)


# ================================================================ 실행

def validate(m: SpaceModel, only: list[str] | None = None) -> list[Violation]:
    """전체 검증 실행. only가 주어지면 해당 rule_id만 검사."""
    out: list[Violation] = []
    for rid, fn in _CHECKS.items():
        if only and rid not in only:
            continue
        out.extend(fn(m))
    # warn 먼저, 그 다음 rule_id 순 — 프런트 패널이 그대로 쓴다
    out.sort(key=lambda v: (0 if v.severity == "warn" else 1, v.rule_id))
    return out


def coverage() -> dict:
    """구현된 검증기 / 정의된 규칙 비교. 미구현 규칙을 드러낸다."""
    defined = {r["id"] for r in load_rules()["rules"]}
    implemented = set(_CHECKS)
    return {
        "defined": sorted(defined),
        "implemented": sorted(implemented),
        "missing": sorted(defined - implemented),
    }
