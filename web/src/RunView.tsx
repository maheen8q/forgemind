import { useEffect, useState } from "react";
import Markdown from "react-markdown";
import { api, type Finding, isDone, type Run } from "./api";

export function RunView({ id }: { id: string }) {
  const [run, setRun] = useState<Run | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");

  useEffect(() => {
    setRun(null); setError(""); setNote("");
    let closed = false;
    const load = () =>
      api.run(id).then((r) => { if (!closed) setRun(r); }, (e) => { if (!closed) setError(e.message); });
    load();
    // The server sends one event per finished step, then "end".
    const stream = new EventSource(`/api/runs/${encodeURIComponent(id)}/events`);
    stream.addEventListener("stage", load);
    stream.addEventListener("end", () => { stream.close(); load(); });
    return () => { closed = true; stream.close(); };
  }, [id]);

  if (error) return <p className="error">{error}</p>;
  if (!run) return <p className="muted">Loading…</p>;

  const report = run.record?.report;
  const checks = run.record?.checks ?? [];
  const findings = run.workflow === "scrutiny" ? ((run.record?.findings ?? []) as Finding[]) : [];

  async function propose() {
    try {
      const { proposed } = await api.propose(id);
      setNote(proposed.length
        ? `${proposed.length} proposed. Approve them on the Memory page before any run can use them.`
        : "Nothing new to propose.");
    } catch (e) {
      setNote((e as Error).message);
    }
  }

  return (
    <div>
      <div className="card">
        <h2>{run.workflow} <span className={`badge ${run.status}`}>{run.status}</span></h2>
        <p className="muted">{run.id}{run.project ? ` · project ${run.project}` : ""}</p>
        <ol className="steps">
          {run.events.map((e) => <li key={e.seq}>{e.stage}</li>)}
          {!isDone(run.status) && <li className="working">working…</li>}
        </ol>
        {run.error && <p className="error">{run.error}</p>}
      </div>

      {report && (
        <div className="card">
          <h2>Verdict: {report.verdict.replace("_", " ")}</h2>
          <p>{report.summary}</p>
          <ol>{report.changes.map((c, i) => <li key={i}>{c}</li>)}</ol>
          <button onClick={propose}>Propose top risks to memory</button>
          {note && <p className="muted">{note}</p>}
        </div>
      )}

      {checks.length > 0 && (
        <div className="card">
          <h2>Computed by code</h2>
          {checks.map((c, i) => (
            <p key={i}>
              <span className={`badge ${c.verified ? "succeeded" : "failed"}`}>
                {c.verified ? "inputs found" : "check inputs"}
              </span> {c.detail}
            </p>
          ))}
        </div>
      )}

      {findings.map((f) => (
        <details className="card" key={f.id} open={f.severity === "blocker"}>
          <summary>
            <span className={`badge ${f.severity}`}>{f.severity}</span> <strong>{f.title}</strong>{" "}
            <span className="muted">{f.id}</span>
          </summary>
          <p>{f.claim}</p>
          <p className="muted">{f.reasoning}</p>
          <p><strong>Do:</strong> {f.action}</p>
          <p className="muted">Basis (the model's own label): {f.basis.replace("_", " ")}</p>
          {f.evidence?.map((e, i) => (
            <blockquote key={i}>
              “{e.detail}”
              <div className="muted">{e.verified ? "Quote found in your text" : "Quote NOT found in your text"}</div>
            </blockquote>
          ))}
        </details>
      ))}

      {run.markdown && (
        <details className="card" open={run.workflow !== "scrutiny"}>
          <summary><strong>Full report</strong></summary>
          {/* react-markdown ignores raw HTML, which matters: this text comes from a model. */}
          <Markdown components={{ img: () => null }}>{run.markdown}</Markdown>
        </details>
      )}
    </div>
  );
}
