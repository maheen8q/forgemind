import { type FormEvent, useState } from "react";
import { api } from "./api";

export function OpenSource({ onStarted }: { onStarted: (id: string) => void }) {
  const [target, setTarget] = useState("");
  const [issueText, setIssueText] = useState("");
  const [ref, setRef] = useState("");
  const [project, setProject] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(""); setBusy(true);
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
    <form className="card" onSubmit={submit}>
      <h2>Open-source contribution plan</h2>
      <p className="muted">
        Read-only analysis: fetches a public GitHub issue (or uses pasted text), indexes the repository,
        verifies cited <code>file:line</code> quotes in code, and writes a contribution plan.
        ForgeMind never comments, pushes, or opens pull requests.
      </p>
      <label><span>GitHub issue URL (or GitHub repo URL with pasted issue text below)</span>
        <input required value={target} onChange={(e) => setTarget(e.target.value)}
               placeholder="https://github.com/owner/repo/issues/42" /></label>
      <label><span>Pasted issue text (optional fallback if GitHub rate-limits)</span>
        <textarea value={issueText} onChange={(e) => setIssueText(e.target.value)} /></label>
      <div className="grid-2">
        <label><span>Branch, tag or commit (optional)</span>
          <input value={ref} onChange={(e) => setRef(e.target.value)} /></label>
        <label><span>Project label (optional)</span>
          <input value={project} onChange={(e) => setProject(e.target.value)} /></label>
      </div>
      {error && <p className="error">{error}</p>}
      <button className="primary" disabled={busy}>{busy ? "Starting…" : "Plan contribution"}</button>
    </form>
  );
}
