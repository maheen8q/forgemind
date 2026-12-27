import { type FormEvent, useEffect, useState } from "react";
import { api, type Entry } from "./api";
import { IconArrowRight } from "./icons";

const PROFILE_KINDS = ["preference", "learning"];
const KINDS = ["decision", "problem", "lesson", "milestone", "discovery", ...PROFILE_KINDS];

export function Memory() {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [text, setText] = useState("");
  const [kind, setKind] = useState("decision");
  const [project, setProject] = useState("");
  const [error, setError] = useState("");

  const load = () => api.memory().then(setEntries, (e) => setError(e.message));
  useEffect(() => {
    load();
  }, []);

  async function act(action: () => Promise<unknown>) {
    setError("");
    try {
      await action();
      await load();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  function add(event: FormEvent) {
    event.preventDefault();
    act(async () => {
      await api.addMemory({ text, kind, project: project || null });
      setText("");
    });
  }

  return (
    <div>
      <header className="page-head">
        <p className="page-kicker">Persistent context</p>
        <h1 className="page-title">Memory</h1>
        <p className="page-sub">
          Review, approve, and manage decisions, lessons, and preferences shared across ForgeMind runs.
        </p>
      </header>

      <form className="card" onSubmit={add}>
        <div className="card-header">
          <h2>Add to memory</h2>
          <p className="card-desc">Entries added here are saved directly into your local SQLite store.</p>
        </div>
        <label>
          <span>What to remember</span>
          <input
            required
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="Record a decision, lesson, or engineering preference…"
          />
        </label>
        <div className={PROFILE_KINDS.includes(kind) ? undefined : "grid-2"}>
          <label>
            <span>Kind</span>
            <select value={kind} onChange={(e) => setKind(e.target.value)}>
              {KINDS.map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
          </label>
          {!PROFILE_KINDS.includes(kind) && (
            <label>
              <span>Project</span>
              <input
                required
                value={project}
                onChange={(e) => setProject(e.target.value)}
                placeholder="e.g. flood"
              />
            </label>
          )}
        </div>
        {error && <p className="error">{error}</p>}
        <button className="primary">
          <span>Save entry</span>
          <IconArrowRight />
        </button>
      </form>

      <div className="section-head">
        <h2 className="section-title">Stored entries</h2>
        <span className="section-count">
          {String(entries.length).padStart(2, "0")} {entries.length === 1 ? "entry" : "entries"}
        </span>
      </div>

      {entries.length === 0 ? (
        <div className="table-card">
          <div className="empty-box">Nothing stored yet.</div>
        </div>
      ) : (
        entries.map((e) => (
          <div className="card row-top" key={e.id}>
            <div style={{ minWidth: 0, flex: 1 }}>
              <div className="actions" style={{ marginBottom: 6 }}>
                <span className={`badge ${e.status}`}>{e.status}</span>
                <span className="muted mono">
                  M{e.id} · {e.project ?? "profile"} · {e.kind} · from {e.origin}
                </span>
              </div>
              <p style={{ margin: 0 }}>{e.text}</p>
            </div>
            <div className="actions">
              {e.status === "proposed" && (
                <button className="sm" onClick={() => act(() => api.approve(e.id))}>
                  Approve
                </button>
              )}
              <button
                className="sm danger"
                onClick={() => window.confirm("Delete this entry?") && act(() => api.forget(e.id))}
              >
                Delete
              </button>
            </div>
          </div>
        ))
      )}
    </div>
  );
}
