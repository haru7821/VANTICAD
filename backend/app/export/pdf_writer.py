"""SpaceModel → A3 가로 배치도 PDF. reportlab 사용.

시트 구성
---------
    ┌───────────────────────────────────────────────┐
    │ 표제란: 프로젝트명 · 축척 · 작성일 · 입력출처  │
    ├──────────────────────────────┬────────────────┤
    │ 배치 평면도 + 주요 치수선     │ 범례           │
    ├──────────────────────────────┴────────────────┤
    │ 적용 규칙표: 규칙명/요구값/실제값/판정/근거/확실도 │
    ├───────────────────────────────────────────────┤
    │ 고정 면책 문구                                 │
    └───────────────────────────────────────────────┘

수치 원칙
---------
* 설계 치수(이격·통로폭·면적 등)는 전부 app.design.rules에서 온다.
* 도면에 찍히는 실측값은 app.export.report.measure_layout()에서 온다.
* 이 파일의 숫자 상수는 **종이 기하**(용지·여백·글자크기·선굵기)뿐이며
  전부 아래 상수 블록에 모아 둔다. 설계 규칙이 아니다.
"""
from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path

from reportlab.lib.pagesizes import A3, landscape
from reportlab.lib.units import mm as MM          # 1 mm(종이) = 2.8346 pt
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen import canvas as rl_canvas

from app.design.rules import defaults, footprint, load_rules
from app.export.report import (
    DISCLAIMER_KO, SOURCE_KIND_LABEL_KO, measure_layout, rule_table,
)
from app.model.space import ItemKind, SpaceModel

# ==================== 종이 기하 상수 (설계 치수 아님) ==========================
PAGE_SIZE = landscape(A3)                 # 420 × 297 mm
MARGIN_MM = 10.0
HEADER_H_MM = 26.0
FOOTER_H_MM = 12.0
BLOCK_GAP_MM = 4.0
TABLE_H_MM = 88.0
LEGEND_W_MM = 74.0
DIM_PAD_MM = 15.0                          # 도면 좌·하단 치수선 자리
DRAW_PAD_MM = 6.0                          # 도면 우·상단 여유

FS_TITLE = 16.0
FS_META = 7.6
FS_SECTION = 8.6
FS_TABLE = 6.3
FS_TABLE_HEAD = 6.6
FS_LEGEND = 7.0
FS_DIM = 6.4
FS_STATION_MIN = 4.2
FS_STATION_MAX = 8.0
FS_FOOTER = 7.8

LW_HAIR = 0.25
LW_THIN = 0.4
LW_MED = 0.7
LW_BOLD = 1.3

ROW_H_MM = 4.4
TABLE_HEAD_H_MM = 5.4
CAVEAT_LINE_MM = 3.4
LEGEND_ROW_H_MM = 6.6
LEGEND_SWATCH_MM = 8.0
DIM_TICK_MM = 1.6

# 축척 사다리 — 건축도면 관용 축척. 공간 크기에 맞춰 이 중 하나를 고른다.
SCALE_STEPS = (20, 25, 50, 75, 100, 125, 150, 200, 250, 300, 400, 500,
               750, 1000, 1250, 1500, 2000, 2500, 5000)

# 색 — 회색조 + 강조 2색 (CLAUDE.md: 3색 이내)
INK = (0.10, 0.10, 0.12)
GREY = (0.45, 0.45, 0.48)
GREY_LIGHT = (0.78, 0.78, 0.80)
PAPER = (1.0, 1.0, 1.0)
FILL_MACHINE = (0.86, 0.87, 0.89)
FILL_HOLE = (0.55, 0.55, 0.58)
FILL_NURSE = (0.92, 0.92, 0.94)
WARN = (0.85, 0.42, 0.10)          # 미충족(경고)
NOTE = (0.30, 0.40, 0.62)          # 미충족(안내)

