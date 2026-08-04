"""SpaceModel → DXF. ezdxf 사용.

담는 것
-------
* 경계(외곽 + 기둥) · 아이템 사각형 · 스테이션 번호
* 실제 DIMENSION 엔티티(전체 폭·깊이, 주통로 폭, 대표 스테이션 이격)
* 범례 블록(LEGEND) — 레이어명과 한글 설명을 도면 위에 병기
* 면책 문구

레이어명은 ASCII로 유지하고(구형 CAD 호환) 한글은 레이어 description과
범례 블록에 병기한다. 치수 수치는 전부 배치 결과 실측값에서 온다.
"""
from __future__ import annotations

from pathlib import Path

from app.export.report import DISCLAIMER_KO, measure_layout
from app.model.space import ItemKind, SpaceModel

# --- 도면 표기 상수 (설계 치수가 아니라 작도 기법) --------------------------
TEXT_H_STATION_MM = 220      # 스테이션 번호 글자 높이
TEXT_H_NOTE_MM = 250         # 주기 글자 높이
TEXT_H_LEGEND_MM = 300       # 범례 글자 높이
DIM_TEXT_H_MM = 250          # 치수 문자 높이
DIM_ARROW_MM = 150           # 치수 화살표 크기
DIM_EXE_MM = 120             # 치수보조선 연장
DIM_OFFSET_MM = 1500         # 외곽 치수선 이격
LEGEND_SWATCH_MM = 700       # 범례 기호 한 변
LEGEND_ROW_MM = 900          # 범례 행 간격
LEGEND_GAP_MM = 1200         # 범례 블록과 도면 사이 간격
NOTE_GAP_MM = 2500           # 면책 문구와 도면 사이 간격

# 레이어: 이름(ASCII) → (색, 한글 설명)
LAYERS: dict[str, tuple[int, str]] = {
    "BOUNDARY": (7, "공간 경계(벽) 및 기둥"),
    "STATION": (3, "투석 스테이션(체어/베드)"),
    "MACHINE": (4, "인공신장기 본체"),
    "SINK": (6, "손위생 세면대"),
    "NURSE": (5, "간호스테이션 카운터"),
    "WHEELCHAIR": (5, "휠체어 파킹"),
    "ZONE": (4, "용도 구역"),
    "OPENING": (1, "개구부(문/창)"),
    "DIM": (2, "치수선"),
    "TEXT": (2, "문자·번호"),
    "LEGEND": (7, "범례"),
    "VIOLATION": (1, "규칙 위반 표시"),
}

LAYER_OF: dict[ItemKind, str] = {
    ItemKind.STATION_CHAIR: "STATION",
    ItemKind.STATION_BED: "STATION",
    ItemKind.DIALYSIS_MACHINE: "MACHINE",
    ItemKind.HANDWASH_SINK: "SINK",
    ItemKind.NURSE_COUNTER: "NURSE",
    ItemKind.WHEELCHAIR_BAY: "WHEELCHAIR",
}

# 아이템 레이어 — 라운드트립 검사가 세는 대상
ITEM_LAYERS = ("STATION", "MACHINE", "SINK", "NURSE", "WHEELCHAIR")

DIMSTYLE_NAME = "DIALYSIS_MM"
LEGEND_BLOCK = "LEGEND_DIALYSIS"


def _rect_points(x: int, y: int, w: int, d: int) -> list[tuple[int, int]]:
    return [(x, y), (x + w, y), (x + w, y + d), (x, y + d)]


def _station_no(it) -> str:
    n = it.meta.get("slot")
    if n:
        return str(n)
    tail = "".join(ch for ch in it.id if ch.isdigit())
    return str(int(tail)) if tail else it.id


def _setup_layers(doc) -> None:
    for name, (color, desc) in LAYERS.items():
        layer = doc.layers.add(name=name, color=color)
        try:
            layer.description = desc          # 한글 병기 (AcAecLayerStandard XDATA)
        except Exception:
            pass


