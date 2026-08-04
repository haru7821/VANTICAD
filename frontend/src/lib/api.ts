/** FastAPI 백엔드 호출. SpaceModel 은 항상 JSON '문자열' 로 주고받는다. */
import type { RuleCatalog, Strategy, Violation } from "./types";

const BASE = "/api";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function readError(res: Response): Promise<string> {
  try {
    const t = await res.text();
    try {
      const j = JSON.parse(t);
      const d = j.detail ?? j.message ?? j.message_ko;
      if (typeof d === "string") return d;
      if (d) return JSON.stringify(d);
    } catch {
      /* 본문이 JSON 이 아니면 원문 사용 */
    }
    return t.slice(0, 300) || `서버 오류 (HTTP ${res.status})`;
  } catch {
    return `서버 오류 (HTTP ${res.status})`;
  }
}

async function jsonPost<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(BASE + path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new ApiError(res.status, await readError(res));
  return (await res.json()) as T;
}

// ---- ingest ------------------------------------------------------------

export interface IngestReady {
  state?: string;
  model: string;
  source_kind?: string;
  source_name?: string;
  scale_note?: string;
  area_mm2?: number;
  staged_id?: string;
}

export interface IngestNeedsUnit {
  state: "needs_input";
  staged_id: string;
  needs_input: string;
  message_ko: string;
  /** 백엔드 dxf_reader 는 [{code,label_ko}] 형태로 준다. */
  options?: ({ code: string; label_ko: string } | string)[];
  source_name?: string;
  insunits?: number;
}

export interface IngestCalibrationRequired {
  state: "calibration_required";
  staged_id: string;
  source_kind: string;
  source_name: string;
  image_url: string;
  dpi: number | null;
  width_px: number;
  height_px: number;
  message_ko: string;
}

export type IngestFileResult = IngestReady | IngestNeedsUnit | IngestCalibrationRequired;

export async function ingestManual(
  widthMm: number,
  depthMm: number,
  name: string,
): Promise<IngestReady> {
  const q = new URLSearchParams({
    width_mm: String(widthMm),
    depth_mm: String(depthMm),
    name,
  });
  const res = await fetch(`${BASE}/ingest/manual?${q.toString()}`, { method: "POST" });
  if (!res.ok) throw new ApiError(res.status, await readError(res));
  return (await res.json()) as IngestReady;
}

export async function ingestFile(file: File): Promise<IngestFileResult> {
  const fd = new FormData();
  fd.append("f", file);
  const res = await fetch(`${BASE}/ingest/file`, { method: "POST", body: fd });
  if (!res.ok) throw new ApiError(res.status, await readError(res));
  return (await res.json()) as IngestFileResult;
}

export function ingestUnit(stagedId: string, unit: string, name: string): Promise<IngestReady> {
  return jsonPost<IngestReady>("/ingest/unit", { staged_id: stagedId, unit, name });
}

export function ingestCalibrate(
  stagedId: string,
  points: [number, number][],
  refEdgeIndex: number,
  refLengthMm: number,
  name: string,
): Promise<IngestReady> {
  return jsonPost<IngestReady>("/ingest/calibrate", {
    staged_id: stagedId,
    points: points.map((p) => [p[0], p[1]]),
    ref_edge_index: refEdgeIndex,
    ref_length_mm: refLengthMm,
    name,
  });
}

// ---- design ------------------------------------------------------------

export interface AutoResult {
  model: string;
  violations: Violation[];
  strategy: Strategy | null;
  notes_ko: string;
}

export function designAuto(modelJson: string, useLlm = true): Promise<AutoResult> {
  return jsonPost<AutoResult>(`/design/auto?use_llm=${useLlm ? "true" : "false"}`, {
    model_json: modelJson,
  });
}

export function designValidate(
  modelJson: string,
): Promise<{ violations: Violation[]; count: number }> {
  return jsonPost("/design/validate", { model_json: modelJson });
}

export async function fetchRules(): Promise<RuleCatalog> {
  const res = await fetch(`${BASE}/design/rules`);
  if (!res.ok) throw new ApiError(res.status, await readError(res));
  return (await res.json()) as RuleCatalog;
}

// ---- export ------------------------------------------------------------

/** DXF/PDF 는 파일을 그대로 내려받는다. 501(미구현)도 여기서 ApiError 로 올라간다. */
export async function exportFile(kind: "dxf" | "pdf", modelJson: string): Promise<Blob> {
  const res = await fetch(`${BASE}/export/${kind}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model_json: modelJson }),
  });
  if (!res.ok) throw new ApiError(res.status, await readError(res));
  return await res.blob();
}

export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
