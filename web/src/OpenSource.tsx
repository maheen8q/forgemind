import { type FormEvent, useState } from "react";
import { api } from "./api";
import { IconArrowRight } from "./icons";

export function OpenSource({ onStarted }: { onStarted: (id: string) => void }) {
  const [target, setTarget] = useState("");
  const [issueText, setIssueText] = useState("");
  const [ref, setRef] = useState("");
  const [project, setProject] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError("");
    setBusy(true);
    const inputs: Record<string, string> = { target: target.trim() };
    if (issueText.trim()) inputs.issue_text = issueText.trim();
    if (ref.trim()) inputs.ref = ref.trim();
    if (project.trim()) inputs.project = project.trim();
    try {
      onStarted((await api.start("opensource", inputs)).run_id);
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  return (
    <div>
      <header className="page-head">
        <p className="page-kicker">Read-only analysis</p>
        <h1 className="page-title">Open source</h1>
        <p className="page-sub">
          Fetches a public GitHub issue, indexes the repository, verifies cited{" "}
          <code>file:line</code> quotes in code, and writes a contribution plan without commenting, pushing, or opening pull requests.
        </p>
      </header>

      <form className="card" onSubmit={submit}>
        <div className="card-header">
          <h2>Contribution plan</h2>
          <p className="card-desc">Provide a public GitHub issue URL or a repo URL with pasted issue text.</p>
        </div>
        <label>
          <span>GitHub issue URL</span>
          <input
            required
            value={target}
            onChange={(e) => setTarget(e.target.value)}
            placeholder="https://github.com/owner/repo/issues/42"
          />
        </label>
        <label>
          <span>Pasted issue text <em className="opt">(optional fallback if GitHub rate-limits)</em></span>
          <textarea value={issueText} onChange={(e) => setIssueText(e.target.value)} />
        </label>
        <div className="grid-2">
          <label>
            <span>Branch, tag or commit <em className="opt">(optional)</em></span>
            <input value={ref} onChange={(e) => setRef(e.target.value)} />
          </label>
          <label>
            <span>Project label <em className="opt">(optional)</em></span>
            <input value={project} onChange={(e) => setProject(e.target.value)} />
          </label>
        </div>
        {error && <p className="error">{error}</p>}
        <button className="primary" disabled={busy}>
          <span>{busy ? "Starting…" : "Plan contribution"}</span>
          {!busy && <IconArrowRight />}
        </button>
      </form>
    </div>
  );
}
