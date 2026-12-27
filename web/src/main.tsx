import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, type RunSummary } from "./api";
import { Approve } from "./Approve";
import { Memory } from "./Memory";
import { Mentor } from "./Mentor";
import { NewRun } from "./NewRun";
import { OpenSource } from "./OpenSource";
import { RunView } from "./RunView";
import { Session } from "./Session";
import { Tasks } from "./Tasks";
import "./styles.css";

const route = () => window.location.hash.slice(1) || "/new";

const TITLES: Record<string, string> = {
  "/new": "New run",
  "/session": "Hackathon session",
  "/tasks": "Tasks",
  "/approve": "Fix approval",
  "/mentor": "Mentor",
  "/opensource": "Open source",
  "/memory": "Memory",
};

function App() {
  const [path, setPath] = useState(route);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [theme, setTheme] = useState<"light" | "dark">(() =>
    (localStorage.getItem("forgemind-theme") === "dark" ? "dark" : "light"),
  );

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("forgemind-theme", theme);
  }, [theme]);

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
  const openRun = (id: string) => { window.location.hash = `/run/${id}`; };

  const navItems: [string, string][] = [
    ["/new", "New run"],
    ["/session", "Hackathon session"],
    ["/tasks", "Tasks"],
    ["/approve", "Fix approval"],
    ["/mentor", "Mentor"],
    ["/opensource", "Open source"],
    ["/memory", "Memory"],
  ];

  return (
    <div className="shell">
      <nav className="sidebar">
        <div className="brand">
          <h1>ForgeMind</h1>
          <button className="sm" onClick={() => setTheme((t) => (t === "light" ? "dark" : "light"))}>
            {theme === "light" ? "Dark" : "Light"}
          </button>
        </div>
        {navItems.map(([href, label]) => (
          <a key={href} href={`#${href}`} className={`nav-link ${path === href ? "on" : ""}`}>
            {label}
          </a>
        ))}
        <div className="nav-section">History</div>
        {runs.length === 0 && <p className="muted" style={{ padding: "0 10px" }}>No runs yet.</p>}
        {runs.map((r) => (
          <a key={r.id} href={`#/run/${r.id}`} className={`hist-link ${r.id === runId ? "on" : ""}`}>
            <span className={`dot ${r.status}`} title={r.status} />
            {r.workflow}{r.project ? ` · ${r.project}` : ""}
            <small>{r.summary ?? r.status}</small>
          </a>
        ))}
      </nav>
      <div className="main">
        <header className="topbar">
          <span className="topbar-title">{runId ? `Run ${runId}` : (TITLES[path] ?? "ForgeMind")}</span>
          <span className="muted">Local only · human approval required for writes</span>
        </header>
        <main className="content">
          {runId ? <RunView id={runId} />
            : path === "/session" ? <Session onOpenRun={openRun} />
            : path === "/tasks" ? <Tasks />
            : path === "/approve" ? <Approve />
            : path === "/mentor" ? <Mentor />
            : path === "/opensource" ? <OpenSource onStarted={openRun} />
            : path === "/memory" ? <Memory />
            : <NewRun onStarted={openRun} />}
        </main>
      </div>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
