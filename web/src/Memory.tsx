import { type FormEvent, useEffect, useState } from "react";
import { api, type Entry } from "./api";

const PROFILE_KINDS = ["preference", "learning"];
const KINDS = ["decision", "problem", "lesson", "milestone", "discovery", ...PROFILE_KINDS];

export function Memory() {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [text, setText] = useState("");
  const [kind, setKind] = useState("decision");
  const [project, setProject] = useState("");
  const [error, setError] = useState("");

  const load = () => api.memory().then(setEntries, (e) => setError(e.message));
  useEffect(() => { load(); }, []);

  async function act(action: () => Promise<unknown>) {
    setError("");
    try { await action(); await load(); } catch (e) { setError((e as Error).message); }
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
      <form className="card" onSubmit={add}>
        <h2>Add to memory</h2>
        <label><span>What to remember</span>
          <input required value={text} onChange={(e) => setText(e.target.value)} /></label>
        <label><span>Kind</span>
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            {KINDS.map((k) => <option key={k}>{k}</option>)}
          </select></label>
        {!PROFILE_KINDS.includes(kind) && (
          <label><span>Project</span>
            <input required value={project} onChange={(e) => setProject(e.target.value)} /></label>
        )}
        {error && <p className="error">{error}</p>}
        <button className="primary">Save</button>
      </form>

      {entries.length === 0 && <p className="muted">Nothing stored yet.</p>}
      {entries.map((e) => (
        <div className="card row" key={e.id}>
          <div>
            <span className={`badge ${e.status}`}>{e.status}</span>{" "}
            <span className="muted">M{e.id} · {e.project ?? "profile"} · {e.kind} · from {e.origin}</span>
            <p>{e.text}</p>
          </div>
          <div>
            {e.status === "proposed" && <button onClick={() => act(() => api.approve(e.id))}>Approve</button>}{" "}
            <button onClick={() => window.confirm("Delete this entry?") && act(() => api.forget(e.id))}>
              Delete
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}