def _setup_dimstyle(doc):
    """mm 단위 도면용 치수 스타일. 없으면 만들고 있으면 덮어쓴다."""
    if DIMSTYLE_NAME in doc.dimstyles:
        ds = doc.dimstyles.get(DIMSTYLE_NAME)
    else:
        ds = doc.dimstyles.add(DIMSTYLE_NAME)
    ds.dxf.dimtxt = DIM_TEXT_H_MM
    ds.dxf.dimasz = DIM_ARROW_MM
    ds.dxf.dimexe = DIM_EXE_MM
    ds.dxf.dimexo = DIM_EXE_MM
    ds.dxf.dimgap = DIM_EXE_MM / 2
    ds.dxf.dimdec = 0            # mm 정수 표기
    ds.dxf.dimlunit = 2          # decimal
    ds.dxf.dimscale = 1.0
    return ds


def _add_dim(msp, p1, p2, base, angle: float) -> None:
    """선형 치수 1개. angle=0이면 수평, 90이면 수직 측정."""
    dim = msp.add_linear_dim(
        base=base, p1=p1, p2=p2, angle=angle,
        dimstyle=DIMSTYLE_NAME, dxfattribs={"layer": "DIM"},
    )
    dim.render()


def _add_dimensions(msp, m: SpaceModel, meas: dict) -> int:
    """전체 폭·깊이 + 주통로 + 대표 스테이션 이격. 그린 개수를 돌려준다."""
    bb = meas["bbox"]
    if bb is None:
        return 0
    minx, miny, maxx, maxy = bb
    n = 0
    _add_dim(msp, (minx, miny), (maxx, miny),
             (minx, miny - DIM_OFFSET_MM), 0)
    n += 1
    _add_dim(msp, (minx, miny), (minx, maxy),
             (minx - DIM_OFFSET_MM, miny), 90)
    n += 1

    aisle = meas["main_aisle"]
    if aisle:
        p1, p2 = aisle["p1"], aisle["p2"]
        if aisle["dir"] == "y":
            _add_dim(msp, p1, p2, (p1[0], p1[1]), 90)
        else:
            _add_dim(msp, p1, p2, (p1[0], p1[1]), 0)
        n += 1

    pitch = meas["station_pitch"]
    if pitch:
        p1, p2 = pitch["p1"], pitch["p2"]
        if pitch["dir"] == "x":
            _add_dim(msp, p1, p2, (p1[0], p1[1]), 0)
        else:
            _add_dim(msp, p1, p2, (p1[0], p1[1]), 90)
        n += 1
    return n


