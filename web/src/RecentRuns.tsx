import type { RunSummary } from "./api";
import { StatusBadge, WorkflowIcon } from "./icons";

export function RecentRuns({
  runs,
  onOpenRun,
  title = "Recent runs",
  limit = 10,
}: {
  runs: RunSummary[];
  onOpenRun: (id: string) => void;
  title?: string;
  limit?: number;
}) {
  const shown = runs.slice(0, limit);
  const countLabel = String(runs.length).padStart(2, "0") + (runs.length === 1 ? " run" : " runs");
  return (
    <section>
      <div className="section-head">
        <h2 className="section-title">{title}</h2>
        <span className="section-count">{countLabel}</span>
      </div>
      <div className="table-card">
        {shown.length === 0 ? (
          <div className="empty-box">
            No runs yet. Start a workflow from <strong>New run</strong> or inside a hackathon session.
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Run</th>
                  <th>Result</th>
                  <th style={{ width: 132 }}>Status</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((r) => (
                  <tr
                    key={r.id}
                    className="clickable"
                    onClick={() => onOpenRun(r.id)}
                  >
                    <td>
                      <a
                        href={`#/run/${r.id}`}
                        className="run-cell"
                        onClick={(e) => {
                          e.preventDefault();
                          e.stopPropagation();
                          onOpenRun(r.id);
                        }}
                      >
                        <WorkflowIcon workflow={r.workflow} />
                        <span>
                          {r.workflow}
                          {r.project && (
                            <>
                              <span className="run-sep"> / </span>
                              {r.project}
                            </>
                          )}
                        </span>
                      </a>
                    </td>
                    <td className="result-cell" title={r.error ?? r.summary ?? ""}>
                      {r.error ? (
                        <span style={{ color: "var(--err)" }}>{r.error}</span>
                      ) : (
                        r.summary ?? "—"
                      )}
                    </td>
                    <td>
                      <StatusBadge status={r.status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}
