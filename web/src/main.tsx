import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, type RunSummary } from "./api";
import { Memory } from "./Memory";
import { NewRun } from "./NewRun";
import { RunView } from "./RunView";
import "./styles.css";

const route = () => window.location.hash.slice(1) || "/new";

function App() {
  const [path, setPath] = useState(route);
  const [runs, setRuns] = useState<RunSummary[]>([]);

  useEffect(() => {
    const change = () => setPath(route());
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);

  useEffect(() => {
    const load = () => api.runs().then(setRuns, () => {});
    load();
    const timer = setInterval(load, 3000);
    return () => clearInterval(timer);
  }, [path]);

  const runId = path.startsWith("/run/") ? path.slice(5) : null;

  return (
    <div className="layout">
      <nav>
        <h1>ForgeMind</h1>
        <a href="#/new" className={path === "/new" ? "on" : ""}>New run</a>
        <a href="#/memory" className={path === "/memory" ? "on" : ""}>Memory</a>
        <h3>History</h3>
        {runs.length === 0 && <p className="muted">No runs yet.</p>}
        {runs.map((r) => (
          <a key={r.id} href={`#/run/${r.id}`} className={r.id === runId ? "on" : ""}>
            <span className={`dot ${r.status}`} title={r.status} />
            {r.workflow}{r.project ? ` · ${r.project}` : ""}
            <small>{r.summary ?? r.status}</small>
          </a>
        ))}
      </nav>
      <main>
        {runId ? <RunView id={runId} />
          : path === "/memory" ? <Memory />
          : <NewRun onStarted={(id) => { window.location.hash = `/run/${id}`; }} />}
      </main>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
