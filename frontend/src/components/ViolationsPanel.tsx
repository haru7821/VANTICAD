/** 우측 위반 패널. severity 별 그룹(warn 먼저), 클릭하면 캔버스가 그 위치로 이동한다. */
import type { RuleCatalog, Severity, Violation } from "../lib/types";
import { DISCLAIMER_KO, SELF_EVIDENT, isGeometryError, violationBadge } from "../lib/types";

interface Props {
  violations: Violation[];
  rules: RuleCatalog | null;
  activeKey: string | null;
  onFocus: (v: Violation, key: string) => void;
  hasModel: boolean;
}

const SEVERITY_LABEL: Record<Severity, string> = {
  warn: "경고",
  info: "참고",
};

export default function ViolationsPanel({
  violations,
  rules,
  activeKey,
  onFocus,
  hasModel,
}: Props) {
  const ruleById = new Map((rules?.rules ?? []).map((r) => [r.id, r]));
  const groups: [Severity, Violation[]][] = [
    ["warn", violations.filter((v) => v.severity === "warn")],
    ["info", violations.filter((v) => v.severity === "info")],
  ];

  const sourceTitle = (id: string): string => {
    const s = rules?.sources?.[id];
    if (!s) return id;
    return [s.title, s.status].filter(Boolean).join("\n");
  };

  return (
    <aside className="panel">
      <p className="disclaimer" data-testid="disclaimer">
        {DISCLAIMER_KO}
      </p>

      <div className="panel__head">
        <h2>규칙 검토 결과</h2>
        <span className="panel__count" data-testid="violation-count">
          {violations.length}건
        </span>
      </div>

      {!hasModel && <p className="empty">아직 검토할 배치가 없습니다.</p>}

      {hasModel && violations.length === 0 && (
        <p className="empty">
          지적사항이 없습니다.
          <br />
          적용된 규칙은 규칙집 v{rules?.version ?? "—"} 기준입니다.
        </p>
      )}

      {groups.map(([sev, list]) =>
        list.length === 0 ? null : (
          <div key={sev}>
            <div className="vgroup__title">
              <span className={`vgroup__dot vgroup__dot--${sev}`} />
              {SEVERITY_LABEL[sev]} {list.length}건
            </div>
            <ul className="vlist">
              {list.map((v, i) => {
                const key = `${sev}-${i}-${v.rule_id}`;
                const info = ruleById.get(v.rule_id);
                const badge = violationBadge(v, rules);
                const geom = isGeometryError(v);
                return (
                  <li key={key}>
                    <button
                      className={`vrow vrow--${sev}${geom ? " vrow--geom" : ""}`}
                      aria-current={activeKey === key}
                      onClick={() => onFocus(v, key)}
                      data-testid="violation-row"
                    >
                      <div className="vrow__top">
                        <span className="vrow__name" title={info?.name_ko ?? v.rule_id}>
                          {info?.name_ko ?? v.rule_id}
                        </span>
                        <span className={`badge ${badge.cls}`} data-testid="grade-badge">
                          {badge.label}
                        </span>
                      </div>
                      <div className="vrow__msg">{v.message_ko}</div>
                      <div className="vrow__nums">
                        <span className="vrow__k">실제</span>
                        <span className="vrow__v">{v.actual || "—"}</span>
                        <span className="vrow__k">요구</span>
                        <span className="vrow__v vrow__v--req">{v.required || "—"}</span>
                      </div>
                      <div className="vrow__foot">
                        <span className="badge badge--source" title={sourceTitle(v.source_id)}>
                          {v.source_id === SELF_EVIDENT ? "기하 불변식(출처 아님)" : `출처 ${v.source_id}`}
                        </span>
                        {info?.confidence && (
                          <span
                            className="badge badge--source"
                            title={rules?.confidence_levels?.[info.confidence] ?? ""}
                          >
                            확실도 {info.confidence}
                          </span>
                        )}
                        {v.location && <span className="badge badge--source">위치보기</span>}
                      </div>
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        ),
      )}
    </aside>
  );
}
