/** backend/app/model/space.py 의 SpaceModel 을 그대로 옮긴 타입.
 *  좌표 단위는 전부 정수 mm. 화면 표시할 때만 m/㎡로 바꾼다. */

export type Point = [number, number];

export type ItemKind =
  | "station_chair"
  | "station_bed"
  | "dialysis_machine"
  | "handwash_sink"
  | "nurse_counter"
  | "wheelchair_bay";

export type Grade = "recommended" | "reference";
export type Severity = "warn" | "info";

export interface Opening {
  id: string;
  kind: "door" | "window" | "pass";
  start: Point;
  end: Point;
  swing_mm: number;
  is_entrance: boolean;
}

export interface Boundary {
  outline: Point[];
  holes: Point[][];
}

export interface Zone {
  id: string;
  kind: string;
  polygon: Point[];
  label_ko: string;
}

export interface PlacedItem {
  id: string;
  kind: ItemKind;
  origin: Point;
  w_mm: number;
  d_mm: number;
  rotation_deg: number;
  zone_id: string | null;
  locked: boolean;
  meta: Record<string, unknown>;
}

export interface Violation {
  rule_id: string;
  grade: Grade;
  severity: Severity;
  message_ko: string;
  actual: string;
  required: string;
  source_id: string;
  item_ids: string[];
  location: Point | null;
}

export interface ProjectBrief {
  name: string;
  target_station_count: number;
  station_type: "chair" | "bed" | "mixed";
  isolation_room_count: number;
  hbsag_positive_patients: number;
  include_water_treatment: boolean;
  include_reprocessing: boolean;
  rule_profile: string;
  notes: string;
}

export interface SpaceModel {
  schema_version: string;
  brief: ProjectBrief;
  boundary: Boundary | null;
  zones: Zone[];
  openings: Opening[];
  items: PlacedItem[];
  violations: Violation[];
  source_kind: "dxf" | "pdf" | "image" | "manual" | "none";
  source_name: string;
  scale_note: string;
}

/** GET /api/design/rules */
export interface RuleInfo {
  id: string;
  name_ko: string;
  category: string;
  grade: Grade;
  value_display: string;
  source_id: string;
  confidence: string;
  note: string;
  implemented: boolean;
}

export interface SourceInfo {
  title: string;
  urls?: string[];
  status?: string;
  caveat?: string;
}

export interface RuleCatalog {
  version: string;
  disclaimer: string;
  grades: Record<string, string>;
  confidence_levels: Record<string, string>;
  rules: RuleInfo[];
  sources: Record<string, SourceInfo>;
  known_gaps: unknown[];
}

export interface Strategy {
  arrangement: string;
  main_aisle_w_mm: number;
  machine_position: string;
  rationale_ko: string;
  source: string;
}

export const ITEM_LABEL_KO: Record<ItemKind, string> = {
  station_chair: "투석 체어",
  station_bed: "투석 베드",
  dialysis_machine: "인공신장기",
  handwash_sink: "손위생 세면대",
  nurse_counter: "간호 스테이션",
  wheelchair_bay: "휠체어 대기",
};

export const GRADE_LABEL_KO: Record<Grade, string> = {
  recommended: "국내 권고",
  reference: "해외 참고",
};

/** 손으로 고친 프로젝트 JSON도 [불러오기]로 들어온다.
 *  그릴 수 없는 아이템을 캔버스에 넘기면 화면이 통째로 죽으므로 미리 거른다. */
export function isDrawableItem(x: unknown): x is PlacedItem {
  const i = x as PlacedItem | null;
  return (
    !!i &&
    typeof i === "object" &&
    typeof i.id === "string" &&
    typeof i.kind === "string" &&
    Array.isArray(i.origin) &&
    i.origin.length >= 2 &&
    Number.isFinite(i.origin[0]) &&
    Number.isFinite(i.origin[1]) &&
    Number.isFinite(i.w_mm) &&
    Number.isFinite(i.d_mm)
  );
}

/** 외부 문헌이 아니라 '벽을 뚫으면 안 된다' 같은 자명한 기하 제약의 표식. */
export const SELF_EVIDENT = "SELF_EVIDENT";

/** 위반 1건에 붙일 배지.
 *  기하 불변식(GEOM_*)은 grade 가 reference 라도 "해외 참고"로 보이면 안 된다.
 *  벽 밖으로 끌린 체어는 참고사항이 아니라 즉시 고쳐야 할 오류다. */
export function violationBadge(v: Violation): { label: string; cls: string } {
  if (v.source_id === SELF_EVIDENT) return { label: "기하 오류", cls: "badge--geom" };
  return { label: GRADE_LABEL_KO[v.grade] ?? v.grade, cls: `badge--${v.grade}` };
}

export function isGeometryError(v: Violation): boolean {
  return v.source_id === SELF_EVIDENT;
}

export const DISCLAIMER_KO =
  "설계 검토용 참고자료입니다. 국내 인공신장실 전용 법정 시설기준은 없습니다.";
