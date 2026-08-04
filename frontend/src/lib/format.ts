/** 내부 좌표는 mm 정수. 사용자에게는 m / ㎡ 로만 보여준다. */
import type { Point, SpaceModel } from "./types";

export function m(mm: number, digits = 2): string {
  return (mm / 1000).toFixed(digits);
}

export function m2(mm2: number, digits = 1): string {
  return (mm2 / 1_000_000).toFixed(digits);
}

export interface Bbox {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  w: number;
  d: number;
}

export function bboxOf(pts: Point[]): Bbox | null {
  if (!pts.length) return null;
  let x0 = Infinity;
  let y0 = Infinity;
  let x1 = -Infinity;
  let y1 = -Infinity;
  for (const [x, y] of pts) {
    if (x < x0) x0 = x;
    if (y < y0) y0 = y;
    if (x > x1) x1 = x;
    if (y > y1) y1 = y;
  }
  return { x0, y0, x1, y1, w: x1 - x0, d: y1 - y0 };
}

/** 신발끈 공식 (구멍 차감). backend Boundary.area_mm2 와 같은 계산. */
export function polygonArea(pts: Point[]): number {
  if (!Array.isArray(pts) || pts.length < 3) return 0;
  let a = 0;
  for (let i = 0; i < pts.length; i++) {
    const [x1, y1] = pts[i];
    const [x2, y2] = pts[(i + 1) % pts.length];
    a += x1 * y2 - x2 * y1;
  }
  return Math.abs(a) / 2;
}

export function usableAreaMm2(model: SpaceModel | null): number {
  if (!model?.boundary) return 0;
  const outer = polygonArea(model.boundary.outline);
  const holes = arr(model.boundary.holes).reduce((s, h) => s + polygonArea(h), 0);
  return Math.max(0, outer - holes);
}

/** 손으로 고친 프로젝트 JSON도 열리므로, 배열이 아닌 값은 빈 배열로 본다. */
export function arr<T>(v: T[] | undefined | null): T[] {
  return Array.isArray(v) ? v : [];
}

export function stationCount(model: SpaceModel | null): number {
  if (!model) return 0;
  return arr(model.items).filter((i) => i.kind === "station_chair" || i.kind === "station_bed")
    .length;
}

/** 배치엔진이 brief.notes 에 남긴 한국어 설명을 줄 단위로 나눈다. */
export function noteLines(notes: string): string[] {
  return notes
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean);
}
