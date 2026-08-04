"""SpaceModel → DXF. ezdxf 사용."""
from pathlib import Path
from app.model.space import ItemKind, SpaceModel

LAYERS = {
    "BOUNDARY": 7, "STATION": 3, "MACHINE": 4,
    "SINK": 6, "NURSE": 5, "TEXT": 2, "VIOLATION": 1,
}


def write(m: SpaceModel, path: Path) -> Path:
    import ezdxf
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4  # millimeters
    msp = doc.modelspace()
    for name, color in LAYERS.items():
        doc.layers.add(name=name, color=color)

    if m.boundary:
        msp.add_lwpolyline(m.boundary.outline, close=True, dxfattribs={"layer": "BOUNDARY"})
        for h in m.boundary.holes:
            msp.add_lwpolyline(h, close=True, dxfattribs={"layer": "BOUNDARY"})

    layer_of = {
        ItemKind.STATION_CHAIR: "STATION", ItemKind.STATION_BED: "STATION",
        ItemKind.DIALYSIS_MACHINE: "MACHINE", ItemKind.HANDWASH_SINK: "SINK",
        ItemKind.NURSE_COUNTER: "NURSE", ItemKind.WHEELCHAIR_BAY: "NURSE",
    }
    for it in m.items:
        x, y = it.origin
        pts = [(x, y), (x + it.w_mm, y), (x + it.w_mm, y + it.d_mm), (x, y + it.d_mm)]
        msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer_of.get(it.kind, "TEXT")})
        if it.kind in (ItemKind.STATION_CHAIR, ItemKind.STATION_BED):
            msp.add_text(it.id, height=150,
                         dxfattribs={"layer": "TEXT"}).set_placement((x + 60, y + 60))

    msp.add_text("설계 검토용 참고자료 — 법적 인허가 근거로 사용할 수 없음",
                 height=250, dxfattribs={"layer": "TEXT"}).set_placement((0, -1200))
    doc.saveas(path)
    return path
