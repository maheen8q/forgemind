import { type FormEvent, useEffect, useState } from "react";
import { api, type FixPreview, type FixSummary } from "./api";
import { IconArrowRight, StatusBadge } from "./icons";

export function Approve() {
  const [folders, setFolders] = useState<string[]>([]);
  const [fixes, setFixes] = useState<FixSummary[]>([]);
  const [folder, setFolder] = useState("");
  const [project, setProject] = useState("");
  const [preview, setPreview] = useState<FixPreview | null>(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [note, setNote] = useState("");

  const load = () => {
    api.allowedFolders().then(
      (fs) => {
        setFolders(fs);
        setFolder((cur) => cur || fs[0] || "");
      },
      (e) => setError(e.message),
    );
    api.fixes().then(setFixes, (e) => setError(e.message));
  };

  useEffect(() => {
    load();
  }, []);

  async function propose(e: FormEvent) {
    e.preventDefault();
    setError("");
    setNote("");
    try {
      const res = await api.proposeFix(folder, project || undefined);
      setNote(`Started fix run ${res.run_id}. Refresh in a moment once tests finish.`);
      await load();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function requestCode(runId: string) {
    setError("");
    setNote("");
    setCode("");
    try {
      const res = await api.requestFixCode(runId);
      setPreview(res);
      setNote("One-time approval code printed in the ForgeMind server terminal.");
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function apply(e: FormEvent) {
    e.preventDefault();
    if (!preview) return;
    setError("");
    setNote("");
    try {
      const res = await api.applyFix(preview.run_id, preview.diff_hash, code.trim());
      setNote(`Applied to ${res.changed.join(", ")} (recorded as ${res.apply_id}).`);
      setPreview(null);
      setCode("");
      await load();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  return (
    <div>
      <header className="page-head">
        <p className="page-kicker">Verified writes</p>
        <h1 className="page-title">Fix approval</h1>
        <p className="page-sub">
          Browser fixes work only inside allow-listed directories and require the exact{" "}
          <code>diff_hash</code> plus a single-use code printed to the server terminal.
        </p>
      </header>

      <div className="card">
        <div className="card-header">
          <h2>Propose a fix</h2>
          <p className="card-desc">
            Runs tests inside the isolated Docker sandbox against a copy of an allow-listed folder.
          </p>
        </div>
        {folders.length === 0 ? (
          <div className="warn-box">
            No allow-listed folders configured. Start the server with{" "}
            <code>FORGEMIND_ALLOWED_FOLDERS</code> set to enable browser fix runs.
          </div>
        ) : (
          <form onSubmit={propose}>
            <div className="grid-2">
              <label>
                <span>Allow-listed folder</span>
                <select value={folder} onChange={(e) => setFolder(e.target.value)}>
                  {folders.map((f) => (
                    <option key={f} value={f}>{f}</option>
                  ))}
                </select>
              </label>
              <label>
                <span>Project label <em className="opt">(optional)</em></span>
                <input value={project} onChange={(e) => setProject(e.target.value)} />
              </label>
            </div>
            <button className="primary">
              <span>Propose fix (Docker sandbox)</span>
              <IconArrowRight />
            </button>
          </form>
        )}
        {error && <p className="error">{error}</p>}
        {note && <p className="notice">{note}</p>}
      </div>

      {preview && (
        <form className="card" onSubmit={apply}>
          <div className="card-header">
            <h2>
              Approve &amp; apply <span className="mono">{preview.run_id}</span>
            </h2>
            <p className="card-desc mono">Target: {preview.root}</p>
            <p className="card-desc mono">Diff SHA-256: {preview.diff_hash}</p>
          </div>
          <pre className="diff">{preview.diff}</pre>
          <label>
            <span>One-time code from server terminal</span>
            <input
              required
              value={code}
              onChange={(e) => setCode(e.target.value)}
              placeholder="Paste the code printed by ForgeMind"
              autoComplete="off"
            />
          </label>
          <div className="actions">
            <button className="primary">Apply verified diff</button>
            <button
              type="button"
              onClick={() => {
                setPreview(null);
                setCode("");
              }}
            >
              Cancel
            </button>
          </div>
        </form>
      )}

      <div className="section-head">
        <h2 className="section-title">Fix runs</h2>
        <button className="sm" onClick={load}>Refresh</button>
      </div>
      <div className="table-card">
        {fixes.length === 0 ? (
          <div className="empty-box">No fix runs yet.</div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Run</th>
                  <th>Status</th>
                  <th>Tests</th>
                  <th>Hash</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {fixes.map((f) => (
                  <tr key={f.run_id}>
                    <td className="mono">
                      <a href={`#/run/${f.run_id}`}>{f.run_id}</a>
                      <div className="muted">{f.root ?? f.error ?? ""}</div>
                    </td>
                    <td><StatusBadge status={f.status} /></td>
                    <td>
                      {f.applied ? (
                        <span className="badge done">applied</span>
                      ) : f.passed === true ? (
                        <span className="badge succeeded">passed</span>
                      ) : f.passed === false ? (
                        <span className="badge failed">failed</span>
                      ) : (
                        <span className="badge">—</span>
                      )}
                    </td>
                    <td className="mono muted">
                      {f.diff_hash ? f.diff_hash.slice(0, 12) : "—"}
                    </td>
                    <td>
                      {f.status === "succeeded" && f.passed && !f.applied ? (
                        <button className="sm" onClick={() => requestCode(f.run_id)}>
                          Review &amp; request code
                        </button>
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
