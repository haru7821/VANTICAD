"""규칙 로더 + 검증 엔진.

원칙: 수치는 전부 data/rules/dialysis_rules_v1.json에서 온다.
이 파일에 치수 매직넘버를 쓰지 마라.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from app.model.space import SpaceModel, Violation, ItemKind

RULES_PATH = Path(__file__).resolve().parents[3] / "data" / "rules" / "dialysis_rules_v1.json"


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


# ---------------------------------------------------------------- 검증기

CheckFn = "callable"
_CHECKS: dict[str, CheckFn] = {}


def check(rule_id: str):
    """검증 함수 등록 데코레이터. 함수는 list[Violation]을 반환한다."""
    def deco(fn):
        _CHECKS[rule_id] = fn
        return fn
    return deco


def _severity(grade: str) -> str:
    return "warn" if grade == "recommended" else "info"


def _violation(r: dict, message: str, actual: str, required: str, **kw) -> Violation:
    return Violation(
        rule_id=r["id"],
        grade=r["grade"],
        severity=_severity(r["grade"]),
        message_ko=message,
        actual=actual,
        required=required,
        source_id=r["source_id"],
        **kw,
    )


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
    from app.model.space import ZoneKind
    r = rule("ISOLATION_ROOM_COUNT")
    have = sum(1 for z in m.zones if z.kind == ZoneKind.ISOLATION)
    need = max(r["value"], m.brief.isolation_room_count)
    if have < need:
        return [_violation(r, "격리 투석실이 부족합니다.", f"{have}실", f"{need}실 이상")]
    return []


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


@check("STATION_SIDE_GAP")
def _check_side_gap(m: SpaceModel) -> list[Violation]:
    """AABB 기준 근사 검사. 회전된 아이템의 정밀 검사는 shapely 도입 시 교체."""
    r = rule("STATION_SIDE_GAP")
    out: list[Violation] = []
    st = m.stations()
    for a_i in range(len(st)):
        for b_i in range(a_i + 1, len(st)):
            a, b = st[a_i], st[b_i]
            ax0, ay0 = a.origin; ax1, ay1 = ax0 + a.w_mm, ay0 + a.d_mm
            bx0, by0 = b.origin; bx1, by1 = bx0 + b.w_mm, by0 + b.d_mm
            # Y축이 겹치는(같은 열에 나란한) 경우만 측면 이격으로 본다
            if min(ay1, by1) - max(ay0, by0) <= 0:
                continue
            gap = max(bx0 - ax1, ax0 - bx1)
            if gap < r["value_mm"]:
                out.append(_violation(
                    r, "스테이션 간 측면 이격이 부족합니다.",
                    f"{max(gap, 0):,} mm", f"{r['value_mm']:,} mm 이상",
                    item_ids=[a.id, b.id], location=a.origin,
                ))
    return out


def validate(m: SpaceModel, only: list[str] | None = None) -> list[Violation]:
    """전체 검증 실행. only가 주어지면 해당 rule_id만 검사."""
    out: list[Violation] = []
    for rid, fn in _CHECKS.items():
        if only and rid not in only:
            continue
        out.extend(fn(m))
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
