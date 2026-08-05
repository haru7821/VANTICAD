"""SpaceModel — 프로젝트의 유일한 진실의 원천(single source of truth).

모든 입력(DXF/PDF/이미지/수기입력)은 이 모델로 수렴하고,
모든 출력(자동배치/검증/DXF/PDF)은 이 모델에서 파생된다.

좌표계 규약
-----------
* 단위: 밀리미터(mm), 정수
* 원점: 도면 좌하단
* X 오른쪽 +, Y 위쪽 +  (CAD 표준과 동일)
* 각도: 도(degree), 반시계 방향 +
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Literal
import json

Point = tuple[int, int]


class ZoneKind(str, Enum):
    """공간의 용도 구분."""
    TREATMENT = "treatment"          # 개방형 투석 치료구역
    ISOLATION = "isolation"          # 격리 투석실
    WATER_TREATMENT = "water"        # 수처리실(RO실)
    REPROCESSING_SOILED = "soiled"   # 오염 재처리
    REPROCESSING_CLEAN = "clean"     # 청결 준비/보관
    NURSE = "nurse"                  # 간호스테이션
    MEDICATION = "medication"        # 약품 조제·보관 구역
    SUPPORT = "support"              # 창고·탈의·상담 등
    CIRCULATION = "circulation"      # 통로
    EXCLUDED = "excluded"            # 배치 금지 영역 (기둥·계단·설비)


class ItemKind(str, Enum):
    """배치 대상 오브젝트."""
    STATION_CHAIR = "station_chair"
    STATION_BED = "station_bed"
    DIALYSIS_MACHINE = "dialysis_machine"
    HANDWASH_SINK = "handwash_sink"
    NURSE_COUNTER = "nurse_counter"
    WHEELCHAIR_BAY = "wheelchair_bay"


@dataclass
class Opening:
    """문·창 개구부. 벽 위의 한 구간으로 표현한다."""
    id: str
    kind: Literal["door", "window", "pass"]
    start: Point
    end: Point
    swing_mm: int = 0          # 문 회전반경 (0이면 미지정)
    is_entrance: bool = False  # 치료구역 주출입구 여부


@dataclass
class Boundary:
    """공간 경계. 외곽 폴리곤 + 내부 구멍(기둥 등)."""
    outline: list[Point]                       # 시계/반시계 무관, 자동 정규화
    holes: list[list[Point]] = field(default_factory=list)

    def area_mm2(self) -> int:
        """순바닥면적. 구멍은 서로 겹치거나 외곽 밖으로 나가도 이중으로 차감하지 않는다.

        단순 신발끈 차감은 구멍이 중첩/중복될 때 음수 면적을 만들어
        '최대 수용 대수 -4대' 같은 값이 사용자에게 노출된다. 그래서 합집합으로 뺀다.
        """
        if len(self.outline) < 3:
            return 0
        from shapely.geometry import Polygon as _Poly
        from shapely.ops import unary_union as _union

        outer = _Poly(self.outline)
        if not outer.is_valid:
            outer = outer.buffer(0)
        rings = [_Poly(h) for h in self.holes if len(h) >= 3]
        rings = [r if r.is_valid else r.buffer(0) for r in rings]
        rings = [r for r in rings if not r.is_empty]
        if rings:
            outer = outer.difference(_union(rings))
        return max(0, int(outer.area))


@dataclass
class Zone:
    """용도 구역. 자동배치 엔진이 구역별로 다른 규칙을 적용한다."""
    id: str
    kind: ZoneKind
    polygon: list[Point]
    label_ko: str = ""


@dataclass
class PlacedItem:
    """배치된 오브젝트 1개. 자동배치 엔진의 출력 단위."""
    id: str
    kind: ItemKind
    origin: Point          # 바운딩박스 좌하단
    w_mm: int
    d_mm: int
    h_mm: int | None = None   # 바닥에서의 높이. 모르면 None — 지어내지 않는다.
    rotation_deg: int = 0
    zone_id: str | None = None
    locked: bool = False   # 사용자가 손으로 고정 → 재배치 시 유지
    meta: dict = field(default_factory=dict)


@dataclass
class Violation:
    """규칙 검증 결과 1건."""
    rule_id: str
    grade: Literal["recommended", "reference"]
    severity: Literal["warn", "info"]
    message_ko: str
    actual: str
    required: str
    source_id: str
    item_ids: list[str] = field(default_factory=list)
    location: Point | None = None


@dataclass
class ProjectBrief:
    """사용자가 입력하는 설계 요구조건."""
    name: str = "무제 프로젝트"
    target_station_count: int = 20
    station_type: Literal["chair", "bed", "mixed"] = "chair"
    isolation_room_count: int = 1
    hbsag_positive_patients: int = 0
    include_water_treatment: bool = True
    include_reprocessing: bool = False
    rule_profile: Literal["kr_recommended", "fgi_reference", "strict"] = "kr_recommended"
    notes: str = ""


@dataclass
class SpaceModel:
    """★ 프로젝트 전체 상태. 이 객체 하나를 JSON으로 저장/불러오기 한다."""
    schema_version: str = "1.0.0"
    brief: ProjectBrief = field(default_factory=ProjectBrief)
    boundary: Boundary | None = None
    zones: list[Zone] = field(default_factory=list)
    openings: list[Opening] = field(default_factory=list)
    items: list[PlacedItem] = field(default_factory=list)
    violations: list[Violation] = field(default_factory=list)

    # 입력 출처 추적 — 검증 리포트에 표기
    source_kind: Literal["dxf", "pdf", "image", "manual", "none"] = "none"
    source_name: str = ""
    scale_note: str = ""   # 이미지/PDF 입력 시 사용자가 지정한 스케일 근거

    # ---- 직렬화 -------------------------------------------------------
    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2, default=str)

    @staticmethod
    def from_json(raw: str) -> "SpaceModel":
        d = json.loads(raw)
        m = SpaceModel()
        m.schema_version = d.get("schema_version", "1.0.0")
        m.brief = ProjectBrief(**d.get("brief", {}))
        if d.get("boundary"):
            b = d["boundary"]
            m.boundary = Boundary(
                outline=[tuple(p) for p in b["outline"]],
                holes=[[tuple(p) for p in h] for h in b.get("holes", [])],
            )
        m.zones = [
            Zone(id=z["id"], kind=ZoneKind(z["kind"]),
                 polygon=[tuple(p) for p in z["polygon"]], label_ko=z.get("label_ko", ""))
            for z in d.get("zones", [])
        ]
        m.openings = [
            Opening(id=o["id"], kind=o["kind"], start=tuple(o["start"]), end=tuple(o["end"]),
                    swing_mm=o.get("swing_mm", 0), is_entrance=o.get("is_entrance", False))
            for o in d.get("openings", [])
        ]
        m.items = [
            PlacedItem(id=i["id"], kind=ItemKind(i["kind"]), origin=tuple(i["origin"]),
                       w_mm=i["w_mm"], d_mm=i["d_mm"], rotation_deg=i.get("rotation_deg", 0),
                       zone_id=i.get("zone_id"), locked=i.get("locked", False),
                       meta=i.get("meta", {}))
            for i in d.get("items", [])
        ]
        m.violations = [
            Violation(
                rule_id=v["rule_id"], grade=v["grade"], severity=v["severity"],
                message_ko=v.get("message_ko", ""), actual=v.get("actual", ""),
                required=v.get("required", ""), source_id=v.get("source_id", ""),
                item_ids=list(v.get("item_ids", [])),
                location=tuple(v["location"]) if v.get("location") else None,
            )
            for v in d.get("violations", [])
        ]
        m.source_kind = d.get("source_kind", "none")
        m.source_name = d.get("source_name", "")
        m.scale_note = d.get("scale_note", "")
        return m

    # ---- 편의 -------------------------------------------------------
    def stations(self) -> list[PlacedItem]:
        return [i for i in self.items
                if i.kind in (ItemKind.STATION_CHAIR, ItemKind.STATION_BED)]

    def usable_area_mm2(self) -> int:
        return self.boundary.area_mm2() if self.boundary else 0
