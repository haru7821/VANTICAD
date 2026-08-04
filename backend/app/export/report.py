"""근거 리포트 — 어떤 배치 결정이 어떤 규칙·출처에 근거했는지 마크다운으로 낸다.

이 모듈은 두 가지 일을 한다.

1. `measure_layout()` — 배치 결과에서 **실측값**을 뽑는다.
   주통로 폭·스테이션 간 이격 같은 값은 규칙 JSON의 요구값이 아니라
   실제로 찍힌 좌표에서 계산한다. PDF 치수선도 같은 함수를 쓴다(단일 진실).
2. `build_report()` — 결정↔근거 표를 포함한 마크다운을 만든다.

치수 매직넘버 금지: 요구값은 전부 app.design.rules에서 온다.
여기 등장하는 숫자는 문자열 포맷 자리수뿐이다.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date
from functools import partial

from shapely.geometry import MultiPolygon, box
from shapely.ops import unary_union

from app.design.rules import defaults, footprint, load_rules, rule, validate
from app.model.space import ItemKind, SpaceModel

# 기하 판정 여유 (설계 치수가 아니라 부동소수 오차 흡수용)
_EPS_MM = 1.0

# --- 표시용 라벨 (설계 수치가 아니라 UI 문구) --------------------------------
# grade는 '규범적 강도', origin은 '출처의 국적'이다. 둘을 섞으면
# 국내 시행규칙 기반 규칙이 '해외 참고'로 인쇄된다.
CONFIDENCE_LABEL_KO = {
    "confirmed": "확인", "estimated": "추정",
    "unverified": "미확인", "planning": "계획값",
}
_FALLBACK_ORIGIN_LABEL_KO = {
    "kr": "국내 참고", "intl": "해외 참고", "none": "기하 불변식(출처 아님)",
}
# 밴드 라벨("… , 스테이션 11~22개") — 해당 밴드 밖에서는 붙이면 안 된다.
_BAND_LABEL_RE = re.compile(
    r"[,，]?\s*스테이션\s*\d+\s*[~\-–—]\s*\d+\s*개\s*")
SOURCE_KIND_LABEL_KO = {
    "dxf": "DXF 도면", "pdf": "PDF 도면", "image": "이미지·사진",
    "manual": "직접 치수 입력", "none": "미지정",
}
DISCLAIMER_KO = (
    "본 도면은 설계 검토용 참고자료이며 인허가 근거로 사용할 수 없습니다. "
    "2026년 현재 국내에는 인공신장실 전용 법정 시설기준이 없습니다."
)


def origin_of(source_id: str) -> str:
    """출처의 국적. 규칙집 sources[*].origin에서 온다."""
    return load_rules()["sources"].get(source_id, {}).get("origin", "intl")


def grade_label(grade: str, source_id: str) -> str:
    """표·배지에 찍는 등급 라벨.

    recommended는 항상 국내 권고안이므로 '국내 권고'.
    그 외에는 출처의 국적(origin)으로 '국내 참고 / 해외 참고'를 구분한다.
    """
    if grade == "recommended":
        return "국내 권고"
    labels = load_rules().get("origin_labels", _FALLBACK_ORIGIN_LABEL_KO)
    origin = origin_of(source_id)
    return labels.get(origin) or _FALLBACK_ORIGIN_LABEL_KO.get(origin, "해외 참고")


def confidence_ko(conf: str) -> str:
    return CONFIDENCE_LABEL_KO.get(conf, conf or "미확인")


# ================================================================ 밴드 선택
def active_band(r: dict, n_stations: int) -> dict:
    """스테이션 수에 해당하는 밴드를 골라 요구값·출처·확실도를 확정한다.

    규칙집의 `bands`는 출처가 실제로 규정한 구간만 담는다(예: VA PG-18은
    1~10개·11~22개 두 밴드뿐). 스테이션 수가 마지막 밴드를 넘으면
    **그 규모를 뒷받침하는 출처가 없다**는 뜻이므로

    * 마지막 밴드 값을 '하한 참고값'으로만 쓰고,
    * 요구값에서 밴드 라벨(스테이션 N~M개)을 떼고,
    * 확실도를 above_max_band.confidence(보통 unverified)로 내리고,
    * above_max_band.message_ko를 caveat_ko로 실어 보낸다.

    검증기(app.design.rules._check_water_area)와 같은 규칙을 적용한다.
    두 구현이 갈라지면 tests/test_export.py의 정합성 테스트가 깨진다.
    """
    top = {
        "value_mm2": r.get("value_mm2"),
        "value_mm": r.get("value_mm"),
        "value_display": r.get("value_display", str(r.get("value", ""))),
        "source_id": r["source_id"],
        "confidence": r.get("confidence", "unverified"),
        "above_max": False,
        "caveat_ko": "",
    }
    bands = r.get("bands")
    if not bands:
        return top

    band = next((b for b in bands
                 if int(b["min_stations"]) <= n_stations <= int(b["max_stations"])),
                None)
    above = r.get("above_max_band") or {}
    if band is not None:
        return {
            "value_mm2": band.get("value_mm2", top["value_mm2"]),
            "value_mm": band.get("value_mm", top["value_mm"]),
            "value_display": band["value_display"],
            "source_id": band.get("source_id", top["source_id"]),
            "confidence": band.get("confidence", top["confidence"]),
            "above_max": False,
            "caveat_ko": "",
        }

    # 마지막 밴드보다 큰 규모 — 출처가 규정하지 않은 구간
    last = bands[-1]
    if n_stations < int(bands[0]["min_stations"]):
        last = bands[0]                      # 밴드 하한 미만(보통 0대)
        return {
            "value_mm2": last.get("value_mm2", top["value_mm2"]),
            "value_mm": last.get("value_mm", top["value_mm"]),
            "value_display": last["value_display"],
            "source_id": last.get("source_id", top["source_id"]),
            "confidence": last.get("confidence", top["confidence"]),
            "above_max": False,
            "caveat_ko": "",
        }
    display = _BAND_LABEL_RE.sub("", last["value_display"]).replace("()", "").strip()
    display = re.sub(r"\(\s*\)", "", display).strip()
    return {
        "value_mm2": last.get("value_mm2", top["value_mm2"]),
        "value_mm": last.get("value_mm", top["value_mm"]),
        "value_display": display + " (밴드 상한 초과, 하한 참고값)",
        "source_id": last.get("source_id", top["source_id"]),
        "confidence": above.get("confidence", "unverified"),
        "above_max": True,
        "caveat_ko": above.get("message_ko", ""),
    }


# ================================================================ 실측
def _bbox(m: SpaceModel) -> tuple[int, int, int, int] | None:
    if m.boundary is None or len(m.boundary.outline) < 3:
        return None
    xs = [p[0] for p in m.boundary.outline]
    ys = [p[1] for p in m.boundary.outline]
    return min(xs), min(ys), max(xs), max(ys)


def _row_axis(i) -> str:
    """스테이션 행이 늘어선 축. 회전 0/180이면 X를 따라, 90/270이면 Y를 따라."""
    return "x" if int(i.rotation_deg) % 180 == 0 else "y"


def _row_bands(stations: list) -> list[dict]:
    """같은 행에 속한 스테이션을 묶는다.

    행이 X를 따라 늘어서면(axis='x') 밴드는 Y구간 [lo, hi]을 차지하고,
    행을 따라가는 방향(span)은 X구간이다.
    """
    groups: dict[tuple, list] = {}
    for s in stations:
        axis = _row_axis(s)
        key = (axis, s.origin[1] if axis == "x" else s.origin[0])
        groups.setdefault(key, []).append(s)

    bands: list[dict] = []
    for (axis, _k), items in groups.items():
        if axis == "x":
            lo = min(i.origin[1] for i in items)
            hi = max(i.origin[1] + i.d_mm for i in items)
            s_lo = min(i.origin[0] for i in items)
            s_hi = max(i.origin[0] + i.w_mm for i in items)
        else:
            lo = min(i.origin[0] for i in items)
            hi = max(i.origin[0] + i.w_mm for i in items)
            s_lo = min(i.origin[1] for i in items)
            s_hi = max(i.origin[1] + i.d_mm for i in items)
        bands.append({"axis": axis, "lo": int(lo), "hi": int(hi),
                      "span_lo": int(s_lo), "span_hi": int(s_hi), "items": items})
    bands.sort(key=lambda b: (b["axis"], b["lo"]))
    return bands


def _gap_segment(m: SpaceModel, axis: str, lo: int, hi: int,
                 span_lo: int, span_hi: int) -> int | None:
    """두 행 사이 띠에서 아이템 없이 lo~hi 전 폭이 뚫린 구간의 중앙 좌표.

    띠 어딘가에 세면대 하나가 끼어 있어도 나머지 구간은 통로다.
    그래서 '띠 전체가 비었는가'가 아니라 '전 폭이 뚫린 최장 구간'을 찾는다.
    뚫린 구간이 없으면 None.
    """
    if hi <= lo or span_hi <= span_lo:
        return None
    rect = (box(span_lo, lo, span_hi, hi) if axis == "x"
            else box(lo, span_lo, hi, span_hi))
    obstacles = []
    for it in m.items:
        b = box(it.origin[0], it.origin[1],
                it.origin[0] + it.w_mm, it.origin[1] + it.d_mm)
        if b.intersection(rect).area > 0:
            obstacles.append(b)
    free = rect.difference(unary_union(obstacles)) if obstacles else rect
    if free.is_empty:
        return None
    pieces = list(free.geoms) if isinstance(free, MultiPolygon) else [free]

    best: tuple[int, float] | None = None
    for g in pieces:
        gx0, gy0, gx1, gy1 = g.bounds
        cross = (gy1 - gy0) if axis == "x" else (gx1 - gx0)
        if cross < (hi - lo) - _EPS_MM:          # 전 폭이 뚫리지 않았다
            continue
        mid = ((gx0 + gx1) / 2) if axis == "x" else ((gy0 + gy1) / 2)
        length = (gx1 - gx0) if axis == "x" else (gy1 - gy0)
        probe = (box(mid - _EPS_MM, lo, mid + _EPS_MM, hi) if axis == "x"
                 else box(lo, mid - _EPS_MM, hi, mid + _EPS_MM))
        if not free.contains(probe):
            continue
        if best is None or length > best[1]:
            best = (int(mid), length)
    return best[0] if best else None


_MODULE_KINDS = (ItemKind.STATION_CHAIR, ItemKind.STATION_BED,
                 ItemKind.DIALYSIS_MACHINE)


def _module_strips(m: SpaceModel, axis: str) -> list[dict]:
    """스테이션+인공신장기가 차지한 띠(행 모듈)를 교차축에서 병합한다.

    인공신장기는 헤드월(체어 뒤)에 놓이므로 체어 행만 보면 통로 폭이
    '통로 + 장비 깊이'로 부풀어 잘못 측정된다. 두 가지를 한 덩어리로 묶는다.
    """
    ivs: list[tuple[int, int, int, int]] = []
    for it in m.items:
        if it.kind not in _MODULE_KINDS:
            continue
        x0, y0 = it.origin
        x1, y1 = x0 + it.w_mm, y0 + it.d_mm
        if axis == "x":                 # 행이 X를 따라 → 교차축은 Y
            ivs.append((y0, y1, x0, x1))
        else:
            ivs.append((x0, x1, y0, y1))
    if not ivs:
        return []
    ivs.sort()
    strips: list[dict] = []
    for lo, hi, s_lo, s_hi in ivs:
        if strips and lo <= strips[-1]["hi"]:
            strips[-1]["hi"] = max(strips[-1]["hi"], hi)
            strips[-1]["span_lo"] = min(strips[-1]["span_lo"], s_lo)
            strips[-1]["span_hi"] = max(strips[-1]["span_hi"], s_hi)
        else:
            strips.append({"lo": lo, "hi": hi, "span_lo": s_lo, "span_hi": s_hi})
    return strips


def _main_aisle(m: SpaceModel, bands: list[dict]) -> dict | None:
    """행 모듈과 행 모듈(또는 벽) 사이의 빈 띠 중 가장 넓은 것 = 주통로."""
    bb = _bbox(m)
    if bb is None or not bands:
        return None
    x0, y0, x1, y1 = bb
    axis = bands[0]["axis"]
    strips = _module_strips(m, axis)
    if not strips:
        return None
    wall_lo, wall_hi = (y0, y1) if axis == "x" else (x0, x1)
    span_lo = min(s["span_lo"] for s in strips)
    span_hi = max(s["span_hi"] for s in strips)
    seq = ([{"lo": wall_lo, "hi": wall_lo, "span_lo": span_lo, "span_hi": span_hi}]
           + strips
           + [{"lo": wall_hi, "hi": wall_hi, "span_lo": span_lo, "span_hi": span_hi}])

    best: dict | None = None
    for a, b in zip(seq, seq[1:]):
        lo, hi = a["hi"], b["lo"]
        s_lo = max(a["span_lo"], b["span_lo"])
        s_hi = min(a["span_hi"], b["span_hi"])
        mid = _gap_segment(m, axis, lo, hi, s_lo, s_hi)
        if mid is None:
            continue
        width = hi - lo
        if best is None or width > best["mm"]:
            p1 = (mid, lo) if axis == "x" else (lo, mid)
            p2 = (mid, hi) if axis == "x" else (hi, mid)
            best = {"mm": int(width), "p1": p1, "p2": p2,
                    "dir": "y" if axis == "x" else "x"}
    return best


def _station_pitch(bands: list[dict]) -> dict | None:
    """스테이션이 가장 많은 행에서 이웃 간 측면 이격의 대표값(최빈값)."""
    rows = [b for b in bands if len(b["items"]) >= 2]
    if not rows:
        return None
    row = max(rows, key=lambda b: len(b["items"]))
    axis = row["axis"]
    if axis == "x":
        ordered = sorted(row["items"], key=lambda i: i.origin[0])
        edges = [(i.origin[0], i.origin[0] + i.w_mm) for i in ordered]
        cross = (row["lo"] + row["hi"]) // 2
    else:
        ordered = sorted(row["items"], key=lambda i: i.origin[1])
        edges = [(i.origin[1], i.origin[1] + i.d_mm) for i in ordered]
        cross = (row["lo"] + row["hi"]) // 2
    gaps = [(int(b[0] - a[1]), a[1], b[0]) for a, b in zip(edges, edges[1:])]
    gaps = [g for g in gaps if g[0] >= 0]
    if not gaps:
        return None
    common = Counter(g[0] for g in gaps).most_common(1)[0][0]
    lo, hi = next((g[1], g[2]) for g in gaps if g[0] == common)
    p1 = (lo, cross) if axis == "x" else (cross, lo)
    p2 = (hi, cross) if axis == "x" else (cross, hi)
    return {"mm": int(common), "p1": p1, "p2": p2, "dir": axis,
            "sample_count": len(gaps)}


def measure_layout(m: SpaceModel) -> dict:
    """배치 결과의 실측값. PDF 치수선과 리포트가 같은 값을 쓴다."""
    bb = _bbox(m)
    stations = m.stations()
    bands = _row_bands(stations)
    counts = Counter(i.kind for i in m.items)
    n = len(stations)
    area = m.usable_area_mm2()
    return {
        "bbox": bb,
        "overall_w_mm": (bb[2] - bb[0]) if bb else 0,
        "overall_d_mm": (bb[3] - bb[1]) if bb else 0,
        "area_mm2": area,
        "station_count": n,
        "area_per_station_mm2": (area // n) if n else 0,
        "row_bands": bands,
        "row_count": len(bands),
        "main_aisle": _main_aisle(m, bands),
        "station_pitch": _station_pitch(bands),
        "counts": {k.value: counts.get(k, 0) for k in ItemKind},
        "hole_count": len(m.boundary.holes) if m.boundary else 0,
        "opening_count": len(m.openings),
        "zone_count": len(m.zones),
    }


# ================================================================ 결정 ↔ 근거
def _mm(v) -> str:
    return f"{int(v):,} mm"


def _m2(v_mm2) -> str:
    return f"{v_mm2 / 1_000_000:.2f} ㎡"


def _rule_row(rule_id: str, decision_ko: str, actual: str, note: str = "",
              n_stations: int = 0) -> dict:
    """규칙 1건을 '결정↔근거' 행으로. 밴드가 있으면 스테이션 수로 고른다."""
    r = rule(rule_id)
    band = active_band(r, n_stations)
    return {
        "decision_ko": decision_ko,
        "basis": rule_id,
        "name_ko": r["name_ko"],
        "grade": r["grade"],
        "required": band["value_display"],
        "actual": actual,
        "source_id": band["source_id"],
        "confidence": band["confidence"],
        "above_max_band": band["above_max"],
        "caveat_ko": band["caveat_ko"],
        "note": note or r.get("note", ""),
    }


def _fp_row(key: str, decision_ko: str, actual: str, note: str = "") -> dict:
    fp = footprint(key)
    return {
        "decision_ko": decision_ko,
        "basis": f"equipment_footprints.{key}",
        "name_ko": fp.get("name_ko", key),
        "grade": "reference",
        "required": f"{int(fp['w_mm']):,} × {int(fp['d_mm']):,} mm",
        "actual": actual,
        "source_id": fp.get("source_id", "SELF_EVIDENT"),
        "confidence": fp.get("confidence", "unverified"),
        "above_max_band": False,
        "caveat_ko": "",
        "note": note or fp.get("note", ""),
    }


def decisions(m: SpaceModel) -> list[dict]:
    """배치 결정 하나하나가 어떤 규칙·출처에 근거했는지."""
    d = defaults()
    meas = measure_layout(m)
    n = meas["station_count"]
    out: list[dict] = []
    # 밴드가 있는 규칙은 현재 스테이션 수로 밴드를 골라야 한다
    _row = partial(_rule_row, n_stations=n)

    out.append(_row(
        "AREA_PER_STATION", "스테이션 수용 대수 상한 결정",
        f"{_m2(meas['area_per_station_mm2'])}/대 ({n}대 배치, 요청 "
        f"{m.brief.target_station_count}대)" if n else "스테이션 0대"))

    chair_key = "dialysis_bed" if m.brief.station_type == "bed" else "dialysis_chair"
    if n:
        sizes = Counter((s.w_mm, s.d_mm) for s in m.stations()).most_common(1)[0][0]
        placed = f"{sizes[0]:,} × {sizes[1]:,} mm (배치 {n}대)"
    else:
        placed = "배치 없음"
    out.append(_fp_row(chair_key, "스테이션 유닛 외형 치수", placed))
    out.append(_fp_row(
        "dialysis_machine", "인공신장기 외형 치수 및 모듈 폭",
        f"장비 위치 = {d['machine_position']} "
        f"(헤드월 배치 시 모듈 폭이 장비 폭만큼 줄어든다)"))

    pitch = meas["station_pitch"]
    pitch_txt = (f"{_mm(pitch['mm'])} (대표값, {pitch['sample_count']}개 구간)"
                 if pitch else "측정 대상 없음")
    out.append(_row("STATION_SIDE_GAP", "스테이션 간 측면 이격 결정", pitch_txt))
    out.append(_row("KR_BED_SPACING_IC", "감염관리 관점 침상 간격 병기", pitch_txt))

    aisle = meas["main_aisle"]
    aisle_txt = _mm(aisle["mm"]) if aisle else "측정 불가(행 1개 이하)"
    out.append(_row("AISLE_WIDTH_STRETCHER", "주통로 폭 결정", aisle_txt))
    out.append(_row(
        "AISLE_WIDTH_GENERAL", "보조통로 폭 결정",
        f"{_mm(d['secondary_aisle_w_mm'])} (엔진 파라미터)"))
    out.append(_row(
        "KR_CORRIDOR_WIDTH", "국내 복도 유효폭 대조",
        aisle_txt if aisle else f"{_mm(d['secondary_aisle_w_mm'])} (엔진 파라미터)"))
    out.append(_row(
        "ADA_ROUTE_WIDTH", "휠체어 접근로 연속폭 대조",
        aisle_txt if aisle else "측정 불가"))
    out.append(_row(
        "STATION_WALL_GAP", "외벽·기둥 회피 오프셋 결정",
        f"{_mm(d['perimeter_offset_mm'])} (배치가능영역 축소량)"))
    out.append(_row(
        "STATION_FOOT_CLEARANCE", "발치(足) 여유 확보",
        f"스테이션 {n}대에 대해 검증" if n else "대상 없음"))

    out.append(_row(
        "KR_DOOR_FRONT_CLEARANCE", "문 앞 배치금지 영역 설정",
        f"개구부 {meas['opening_count']}개소에 적용"))
    out.append(_row(
        "KR_DOOR_CLEAR_WIDTH", "출입구 유효폭 대조",
        f"개구부 {meas['opening_count']}개소 검사"))

    c = meas["counts"]
    ratio_sink = int(rule("HANDWASH_RATIO")["value"])
    out.append(_row(
        "HANDWASH_RATIO", "손위생 세면대 수량 결정",
        f"{c['handwash_sink']}개 (스테이션 {n}대 → 필요 {-(-n // ratio_sink) if n else 0}개)"))
    cover = int(rule("NURSE_STATION_COVERAGE")["value"])
    out.append(_row(
        "NURSE_STATION_COVERAGE", "간호스테이션 개소 수 결정",
        f"{c['nurse_counter']}개소 (스테이션 {n}대 → 필요 "
        f"{-(-n // cover) if n else 0}개소)"))
    wc = int(rule("WHEELCHAIR_PARKING_RATIO")["value"])
    out.append(_row(
        "WHEELCHAIR_PARKING_RATIO", "휠체어 파킹 면수 결정",
        f"{c['wheelchair_bay']}면 (스테이션 {n}대 → 필요 {-(-n // wc) if n else 0}면)"))

    from app.model.space import ZoneKind
    iso = [z for z in m.zones if z.kind == ZoneKind.ISOLATION]
    out.append(_row("ISOLATION_ROOM_COUNT", "격리 투석실 개수 결정", f"{len(iso)}실"))
    out.append(_row(
        "ISOLATION_ROOM_AREA", "격리 투석실 면적 검토",
        "구역 미지정" if not iso else
        " / ".join(_m2(int(abs(_shoelace(z.polygon)))) for z in iso)))
    if m.brief.include_water_treatment:
        wt = [z for z in m.zones if z.kind == ZoneKind.WATER_TREATMENT]
        out.append(_row(
            "WATER_TREATMENT_AREA", "수처리실(RO실) 면적 검토",
            "구역 미지정" if not wt else
            " / ".join(_m2(int(abs(_shoelace(z.polygon)))) for z in wt)))
    if m.brief.include_reprocessing:
        out.append(_row("REPROCESSING_FLOW", "재처리 오염→청결 동선 검토",
                             f"구역 {meas['zone_count']}개 검사"))
    if m.brief.hbsag_positive_patients > 0:
        out.append(_row(
            "ISOLATION_MACHINE_RATIO", "격리 투석기 대수 검토",
            f"HBsAg 양성 {m.brief.hbsag_positive_patients}명"))

    out.append(_row("GEOM_INSIDE_BOUNDARY", "경계·기둥 침범 여부",
                         f"아이템 {len(m.items)}개 검사"))
    out.append(_row("GEOM_NO_OVERLAP", "아이템 겹침 여부",
                         f"아이템 {len(m.items)}개 검사"))

    # 판정을 붙인다 — 검증 결과에 해당 규칙의 위반이 있는지로.
    viol = validate(m)
    hit: dict[str, list] = {}
    for v in viol:
        hit.setdefault(v.rule_id, []).append(v)
    for row in out:
        vs = hit.get(row["basis"], [])
        if not vs:
            row["verdict"] = "충족"
            row["severity"] = ""
        else:
            row["verdict"] = f"미충족 {len(vs)}건"
            row["severity"] = vs[0].severity
    return out


def _shoelace(pts: list) -> int:
    a = 0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        a += x1 * y2 - x2 * y1
    return a // 2


# ================================================================ 규칙 전수 표
def rule_table(m: SpaceModel | None) -> list[dict]:
    """정의된 모든 규칙 × 검증 결과. PDF 하단 표와 리포트가 공유한다."""
    from app.design.rules import coverage
    cov = coverage()
    implemented = set(cov["implemented"])
    viol: dict[str, list] = {}
    if m is not None:
        for v in validate(m):
            viol.setdefault(v.rule_id, []).append(v)

    n_stations = len(m.stations()) if m is not None else 0

    rows: list[dict] = []
    for r in load_rules()["rules"]:
        rid = r["id"]
        vs = viol.get(rid, [])
        if m is None:
            actual, verdict, severity = "-", "미검증", ""
        elif rid not in implemented:
            actual, verdict, severity = "-", "검증기 미구현", ""
        elif vs:
            actual = vs[0].actual + (f" 외 {len(vs) - 1}건" if len(vs) > 1 else "")
            verdict = "미충족(경고)" if vs[0].severity == "warn" else "미충족(안내)"
            severity = vs[0].severity
        else:
            actual, verdict, severity = "기준 충족", "충족", ""

        if m is None and r.get("bands"):
            # 배치가 없으면 어느 밴드인지 정할 수 없다 — 밴드를 전부 보여준다.
            band = {
                "value_display": " / ".join(b["value_display"] for b in r["bands"]),
                "source_id": r["source_id"],
                "confidence": r.get("confidence", "unverified"),
                "above_max": False,
                "caveat_ko": (r.get("above_max_band") or {}).get("message_ko", ""),
            }
        else:
            band = active_band(r, n_stations)

        rows.append({
            "id": rid,
            "name_ko": r["name_ko"],
            "grade": r["grade"],
            "grade_ko": grade_label(r["grade"], band["source_id"]),
            "required": band["value_display"],
            "actual": actual,
            "verdict": verdict,
            "severity": severity,
            "source_id": band["source_id"],
            "confidence": band["confidence"],
            "confidence_ko": confidence_ko(band["confidence"]),
            "above_max_band": band["above_max"],
            "caveat_ko": band["caveat_ko"],
            "implemented": rid in implemented,
        })
    return rows


# ================================================================ 마크다운
def _md_escape(s: str) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def _table(headers: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join(["---"] * len(headers)) + "|"]
    for r in rows:
        out.append("| " + " | ".join(_md_escape(c) for c in r) + " |")
    return "\n".join(out)


def build_report(m: SpaceModel | None = None, today: str | None = None) -> str:
    """근거 리포트(마크다운). m이 None이면 규칙집만으로 된 참고본을 낸다."""
    raw = load_rules()
    today = today or date.today().isoformat()
    name = m.brief.name if m else "규칙집 참고본"
    L: list[str] = []

    L.append(f"# 배치 근거 리포트 — {name}")
    L.append("")
    L.append(f"- 작성일: {today}")
    L.append(f"- 규칙집: `dialysis_rules_v1.json` v{raw['version']} (갱신 {raw['updated']})")
    L.append(f"- 단위: {raw['unit']} (내부 좌표계는 정수 mm)")
    if m is not None:
        L.append(f"- 입력 출처: {SOURCE_KIND_LABEL_KO.get(m.source_kind, m.source_kind)}"
                 f"{' / ' + m.source_name if m.source_name else ''}")
        if m.scale_note:
            L.append(f"- 축척 근거: {m.scale_note}")
    L.append("")
    L.append(f"> {DISCLAIMER_KO}")
    L.append("")

    if m is not None:
        meas = measure_layout(m)
        L.append("## 1. 배치 요약")
        L.append("")
        summary = [
            ["공간 외곽 치수", f"{meas['overall_w_mm']:,} × {meas['overall_d_mm']:,} mm"],
            ["바닥 면적(기둥 제외)", _m2(meas["area_mm2"])],
            ["배치 스테이션", f"{meas['station_count']}대 "
                             f"(요청 {m.brief.target_station_count}대)"],
            ["스테이션 1대당 면적", _m2(meas["area_per_station_mm2"]) + "/대"],
            ["스테이션 행 수", f"{meas['row_count']}행"],
            ["주통로 폭(실측)", _mm(meas["main_aisle"]["mm"]) if meas["main_aisle"]
                              else "측정 불가"],
            ["스테이션 간 이격(대표 실측)",
             _mm(meas["station_pitch"]["mm"]) if meas["station_pitch"] else "측정 불가"],
            ["인공신장기", f"{meas['counts']['dialysis_machine']}대"],
            ["손위생 세면대", f"{meas['counts']['handwash_sink']}개"],
            ["간호스테이션", f"{meas['counts']['nurse_counter']}개소"],
            ["휠체어 파킹", f"{meas['counts']['wheelchair_bay']}면"],
            ["기둥(구멍)", f"{meas['hole_count']}개"],
            ["개구부", f"{meas['opening_count']}개소"],
        ]
        L.append(_table(["항목", "값"], summary))
        L.append("")
        if m.brief.notes:
            L.append("### 자동배치 기록")
            L.append("")
            for line in m.brief.notes.splitlines():
                if line.strip():
                    L.append(f"- {line.strip()}")
            L.append("")

        L.append("## 2. 배치 결정 ↔ 근거 규칙")
        L.append("")
        L.append("각 행은 '엔진이 내린 결정'과 '그 결정이 근거한 규칙·출처'의 대응이다.")
        L.append("")
        rows = [[
            d["decision_ko"], f"`{d['basis']}`", d["name_ko"],
            grade_label(d["grade"], d["source_id"]),
            d["required"] + (" ※" if d.get("above_max_band") else ""),
            d["actual"], d["verdict"],
            f"`{d['source_id']}`", confidence_ko(d["confidence"]),
        ] for d in decisions(m)]
        L.append(_table(
            ["배치 결정", "근거 ID", "규칙명", "등급", "요구값", "실제값", "판정",
             "출처", "확실도"], rows))
        L.append("")
        for d in decisions(m):
            if d.get("caveat_ko"):
                L.append(f"> ※ `{d['basis']}` — {d['caveat_ko']}")
                L.append("")

    L.append(f"## {'3' if m else '1'}. 규칙 전수 검증표")
    L.append("")
    table = rule_table(m)
    rows = [[
        f"`{r['id']}`", r["name_ko"], r["grade_ko"],
        r["required"] + (" ※" if r["above_max_band"] else ""),
        r["actual"], r["verdict"], f"`{r['source_id']}`", r["confidence_ko"],
        "○" if r["implemented"] else "×",
    ] for r in table]
    L.append(_table(
        ["규칙 ID", "규칙명", "등급", "요구값", "실제값", "판정", "출처", "확실도",
         "검증기"], rows))
    L.append("")
    for r in table:
        if r["caveat_ko"]:
            L.append(f"> ※ `{r['id']}` — {r['caveat_ko']}")
            L.append("")

    if m is not None:
        vs = validate(m)
        L.append("## 4. 위반 상세")
        L.append("")
        if not vs:
            L.append("검출된 위반이 없다.")
        else:
            rows = [[
                f"`{v.rule_id}`", grade_label(v.grade, v.source_id),
                "경고" if v.severity == "warn" else "안내",
                v.message_ko, v.actual, v.required, f"`{v.source_id}`",
                ", ".join(v.item_ids[:4]) or "-",
                f"({v.location[0]:,}, {v.location[1]:,})" if v.location else "-",
            ] for v in vs]
            L.append(_table(
                ["규칙", "등급", "심각도", "내용", "실제값", "요구값", "출처",
                 "대상", "위치(mm)"], rows))
        L.append("")

    L.append(f"## {'5' if m else '2'}. 출처 목록")
    L.append("")
    for sid, s in load_rules()["sources"].items():
        L.append(f"### `{sid}` — {s.get('title', '')}")
        L.append("")
        for u in s.get("urls", []):
            L.append(f"- {u}")
        if s.get("status"):
            L.append(f"- 상태: {s['status']}")
        if s.get("caveat"):
            L.append(f"- 유의: {s['caveat']}")
        L.append("")

    L.append(f"## {'6' if m else '3'}. 알려진 공백 (known_gaps)")
    L.append("")
    for g in load_rules()["known_gaps"]:
        L.append(f"- {g}")
    L.append("")
    L.append("---")
    L.append("")
    L.append(raw["disclaimer"])
    L.append("")
    L.append(DISCLAIMER_KO)
    L.append("")
    return "\n".join(L)


def write(m: SpaceModel | None, path) -> "object":
    """리포트를 파일로 쓴다. path는 pathlib.Path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_report(m), encoding="utf-8")
    return path
