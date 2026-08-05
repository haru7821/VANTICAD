/** 단일 화면 애플리케이션.
 *  상태관리 라이브러리 없이 useState 만 쓴다.
 *  SpaceModel 은 항상 JSON '문자열'(modelJson)로 들고 있고, 렌더링할 때만 파싱한다.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import BriefForm, { type BriefState } from "./components/BriefForm";
import BottomBar from "./components/BottomBar";
import CanvasView from "./components/CanvasView";
import ViolationsPanel from "./components/ViolationsPanel";
import { CalibrateModal, UnitModal } from "./components/Modals";
import * as api from "./lib/api";
import type {
  IngestCalibrationRequired,
  IngestNeedsUnit,
} from "./lib/api";
import type { PlacedItem, Point, RuleCatalog, SpaceModel, Strategy, Violation } from "./lib/types";
import { isDrawableItem } from "./lib/types";
import { arr, m2, stationCount, usableAreaMm2 } from "./lib/format";

type Status = { text: string; kind: "" | "ok" | "err" };

const INITIAL_BRIEF: BriefState = {
  name: "무제 프로젝트",
  mode: "manual",
  widthM: "20",
  depthM: "11",
  target: "24",
  stationType: "chair",
  isolation: "1",
  water: true,
};

export default function App() {
  const [brief, setBrief] = useState<BriefState>(INITIAL_BRIEF);
  const [modelJson, setModelJson] = useState<string | null>(null);
  const [violations, setViolations] = useState<Violation[]>([]);
  const [strategy, setStrategy] = useState<Strategy | null>(null);
  const [rules, setRules] = useState<RuleCatalog | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [highlightIds, setHighlightIds] = useState<string[]>([]);
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [focus, setFocus] = useState<{ location: Point | null; nonce: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<Status>({ text: "치수를 입력하고 [자동배치]를 누르세요.", kind: "" });
  const [unitAsk, setUnitAsk] = useState<IngestNeedsUnit | null>(null);
  const [calibAsk, setCalibAsk] = useState<IngestCalibrationRequired | null>(null);

  const validateSeq = useRef(0);

  const model = useMemo<SpaceModel | null>(() => {
    if (!modelJson) return null;
    try {
      return JSON.parse(modelJson) as SpaceModel;
    } catch {
      return null;
    }
  }, [modelJson]);

  useEffect(() => {
    api
      .fetchRules()
      .then(setRules)
      .catch(() => setStatus({ text: "규칙집을 불러오지 못했습니다.", kind: "err" }));
  }, []);

  // ---------------------------------------------------------------- 검증
  const revalidate = useCallback(async (json: string, opts?: { silent?: boolean }) => {
    const seq = ++validateSeq.current;
    try {
      const r = await api.designValidate(json);
      if (seq !== validateSeq.current) return; // 뒤늦게 온 응답은 버린다
      setViolations(r.violations);
      // 검토 결과를 모델에도 써 둔다 → [프로젝트 저장(JSON)] 이 최신 결과를 담는다.
      setModelJson((prev) => {
        if (!prev) return prev;
        try {
          const obj = JSON.parse(prev) as SpaceModel;
          obj.violations = r.violations;
          return JSON.stringify(obj);
        } catch {
          return prev;
        }
      });
      if (opts?.silent) return; // 업로드 직후 안내문을 덮어쓰지 않는다
      const warn = r.violations.filter((v) => v.severity === "warn").length;
      setStatus({
        text: `검토 갱신됨 — 경고 ${warn}건 / 참고 ${r.violations.length - warn}건`,
        kind: warn > 0 ? "" : "ok",
      });
    } catch (e) {
      setStatus({ text: `검증 실패: ${(e as Error).message}`, kind: "err" });
    }
  }, []);

  /** 새 모델을 통째로 갈아끼운다(업로드·불러오기). 검증은 조용히 돌린다. */
  const applyModel = useCallback(
    (json: string) => {
      setModelJson(json);
      void revalidate(json, { silent: true });
    },
    [revalidate],
  );

  /** 아이템 목록을 바꾸고 즉시 재검증한다 (드래그 이동을 놓는 순간 포함). */
  const mutateItems = useCallback(
    (fn: (items: PlacedItem[]) => PlacedItem[], opts?: { validate?: boolean }) => {
      setModelJson((prev) => {
        if (!prev) return prev;
        const obj = JSON.parse(prev) as SpaceModel;
        obj.items = fn(arr(obj.items));
        const next = JSON.stringify(obj);
        if (opts?.validate !== false) void revalidate(next);
        return next;
      });
    },
    [revalidate],
  );

  // ---------------------------------------------------------------- 브리프
  const patchBrief = (p: Partial<BriefState>) => setBrief((b) => ({ ...b, ...p }));

  const withBrief = useCallback(
    (json: string): string => {
      const obj = JSON.parse(json) as SpaceModel;
      obj.brief = {
        ...obj.brief,
        name: brief.name || "무제 프로젝트",
        target_station_count: Math.max(0, Math.round(Number(brief.target) || 0)),
        station_type: brief.stationType,
        isolation_room_count: Math.max(0, Math.round(Number(brief.isolation) || 0)),
        include_water_treatment: brief.water,
      };
      return JSON.stringify(obj);
    },
    [brief],
  );

  // ---------------------------------------------------------------- 업로드
  /** 주출입구를 사람이 고친다. 도면에서 읽은 값은 추정이고, 부속실 배치가 여기에 달려 있다. */
  const setEntrance = (openingId: string) => {
    if (!model) return;
    const next = {
      ...model,
      openings: model.openings.map((o) => ({ ...o, is_entrance: o.id === openingId })),
    };
    applyModel(JSON.stringify(next));
    setStatus({
      text: "주출입구를 바꿨습니다. [자동배치]를 다시 누르면 부속실이 이 방향에 맞춰 재배치됩니다.",
      kind: "ok",
    });
  };

  const handleFile = async (file: File) => {
    setBusy(true);
    setStatus({ text: `${file.name} 읽는 중…`, kind: "" });
    try {
      const r = await api.ingestFile(file);
      if ("state" in r && r.state === "needs_input") {
        setUnitAsk(r as IngestNeedsUnit);
        setStatus({ text: "도면 단위를 지정해 주세요.", kind: "" });
      } else if ("state" in r && r.state === "calibration_required") {
        setCalibAsk(r as IngestCalibrationRequired);
        setStatus({ text: "축척 보정이 필요합니다.", kind: "" });
      } else {
        const ready = r as api.IngestReady;
        applyModel(ready.model);
        setStatus({ text: `${file.name} 불러왔습니다. [자동배치]를 누르세요.`, kind: "ok" });
      }
    } catch (e) {
      setStatus({ text: `불러오기 실패: ${(e as Error).message}`, kind: "err" });
    } finally {
      setBusy(false);
    }
  };

  const submitUnit = async (unit: string) => {
    if (!unitAsk) return;
    setBusy(true);
    try {
      const r = await api.ingestUnit(unitAsk.staged_id, unit, brief.name);
      applyModel(r.model);
      setUnitAsk(null);
      setStatus({ text: "도면을 불러왔습니다. [자동배치]를 누르세요.", kind: "ok" });
    } catch (e) {
      setStatus({ text: `단위 적용 실패: ${(e as Error).message}`, kind: "err" });
    } finally {
      setBusy(false);
    }
  };

  const submitCalib = async (pts: [number, number][], edge: number, lenMm: number) => {
    if (!calibAsk) return;
    setBusy(true);
    try {
      const r = await api.ingestCalibrate(calibAsk.staged_id, pts, edge, lenMm, brief.name);
      applyModel(r.model);
      setCalibAsk(null);
      setStatus({ text: "축척 보정 완료. [자동배치]를 누르세요.", kind: "ok" });
    } catch (e) {
      setStatus({ text: `보정 실패: ${(e as Error).message}`, kind: "err" });
    } finally {
      setBusy(false);
    }
  };

  // ---------------------------------------------------------------- 자동배치
  const handleAuto = async () => {
    setBusy(true);
    setStatus({ text: "자동배치를 계산하는 중…", kind: "" });
    try {
      let base = modelJson;
      if (brief.mode === "manual") {
        const w = Math.round((Number(brief.widthM) || 0) * 1000);
        const d = Math.round((Number(brief.depthM) || 0) * 1000);
        if (w <= 0 || d <= 0) {
          setStatus({ text: "폭과 깊이를 m 단위로 입력해 주세요.", kind: "err" });
          setBusy(false);
          return;
        }
        const r = await api.ingestManual(w, d, brief.name || "무제 프로젝트");
        // 치수를 다시 넣어도 경계만 갈아끼운다.
        // 잠근 아이템(locked)까지 지워버리면 사용자가 손으로 고정한 배치가 소리 없이 날아간다.
        // 새 치수 때문에 경계를 벗어난 아이템은 백엔드가 GEOM_INSIDE_BOUNDARY 로 잡아준다.
        if (modelJson) {
          const fresh = JSON.parse(r.model) as SpaceModel;
          const cur = JSON.parse(modelJson) as SpaceModel;
          fresh.items = arr(cur.items);
          fresh.zones = arr(cur.zones);
          fresh.openings = arr(cur.openings);
          fresh.brief = { ...fresh.brief, notes: cur.brief?.notes ?? "" };
          base = JSON.stringify(fresh);
        } else {
          base = r.model;
        }
      }
      if (!base) {
        setStatus({ text: "먼저 도면 파일을 올리거나 직접치수를 입력해 주세요.", kind: "err" });
        setBusy(false);
        return;
      }
      const res = await api.designAuto(withBrief(base));
      setModelJson(res.model);
      setViolations(res.violations);
      setStrategy(res.strategy);
      setSelectedId(null);
      setHighlightIds([]);
      setActiveKey(null);
      const warn = res.violations.filter((v) => v.severity === "warn").length;
      const next = JSON.parse(res.model) as SpaceModel;
      const placed = stationCount(next);
      const locked = arr(next.items).filter((i) => i.locked).length;
      setStatus({
        text:
          `자동배치 완료 — ${placed}대 배치 · 경고 ${warn}건 / 참고 ${res.violations.length - warn}건` +
          (locked > 0 ? ` · 잠금 ${locked}개 유지` : ""),
        kind: "ok",
      });
    } catch (e) {
      setStatus({ text: `자동배치 실패: ${(e as Error).message}`, kind: "err" });
    } finally {
      setBusy(false);
    }
  };

  // ---------------------------------------------------------------- 캔버스 편집
  const handleMoveItem = useCallback(
    (id: string, origin: Point) => {
      mutateItems((items) =>
        items.map((i) => (i.id === id ? { ...i, origin: [Math.round(origin[0]), Math.round(origin[1])] as Point } : i)),
      );
      setStatus({ text: "이동 반영 — 검증 중…", kind: "" });
    },
    [mutateItems],
  );

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      const tag = t?.tagName;
      if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA" || t?.isContentEditable) return;
      if (e.key === "Escape") {
        setSelectedId(null);
        return;
      }
      if (!selectedId) return;

      if (e.code === "KeyR") {
        e.preventDefault();
        mutateItems((items) =>
          items.map((i) => {
            if (i.id !== selectedId || i.locked) return i;
            const cx = i.origin[0] + i.w_mm / 2;
            const cy = i.origin[1] + i.d_mm / 2;
            return {
              ...i,
              origin: [Math.round(cx - i.d_mm / 2), Math.round(cy - i.w_mm / 2)] as Point,
              w_mm: i.d_mm,
              d_mm: i.w_mm,
              rotation_deg: (i.rotation_deg + 90) % 360,
            };
          }),
        );
        setStatus({ text: "90° 회전 — 검증 중…", kind: "" });
      } else if (e.code === "KeyL") {
        e.preventDefault();
        mutateItems(
          (items) => items.map((i) => (i.id === selectedId ? { ...i, locked: !i.locked } : i)),
          { validate: false },
        );
        setStatus({ text: "잠금 상태를 변경했습니다.", kind: "" });
      } else if (e.key === "Delete" || e.key === "Backspace") {
        e.preventDefault();
        mutateItems((items) => items.filter((i) => i.id !== selectedId));
        setSelectedId(null);
        setStatus({ text: "삭제 — 검증 중…", kind: "" });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedId, mutateItems]);

  // ---------------------------------------------------------------- 위반 클릭
  const focusViolation = (v: Violation, key: string) => {
    setActiveKey(key);
    setHighlightIds(v.item_ids ?? []);
    if (v.location) {
      setFocus({ location: v.location, nonce: Date.now() });
    } else if (v.item_ids?.length && model) {
      const it = arr(model.items).find((i) => i.id === v.item_ids[0]);
      if (it) {
        setFocus({
          location: [it.origin[0] + Math.round(it.w_mm / 2), it.origin[1] + Math.round(it.d_mm / 2)],
          nonce: Date.now(),
        });
      }
    }
    if (v.item_ids?.length) setSelectedId(v.item_ids[0]);
  };

  // ---------------------------------------------------------------- 내보내기
  const safeName = (brief.name || "프로젝트").replace(/[\\/:*?"<>|]/g, "_");

  const doExport = async (kind: "dxf" | "pdf") => {
    if (!modelJson) return;
    setBusy(true);
    setStatus({ text: `${kind.toUpperCase()} 생성 중…`, kind: "" });
    try {
      const blob = await api.exportFile(kind, modelJson);
      api.downloadBlob(blob, `${safeName}_배치도.${kind}`);
      setStatus({ text: `${kind.toUpperCase()} 파일을 내려받았습니다.`, kind: "ok" });
    } catch (e) {
      const err = e as api.ApiError;
      const detail = err.message || "알 수 없는 오류";
      setStatus({
        text:
          err.status === 501
            ? `${kind.toUpperCase()} 저장은 아직 준비 중입니다. (${detail})`
            : `${kind.toUpperCase()} 저장 실패: ${detail}`,
        kind: "err",
      });
    } finally {
      setBusy(false);
    }
  };

  const saveJson = () => {
    if (!modelJson) return;
    api.downloadBlob(new Blob([modelJson], { type: "application/json" }), `${safeName}.json`);
    setStatus({ text: "프로젝트 JSON 을 저장했습니다.", kind: "ok" });
  };

  const loadJson = async (file: File) => {
    setBusy(true);
    try {
      const text = await file.text();
      // [불러오기]는 아무 파일이나 받는다. 어떤 실패든 한국어로 안내하고 화면은 살려둔다.
      let obj: SpaceModel;
      try {
        obj = JSON.parse(text) as SpaceModel;
      } catch {
        throw new Error(
          "JSON 형식이 아닙니다. [프로젝트 저장(JSON)]으로 만든 파일인지 확인해 주세요.",
        );
      }
      if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
        throw new Error("프로젝트 파일 형식이 아닙니다.");
      }
      if (!obj.boundary || !Array.isArray(obj.boundary.outline) || obj.boundary.outline.length < 3) {
        throw new Error("경계 정보가 없는 파일입니다. 이 프로그램에서 저장한 JSON인지 확인해 주세요.");
      }
      if (obj.items !== undefined && !Array.isArray(obj.items)) {
        throw new Error("배치 항목(items) 형식이 어긋난 파일입니다.");
      }
      const badIndex = arr(obj.items).findIndex((i) => !isDrawableItem(i));
      if (badIndex >= 0) {
        throw new Error(
          `배치 항목 ${badIndex + 1}번의 형식이 어긋났습니다(id·종류·좌표·크기 필요). ` +
            "이 프로그램에서 저장한 JSON인지 확인해 주세요.",
        );
      }
      setBrief((b) => ({
        ...b,
        name: obj.brief?.name ?? b.name,
        target: String(obj.brief?.target_station_count ?? b.target),
        stationType: obj.brief?.station_type === "bed" ? "bed" : "chair",
        isolation: String(obj.brief?.isolation_room_count ?? b.isolation),
        water: obj.brief?.include_water_treatment ?? b.water,
      }));
      setStrategy(null);
      setSelectedId(null);
      setHighlightIds([]);
      setActiveKey(null);
      // 저장된 검토 결과를 먼저 그대로 보여주고(왕복 보존됨), 서버 재검증으로 확인한다.
      setViolations(Array.isArray(obj.violations) ? obj.violations : []);
      applyModel(JSON.stringify(obj));
      const saved = Array.isArray(obj.violations) ? obj.violations.length : 0;
      setStatus({
        text: `${file.name} 을(를) 불러왔습니다. (저장된 검토 결과 ${saved}건)`,
        kind: "ok",
      });
    } catch (e) {
      setStatus({ text: `불러오기 실패: ${(e as Error).message}`, kind: "err" });
    } finally {
      setBusy(false);
    }
  };

  // ---------------------------------------------------------------- 렌더
  const warnCount = violations.filter((v) => v.severity === "warn").length;

  return (
    <div className="app">
      <header className="head">
        <div className="head__mark">
          <span className="head__title">인공신장실 배치설계</span>
          <span className="head__sub">
            dialysis layout · 규칙집 v{rules?.version ?? "—"}
          </span>
        </div>
        <div className="head__stats">
          <div className="stat">
            <span className="stat__k">순면적</span>
            <span className="stat__v">{m2(usableAreaMm2(model))} ㎡</span>
          </div>
          <div className="stat">
            <span className="stat__k">스테이션</span>
            <span className="stat__v stat__v--teal" data-testid="stat-stations">
              {stationCount(model)} 대
            </span>
          </div>
          <div className="stat">
            <span className="stat__k">경고</span>
            <span className="stat__v stat__v--amber" data-testid="stat-warn">
              {warnCount}
            </span>
          </div>
          <div className="stat">
            <span className="stat__k">참고</span>
            <span className="stat__v">{violations.length - warnCount}</span>
          </div>
        </div>
      </header>

      <BriefForm
        brief={brief}
        onChange={patchBrief}
        onPickFile={handleFile}
        onSetEntrance={setEntrance}
        onAuto={handleAuto}
        busy={busy}
        model={model}
        strategy={strategy}
      />

      <CanvasView
        model={model}
        selectedId={selectedId}
        highlightIds={highlightIds}
        focus={focus}
        onSelect={(id) => {
          setSelectedId(id);
          if (!id) setHighlightIds([]);
        }}
        onMoveItem={handleMoveItem}
      />

      <ViolationsPanel
        violations={violations}
        rules={rules}
        activeKey={activeKey}
        onFocus={focusViolation}
        hasModel={!!model?.boundary}
      />

      <BottomBar
        enabled={!!modelJson}
        busy={busy}
        status={status}
        onExportDxf={() => doExport("dxf")}
        onExportPdf={() => doExport("pdf")}
        onSaveJson={saveJson}
        onLoadJson={loadJson}
      />

      {unitAsk && (
        <UnitModal
          info={unitAsk}
          busy={busy}
          onCancel={() => setUnitAsk(null)}
          onSubmit={submitUnit}
        />
      )}
      {calibAsk && (
        <CalibrateModal
          info={calibAsk}
          busy={busy}
          onCancel={() => setCalibAsk(null)}
          onSubmit={submitCalib}
        />
      )}
    </div>
  );
}
