/** 업로드 후처리 대화상자 두 개.
 *  - UnitModal:      단위가 없는 DXF 에 단위를 지정한다 (추측하지 않는다).
 *  - CalibrateModal: 이미지/PDF 위에서 4점을 찍고 한 변의 실제 길이를 입력한다
 *                    (자동 축척 추정은 하지 않는다 — CLAUDE.md).
 */
import { useRef, useState } from "react";
import type { IngestCalibrationRequired, IngestNeedsUnit } from "../lib/api";

const UNITS: { code: string; label_ko: string }[] = [
  { code: "mm", label_ko: "밀리미터(mm)" },
  { code: "cm", label_ko: "센티미터(cm)" },
  { code: "m", label_ko: "미터(m)" },
  { code: "in", label_ko: "인치(in)" },
  { code: "ft", label_ko: "피트(ft)" },
];

export function UnitModal({
  info,
  busy,
  onCancel,
  onSubmit,
}: {
  info: IngestNeedsUnit;
  busy: boolean;
  onCancel: () => void;
  onSubmit: (unit: string) => void;
}) {
  const [unit, setUnit] = useState("mm");
  // 백엔드는 [{code,label_ko}] 로 준다. 문자열 배열로 와도 견디게 정규화한다.
  const options = (info.options?.length ? info.options : UNITS).map((o) =>
    typeof o === "string" ? { code: o, label_ko: UNITS.find((u) => u.code === o)?.label_ko ?? o } : o,
  );
  return (
    <div className="modal-back">
      <div className="modal" style={{ width: 420 }}>
        <div className="modal__head">도면 단위 지정</div>
        <div className="modal__body">
          <p>{info.message_ko}</p>
          <div className="field">
            <label className="field__label" htmlFor="unit-sel">
              이 DXF 의 도면 단위
            </label>
            <select id="unit-sel" value={unit} onChange={(e) => setUnit(e.target.value)}>
              {options.map((u) => (
                <option key={u.code} value={u.code}>
                  {u.label_ko}
                </option>
              ))}
            </select>
          </div>
        </div>
        <div className="modal__foot">
          <button className="btn" onClick={onSubmit.bind(null, unit)} disabled={busy}>
            적용
          </button>
          <button className="btn btn--ghost" onClick={onCancel} disabled={busy}>
            취소
          </button>
        </div>
      </div>
    </div>
  );
}

export function CalibrateModal({
  info,
  busy,
  onCancel,
  onSubmit,
}: {
  info: IngestCalibrationRequired;
  busy: boolean;
  onCancel: () => void;
  onSubmit: (points: [number, number][], refEdge: number, refLenMm: number) => void;
}) {
  const imgRef = useRef<HTMLImageElement | null>(null);
  const [pts, setPts] = useState<[number, number][]>([]);
  const [edge, setEdge] = useState(0);
  const [lenM, setLenM] = useState("10");
  const [err, setErr] = useState("");

  const click = (e: React.MouseEvent<HTMLDivElement>) => {
    const img = imgRef.current;
    if (!img || pts.length >= 4) return;
    const r = img.getBoundingClientRect();
    const kx = (info.width_px || img.naturalWidth) / r.width;
    const ky = (info.height_px || img.naturalHeight) / r.height;
    setPts([...pts, [(e.clientX - r.left) * kx, (e.clientY - r.top) * ky]]);
  };

  const submit = () => {
    const len = Number(lenM);
    if (pts.length !== 4) {
      setErr("4점을 모두 찍어주세요.");
      return;
    }
    if (!isFinite(len) || len <= 0) {
      setErr("기준변 실제 길이를 m 단위로 입력해 주세요.");
      return;
    }
    setErr("");
    onSubmit(pts, edge, Math.round(len * 1000));
  };

  const dispScale = (): { kx: number; ky: number } => {
    const img = imgRef.current;
    if (!img) return { kx: 1, ky: 1 };
    const r = img.getBoundingClientRect();
    return {
      kx: r.width / (info.width_px || img.naturalWidth || 1),
      ky: r.height / (info.height_px || img.naturalHeight || 1),
    };
  };
  const { kx, ky } = dispScale();

  return (
    <div className="modal-back">
      <div className="modal">
        <div className="modal__head">축척 보정 — 4점 지정</div>
        <div className="modal__body">
          <p>
            {info.message_ko}
            <br />
            도면에서 실제 치수를 아는 사각형 영역의 <b>네 꼭짓점</b>을 순서대로 클릭한 뒤, 그중 한
            변의 실제 길이를 입력하세요. 자동 축척 추정은 하지 않습니다.
          </p>
          <div className="calib-stage" onClick={click}>
            <img ref={imgRef} src={info.image_url} alt="업로드한 도면" />
            {pts.map((p, i) => (
              <span
                key={i}
                className="calib-pt"
                style={{ left: p[0] * kx, top: p[1] * ky }}
              >
                {i + 1}
              </span>
            ))}
          </div>
          <div className="field__row" style={{ marginTop: 12 }}>
            <div className="field" style={{ flex: 1 }}>
              <label className="field__label" htmlFor="cal-edge">
                기준변
              </label>
              <select
                id="cal-edge"
                value={edge}
                onChange={(e) => setEdge(Number(e.target.value))}
              >
                {[0, 1, 2, 3].map((i) => (
                  <option key={i} value={i}>
                    {i + 1}번 → {((i + 1) % 4) + 1}번 점
                  </option>
                ))}
              </select>
            </div>
            <div className="field" style={{ flex: 1 }}>
              <label className="field__label" htmlFor="cal-len">
                기준변 실제 길이 (m)
              </label>
              <input
                id="cal-len"
                type="number"
                step="0.1"
                min="0.1"
                value={lenM}
                onChange={(e) => setLenM(e.target.value)}
              />
            </div>
          </div>
          {err && <p className="err-text">{err}</p>}
        </div>
        <div className="modal__foot">
          <button className="btn" onClick={submit} disabled={busy}>
            보정 적용
          </button>
          <button className="btn btn--ghost" onClick={() => setPts([])} disabled={busy}>
            점 지우기
          </button>
          <button className="btn btn--ghost" onClick={onCancel} disabled={busy}>
            취소
          </button>
          <span style={{ marginLeft: "auto", fontFamily: "var(--font-mono)", fontSize: 11 }}>
            {pts.length}/4 점
          </span>
        </div>
      </div>
    </div>
  );
}
