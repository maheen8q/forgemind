import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, type RunSummary } from "./api";
import { Approve } from "./Approve";
import {
  BrandMark,
  IconBolt,
  IconChevronRight,
  IconClock,
  IconCode,
  IconMemory,
  IconMentor,
  IconMoon,
  IconPlus,
  IconShield,
  IconTasks,
  IconWorkspace,
} from "./icons";
import { Memory } from "./Memory";
import { Mentor } from "./Mentor";
import { NewRun } from "./NewRun";
import { OpenSource } from "./OpenSource";
import { RecentRuns } from "./RecentRuns";
import { RunView } from "./RunView";
import { Session } from "./Session";
import { Tasks } from "./Tasks";
import "./styles.css";

const route = () => window.location.hash.slice(1) || "/session";

const TITLES: Record<string, string> = {
  "/new": "New run",
  "/session": "Hackathon session",
  "/runs": "Recent runs",
  "/tasks": "Tasks",
  "/approve": "Fix approval",
  "/mentor": "Mentor",
  "/opensource": "Open source",
  "/memory": "Memory",
};

const START_NAV = [
  { href: "/new", label: "New run", Icon: IconPlus },
  { href: "/session", label: "Hackathon session", Icon: IconBolt },
  { href: "/runs", label: "Recent runs", Icon: IconClock },
];

const EXECUTION_NAV = [
  { href: "/tasks", label: "Tasks", Icon: IconTasks },
  { href: "/approve", label: "Fix approval", Icon: IconShield },
];

const TOOLS_NAV = [
  { href: "/mentor", label: "Mentor", Icon: IconMentor },
  { href: "/opensource", label: "Open source", Icon: IconCode },
  { href: "/memory", label: "Memory", Icon: IconMemory },
];

function NavGroup({
  title,
  items,
  path,
}: {
  title: string;
  items: typeof START_NAV;
  path: string;
}) {
  return (
    <div className="nav-group">
      <div className="nav-section">{title}</div>
      {items.map(({ href, label, Icon }) => {
        const active = path === href;
        return (
          <a key={href} href={`#${href}`} className={`nav-link ${active ? "on" : ""}`}>
            <Icon />
            <span>{label}</span>
            {active && (
              <span className="nav-active-chev" aria-hidden="true">
                <IconChevronRight />
              </span>
            )}
          </a>
        );
      })}
    </div>
  );
}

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
  const sectionLabel =
    path === "/mentor" || path === "/opensource" || path === "/memory"
      ? "Tools"
      : path === "/tasks" || path === "/approve"
        ? "Execution"
        : "Workspace";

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

        <NavGroup title="Start" items={START_NAV} path={path} />
        <NavGroup title="Execution" items={EXECUTION_NAV} path={path} />
        <NavGroup title="Tools" items={TOOLS_NAV} path={path} />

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
            <span>{sectionLabel}</span>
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
            : path === "/runs" ? (
              <div>
                <header className="page-head">
                  <p className="page-kicker">History</p>
                  <h1 className="page-title">Recent runs</h1>
                </header>
                <RecentRuns runs={runs} onOpenRun={openRun} limit={50} />
              </div>
            )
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
