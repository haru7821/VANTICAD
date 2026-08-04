"""자동배치 엔진 (결정론적 기하 알고리즘).

⚠️ 현재는 **직사각형 경계 + perimeter_then_island 전략**만 구현된 최소 골격이다.
Claude Code가 확장해야 할 지점은 TODO로 표시했다.

설계 의도
---------
LLM은 좌표를 만들지 않는다. LLM은 strategy.py에서 아래 파라미터만 고른다:
  arrangement, main_aisle_w_mm, station_type, isolation_placement
그 파라미터를 받아 실제 좌표를 찍는 것은 이 파일의 순수 함수다.
"""
from __future__ import annotations

from app.design.rules import defaults, footprint, rule
from app.model.space import (Boundary, ItemKind, PlacedItem, SpaceModel)


def _bbox(b: Boundary) -> tuple[int, int, int, int]:
    xs = [p[0] for p in b.outline]
    ys = [p[1] for p in b.outline]
    return min(xs), min(ys), max(xs), max(ys)


def autolayout(m: SpaceModel, arrangement: str | None = None) -> SpaceModel:
    """SpaceModel의 boundary를 읽어 items를 채워 반환한다.

    locked=True인 기존 아이템은 유지하고 그 외는 재배치한다.
    """
    if m.boundary is None:
        raise ValueError("경계(boundary)가 없습니다. 먼저 도면을 불러오거나 치수를 입력하세요.")

    d = defaults()
    arrangement = arrangement or d["preferred_arrangement"]

    chair = footprint("dialysis_chair")
    machine = footprint("dialysis_machine")
    sink = footprint("handwash_sink")

    # 스테이션 1개가 차지하는 모듈 크기 = 체어 + 장비 + 측면이격
    side_gap = rule("STATION_SIDE_GAP")["value_mm"]
    mod_w = chair["w_mm"] + machine["w_mm"] + side_gap
    mod_d = max(chair["d_mm"], machine["d_mm"]) + rule("STATION_FOOT_CLEARANCE")["value_mm"]

    offset = d["perimeter_offset_mm"]
    aisle = d["main_aisle_w_mm"]

    x0, y0, x1, y1 = _bbox(m.boundary)
    inner_w = (x1 - x0) - 2 * offset
    inner_h = (y1 - y0) - 2 * offset

    kept = [i for i in m.items if i.locked]
    placed: list[PlacedItem] = list(kept)

    target = m.brief.target_station_count
    kind = ItemKind.STATION_BED if m.brief.station_type == "bed" else ItemKind.STATION_CHAIR

    per_row = max(1, inner_w // mod_w)
    row_pitch = mod_d + aisle
    max_rows = max(1, (inner_h + aisle) // row_pitch)

    n = 0
    for r in range(int(max_rows)):
        if n >= target:
            break
        ry = y0 + offset + r * row_pitch
        for c in range(int(per_row)):
            if n >= target:
                break
            cx = x0 + offset + c * mod_w
            placed.append(PlacedItem(
                id=f"st-{n+1:03d}", kind=kind,
                origin=(int(cx), int(ry)),
                w_mm=chair["w_mm"], d_mm=chair["d_mm"],
                meta={"row": r, "col": c},
            ))
            placed.append(PlacedItem(
                id=f"mc-{n+1:03d}", kind=ItemKind.DIALYSIS_MACHINE,
                origin=(int(cx + chair["w_mm"]), int(ry)),
                w_mm=machine["w_mm"], d_mm=machine["d_mm"],
                meta={"serves": f"st-{n+1:03d}"},
            ))
            n += 1

    # 손위생 세면대: 규칙 비율에 맞춰 각 열 시작부에 배치
    ratio = rule("HANDWASH_RATIO")["value"]
    need_sinks = -(-n // ratio) if n else 0
    for s in range(need_sinks):
        r = s % max(1, int(max_rows))
        placed.append(PlacedItem(
            id=f"sink-{s+1:02d}", kind=ItemKind.HANDWASH_SINK,
            origin=(int(x0 + offset - sink["w_mm"] - 100), int(y0 + offset + r * row_pitch)),
            w_mm=sink["w_mm"], d_mm=sink["d_mm"],
            meta={"auto": True},
        ))

    m.items = placed
    m.brief.notes = (m.brief.notes or "") + f"\n[autolayout] {arrangement}, 배치 {n}/{target}대"
    return m


# TODO(Claude Code):
#  1. 비직사각형(L자·U자) 경계 지원 — shapely로 offset polygon 생성 후 행 슬라이싱
#  2. holes(기둥) 회피 — 모듈 배치 전 충돌 검사
#  3. 개구부(문) 앞 스윙 영역 회피
#  4. 격리실 zone 자동 생성 및 ISOLATION_ROOM_AREA 충족 배치
#  5. 간호스테이션 위치를 sightline 커버리지 최대화 지점으로 선정
#  6. 수처리실 zone 배치 (WATER_TREATMENT_AREA)
#  7. 배치 후 validate() 결과를 파라미터에 되먹여 1~2회 재시도하는 refine 루프
