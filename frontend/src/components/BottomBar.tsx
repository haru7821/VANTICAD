/** 하단 내보내기 바. 아이콘 없이 텍스트 버튼만 쓴다. */
import type { ChangeEvent } from "react";

interface Props {
  enabled: boolean;
  busy: boolean;
  status: { text: string; kind: "" | "ok" | "err" };
  onExportDxf: () => void;
  onExportPdf: () => void;
  onSaveJson: () => void;
  onLoadJson: (file: File) => void;
}

export default function BottomBar({
  enabled,
  busy,
  status,
  onExportDxf,
  onExportPdf,
  onSaveJson,
  onLoadJson,
}: Props) {
  const pick = (e: ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    if (f) onLoadJson(f);
    e.target.value = "";
  };

  return (
    <footer className="foot">
      <button className="btn" onClick={onExportDxf} disabled={!enabled || busy}>
        DXF 저장
      </button>
      <button
        className="btn"
        onClick={onExportPdf}
        disabled={!enabled || busy}
        data-testid="btn-pdf"
      >
        PDF 저장
      </button>
      <button className="btn" onClick={onSaveJson} disabled={!enabled || busy}>
        프로젝트 저장(JSON)
      </button>
      <label className="btn" style={{ display: "inline-flex", alignItems: "center" }}>
        불러오기
        <input type="file" accept=".json" onChange={pick} style={{ display: "none" }} />
      </label>
      <span
        className={`status${status.kind ? ` status--${status.kind}` : ""}`}
        data-testid="status"
        title={status.text}
      >
        {busy && <span className="spinner" />}
        {status.text}
      </span>
    </footer>
  );
}