# 한글 폰트 후보 — TTF가 있으면 쓰고, 없으면 reportlab 내장 CID 폰트로 폴백한다.
_TTF_CANDIDATES = (
    (Path(__file__).resolve().parent / "assets" / "NanumGothic.ttf", None),
    (Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"), None),
    (Path("/usr/share/fonts/truetype/nanum/NanumBarunGothic.ttf"), None),
    (Path("/usr/share/fonts/truetype/noto/NotoSansKR-Regular.ttf"), None),
    (Path("/usr/share/fonts/opentype/noto/NotoSansKR-Regular.otf"), None),
    (Path("C:/Windows/Fonts/malgun.ttf"), None),
    (Path("/System/Library/Fonts/AppleSDGothicNeo.ttc"), 0),
)
_CID_REGULAR = "HYGothic-Medium"
_CID_TITLE = "HYSMyeongJo-Medium"

# CID 폰트에 글리프가 없어 사라지는 문장부호 → 안전한 대체 문자
_PUNCT_FALLBACK = {
    "\u00b7": "\u318d",   # · → ㆍ
    "\u2219": "\u318d",
    "\u30fb": "\u318d",
    "\u2014": "-",        # — → -
    "\u2013": "-",        # – → -
    "\u2015": "-",
}


@lru_cache(maxsize=1)
def register_korean_font() -> dict:
    """한글 폰트를 등록하고 {'regular','title','kind'}를 돌려준다.

    TTF를 못 찾으면 reportlab 내장 한국어 CID 폰트를 쓴다.
    CID 폰트는 파일 없이도 동작하지만 일부 문장부호 글리프가 없어
    `_safe()`로 치환해야 한다.
    """
    from reportlab.pdfbase.ttfonts import TTFont

    for path, idx in _TTF_CANDIDATES:
        if not path.exists():
            continue
        try:
            kw = {"subfontIndex": idx} if idx is not None else {}
            pdfmetrics.registerFont(TTFont("KoreanUI", str(path), **kw))
            return {"regular": "KoreanUI", "title": "KoreanUI",
                    "kind": "ttf", "path": str(path)}
        except Exception:
            continue

    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    pdfmetrics.registerFont(UnicodeCIDFont(_CID_REGULAR))
    pdfmetrics.registerFont(UnicodeCIDFont(_CID_TITLE))
    return {"regular": _CID_REGULAR, "title": _CID_TITLE,
            "kind": "cid", "path": "reportlab 내장 CID"}


def _safe(text: str) -> str:
    """CID 폴백에서 글리프가 빠지는 문장부호를 치환한다."""
    if register_korean_font()["kind"] == "ttf":
        return str(text)
    s = str(text)
    for bad, good in _PUNCT_FALLBACK.items():
        s = s.replace(bad, good)
    return s


# ==================== 좌표 변환 =============================================
class _Tx:
    """모델 좌표(mm 정수) → 종이 좌표(pt). 축척 1:denom."""

    def __init__(self, minx: int, miny: int, denom: int, ox: float, oy: float):
        self.minx, self.miny, self.denom = minx, miny, denom
        self.ox, self.oy = ox, oy

    def x(self, v: float) -> float:
        return self.ox + (v - self.minx) / self.denom * MM

    def y(self, v: float) -> float:
        return self.oy + (v - self.miny) / self.denom * MM

    def pt(self, p) -> tuple[float, float]:
        return self.x(p[0]), self.y(p[1])

    def d(self, v: float) -> float:
        return v / self.denom * MM


def pick_scale(model_w_mm: int, model_d_mm: int,
               avail_w_pt: float, avail_h_pt: float) -> int:
    """도면이 종이에 들어가는 가장 큰(=분모가 작은) 관용 축척."""
    for denom in SCALE_STEPS:
        if (model_w_mm / denom) * MM <= avail_w_pt and \
           (model_d_mm / denom) * MM <= avail_h_pt:
            return denom
    return SCALE_STEPS[-1]


# ==================== 저수준 그리기 =========================================
def _text(c, x, y, s, font, size, color=INK, align="l"):
    c.setFont(font, size)
    c.setFillColorRGB(*color)
    s = _safe(s)
    if align == "l":
        c.drawString(x, y, s)
    elif align == "r":
        c.drawRightString(x, y, s)
    else:
        c.drawCentredString(x, y, s)


def _fit(s: str, font: str, size: float, max_w: float) -> str:
    """폭을 넘으면 말줄임한다."""
    s = _safe(s)
    if pdfmetrics.stringWidth(s, font, size) <= max_w:
        return s
    ell = "…"
    while s and pdfmetrics.stringWidth(s + ell, font, size) > max_w:
        s = s[:-1]
    return s + ell


def _rect(c, x, y, w, h, stroke=INK, fill=None, lw=LW_THIN, dash=None):
    c.saveState()
    c.setLineWidth(lw)
    c.setStrokeColorRGB(*stroke)
    if dash:
        c.setDash(dash)
    if fill is not None:
        c.setFillColorRGB(*fill)
    c.rect(x, y, w, h, stroke=1, fill=1 if fill is not None else 0)
    c.restoreState()


def _poly(c, pts, stroke=INK, fill=None, lw=LW_THIN, close=True, dash=None):
    if len(pts) < 2:
        return
    c.saveState()
    c.setLineWidth(lw)
    c.setStrokeColorRGB(*stroke)
    if dash:
        c.setDash(dash)
    if fill is not None:
        c.setFillColorRGB(*fill)
    p = c.beginPath()
    p.moveTo(*pts[0])
    for q in pts[1:]:
        p.lineTo(*q)
    if close:
        p.close()
    c.drawPath(p, stroke=1, fill=1 if fill is not None else 0)
    c.restoreState()


def _tick(c, x, y):
    """건축 치수선 사선 마크."""
    t = DIM_TICK_MM * MM / 2
    c.saveState()
    c.setLineWidth(LW_MED)
    c.setStrokeColorRGB(*INK)
    c.line(x - t, y - t, x + t, y + t)
    c.restoreState()


def _halo(c, x, y, s, font, size, align="c"):
    """도면 위 문자 뒤에 흰 바탕을 깔아 선과 겹쳐도 읽히게 한다."""
    w = pdfmetrics.stringWidth(_safe(s), font, size)
    pad = 0.5 * MM
    left = {"c": x - w / 2, "l": x, "r": x - w}[align]
    c.saveState()
    c.setFillColorRGB(*PAPER)
    c.rect(left - pad, y - pad * 0.8, w + 2 * pad, size + pad * 0.4,
           stroke=0, fill=1)
    c.restoreState()


def _dim_h(c, x1, x2, y, label, font, ext_y=None, above=True, halo=False):
    """수평 치수선. ext_y가 주어지면 그 높이에서 치수선까지 보조선을 긋는다."""
    c.saveState()
    c.setLineWidth(LW_THIN)
    c.setStrokeColorRGB(*INK)
    if ext_y is not None and abs(ext_y - y) > 0.5:
        c.setLineWidth(LW_HAIR)
        c.setStrokeColorRGB(*GREY)
        c.line(x1, ext_y, x1, y)
        c.line(x2, ext_y, x2, y)
        c.setLineWidth(LW_THIN)
        c.setStrokeColorRGB(*INK)
    c.line(x1, y, x2, y)
    c.restoreState()
    _tick(c, x1, y)
    _tick(c, x2, y)
    dy = (1.2 if above else -3.0) * MM
    if halo:
        _halo(c, (x1 + x2) / 2, y + dy, label, font, FS_DIM)
    _text(c, (x1 + x2) / 2, y + dy, label, font, FS_DIM, INK, align="c")


def _dim_v(c, y1, y2, x, label, font, ext_x=None, left=True, halo=False):
    c.saveState()
    c.setLineWidth(LW_THIN)
    c.setStrokeColorRGB(*INK)
    if ext_x is not None and abs(ext_x - x) > 0.5:
        c.setLineWidth(LW_HAIR)
        c.setStrokeColorRGB(*GREY)
        c.line(ext_x, y1, x, y1)
        c.line(ext_x, y2, x, y2)
        c.setLineWidth(LW_THIN)
        c.setStrokeColorRGB(*INK)
    c.line(x, y1, x, y2)
    c.restoreState()
    _tick(c, x, y1)
    _tick(c, x, y2)
    c.saveState()
    c.translate(x + (-1.2 if left else 1.2) * MM, (y1 + y2) / 2)
    c.rotate(90)
    if halo:
        _halo(c, 0, 0, label, font, FS_DIM)
    _text(c, 0, 0, label, font, FS_DIM, INK, align="c")
    c.restoreState()


# ==================== 아이템 기호 ===========================================
_FOOTPRINT_KEY_OF: dict[ItemKind, str] = {
    ItemKind.STATION_CHAIR: "dialysis_chair",
    ItemKind.STATION_BED: "dialysis_bed",
    ItemKind.DIALYSIS_MACHINE: "dialysis_machine",
    ItemKind.HANDWASH_SINK: "handwash_sink",
    ItemKind.NURSE_COUNTER: "nurse_counter",
    ItemKind.WHEELCHAIR_BAY: "wheelchair_bay",
}

# 범례 수량 단위 — 규칙 JSON의 name_ko와 함께 쓴다
_UNIT_OF: dict[ItemKind, str] = {
    ItemKind.STATION_CHAIR: "대", ItemKind.STATION_BED: "대",
    ItemKind.DIALYSIS_MACHINE: "대", ItemKind.HANDWASH_SINK: "개",
    ItemKind.NURSE_COUNTER: "개소", ItemKind.WHEELCHAIR_BAY: "면",
}


def _kind_label(kind: ItemKind) -> str:
    """아이템 종류의 한글명. 규칙 JSON의 equipment_footprints에서 가져온다."""
    key = _FOOTPRINT_KEY_OF[kind]
    return footprint(key).get("name_ko", key)


def _draw_symbol(c, kind: ItemKind, x, y, w, h):
    """아이템 1개의 기호. 평면도와 범례가 같은 함수를 쓴다."""
    if kind in (ItemKind.STATION_CHAIR, ItemKind.STATION_BED):
        _rect(c, x, y, w, h, stroke=INK, fill=PAPER, lw=LW_MED)
    elif kind is ItemKind.DIALYSIS_MACHINE:
        _rect(c, x, y, w, h, stroke=GREY, fill=FILL_MACHINE, lw=LW_HAIR)
    elif kind is ItemKind.HANDWASH_SINK:
        _rect(c, x, y, w, h, stroke=INK, fill=PAPER, lw=LW_THIN)
        c.saveState()
        c.setLineWidth(LW_HAIR)
        c.setStrokeColorRGB(*INK)
        r = min(w, h) * 0.32
        c.circle(x + w / 2, y + h / 2, max(r, 0.4), stroke=1, fill=0)
        c.restoreState()
    elif kind is ItemKind.NURSE_COUNTER:
        _rect(c, x, y, w, h, stroke=INK, fill=FILL_NURSE, lw=LW_MED)
        c.saveState()
        c.setLineWidth(LW_HAIR)
        c.setStrokeColorRGB(*GREY)
        c.line(x, y, x + w, y + h)
        c.line(x, y + h, x + w, y)
        c.restoreState()
    elif kind is ItemKind.WHEELCHAIR_BAY:
        _rect(c, x, y, w, h, stroke=GREY, fill=None, lw=LW_THIN, dash=(1.5, 1.5))
    else:
        _rect(c, x, y, w, h, stroke=GREY, fill=None, lw=LW_HAIR)


def _station_no(it) -> str:
    n = it.meta.get("slot")
    if n:
        return str(n)
    tail = "".join(ch for ch in it.id if ch.isdigit())
    return str(int(tail)) if tail else it.id


# ==================== 평면도 ================================================
def plan_scale(meas: dict, w: float, h: float) -> int:
    """표제란이 축척을 먼저 찍어야 하므로 도면을 그리기 전에 축척을 정한다."""
    bb = meas["bbox"]
    if bb is None:
        return SCALE_STEPS[-1]
    minx, miny, maxx, maxy = bb
    return pick_scale(max(maxx - minx, 1), max(maxy - miny, 1),
                      w - (DIM_PAD_MM + DRAW_PAD_MM) * MM,
                      h - (DIM_PAD_MM + DRAW_PAD_MM) * MM)


def _draw_plan(c, m: SpaceModel, meas: dict, fonts: dict,
               x0, y0, w, h, denom: int) -> int:
    """평면도를 (x0,y0,w,h) 안에 축척 1:denom으로 그린다."""
    bb = meas["bbox"]
    if bb is None:
        _text(c, x0 + w / 2, y0 + h / 2, "경계가 없어 평면도를 그릴 수 없습니다.",
              fonts["regular"], FS_SECTION, GREY, align="c")
        return SCALE_STEPS[-1]

    minx, miny, maxx, maxy = bb
    mw, md = max(maxx - minx, 1), max(maxy - miny, 1)
    avail_w = w - (DIM_PAD_MM + DRAW_PAD_MM) * MM
    avail_h = h - (DIM_PAD_MM + DRAW_PAD_MM) * MM

    draw_w, draw_h = mw / denom * MM, md / denom * MM
    ox = x0 + DIM_PAD_MM * MM + (avail_w - draw_w) / 2
    oy = y0 + DIM_PAD_MM * MM + (avail_h - draw_h) / 2
    T = _Tx(minx, miny, denom, ox, oy)

    # 구역(zone) — 점선 + 라벨
    for z in m.zones:
        if len(z.polygon) < 3:
            continue
        _poly(c, [T.pt(p) for p in z.polygon], stroke=NOTE, fill=None,
              lw=LW_THIN, dash=(2.5, 2.0))
        cx = sum(p[0] for p in z.polygon) / len(z.polygon)
        cy = sum(p[1] for p in z.polygon) / len(z.polygon)
        _text(c, T.x(cx), T.y(cy), z.label_ko or z.kind.value,
              fonts["regular"], FS_LEGEND, NOTE, align="c")

    # 경계
    _poly(c, [T.pt(p) for p in m.boundary.outline], stroke=INK, fill=None, lw=LW_BOLD)
    for hole in m.boundary.holes:
        _poly(c, [T.pt(p) for p in hole], stroke=INK, fill=FILL_HOLE, lw=LW_THIN)

    # 개구부 — 벽을 끊고 스윙 호를 그린다
    for o in m.openings:
        if o.kind == "window":
            continue
        (ax, ay), (bx, by) = T.pt(o.start), T.pt(o.end)
        c.saveState()
        c.setLineWidth(LW_BOLD + 0.6)
        c.setStrokeColorRGB(*PAPER)
        c.line(ax, ay, bx, by)                     # 벽선 지우기
        c.setLineWidth(LW_THIN)
        c.setStrokeColorRGB(*INK)
        c.line(ax, ay, bx, by)
        c.restoreState()

    # 아이템
    for it in m.items:
        px, py = T.pt(it.origin)
        pw, ph = T.d(it.w_mm), T.d(it.d_mm)
        _draw_symbol(c, it.kind, px, py, pw, ph)

    # 스테이션 번호
    for it in m.stations():
        px, py = T.pt(it.origin)
        pw, ph = T.d(it.w_mm), T.d(it.d_mm)
        size = max(FS_STATION_MIN, min(FS_STATION_MAX, min(pw, ph) * 0.45))
        if min(pw, ph) < FS_STATION_MIN * 1.2:
            continue
        _text(c, px + pw / 2, py + ph / 2 - size * 0.35, _station_no(it),
              fonts["regular"], size, INK, align="c")

    # --- 치수선 ---------------------------------------------------------
    f = fonts["regular"]
    dim_y = oy - (DIM_PAD_MM * 0.55) * MM
    _dim_h(c, T.x(minx), T.x(maxx), dim_y, f"전체 폭 {mw:,} mm", f, ext_y=oy)
    dim_x = ox - (DIM_PAD_MM * 0.55) * MM
    _dim_v(c, T.y(miny), T.y(maxy), dim_x, f"전체 깊이 {md:,} mm", f, ext_x=ox)

    aisle = meas["main_aisle"]
    if aisle:
        (ax, ay), (bx, by) = T.pt(aisle["p1"]), T.pt(aisle["p2"])
        label = f"주통로 {aisle['mm']:,} mm"
        if aisle["dir"] == "y":
            _dim_v(c, ay, by, ax, label, f, left=False, halo=True)
        else:
            _dim_h(c, ax, bx, ay, label, f, halo=True)

    pitch = meas["station_pitch"]
    if pitch:
        (ax, ay), (bx, by) = T.pt(pitch["p1"]), T.pt(pitch["p2"])
        label = f"스테이션 간 {pitch['mm']:,} mm"
        if pitch["dir"] == "y":
            _dim_h(c, ax, bx, ay, label, f, halo=True)
        else:
            _dim_v(c, ay, by, ax, label, f, left=False, halo=True)

    _text(c, x0 + w, y0 + 1.0 * MM, f"축척 1:{denom} (A3)", f, FS_META, GREY, align="r")
    return denom


# ==================== 범례 ==================================================
def _draw_legend(c, m: SpaceModel, meas: dict, fonts: dict, x0, y0, w, h):
    f = fonts["regular"]
    _rect(c, x0, y0, w, h, stroke=GREY_LIGHT, fill=None, lw=LW_THIN)
    pad = 3.0 * MM
    y = y0 + h - pad - FS_SECTION
    _text(c, x0 + pad, y, "범례", fonts["title"], FS_SECTION, INK)
    y -= 2.0 * MM

    sw = LEGEND_SWATCH_MM * MM
    sh = sw * 0.55

    def row(draw_fn, label, sub=""):
        nonlocal y
        y -= LEGEND_ROW_H_MM * MM
        draw_fn(x0 + pad, y, sw, sh)
        tx = x0 + pad + sw + 2.0 * MM
        _text(c, tx, y + sh * 0.55, _fit(label, f, FS_LEGEND, w - (tx - x0) - pad),
              f, FS_LEGEND, INK)
        if sub:
            _text(c, tx, y - 0.6 * MM,
                  _fit(sub, f, FS_LEGEND - 1.0, w - (tx - x0) - pad),
                  f, FS_LEGEND - 1.0, GREY)

    row(lambda x, yy, ww, hh: _rect(c, x, yy, ww, hh, INK, None, LW_BOLD), "공간 경계(벽)")
    if meas["hole_count"]:
        row(lambda x, yy, ww, hh: _rect(c, x, yy, ww, hh, INK, FILL_HOLE, LW_THIN),
            "기둥·배치금지 영역", f"{meas['hole_count']}개")
    if meas["opening_count"]:
        def _door(x, yy, ww, hh):
            c.saveState(); c.setLineWidth(LW_THIN); c.setStrokeColorRGB(*INK)
            c.line(x, yy + hh / 2, x + ww, yy + hh / 2)
            c.restoreState()
        row(_door, "개구부(문)", f"{meas['opening_count']}개소")
    if m.zones:
        row(lambda x, yy, ww, hh: _rect(c, x, yy, ww, hh, NOTE, None, LW_THIN, (2.5, 2.0)),
            "용도 구역", f"{len(m.zones)}개")

    order = [ItemKind.STATION_CHAIR, ItemKind.STATION_BED, ItemKind.DIALYSIS_MACHINE,
             ItemKind.HANDWASH_SINK, ItemKind.NURSE_COUNTER, ItemKind.WHEELCHAIR_BAY]
    for kind in order:
        n = meas["counts"].get(kind.value, 0)
        if not n:
            continue
        fp = footprint(_FOOTPRINT_KEY_OF[kind])
        row(lambda x, yy, ww, hh, k=kind: _draw_symbol(c, k, x, yy, ww, hh),
            _kind_label(kind),
            f"{n}{_UNIT_OF[kind]} · {int(fp['w_mm']):,}×{int(fp['d_mm']):,} mm")

    y -= LEGEND_ROW_H_MM * MM * 0.7
    _text(c, x0 + pad, y, "스테이션 안 숫자는 배치 순번", f, FS_LEGEND - 1.0, GREY)
    y -= 3.2 * MM
    _text(c, x0 + pad, y, "치수 단위: mm (내부 좌표 정수 mm)", f, FS_LEGEND - 1.0, GREY)
    y -= 3.2 * MM
    d = defaults()
    _text(c, x0 + pad, y, f"배치 전략: {d['preferred_arrangement']}",
          f, FS_LEGEND - 1.0, GREY)


# ==================== 표제란 / 꼬리말 =======================================
def _draw_header(c, m: SpaceModel, meas: dict, fonts: dict, x0, y0, w, h,
                 today: str, page_label: str, denom: int):
    _rect(c, x0, y0, w, h, stroke=INK, fill=None, lw=LW_MED)
    pad = 3.0 * MM
    top = y0 + h - pad - FS_TITLE * 0.85
    _text(c, x0 + pad, top, m.brief.name or "무제 프로젝트",
          fonts["title"], FS_TITLE, INK)
    _text(c, x0 + w - pad, top, page_label, fonts["regular"], FS_META, GREY, align="r")

    raw = load_rules()
    src = SOURCE_KIND_LABEL_KO.get(m.source_kind, m.source_kind)
    if m.source_name:
        src += f" / {m.source_name}"
    line1 = (f"축척 1:{denom} (A3 가로)   |   작성일 {today}   |   "
             f"스테이션 {meas['station_count']}대"
             f"(요청 {m.brief.target_station_count}대)   |   "
             f"바닥면적 {meas['area_mm2'] / 1_000_000:.2f} ㎡   |   "
             f"대당 {meas['area_per_station_mm2'] / 1_000_000:.2f} ㎡")
    line2 = f"입력 출처: {src}   |   규칙집 v{raw['version']} ({raw['updated']})"
    line3 = f"축척 근거: {m.scale_note}" if m.scale_note else \
            "축척 근거: 직접 입력 치수 (별도 환산 없음)"
    yy = top - 5.0 * MM
    for line in (line1, line2, line3):
        _text(c, x0 + pad, yy, _fit(line, fonts["regular"], FS_META, w - 2 * pad),
              fonts["regular"], FS_META, GREY)
        yy -= 3.6 * MM


def _draw_footer(c, fonts: dict, x0, y0, w, h):
    c.saveState()
    c.setLineWidth(LW_THIN)
    c.setStrokeColorRGB(*INK)
    c.line(x0, y0 + h, x0 + w, y0 + h)
    c.restoreState()
    _text(c, x0, y0 + h * 0.35, DISCLAIMER_KO, fonts["regular"], FS_FOOTER, INK)


# ==================== 규칙표 ================================================
_TABLE_COLS = (
    ("규칙명", 0.300, "l"),
    ("요구값", 0.190, "l"),
    ("실제값", 0.185, "l"),
    ("판정", 0.100, "l"),
    ("근거(source_id)", 0.140, "l"),
    ("확실도", 0.085, "l"),
)


def _verdict_color(row: dict):
    if row["severity"] == "warn":
        return WARN
    if row["severity"] == "info":
        return NOTE
    return INK


def _wrap(s: str, font: str, size: float, max_w: float) -> list[str]:
    """폭에 맞춰 줄바꿈. 한글은 어절 단위로 자른다."""
    s = _safe(s)
    words, lines, cur = s.split(" "), [], ""
    for word in words:
        trial = (cur + " " + word).strip()
        if cur and pdfmetrics.stringWidth(trial, font, size) > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines or [""]


def _draw_table(c, rows: list[dict], fonts: dict, x0, y0, w, h,
                title: str) -> list[dict]:
    """규칙표를 그리고 못 담은 행을 돌려준다.

    밴드 상한을 넘어 출처가 뒷받침하지 않는 요구값에는 ※ 표를 달고
    표 아래에 경고 원문을 그대로 싣는다. 이 각주가 빠지면
    '확인된 기준'처럼 보이므로 자리를 먼저 확보한 뒤 행 수를 정한다.
    """
    f, ft = fonts["regular"], fonts["title"]
    _text(c, x0, y0 + h - FS_SECTION * 0.9, title, ft, FS_SECTION, INK)
    top = y0 + h - FS_SECTION * 0.9 - 2.6 * MM

    head_h = TABLE_HEAD_H_MM * MM
    row_h = ROW_H_MM * MM
    body_h = top - y0 - head_h
    cav_line = CAVEAT_LINE_MM * MM
    cav_size = FS_TABLE - 0.3

    # 각주 줄 수만큼 본문 행을 줄인다 (2~3회면 수렴한다)
    capacity = max(0, int(body_h // row_h))
    for _ in range(4):
        cav_rows = [r for r in rows[:capacity] if r.get("caveat_ko")]
        n_lines = sum(len(_wrap(f"※{i} {r['id']} — {r['caveat_ko']}", f, cav_size,
                                w - 2.0 * MM))
                      for i, r in enumerate(cav_rows, start=1))
        need = n_lines * cav_line + (1.6 * MM if cav_rows else 0)
        new_cap = max(0, int((body_h - need) // row_h))
        if new_cap == capacity:
            break
        capacity = new_cap

    xs, acc = [], x0
    for _name, frac, _al in _TABLE_COLS:
        xs.append(acc)
        acc += frac * w
    xs.append(x0 + w)

    # 머리행
    c.saveState()
    c.setFillColorRGB(0.93, 0.93, 0.95)
    c.rect(x0, top - head_h, w, head_h, stroke=0, fill=1)
    c.restoreState()
    for i, (name, _frac, _al) in enumerate(_TABLE_COLS):
        _text(c, xs[i] + 1.2 * MM, top - head_h + 1.7 * MM, name, ft,
              FS_TABLE_HEAD, INK)
    c.saveState()
    c.setLineWidth(LW_THIN)
    c.setStrokeColorRGB(*INK)
    c.line(x0, top - head_h, x0 + w, top - head_h)
    c.line(x0, top, x0 + w, top)
    c.restoreState()

    shown, rest = rows[:capacity], rows[capacity:]
    marker = {}
    for i, row in enumerate([r for r in shown if r.get("caveat_ko")], start=1):
        marker[row["id"]] = i

    y = top - head_h
    for row in shown:
        y -= row_h
        mark = f" ※{marker[row['id']]}" if row["id"] in marker else ""
        cells = [
            f"[{row['grade_ko']}] {row['name_ko']}",
            row["required"] + mark,
            row["actual"],
            row["verdict"],
            row["source_id"],
            row["confidence_ko"] + mark,
        ]
        col = _verdict_color(row)
        for i, cell in enumerate(cells):
            cw = xs[i + 1] - xs[i] - 2.4 * MM
            colr = col if i in (0, 3) else INK
            if row.get("above_max_band") and i in (1, 5):
                colr = WARN          # 출처가 뒷받침하지 않는 요구값
            if not row["implemented"]:
                colr = GREY
            _text(c, xs[i] + 1.2 * MM, y + 1.35 * MM,
                  _fit(cell, f, FS_TABLE, cw), f, FS_TABLE, colr)
        c.saveState()
        c.setLineWidth(LW_HAIR)
        c.setStrokeColorRGB(*GREY_LIGHT)
        c.line(x0, y, x0 + w, y)
        c.restoreState()

    # 밴드 상한 초과 경고 — 규칙집 원문 그대로
    if marker:
        y -= 1.6 * MM
        for row in shown:
            if row["id"] not in marker:
                continue
            text = f"※{marker[row['id']]} {row['id']} — {row['caveat_ko']}"
            for line in _wrap(text, f, cav_size, w - 2.0 * MM):
                y -= cav_line
                _text(c, x0, y, line, f, cav_size, WARN)

    note = ("등급: [국내 권고]=국내 권고안 근거 / [국내 참고]=국내 출처 참고치 / "
            "[해외 참고]=해외·타기관 참고치. 회색 행은 검증기 미구현 규칙. "
            "※ 표시는 출처가 규정한 적용 범위를 벗어난 요구값이다.")
    _text(c, x0, y0 - 0.4 * MM, note, f, FS_TABLE - 0.3, GREY)
    return rest


# ==================== 페이지 조립 ===========================================
def _areas():
    pw, ph = PAGE_SIZE
    mx = MARGIN_MM * MM
    cw = pw - 2 * mx
    header_h = HEADER_H_MM * MM
    footer_h = FOOTER_H_MM * MM
    table_h = TABLE_H_MM * MM
    gap = BLOCK_GAP_MM * MM
    header_y = ph - mx - header_h
    footer_y = mx
    table_y = footer_y + footer_h + gap
    plan_y = table_y + table_h + gap
    plan_h = header_y - gap - plan_y
    return {
        "page": (pw, ph), "x": mx, "w": cw,
        "header": (header_y, header_h),
        "plan": (plan_y, plan_h),
        "table": (table_y, table_h),
        "footer": (footer_y, footer_h),
    }


def write(m: SpaceModel, path: Path, today: str | None = None) -> Path:
    """SpaceModel을 A3 가로 PDF 도면으로 쓴다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fonts = register_korean_font()
    today = today or date.today().isoformat()
    meas = measure_layout(m)
    rows = rule_table(m)

    A = _areas()
    c = rl_canvas.Canvas(str(path), pagesize=PAGE_SIZE)
    c.setTitle(_safe(f"{m.brief.name} 배치도"))
    c.setAuthor("dialysis-cad")
    c.setSubject(_safe(DISCLAIMER_KO))

    page = 1
    plan_w = A["w"] - LEGEND_W_MM * MM - BLOCK_GAP_MM * MM
    denom = plan_scale(meas, plan_w, A["plan"][1])
    _draw_header(c, m, meas, fonts, A["x"], A["header"][0], A["w"], A["header"][1],
                 today, f"Sheet {page}", denom)
    _draw_plan(c, m, meas, fonts, A["x"], A["plan"][0], plan_w, A["plan"][1], denom)
    _draw_legend(c, m, meas, fonts,
                 A["x"] + plan_w + BLOCK_GAP_MM * MM, A["plan"][0],
                 LEGEND_W_MM * MM, A["plan"][1])
    rest = _draw_table(c, rows, fonts, A["x"], A["table"][0], A["w"], A["table"][1],
                       "적용 규칙 검증표")
    _draw_footer(c, fonts, A["x"], A["footer"][0], A["w"], A["footer"][1])

    while rest:
        c.showPage()
        page += 1
        _draw_header(c, m, meas, fonts, A["x"], A["header"][0], A["w"],
                     A["header"][1], today, f"Sheet {page}", denom)
        big_y = A["table"][0]
        big_h = A["plan"][0] + A["plan"][1] - big_y
        rest = _draw_table(c, rest, fonts, A["x"], big_y, A["w"], big_h,
                           "적용 규칙 검증표 (계속)")
        _draw_footer(c, fonts, A["x"], A["footer"][0], A["w"], A["footer"][1])

    c.showPage()
    c.save()
    return path
