import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, type RunSummary } from "./api";
import { Approve } from "./Approve";
import {
  BrandMark,
  IconBolt,
  IconChevronRight,
  IconCode,
  IconMemory,
  IconMentor,
  IconMoon,
  IconNewRun,
  IconPlus,
  IconShield,
  IconTasks,
  IconWorkspace,
} from "./icons";
import { Memory } from "./Memory";
import { Mentor } from "./Mentor";
import { NewRun } from "./NewRun";
import { OpenSource } from "./OpenSource";
import { RunView } from "./RunView";
import { Session } from "./Session";
import { Tasks } from "./Tasks";
import "./styles.css";

const route = () => window.location.hash.slice(1) || "/session";

const TITLES: Record<string, string> = {
  "/new": "New run",
  "/session": "Hackathon session",
  "/tasks": "Tasks",
  "/approve": "Fix approval",
  "/mentor": "Mentor",
  "/opensource": "Open source",
  "/memory": "Memory",
};

const WORKSPACE_NAV = [
  { href: "/new", label: "New run", Icon: IconNewRun },
  { href: "/session", label: "Hackathon session", Icon: IconBolt },
  { href: "/tasks", label: "Tasks", Icon: IconTasks },
  { href: "/approve", label: "Fix approval", Icon: IconShield },
];

const TOOLS_NAV = [
  { href: "/mentor", label: "Mentor", Icon: IconMentor },
  { href: "/opensource", label: "Open source", Icon: IconCode },
  { href: "/memory", label: "Memory", Icon: IconMemory },
];

function App() {
  const [path, setPath] = useState(route);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [theme, setTheme] = useState<"light" | "dark">(() =>
    localStorage.getItem("forgemind-theme") === "dark" ? "dark" : "light",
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
  const openRun = (id: string) => {
    window.location.hash = `/run/${id}`;
  };
  const currentTitle = runId ? `Run ${runId}` : (TITLES[path] ?? "ForgeMind");
  const isTools = path === "/mentor" || path === "/opensource" || path === "/memory";

  return (
    <div className="shell">
      <nav className="sidebar" aria-label="Primary navigation">
        <a href="#/session" className="brand">
          <span className="brand-mark"><BrandMark /></span>
          <span className="brand-copy">
            <span className="brand-name">ForgeMind</span>
            <span className="brand-sub">Workspace</span>
          </span>
        </a>

        <div className="nav-group">
          <div className="nav-section">Workspace</div>
          {WORKSPACE_NAV.map(({ href, label, Icon }) => {
            const active = path === href;
            return (
              <a key={href} href={`#${href}`} className={`nav-link ${active ? "on" : ""}`}>
                <Icon />
                <span>{label}</span>
                {active && <span className="nav-active-dot" aria-hidden="true" />}
              </a>
            );
          })}
        </div>

        <div className="nav-group">
          <div className="nav-section">Tools</div>
          {TOOLS_NAV.map(({ href, label, Icon }) => {
            const active = path === href;
            return (
              <a key={href} href={`#${href}`} className={`nav-link ${active ? "on" : ""}`}>
                <Icon />
                <span>{label}</span>
                {active && <span className="nav-active-dot" aria-hidden="true" />}
              </a>
            );
          })}
        </div>

        <div className="sidebar-footer">
          <button
            type="button"
            className="theme-row"
            role="switch"
            aria-checked={theme === "dark"}
            onClick={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
          >
            <span className="theme-label">
              <IconMoon />
              <span>Dark mode</span>
            </span>
            <span className={`switch ${theme === "dark" ? "on" : ""}`} aria-hidden="true">
              <span className="switch-thumb" />
            </span>
          </button>
          <div className="workspace-pill">
            <IconWorkspace />
            <span>Local workspace</span>
          </div>
        </div>
      </nav>

      <div className="main">
        <header className="topbar">
          <div className="breadcrumbs">
            <IconWorkspace />
            <span>{isTools ? "Tools" : "Workspace"}</span>
            <span className="crumb-sep"><IconChevronRight /></span>
            <span className="crumb-current">{currentTitle}</span>
          </div>
          <a href="#/new" className="btn-link">
            <IconPlus />
            <span>New run</span>
          </a>
        </header>

        <main className="content">
          {runId ? <RunView id={runId} />
            : path === "/new" ? <NewRun onStarted={openRun} runs={runs} />
            : path === "/tasks" ? <Tasks />
            : path === "/approve" ? <Approve />
            : path === "/mentor" ? <Mentor />
            : path === "/opensource" ? <OpenSource onStarted={openRun} />
            : path === "/memory" ? <Memory />
            : <Session onOpenRun={openRun} runs={runs} />}
        </main>
      </div>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
