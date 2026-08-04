/** 좌측 프로젝트 브리프 폼. 사용자가 채워야 하는 것은 이 화면이 전부다. */
import type { ChangeEvent } from "react";
import type { SpaceModel, Strategy } from "../lib/types";
import { m2, noteLines, stationCount, usableAreaMm2 } from "../lib/format";

export type InputMode = "manual" | "dxf" | "image";

export interface BriefState {
  name: string;
  mode: InputMode;
  widthM: string;
  depthM: string;
  target: string;
  stationType: "chair" | "bed";
  isolation: string;
  water: boolean;
}

interface Props {
  brief: BriefState;
  onChange: (patch: Partial<BriefState>) => void;
  onPickFile: (file: File) => void;
  onAuto: () => void;
  busy: boolean;
  model: SpaceModel | null;
  strategy: Strategy | null;
}

const MODE_LABEL: Record<InputMode, string> = {
  manual: "직접치수",
  dxf: "DXF업로드",
  image: "이미지·PDF",
};

const SOURCE_LABEL: Record<string, string> = {
  manual: "직접입력",
  dxf: "DXF",
  pdf: "PDF",
  image: "이미지",
  none: "없음",
};

export default function BriefForm({
  brief,
  onChange,
  onPickFile,
  onAuto,
  busy,
  model,
  strategy,
}: Props) {
  const pick = (e: ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    if (f) onPickFile(f);
    e.target.value = "";
  };

  const notes = model ? noteLines(model.brief.notes) : [];

  return (
    <aside className="side">
      <section className="sec">
        <h2 className="sec__title">프로젝트</h2>
        <div className="field">
          <label className="field__label" htmlFor="f-name">
            이름
          </label>
          <input
            id="f-name"
            type="text"
            value={brief.name}
            onChange={(e) => onChange({ name: e.target.value })}
          />
        </div>
      </section>

      <section className="sec">
        <h2 className="sec__title">공간 입력</h2>
        <div className="seg" role="group" aria-label="공간 입력방식">
          {(Object.keys(MODE_LABEL) as InputMode[]).map((k) => (
            <button
              key={k}
              type="button"
              aria-pressed={brief.mode === k}
              onClick={() => onChange({ mode: k })}
            >
              {MODE_LABEL[k]}
            </button>
          ))}
        </div>

        {brief.mode === "manual" && (
          <div className="field" style={{ marginTop: 10 }}>
            <label className="field__label">외곽 치수 (직사각형)</label>
            <div className="field__row">
              <div className="suffix">
                <input
                  type="number"
                  step="0.1"
                  min="1"
                  aria-label="폭"
                  data-testid="width-m"
                  value={brief.widthM}
                  onChange={(e) => onChange({ widthM: e.target.value })}
                />
                <span className="suffix__u">m 폭</span>
              </div>
              <div className="suffix">
                <input
                  type="number"
                  step="0.1"
                  min="1"
                  aria-label="깊이"
                  data-testid="depth-m"
                  value={brief.depthM}
                  onChange={(e) => onChange({ depthM: e.target.value })}
                />
                <span className="suffix__u">m 깊이</span>
              </div>
            </div>
          </div>
        )}

        {brief.mode === "dxf" && (
          <div className="field" style={{ marginTop: 10 }}>
            <label className="field__label" htmlFor="f-dxf">
              DXF 파일 (DWG는 DXF로 저장 후 업로드)
            </label>
            <input id="f-dxf" type="file" accept=".dxf" onChange={pick} disabled={busy} />
          </div>
        )}

        {brief.mode === "image" && (
          <div className="field" style={{ marginTop: 10 }}>
            <label className="field__label" htmlFor="f-img">
              이미지/PDF (업로드 후 4점 축척 보정)
            </label>
            <input
              id="f-img"
              type="file"
              accept=".png,.jpg,.jpeg,.pdf"
              onChange={pick}
              disabled={busy}
            />
          </div>
        )}
      </section>

      <section className="sec">
        <h2 className="sec__title">요구조건</h2>
        <div className="field">
          <label className="field__label" htmlFor="f-target">
            목표 스테이션 수
          </label>
          <div className="suffix">
            <input
              id="f-target"
              type="number"
              min="0"
              max="200"
              data-testid="target-count"
              value={brief.target}
              onChange={(e) => onChange({ target: e.target.value })}
            />
            <span className="suffix__u">대</span>
          </div>
        </div>

        <div className="field">
          <label className="field__label">스테이션 형식</label>
          <div className="seg" role="group" aria-label="스테이션 형식">
            <button
              type="button"
              aria-pressed={brief.stationType === "chair"}
              onClick={() => onChange({ stationType: "chair" })}
            >
              체어
            </button>
            <button
              type="button"
              aria-pressed={brief.stationType === "bed"}
              onClick={() => onChange({ stationType: "bed" })}
            >
              베드
            </button>
          </div>
        </div>

        <div className="field">
          <label className="field__label" htmlFor="f-iso">
            격리실 수
          </label>
          <div className="suffix">
            <input
              id="f-iso"
              type="number"
              min="0"
              max="20"
              value={brief.isolation}
              onChange={(e) => onChange({ isolation: e.target.value })}
            />
            <span className="suffix__u">실</span>
          </div>
        </div>

        <div className="field">
          <label className="check">
            <input
              type="checkbox"
              checked={brief.water}
              onChange={(e) => onChange({ water: e.target.checked })}
            />
            수처리실(RO실) 포함
          </label>
        </div>
      </section>

      <section className="sec">
        <button
          className="btn btn--primary"
          onClick={onAuto}
          disabled={busy}
          data-testid="btn-auto"
        >
          {busy ? "배치 중…" : "자동배치"}
        </button>
      </section>

      {model && (
        <section className="sec">
          <h2 className="sec__title">현재 공간</h2>
          <dl className="kv">
            <dt>입력출처</dt>
            <dd>{SOURCE_LABEL[model.source_kind] ?? model.source_kind}</dd>
            <dt>원본</dt>
            <dd>{model.source_name || "—"}</dd>
            <dt>순면적</dt>
            <dd>{m2(usableAreaMm2(model))} ㎡</dd>
            <dt>배치 대수</dt>
            <dd>{stationCount(model)} 대</dd>
          </dl>
          {model.scale_note && (
            <p style={{ marginTop: 8, fontSize: 11, color: "var(--text-faint)", lineHeight: 1.5 }}>
              {model.scale_note}
            </p>
          )}
        </section>
      )}

      {strategy?.rationale_ko && (
        <section className="sec">
          <h2 className="sec__title">배치 전략</h2>
          <p className="rationale">
            {strategy.rationale_ko}
            <br />
            <span style={{ fontFamily: "var(--font-mono)", fontSize: 10.5, color: "var(--text-faint)" }}>
              {strategy.arrangement} · 주통로 {strategy.main_aisle_w_mm.toLocaleString()} mm ·{" "}
              {strategy.machine_position}
            </span>
          </p>
        </section>
      )}

      {notes.length > 0 && (
        <section className="sec">
          <h2 className="sec__title">배치 메모</h2>
          <ul className="notes" data-testid="brief-notes">
            {notes.map((n, i) => (
              <li key={i}>{n}</li>
            ))}
          </ul>
        </section>
      )}
    </aside>
  );
}
