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
  /** 출처의 국적. grade(규범적 강도)와는 별개다. */
  origin?: "kr" | "intl" | "none";
}

export interface RuleCatalog {
  version: string;
  disclaimer: string;
  grades: Record<string, string>;
  confidence_levels: Record<string, string>;
  rules: RuleInfo[];
  sources: Record<string, SourceInfo>;
  known_gaps: unknown[];
  /** 규칙집 v1.4.0+ . 아직 API 가 안 내려주면 ORIGIN_LABEL_KO 로 폴백한다. */
  origin_labels?: Record<string, string>;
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

/** 출처 국적 라벨. 규칙집 v1.4.0 의 origin_labels 과 같은 값(폴백용). */
export const ORIGIN_LABEL_KO: Record<string, string> = {
  kr: "국내 참고",
  intl: "해외 참고",
  none: "기하 불변식(출처 아님)",
};

/** 위반 1건에 붙일 배지.
 *  - 기하 불변식(GEOM_*)은 grade 가 reference 라도 "해외 참고"로 보이면 안 된다.
 *    벽 밖으로 끌린 체어는 참고사항이 아니라 즉시 고쳐야 할 오류다.
 *  - grade 는 규범적 강도, origin 은 출처의 국적이다. 국내 시행규칙·학회지 근거인데
 *    "해외 참고"로 표시되면 안 되므로 reference 는 출처 국적으로 라벨을 정한다. */
export function violationBadge(
  v: Violation,
  rules?: RuleCatalog | null,
): { label: string; cls: string } {
  if (v.source_id === SELF_EVIDENT) return { label: "기하 오류", cls: "badge--geom" };
  if (v.grade === "recommended") {
    return { label: GRADE_LABEL_KO.recommended, cls: "badge--recommended" };
  }
  const origin = rules?.sources?.[v.source_id]?.origin ?? "intl";
  const label = rules?.origin_labels?.[origin] ?? ORIGIN_LABEL_KO[origin] ?? GRADE_LABEL_KO.reference;
  return { label, cls: origin === "kr" ? "badge--kr" : "badge--reference" };
}

export function isGeometryError(v: Violation): boolean {
  return v.source_id === SELF_EVIDENT;
}

export const DISCLAIMER_KO =
  "설계 검토용 참고자료입니다. 국내 인공신장실 전용 법정 시설기준은 없습니다.";