def _build_legend_block(doc, m: SpaceModel, meas: dict) -> None:
    """범례 블록 정의. 레이어명(ASCII)과 한글 설명을 나란히 적는다."""
    if LEGEND_BLOCK in doc.blocks:
        return
    blk = doc.blocks.new(name=LEGEND_BLOCK)
    y = 0.0
    blk.add_text("범례 / LEGEND", height=TEXT_H_LEGEND_MM * 1.2,
                 dxfattribs={"layer": "LEGEND"}).set_placement((0, y))
    y -= LEGEND_ROW_MM * 1.3

    counts = meas["counts"]
    rows: list[tuple[str, str, str]] = [("BOUNDARY", "공간 경계(벽)·기둥", "")]
    kind_rows = [
        (ItemKind.STATION_CHAIR, "STATION", "투석 스테이션", "대"),
        (ItemKind.STATION_BED, "STATION", "투석 스테이션(베드)", "대"),
        (ItemKind.DIALYSIS_MACHINE, "MACHINE", "인공신장기", "대"),
        (ItemKind.HANDWASH_SINK, "SINK", "손위생 세면대", "개"),
        (ItemKind.NURSE_COUNTER, "NURSE", "간호스테이션", "개소"),
        (ItemKind.WHEELCHAIR_BAY, "WHEELCHAIR", "휠체어 파킹", "면"),
    ]
    for kind, layer, label, unit in kind_rows:
        c = counts.get(kind.value, 0)
        if c:
            rows.append((layer, label, f"{c}{unit}"))
    if m.zones:
        rows.append(("ZONE", "용도 구역", f"{len(m.zones)}개"))
    if m.openings:
        rows.append(("OPENING", "개구부(문)", f"{meas['opening_count']}개소"))
    rows.append(("DIM", "치수선 (단위 mm)", ""))

    for layer, label, qty in rows:
        blk.add_lwpolyline(
            _rect_points(0, int(y), LEGEND_SWATCH_MM, LEGEND_SWATCH_MM // 2),
            close=True, dxfattribs={"layer": layer})
        text = f"{layer}  {label}" + (f"  {qty}" if qty else "")
        blk.add_text(text, height=TEXT_H_LEGEND_MM,
                     dxfattribs={"layer": "LEGEND"}).set_placement(
            (LEGEND_SWATCH_MM * 1.4, y + LEGEND_SWATCH_MM * 0.1))
        y -= LEGEND_ROW_MM


def write(m: SpaceModel, path: Path) -> Path:
    """SpaceModel을 DXF로 쓴다."""
    import ezdxf

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4  # millimeters
    msp = doc.modelspace()
    _setup_layers(doc)
    _setup_dimstyle(doc)

    meas = measure_layout(m)

    if m.boundary:
        msp.add_lwpolyline(m.boundary.outline, close=True,
                           dxfattribs={"layer": "BOUNDARY"})
        for h in m.boundary.holes:
            msp.add_lwpolyline(h, close=True, dxfattribs={"layer": "BOUNDARY"})

    for z in m.zones:
        if len(z.polygon) >= 3:
            msp.add_lwpolyline(z.polygon, close=True, dxfattribs={"layer": "ZONE"})
            cx = sum(p[0] for p in z.polygon) // len(z.polygon)
            cy = sum(p[1] for p in z.polygon) // len(z.polygon)
            msp.add_text(z.label_ko or z.kind.value, height=TEXT_H_NOTE_MM,
                         dxfattribs={"layer": "ZONE"}).set_placement((cx, cy))

    for o in m.openings:
        msp.add_line(o.start, o.end, dxfattribs={"layer": "OPENING"})

    for it in m.items:
        x, y = it.origin
        msp.add_lwpolyline(_rect_points(x, y, it.w_mm, it.d_mm), close=True,
                           dxfattribs={"layer": LAYER_OF.get(it.kind, "TEXT")})
        if it.kind in (ItemKind.STATION_CHAIR, ItemKind.STATION_BED):
            msp.add_text(_station_no(it), height=TEXT_H_STATION_MM,
                         dxfattribs={"layer": "TEXT"}).set_placement(
                (x + it.w_mm // 2, y + it.d_mm // 2))

    _add_dimensions(msp, m, meas)

    # 범례 블록 — 도면 오른쪽에 INSERT
    _build_legend_block(doc, m, meas)
    bb = meas["bbox"]
    if bb:
        lx, ly = bb[2] + LEGEND_GAP_MM, bb[3]
        note_y = bb[1] - NOTE_GAP_MM
        note_x = bb[0]
    else:
        lx, ly, note_x, note_y = 0, 0, 0, -NOTE_GAP_MM
    msp.add_blockref(LEGEND_BLOCK, (lx, ly), dxfattribs={"layer": "LEGEND"})

    msp.add_text(DISCLAIMER_KO, height=TEXT_H_NOTE_MM,
                 dxfattribs={"layer": "TEXT"}).set_placement((note_x, note_y))
    msp.add_text(f"축척 근거: {m.scale_note}" if m.scale_note
                 else "치수 단위: mm (내부 좌표 정수 mm)",
                 height=TEXT_H_NOTE_MM,
                 dxfattribs={"layer": "TEXT"}).set_placement(
        (note_x, note_y - TEXT_H_NOTE_MM * 2))

    doc.saveas(path)
    return path


def read_back(path: Path) -> dict:
    """생성한 DXF를 다시 읽어 개수를 센다. 테스트·검증이 쓴다."""
    import ezdxf

    doc = ezdxf.readfile(str(path))
    msp = doc.modelspace()
    per_layer: dict[str, int] = {}
    for e in msp:
        if e.dxftype() == "LWPOLYLINE":
            lay = e.dxf.layer
            per_layer[lay] = per_layer.get(lay, 0) + 1
    return {
        "item_polylines": sum(per_layer.get(l, 0) for l in ITEM_LAYERS),
        "polylines_per_layer": per_layer,
        "dimensions": len(msp.query("DIMENSION")),
        "texts": len(msp.query("TEXT")),
        "inserts": len(msp.query("INSERT")),
        "lines": len(msp.query("LINE")),
        "layers": sorted(l.dxf.name for l in doc.layers),
        "layer_descriptions": {
            l.dxf.name: (l.description or "") for l in doc.layers
            if l.dxf.name in LAYERS
        },
        "insunits": doc.header.get("$INSUNITS"),
        "has_legend_block": LEGEND_BLOCK in doc.blocks,
    }
