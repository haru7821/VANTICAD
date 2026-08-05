/** Canvas 2D 도면 뷰.
 *  월드 좌표는 mm(정수, Y 위쪽 +), 화면은 px(Y 아래쪽 +).
 *  휠 = 줌, 빈 곳 드래그 = 팬, 아이템 드래그 = 이동(놓는 순간 부모가 재검증).
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { PlacedItem, Point, SpaceModel } from "../lib/types";
import { ITEM_LABEL_KO, isDrawableItem } from "../lib/types";
import { arr, bboxOf, m } from "../lib/format";

interface Props {
  model: SpaceModel | null;
  selectedId: string | null;
  highlightIds: string[];
  focus: { location: Point | null; nonce: number } | null;
  onSelect: (id: string | null) => void;
  onMoveItem: (id: string, origin: Point) => void;
}

interface View {
  scale: number; // px per mm
  tx: number;
  ty: number;
}

type DragMode = "pan" | "item";

interface DragState {
  mode: DragMode;
  startX: number;
  startY: number;
  view: View;
  itemId?: string;
  itemOrigin?: Point;
  moved: boolean;
}

const SNAP_MM = 10;
const PAD_PX = 62;

const INK = "#171d25";
const INK_SOFT = "#8d939a";
const PAPER = "#f3f0e8";
const AMBER = "#e08a3c";
const TEAL = "#2f8177";

function itemFill(kind: string): string {
  switch (kind) {
    case "station_chair":
    case "station_bed":
      return "#ffffff";
    case "dialysis_machine":
      return "#d9d3c5";
    case "handwash_sink":
      return "#cfe3df";
    case "nurse_counter":
      return "#c2c8cd";
    default:
      return "rgba(255,255,255,0.35)";
  }
}

function shortLabel(it: PlacedItem): string {
  switch (it.kind) {
    case "station_chair":
    case "station_bed": {
      // 도면에서 읽은 스테이션과 프로그램이 새로 넣은 스테이션은 각자 1번부터
      // 번호가 시작된다. 구분 없이 숫자만 찍으면 화면에 1번이 둘 생긴다.
      // 읽은 것에는 D를 붙여 출처를 숫자에 담는다 (D1 · D2 … / 1 · 2 …).
      const read = it.meta?.source === "dxf-block";
      const slot = it.meta && typeof it.meta.slot === "number" ? (it.meta.slot as number) : null;
      if (slot !== null) return (read ? "D" : "") + String(slot);
      const mth = /(\d+)\s*$/.exec(it.id);
      const n = mth ? String(Number(mth[1])) : it.id;
      return read ? `D${n}` : n;
    }
    case "dialysis_machine":
      return "기";
    case "handwash_sink":
      return "세면";
    case "nurse_counter":
      return "간호";
    case "wheelchair_bay":
      return "휠체어";
    default:
      return "";
  }
}

export default function CanvasView({
  model,
  selectedId,
  highlightIds,
  focus,
  onSelect,
  onMoveItem,
}: Props) {
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const viewRef = useRef<View>({ scale: 0.02, tx: 40, ty: 400 });
  const dragRef = useRef<DragState | null>(null);
  const previewRef = useRef<{ id: string; origin: Point } | null>(null);
  const sizeRef = useRef({ w: 800, h: 600 });
  const [cursor, setCursor] = useState<"" | "grab" | "move">("");
  const [, force] = useState(0);

  // 최신 props 를 그리기 루프에서 쓰기 위한 보관함
  const dataRef = useRef({ model, selectedId, highlightIds, focus });
  dataRef.current = { model, selectedId, highlightIds, focus };

  // ---------------------------------------------------------------- 좌표변환
  const toScreen = (x: number, y: number): [number, number] => {
    const v = viewRef.current;
    return [x * v.scale + v.tx, v.ty - y * v.scale];
  };
  const toWorld = (px: number, py: number): [number, number] => {
    const v = viewRef.current;
    return [(px - v.tx) / v.scale, (v.ty - py) / v.scale];
  };

  // ---------------------------------------------------------------- 그리기
  const draw = useCallback(() => {
    const cv = canvasRef.current;
    if (!cv) return;
    const ctx = cv.getContext("2d");
    if (!ctx) return;
    const { w, h } = sizeRef.current;
    const dpr = window.devicePixelRatio || 1;
    if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
      cv.width = Math.round(w * dpr);
      cv.height = Math.round(h * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = "#0e1216";
    ctx.fillRect(0, 0, w, h);

    const d = dataRef.current;
    const mdl = d.model;
    if (!mdl?.boundary || mdl.boundary.outline.length < 3) return;
    const v = viewRef.current;
    const b = mdl.boundary;

    /** 현재 경로에 폴리곤 하나를 '추가'한다. beginPath 는 호출자가 한다
     *  — 경계+구멍을 한 경로에 담아 evenodd 로 칠해야 하기 때문. */
    const addPoly = (pts: Point[]) => {
      pts.forEach(([x, y], i) => {
        const [sx, sy] = toScreen(x, y);
        if (i === 0) ctx.moveTo(sx, sy);
        else ctx.lineTo(sx, sy);
      });
      ctx.closePath();
    };
    const tracePoly = (pts: Point[]) => {
      ctx.beginPath();
      addPoly(pts);
    };

    // --- 도면 종이 (경계 내부) --------------------------------------
    ctx.save();
    ctx.beginPath();
    addPoly(b.outline);
    for (const hole of arr(b.holes)) addPoly(hole);
    ctx.fillStyle = PAPER;
    ctx.fill("evenodd");
    ctx.clip("evenodd");

    // 1 m 격자
    const bb = bboxOf(b.outline);
    if (bb && v.scale * 1000 > 6) {
      ctx.lineWidth = 1;
      ctx.strokeStyle = "rgba(23,29,37,0.09)";
      ctx.beginPath();
      const step = v.scale * 1000 > 14 ? 1000 : 5000;
      for (let x = Math.ceil(bb.x0 / step) * step; x <= bb.x1; x += step) {
        const [sx] = toScreen(x, 0);
        ctx.moveTo(sx, 0);
        ctx.lineTo(sx, h);
      }
      for (let y = Math.ceil(bb.y0 / step) * step; y <= bb.y1; y += step) {
        const [, sy] = toScreen(0, y);
        ctx.moveTo(0, sy);
        ctx.lineTo(w, sy);
      }
      ctx.stroke();
    }
    ctx.restore();

    // --- 구역(zone) --------------------------------------------------
    for (const z of arr(mdl.zones)) {
      if (z.polygon.length < 3) continue;
      // 도면에서 읽은 실은 '사실'이고, 엔진이 만든 부속실은 '제안'이다.
      // 화면에서 같아 보이면 사용자는 둘을 구분할 수 없다.
      const proposed = z.id.startsWith("auto-");
      tracePoly(z.polygon);
      ctx.fillStyle = proposed ? "rgba(224,138,60,0.07)" : "rgba(47,129,119,0.10)";
      ctx.fill();
      ctx.setLineDash(proposed ? [3, 3] : [7, 3]);
      ctx.lineWidth = proposed ? 1 : 1.4;
      ctx.strokeStyle = proposed ? AMBER : TEAL;
      ctx.stroke();
      ctx.setLineDash([]);
      const zb = bboxOf(z.polygon);
      if (zb && z.label_ko) {
        const [lx, ly] = toScreen(zb.x0, zb.y1);
        ctx.font = "500 11px 'IBM Plex Sans KR', sans-serif";
        ctx.textAlign = "left";
        ctx.textBaseline = "top";
        ctx.fillStyle = proposed ? AMBER : TEAL;
        ctx.fillText(z.label_ko, lx + 5, ly + 4);
        ctx.font = "500 9px 'IBM Plex Mono', monospace";
        ctx.fillStyle = proposed ? "rgba(224,138,60,0.75)" : "rgba(47,129,119,0.75)";
        ctx.fillText(proposed ? "제안" : "도면", lx + 5, ly + 18);
      }
    }

    // --- 기둥(holes) --------------------------------------------------
    for (const hole of arr(b.holes)) {
      tracePoly(hole);
      ctx.fillStyle = "#ddd7c9";
      ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = INK;
      ctx.stroke();
      const hb = bboxOf(hole);
      if (hb) {
        ctx.save();
        tracePoly(hole);
        ctx.clip();
        ctx.strokeStyle = "rgba(23,29,37,0.35)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        const [x0s, y0s] = toScreen(hb.x0, hb.y1);
        const [x1s, y1s] = toScreen(hb.x1, hb.y0);
        for (let o = -(y1s - y0s); o < x1s - x0s; o += 7) {
          ctx.moveTo(x0s + o, y0s);
          ctx.lineTo(x0s + o + (y1s - y0s), y1s);
        }
        ctx.stroke();
        ctx.restore();
      }
    }

    // --- 벽 ----------------------------------------------------------
    ctx.lineJoin = "miter";
    ctx.lineWidth = Math.max(2, Math.min(7, 150 * v.scale));
    ctx.strokeStyle = INK;
    tracePoly(b.outline);
    ctx.stroke();

    // --- 개구부 --------------------------------------------------------
    for (const op of arr(mdl.openings)) {
      const [ax, ay] = toScreen(op.start[0], op.start[1]);
      const [bx, by] = toScreen(op.end[0], op.end[1]);
      ctx.lineWidth = Math.max(3, Math.min(9, 170 * v.scale));
      ctx.strokeStyle = PAPER;
      ctx.beginPath();
      ctx.moveTo(ax, ay);
      ctx.lineTo(bx, by);
      ctx.stroke();
      ctx.lineWidth = 1.2;
      ctx.strokeStyle = op.is_entrance ? AMBER : INK_SOFT;
      ctx.beginPath();
      ctx.moveTo(ax, ay);
      ctx.lineTo(bx, by);
      ctx.stroke();
      if (op.swing_mm > 0) {
        const r = op.swing_mm * v.scale;
        const ang = Math.atan2(by - ay, bx - ax);
        ctx.beginPath();
        ctx.arc(ax, ay, r, ang - Math.PI / 2, ang);
        ctx.setLineDash([4, 3]);
        ctx.strokeStyle = INK_SOFT;
        ctx.stroke();
        ctx.setLineDash([]);
      }
    }

    // --- 아이템 --------------------------------------------------------
    const preview = previewRef.current;
    const hi = new Set(d.highlightIds);
    for (const it of arr(mdl.items).filter(isDrawableItem)) {
      const origin = preview && preview.id === it.id ? preview.origin : it.origin;
      const [sx, sy] = toScreen(origin[0], origin[1] + it.d_mm);
      const pw = it.w_mm * v.scale;
      const ph = it.d_mm * v.scale;
      const selected = it.id === d.selectedId;
      const flagged = hi.has(it.id);

      ctx.fillStyle = itemFill(it.kind);
      ctx.fillRect(sx, sy, pw, ph);

      if (flagged) {
        ctx.fillStyle = "rgba(224,138,60,0.22)";
        ctx.fillRect(sx, sy, pw, ph);
      }

      if (it.locked) {
        ctx.save();
        ctx.beginPath();
        ctx.rect(sx, sy, pw, ph);
        ctx.clip();
        ctx.strokeStyle = "rgba(23,29,37,0.22)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        for (let o = -ph; o < pw; o += 6) {
          ctx.moveTo(sx + o, sy);
          ctx.lineTo(sx + o + ph, sy + ph);
        }
        ctx.stroke();
        ctx.restore();
      }

      ctx.lineWidth = selected ? 2.5 : flagged ? 2 : 1.2;
      ctx.strokeStyle = selected ? TEAL : flagged ? AMBER : INK;
      if (it.kind === "wheelchair_bay") ctx.setLineDash([5, 4]);
      ctx.strokeRect(sx, sy, pw, ph);
      ctx.setLineDash([]);

      // 방향 표시 (머리쪽 짧은 띠)
      if (it.kind === "station_chair" || it.kind === "station_bed") {
        const t = Math.max(2, Math.min(7, 90 * v.scale));
        ctx.fillStyle = "rgba(23,29,37,0.5)";
        if (it.rotation_deg % 180 === 0) ctx.fillRect(sx, sy, t, ph);
        else ctx.fillRect(sx, sy, pw, t);
      }

      const label = shortLabel(it);
      const isStation = it.kind === "station_chair" || it.kind === "station_bed";
      if (label && Math.min(pw, ph) > (isStation ? 16 : 20) && Math.max(pw, ph) > 26) {
        ctx.fillStyle = INK;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.font = isStation
          ? `500 ${Math.max(9, Math.min(15, ph * 0.42))}px 'IBM Plex Mono', monospace`
          : `400 ${Math.max(8, Math.min(11, ph * 0.3))}px 'IBM Plex Sans KR', sans-serif`;
        ctx.fillText(label, sx + pw / 2, sy + ph / 2);
      }

      if (selected) {
        ctx.fillStyle = TEAL;
        for (const [hx, hy] of [
          [sx, sy],
          [sx + pw, sy],
          [sx, sy + ph],
          [sx + pw, sy + ph],
        ]) {
          ctx.fillRect(hx - 2.5, hy - 2.5, 5, 5);
        }
      }
    }

    // --- 외곽 치수선 ----------------------------------------------------
    if (bb) {
      const [x0s, y0s] = toScreen(bb.x0, bb.y0);
      const [x1s, y1s] = toScreen(bb.x1, bb.y1);
      ctx.strokeStyle = "#5b6672";
      ctx.fillStyle = "#c3cad1";
      ctx.lineWidth = 1;
      ctx.font = "400 11px 'IBM Plex Mono', monospace";

      const dimY = y0s + 26;
      ctx.beginPath();
      ctx.moveTo(x0s, y0s + 6);
      ctx.lineTo(x0s, dimY + 5);
      ctx.moveTo(x1s, y0s + 6);
      ctx.lineTo(x1s, dimY + 5);
      ctx.moveTo(x0s, dimY);
      ctx.lineTo(x1s, dimY);
      ctx.moveTo(x0s + 5, dimY - 4);
      ctx.lineTo(x0s, dimY);
      ctx.lineTo(x0s + 5, dimY + 4);
      ctx.moveTo(x1s - 5, dimY - 4);
      ctx.lineTo(x1s, dimY);
      ctx.lineTo(x1s - 5, dimY + 4);
      ctx.stroke();
      ctx.textAlign = "center";
      ctx.textBaseline = "bottom";
      const wtxt = `${m(bb.w)} m`;
      const wtw = ctx.measureText(wtxt).width;
      ctx.fillStyle = "#0e1216";
      ctx.fillRect((x0s + x1s) / 2 - wtw / 2 - 4, dimY - 15, wtw + 8, 14);
      ctx.fillStyle = "#c3cad1";
      ctx.fillText(wtxt, (x0s + x1s) / 2, dimY - 2);

      const dimX = x0s - 26;
      ctx.beginPath();
      ctx.moveTo(x0s - 6, y0s);
      ctx.lineTo(dimX - 5, y0s);
      ctx.moveTo(x0s - 6, y1s);
      ctx.lineTo(dimX - 5, y1s);
      ctx.moveTo(dimX, y0s);
      ctx.lineTo(dimX, y1s);
      ctx.moveTo(dimX - 4, y0s - 5);
      ctx.lineTo(dimX, y0s);
      ctx.lineTo(dimX + 4, y0s - 5);
      ctx.moveTo(dimX - 4, y1s + 5);
      ctx.lineTo(dimX, y1s);
      ctx.lineTo(dimX + 4, y1s + 5);
      ctx.stroke();
      ctx.save();
      ctx.translate(dimX - 3, (y0s + y1s) / 2);
      ctx.rotate(-Math.PI / 2);
      const dtxt = `${m(bb.d)} m`;
      const dtw = ctx.measureText(dtxt).width;
      ctx.fillStyle = "#0e1216";
      ctx.fillRect(-dtw / 2 - 4, -13, dtw + 8, 14);
      ctx.fillStyle = "#c3cad1";
      ctx.textAlign = "center";
      ctx.textBaseline = "bottom";
      ctx.fillText(dtxt, 0, 0);
      ctx.restore();
    }

    // --- 위반 위치 마커 ---------------------------------------------------
    const loc = d.focus?.location;
    if (loc) {
      const [mx, my] = toScreen(loc[0], loc[1]);
      ctx.strokeStyle = AMBER;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.arc(mx, my, 13, 0, Math.PI * 2);
      ctx.moveTo(mx - 20, my);
      ctx.lineTo(mx - 6, my);
      ctx.moveTo(mx + 6, my);
      ctx.lineTo(mx + 20, my);
      ctx.moveTo(mx, my - 20);
      ctx.lineTo(mx, my - 6);
      ctx.moveTo(mx, my + 6);
      ctx.lineTo(mx, my + 20);
      ctx.stroke();
    }

    // --- 축척 막대 --------------------------------------------------------
    const targetPx = 110;
    const rawMm = targetPx / v.scale;
    const pow = Math.pow(10, Math.floor(Math.log10(rawMm)));
    const mult = [1, 2, 5, 10].find((k) => k * pow >= rawMm) ?? 10;
    const barMm = mult * pow;
    const barPx = barMm * v.scale;
    const bx0 = w - barPx - 18;
    const by0 = h - 20;
    ctx.strokeStyle = "#5b6672";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(bx0, by0 - 4);
    ctx.lineTo(bx0, by0);
    ctx.lineTo(bx0 + barPx, by0);
    ctx.lineTo(bx0 + barPx, by0 - 4);
    ctx.stroke();
    ctx.fillStyle = "#8d939a";
    ctx.font = "400 10px 'IBM Plex Mono', monospace";
    ctx.textAlign = "right";
    ctx.textBaseline = "bottom";
    ctx.fillText(`${m(barMm, barMm >= 1000 ? 0 : 2)} m`, bx0 + barPx, by0 - 6);
  }, []);

  // ---------------------------------------------------------------- 크기추적
  useLayoutEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => {
      const r = el.getBoundingClientRect();
      sizeRef.current = { w: Math.max(1, r.width), h: Math.max(1, r.height) };
      draw();
    });
    ro.observe(el);
    const r = el.getBoundingClientRect();
    sizeRef.current = { w: Math.max(1, r.width), h: Math.max(1, r.height) };
    return () => ro.disconnect();
  }, [draw]);

  // ---------------------------------------------------------------- 화면맞춤
  const fit = useCallback(() => {
    const mdl = dataRef.current.model;
    if (!mdl?.boundary) return;
    // 경계뿐 아니라 아이템까지 포함해서 맞춘다.
    // 벽 밖으로 끌려나간 아이템이 화면 밖에 숨으면 고칠 수가 없다.
    const pts: Point[] = [...arr(mdl.boundary.outline)];
    for (const it of arr(mdl.items).filter(isDrawableItem)) {
      pts.push([it.origin[0], it.origin[1]]);
      pts.push([it.origin[0] + it.w_mm, it.origin[1] + it.d_mm]);
    }
    const bb = bboxOf(pts);
    if (!bb || bb.w <= 0 || bb.d <= 0) return;
    const { w, h } = sizeRef.current;
    const scale = Math.min((w - PAD_PX * 2) / bb.w, (h - PAD_PX * 2) / bb.d);
    viewRef.current = {
      scale,
      tx: (w - bb.w * scale) / 2 - bb.x0 * scale,
      ty: (h + bb.d * scale) / 2 + bb.y0 * scale,
    };
    draw();
  }, [draw]);

  const fitKey = model?.boundary ? JSON.stringify(model.boundary.outline) : "";
  useEffect(() => {
    fit();
    // 경계가 바뀔 때만 화면을 다시 맞춘다 (아이템 이동 때는 유지)
  }, [fitKey, fit]);

  useEffect(() => {
    draw();
  }, [model, selectedId, highlightIds, draw]);

  // 위반 항목 클릭 → 그 위치로 화면 이동
  useEffect(() => {
    const loc = focus?.location;
    if (!loc) {
      draw();
      return;
    }
    const { w, h } = sizeRef.current;
    const v = viewRef.current;
    const scale = Math.max(v.scale, 0.012);
    viewRef.current = {
      scale,
      tx: w / 2 - loc[0] * scale,
      ty: h / 2 + loc[1] * scale,
    };
    draw();
  }, [focus?.nonce, focus?.location, draw]);

  // ---------------------------------------------------------------- 포인터
  const hitTest = (px: number, py: number): PlacedItem | null => {
    const mdl = dataRef.current.model;
    if (!mdl) return null;
    const [wx, wy] = toWorld(px, py);
    const items = arr(mdl.items).filter(isDrawableItem);
    for (let i = items.length - 1; i >= 0; i--) {
      const it = items[i];
      const [ox, oy] = it.origin;
      if (wx >= ox && wx <= ox + it.w_mm && wy >= oy && wy <= oy + it.d_mm) return it;
    }
    return null;
  };

  const onPointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const cv = canvasRef.current;
    if (!cv) return;
    const r = cv.getBoundingClientRect();
    const px = e.clientX - r.left;
    const py = e.clientY - r.top;
    cv.setPointerCapture(e.pointerId);
    const hit = e.button === 1 ? null : hitTest(px, py);
    if (hit && !hit.locked) {
      dragRef.current = {
        mode: "item",
        startX: px,
        startY: py,
        view: { ...viewRef.current },
        itemId: hit.id,
        itemOrigin: [...hit.origin] as Point,
        moved: false,
      };
      onSelect(hit.id);
      setCursor("move");
    } else {
      if (hit) onSelect(hit.id);
      dragRef.current = {
        mode: "pan",
        startX: px,
        startY: py,
        view: { ...viewRef.current },
        moved: false,
      };
      setCursor("grab");
    }
  };

  const onPointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const dg = dragRef.current;
    const cv = canvasRef.current;
    if (!dg || !cv) return;
    const r = cv.getBoundingClientRect();
    const px = e.clientX - r.left;
    const py = e.clientY - r.top;
    const dx = px - dg.startX;
    const dy = py - dg.startY;
    if (!dg.moved && Math.abs(dx) + Math.abs(dy) < 3) return;
    dg.moved = true;
    if (dg.mode === "pan") {
      viewRef.current = { ...dg.view, tx: dg.view.tx + dx, ty: dg.view.ty + dy };
    } else if (dg.itemId && dg.itemOrigin) {
      const s = dg.view.scale;
      const nx = Math.round((dg.itemOrigin[0] + dx / s) / SNAP_MM) * SNAP_MM;
      const ny = Math.round((dg.itemOrigin[1] - dy / s) / SNAP_MM) * SNAP_MM;
      previewRef.current = { id: dg.itemId, origin: [nx, ny] };
    }
    draw();
  };

  const endDrag = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const dg = dragRef.current;
    dragRef.current = null;
    setCursor("");
    canvasRef.current?.releasePointerCapture?.(e.pointerId);
    if (!dg) return;
    if (dg.mode === "item" && dg.moved && previewRef.current) {
      const { id, origin } = previewRef.current;
      previewRef.current = null;
      onMoveItem(id, origin); // ← 놓는 순간 부모가 /api/design/validate 를 호출한다
    } else if (dg.mode === "pan" && !dg.moved) {
      const cv = canvasRef.current;
      if (cv) {
        const r = cv.getBoundingClientRect();
        if (!hitTest(e.clientX - r.left, e.clientY - r.top)) onSelect(null);
      }
    }
    previewRef.current = null;
    draw();
  };

  // 휠 줌: passive 기본값 때문에 직접 등록한다
  useEffect(() => {
    const cv = canvasRef.current;
    if (!cv) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = cv.getBoundingClientRect();
      const px = e.clientX - r.left;
      const py = e.clientY - r.top;
      const v = viewRef.current;
      const f = Math.exp(-e.deltaY * 0.0015);
      const scale = Math.min(0.9, Math.max(0.0008, v.scale * f));
      viewRef.current = {
        scale,
        tx: px - ((px - v.tx) / v.scale) * scale,
        ty: py + ((v.ty - py) / v.scale) * scale,
      };
      draw();
      force((n) => n + 1);
    };
    cv.addEventListener("wheel", onWheel, { passive: false });
    return () => cv.removeEventListener("wheel", onWheel);
  }, [draw]);

  const selected = arr(model?.items).find((i) => i.id === selectedId) ?? null;

  return (
    <div className="canvas-wrap" ref={wrapRef}>
      <canvas
        ref={canvasRef}
        className={`canvas-el${cursor ? ` canvas-el--${cursor}` : ""}`}
        data-testid="plan-canvas"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
      />
      {!model?.boundary && (
        <div className="canvas-empty">
          <div className="canvas-empty__big">공간이 아직 없습니다</div>
          <div>왼쪽에서 치수를 입력하거나 도면을 올린 뒤 [자동배치]를 누르세요.</div>
        </div>
      )}
      {model?.boundary && (
        <>
          <div className="canvas-tools">
            <button className="btn btn--sm" onClick={fit} title="전체 보기">
              화면맞춤
            </button>
          </div>
          {/* 범례 — 무엇이 도면에서 온 사실이고 무엇이 프로그램의 제안인지 */}
          <div className="canvas-legend" data-testid="canvas-legend">
            <span className="lg">
              <i className="lg__swatch lg__swatch--read" />
              도면에서 읽음
            </span>
            <span className="lg">
              <i className="lg__swatch lg__swatch--proposed" />
              프로그램 제안
            </span>
            <span className="lg">
              <i className="lg__swatch lg__swatch--entrance" />
              주출입구
            </span>
            <span className="lg">
              <i className="lg__swatch lg__swatch--locked" />
              잠금
            </span>
            <span className="lg">
              <b className="lg__tag">D1</b>
              도면의 스테이션
            </span>
          </div>
          <div className="canvas-hint">
            <span>
              <b>휠</b> 줌
            </span>
            <span>
              <b>드래그</b> 팬 / 이동
            </span>
            <span>
              <b>R</b> 회전
            </span>
            <span>
              <b>L</b> 잠금
            </span>
            <span>
              <b>Del</b> 삭제
            </span>
          </div>
        </>
      )}
      {selected && (
        <div className="canvas-sel" data-testid="selection-info">
          <div>
            {ITEM_LABEL_KO[selected.kind] ?? selected.kind}
            {selected.locked ? " · 잠김" : ""}
          </div>
          <div className="canvas-sel__id">
            {selected.id} · {selected.w_mm}×{selected.d_mm} mm · {selected.rotation_deg}°
          </div>
          <div className="canvas-sel__id">
            좌하단 ({selected.origin[0].toLocaleString()}, {selected.origin[1].toLocaleString()})
          </div>
        </div>
      )}
    </div>
  );
}
