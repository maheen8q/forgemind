import { type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { api, type RunSummary, type ScrutinyBlocker, type SessionView } from "./api";
import {
  IconArrowRight,
  IconCode,
  IconEye,
  IconFileText,
  IconList,
  IconPlus,
  IconSearch,
  IconShield,
  IconTerminal,
  StatusBadge,
} from "./icons";
import { PdfAttach } from "./PdfAttach";

const STAGES = ["rulebook", "research", "scrutiny", "repository", "plan"];
const UPSTREAM_STAGES: Record<string, string[]> = {
  scrutiny: ["rulebook", "research", "repository"],
  research: ["rulebook", "scrutiny"],
  plan: ["rulebook", "research", "scrutiny", "repository"],
  repository: ["rulebook", "research", "scrutiny", "plan"],
};

interface StageCardSpec {
  id: string;
  title: string;
  desc: string;
  outcome: string;
  Icon: () => ReactNode;
  href?: string;
}

const STAGE_CARDS: StageCardSpec[] = [
  {
    id: "scrutiny",
    title: "Scrutinize an idea",
    desc: "Scope, risks, and trade-offs.",
    outcome: "Feasibility check",
    Icon: IconEye,
  },
  {
    id: "research",
    title: "Research a question",
    desc: "Evidence before you commit.",
    outcome: "Cited findings",
    Icon: IconSearch,
  },
  {
    id: "rulebook",
    title: "Analyze a rulebook",
    desc: "Rules, deadlines, and limits.",
    outcome: "Rules & limits",
    Icon: IconFileText,
  },
  {
    id: "repository",
    title: "Analyze a repository",
    desc: "Code context before planning.",
    outcome: "Repo findings",
    Icon: IconCode,
  },
  {
    id: "plan",
    title: "Plan implementation",
    desc: "Ordered tasks with effort.",
    outcome: "Task plan",
    Icon: IconList,
  },
  {
    id: "fix",
    title: "Prepare a fix",
    desc: "Scope changes in Fix approval.",
    outcome: "Fix proposal",
    Icon: IconShield,
    href: "#/approve",
  },
];

type DrawerMode = "none" | "create" | "profile" | "stage" | "attach";
type ActivityTab = "runs" | "evidence" | "next";

function parseOptionalNumber(raw: string): number | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const val = Number(trimmed);
  return Number.isFinite(val) && val > 0 ? val : null;
}

export function Session({
  onOpenRun,
}: {
  onOpenRun: (id: string) => void;
  runs?: RunSummary[];
}) {
  const [sessions, setSessions] = useState<SessionView[]>([]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [drawer, setDrawer] = useState<DrawerMode>("none");
  const [activityTab, setActivityTab] = useState<ActivityTab>("runs");

  const [name, setName] = useState("");
  const [project, setProject] = useState("");
  const [idea, setIdea] = useState("");
  const [newMembers, setNewMembers] = useState("");
  const [newHours, setNewHours] = useState("");
  const [newDeadline, setNewDeadline] = useState("");
  const [newRepoUrl, setNewRepoUrl] = useState("");

  const [editIdea, setEditIdea] = useState("");
  const [editMembers, setEditMembers] = useState("");
  const [editHours, setEditHours] = useState("");
  const [editDeadline, setEditDeadline] = useState("");
  const [editRepoUrl, setEditRepoUrl] = useState("");

  const [attachId, setAttachId] = useState("");
  const [attachStage, setAttachStage] = useState("rulebook");

  const [stageToRun, setStageToRun] = useState("scrutiny");
  const [stageInput, setStageInput] = useState("");
  const [members, setMembers] = useState("3");
  const [hours, setHours] = useState("12");
  const [replan, setReplan] = useState(false);
  const [allowInFlight, setAllowInFlight] = useState(false);
  const [target, setTarget] = useState("");

  const [error, setError] = useState("");
  const [note, setNote] = useState("");

  const drawerRef = useRef<HTMLDivElement>(null);
  const gridRef = useRef<HTMLElement>(null);
  const activityRef = useRef<HTMLElement>(null);

  const load = () =>
    api.sessions().then(
      (list) => {
        setSessions(list);
        setSelectedId((cur) =>
          cur && list.some((s) => s.session.id === cur) ? cur : (list[0]?.session.id ?? ""),
        );
      },
      (e) => setError(e.message),
    );

  useEffect(() => {
    load();
  }, []);

  const current = sessions.find((s) => s.session.id === selectedId) ?? null;
  const hasExistingPlan = current?.latest_by_stage.plan?.status === "succeeded";
  const hasRunningRuns = Boolean(
    current?.runs.some((r) => r.status === "queued" || r.status === "running"),
  );
  const inFlightUpstream = (current?.runs ?? []).filter(
    (r) =>
      (UPSTREAM_STAGES[stageToRun] ?? []).includes(r.stage) &&
      (r.status === "queued" || r.status === "running"),
  );

  useEffect(() => {
    setAllowInFlight(false);
  }, [stageToRun, selectedId]);

  useEffect(() => {
    if (!hasRunningRuns) return;
    const timer = setInterval(load, 2500);
    return () => clearInterval(timer);
  }, [hasRunningRuns]);

  const capacity =
    Number(members) > 0 && Number(hours) > 0 ? Number(members) * Number(hours) : 0;

  useEffect(() => {
    if (!current) return;
    const s = current.session;
    setEditIdea(s.idea ?? "");
    setEditMembers(s.members != null ? String(s.members) : "");
    setEditHours(s.hours != null ? String(s.hours) : "");
    setEditDeadline(s.deadline ?? "");
    setEditRepoUrl(s.repo_url ?? "");
    setMembers(s.members != null ? String(s.members) : "3");
    setHours(s.hours != null ? String(s.hours) : "12");
    setTarget(s.repo_url ?? "");
  }, [
    current?.session.id,
    current?.session.idea,
    current?.session.members,
    current?.session.hours,
    current?.session.deadline,
    current?.session.repo_url,
  ]);

  function openDrawer(mode: DrawerMode) {
    setError("");
    setDrawer((cur) => (cur === mode && mode !== "stage" ? "none" : mode));
    requestAnimationFrame(() => {
      drawerRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  }

  function handleSelectStage(card: StageCardSpec) {
    if (card.href) {
      window.location.hash = card.href.slice(1);
      return;
    }
    setStageToRun(card.id);
    setError("");
    if (!current) {
      setDrawer("create");
    } else {
      setDrawer("stage");
    }
    requestAnimationFrame(() => {
      drawerRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  }

  async function create(e: FormEvent) {
    e.preventDefault();
    setError("");
    setNote("");
    try {
      const created = await api.createSession({
        name,
        project,
        idea,
        members: parseOptionalNumber(newMembers),
        hours: parseOptionalNumber(newHours),
        deadline: newDeadline.trim(),
        repo_url: newRepoUrl.trim(),
      });
      setName("");
      setProject("");
      setIdea("");
      setNewMembers("");
      setNewHours("");
      setNewDeadline("");
      setNewRepoUrl("");
      await load();
      setSelectedId(created.session.id);
      setDrawer("none");
      setNote(`Created "${created.session.name}".`);
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function saveProfile(e: FormEvent) {
    e.preventDefault();
    if (!current) return;
    setError("");
    setNote("");
    try {
      await api.updateSession(current.session.id, {
        idea: editIdea,
        members: parseOptionalNumber(editMembers),
        hours: parseOptionalNumber(editHours),
        deadline: editDeadline.trim(),
        repo_url: editRepoUrl.trim(),
      });
      await load();
      setDrawer("none");
      setNote("Profile saved.");
    } catch (err) {
      setError((err as Error).message);
    }
  }

  function sendBlockerToMentor(blocker: ScrutinyBlocker) {
    if (!current) return;
    const contextLines = [
      `Scrutiny run: ${blocker.run_id} (${blocker.severity})`,
      current.session.idea ? `Idea: ${current.session.idea}` : "",
      blocker.claim ? `Concern: ${blocker.claim}` : "",
      blocker.action ? `Suggested action: ${blocker.action}` : "",
    ].filter(Boolean);
    sessionStorage.setItem(
      "forgemind-mentor-prefill",
      JSON.stringify({
        topic: blocker.title,
        context: contextLines.join("\n"),
        project: current.session.project,
      }),
    );
    window.location.hash = "/mentor";
  }

  async function attach(e: FormEvent) {
    e.preventDefault();
    if (!current) return;
    setError("");
    setNote("");
    try {
      await api.attachRun(current.session.id, { stage: attachStage, run_id: attachId.trim() });
      setAttachId("");
      setDrawer("none");
      setActivityTab("runs");
      setNote("Run attached.");
      await load();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function startStage(e: FormEvent) {
    e.preventDefault();
    if (!current) return;
    setError("");
    setNote("");
    const inputs: Record<string, unknown> = { project: current.session.project };
    if (stageToRun === "rulebook") {
      inputs.rulebook = stageInput;
      if (current.session.idea) inputs.idea = current.session.idea;
    } else if (stageToRun === "research") {
      inputs.question = stageInput;
    } else if (stageToRun === "scrutiny") {
      inputs.proposal = stageInput || current.session.idea;
      inputs.members = Number(members);
      inputs.hours = Number(hours);
    } else if (stageToRun === "repository") {
      inputs.target = target.trim() || current.session.repo_url || "";
      inputs.question = stageInput;
    } else if (stageToRun === "plan") {
      inputs.goal = stageInput || current.session.idea;
      if (capacity > 0) inputs.capacity_hours = capacity;
      if (replan || hasExistingPlan) inputs.replan = true;
    }
    try {
      const res = await api.runStage(current.session.id, {
        stage: stageToRun,
        inputs,
        ...(allowInFlight ? { allow_in_flight: true } : {}),
      });
      setNote(`Started ${stageToRun} · ${res.run_id}`);
      setStageInput("");
      setDrawer("none");
      setActivityTab("runs");
      await load();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  const nextSuggested = current?.suggestions.find((s) => STAGES.includes(s.stage))?.stage;
  const heroSubtitle = current
    ? current.session.idea
      ? current.session.idea.length > 110
        ? `${current.session.idea.slice(0, 107)}…`
        : current.session.idea
      : "Pick a stage below using your session context."
    : "Set up a session once and run stages with shared context.";

  const hasActivity = Boolean(
    current &&
      (current.runs.length > 0 ||
        current.evidence.length > 0 ||
        current.suggestions.length > 0 ||
        current.scrutiny_blockers.length > 0),
  );

  function stageState(stageId: string): { label: string; cls: string } | null {
    const run = current?.latest_by_stage[stageId];
    if (!run) return null;
    if (run.status === "queued" || run.status === "running") {
      return { label: run.status, cls: "running" };
    }
    if (run.stale) return { label: "stale", cls: "stale" };
    if (run.status === "succeeded") return { label: "done", cls: "ok" };
    if (run.status === "failed") return { label: "failed", cls: "" };
    return null;
  }

  return (
    <div>
      {/* Hero Banner */}
      <section className="session-hero">
        <div>
          <p className="hero-kicker">
            {current
              ? `ForgeMind / ${current.session.project}`
              : "ForgeMind / Hackathon session"}
          </p>
          <h1 className="hero-title">
            {current ? current.session.name : "What are you building?"}
          </h1>
          <p className="hero-sub">{heroSubtitle}</p>
          <div className="hero-actions">
            {current ? (
              <>
                <button
                  type="button"
                  className="hero-cta"
                  onClick={() => {
                    const targetStage = nextSuggested ?? "scrutiny";
                    setStageToRun(targetStage);
                    openDrawer("stage");
                  }}
                >
                  <span>Run {nextSuggested ?? "scrutiny"}</span>
                  <IconArrowRight />
                </button>
                <button
                  type="button"
                  className="hero-ghost"
                  onClick={() => openDrawer("profile")}
                >
                  Edit profile
                </button>
              </>
            ) : (
              <button
                type="button"
                className="hero-cta"
                onClick={() => openDrawer("create")}
              >
                <span>Set up a hackathon session</span>
                <IconArrowRight />
              </button>
            )}
          </div>
        </div>

        <div className="hero-steps" aria-label="Session steps">
          <button
            type="button"
            className="hero-step"
            onClick={() => openDrawer(current ? "profile" : "create")}
          >
            <span className="hero-step-icon"><IconTerminal /></span>
            <span className="hero-step-copy">
              <strong>{current ? "Session profile" : "Create session"}</strong>
              <span>Name, key, team capacity</span>
            </span>
            <span className="hero-step-num">01</span>
          </button>
          <button
            type="button"
            className="hero-step"
            onClick={() => gridRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })}
          >
            <span className="hero-step-icon"><IconFileText /></span>
            <span className="hero-step-copy">
              <strong>Choose a stage</strong>
              <span>Rulebook through task plan</span>
            </span>
            <span className="hero-step-num">02</span>
          </button>
          <button
            type="button"
            className="hero-step"
            onClick={() => {
              if (current) {
                setActivityTab("runs");
                activityRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
              } else {
                window.location.hash = "/runs";
              }
            }}
          >
            <span className="hero-step-icon"><IconList /></span>
            <span className="hero-step-copy">
              <strong>Review outputs</strong>
              <span>Runs, checks, and evidence</span>
            </span>
            <span className="hero-step-num">03</span>
          </button>
        </div>
      </section>

      {/* Compact session switcher strip */}
      {sessions.length > 0 && (
        <div className="session-bar">
          <div className="session-tabs" role="tablist" aria-label="Saved sessions">
            {sessions.map((s) => (
              <button
                type="button"
                role="tab"
                aria-selected={s.session.id === selectedId}
                key={s.session.id}
                className={`session-tab ${s.session.id === selectedId ? "on" : ""}`}
                onClick={() => {
                  setSelectedId(s.session.id);
                  setError("");
                }}
              >
                <span>{s.session.name}</span>{" "}
                <span className="session-tab-key">{s.session.project}</span>
              </button>
            ))}
          </div>

          <div className="session-meta">
            {current?.session.members != null && current?.session.hours != null && (
              <span>
                {current.session.members} × {current.session.hours}h ={" "}
                {current.session.members * current.session.hours}h
              </span>
            )}
            {current?.session.deadline && (
              <>
                <span className="meta-sep" aria-hidden="true">·</span>
                <span>Due {current.session.deadline}</span>
              </>
            )}
            <button
              type="button"
              className="sm"
              onClick={() => openDrawer("create")}
            >
              <IconPlus />
              <span>New</span>
            </button>
          </div>
        </div>
      )}

      {error && <p className="error">{error}</p>}
      {note && <p className="notice">{note}</p>}

      {/* Contextual drawer (opens inline on click) */}
      <div ref={drawerRef}>
        {drawer === "create" && (
          <form className="drawer-card" onSubmit={create}>
            <div className="drawer-head">
              <h3>New session</h3>
              <button type="button" className="text-btn" onClick={() => setDrawer("none")}>
                Close
              </button>
            </div>
            <div className="grid-2">
              <label>
                <span>Session name</span>
                <input
                  required
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Spring Hack 2027"
                />
              </label>
              <label>
                <span>Project key</span>
                <input
                  required
                  value={project}
                  onChange={(e) => setProject(e.target.value)}
                  placeholder="flood"
                />
              </label>
            </div>
            <div style={{ marginBottom: 14 }}>
              <div className="field-head" style={{ marginBottom: 6 }}>
                <label htmlFor="session-new-idea" style={{ margin: 0 }}>
                  <span>Idea <em className="opt">(optional)</em></span>
                </label>
                <PdfAttach
                  onExtract={(doc) =>
                    setIdea((prev) => (prev.trim() ? `${prev.trim()}\n\n${doc.text}` : doc.text))
                  }
                />
              </div>
              <textarea
                id="session-new-idea"
                value={idea}
                onChange={(e) => setIdea(e.target.value)}
                placeholder="One or two sentences on what you're building"
                style={{ minHeight: 72 }}
              />
            </div>
            <div className="grid-2">
              <label>
                <span>Team size <em className="opt">(optional)</em></span>
                <input
                  type="number"
                  min={1}
                  max={100}
                  value={newMembers}
                  onChange={(e) => setNewMembers(e.target.value)}
                  placeholder="3"
                />
              </label>
              <label>
                <span>Hours per person <em className="opt">(optional)</em></span>
                <input
                  type="number"
                  min={0.5}
                  max={1000}
                  step="0.5"
                  value={newHours}
                  onChange={(e) => setNewHours(e.target.value)}
                  placeholder="12"
                />
              </label>
            </div>
            <div className="grid-2">
              <label>
                <span>Deadline <em className="opt">(optional)</em></span>
                <input
                  value={newDeadline}
                  onChange={(e) => setNewDeadline(e.target.value)}
                  placeholder="Sun 14:00"
                />
              </label>
              <label>
                <span>Repo URL <em className="opt">(optional)</em></span>
                <input
                  value={newRepoUrl}
                  onChange={(e) => setNewRepoUrl(e.target.value)}
                  placeholder="https://github.com/owner/repo"
                />
              </label>
            </div>
            <div className="actions">
              <button className="primary">
                <span>Create session</span>
                <IconArrowRight />
              </button>
              <button type="button" onClick={() => setDrawer("none")}>Cancel</button>
            </div>
          </form>
        )}

        {drawer === "profile" && current && (
          <form className="drawer-card" onSubmit={saveProfile}>
            <div className="drawer-head">
              <h3>Session profile</h3>
              <button type="button" className="text-btn" onClick={() => setDrawer("none")}>
                Close
              </button>
            </div>
            <div style={{ marginBottom: 14 }}>
              <div className="field-head" style={{ marginBottom: 6 }}>
                <label htmlFor="session-edit-idea" style={{ margin: 0 }}>
                  <span>Idea</span>
                </label>
                <PdfAttach
                  onExtract={(doc) =>
                    setEditIdea((prev) => (prev.trim() ? `${prev.trim()}\n\n${doc.text}` : doc.text))
                  }
                />
              </div>
              <textarea
                id="session-edit-idea"
                value={editIdea}
                onChange={(e) => setEditIdea(e.target.value)}
                placeholder="What are you building?"
                style={{ minHeight: 72 }}
              />
            </div>
            <div className="grid-2">
              <label>
                <span>Team size</span>
                <input
                  type="number"
                  min={1}
                  max={100}
                  value={editMembers}
                  onChange={(e) => setEditMembers(e.target.value)}
                  placeholder="3"
                />
              </label>
              <label>
                <span>Hours per person</span>
                <input
                  type="number"
                  min={0.5}
                  max={1000}
                  step="0.5"
                  value={editHours}
                  onChange={(e) => setEditHours(e.target.value)}
                  placeholder="12"
                />
              </label>
            </div>
            <div className="grid-2">
              <label>
                <span>Deadline</span>
                <input
                  value={editDeadline}
                  onChange={(e) => setEditDeadline(e.target.value)}
                  placeholder="Sun 14:00"
                />
              </label>
              <label>
                <span>Repo URL</span>
                <input
                  value={editRepoUrl}
                  onChange={(e) => setEditRepoUrl(e.target.value)}
                  placeholder="https://github.com/owner/repo"
                />
              </label>
            </div>
            <div className="actions">
              <button type="submit" className="primary">Save profile</button>
              <button type="button" onClick={() => setDrawer("none")}>Cancel</button>
            </div>
          </form>
        )}

        {drawer === "stage" && current && (
          <form className="drawer-card" onSubmit={startStage}>
            <div className="drawer-head">
              <h3>Run {stageToRun}</h3>
              <button type="button" className="text-btn" onClick={() => setDrawer("none")}>
                Close
              </button>
            </div>
            {stageToRun === "repository" && (
              <label>
                <span>GitHub URL</span>
                <input
                  required={!current.session.repo_url}
                  value={target}
                  onChange={(e) => setTarget(e.target.value)}
                  placeholder={current.session.repo_url || "https://github.com/owner/repo"}
                />
              </label>
            )}
            <div style={{ marginBottom: 14 }}>
              <div className="field-head" style={{ marginBottom: 6 }}>
                <label htmlFor="session-stage-input" style={{ margin: 0 }}>
                  <span>
                    {stageToRun === "rulebook"
                      ? "Rulebook text"
                      : stageToRun === "research"
                        ? "Question"
                        : stageToRun === "repository"
                          ? "Question"
                          : stageToRun === "plan"
                            ? "Goal"
                            : "Proposal"}
                  </span>
                </label>
                {stageToRun !== "repository" && (
                  <PdfAttach
                    onExtract={(doc) =>
                      setStageInput((prev) => (prev.trim() ? `${prev.trim()}\n\n${doc.text}` : doc.text))
                    }
                  />
                )}
              </div>
              <textarea
                id="session-stage-input"
                value={stageInput}
                onChange={(e) => setStageInput(e.target.value)}
                required={
                  stageToRun === "rulebook" ||
                  stageToRun === "research" ||
                  stageToRun === "repository"
                }
                placeholder={
                  stageToRun === "plan" || stageToRun === "scrutiny"
                    ? "Defaults to session idea"
                    : undefined
                }
                style={{ minHeight: 84 }}
              />
            </div>
            {(stageToRun === "scrutiny" || stageToRun === "plan") && (
              <div className="grid-2">
                <label>
                  <span>Team size</span>
                  <input
                    type="number"
                    min={1}
                    value={members}
                    onChange={(e) => setMembers(e.target.value)}
                  />
                </label>
                <label>
                  <span>Hours per person</span>
                  <input
                    type="number"
                    min={0.5}
                    step="0.5"
                    value={hours}
                    onChange={(e) => setHours(e.target.value)}
                  />
                </label>
              </div>
            )}
            {stageToRun === "plan" && (
              <label className="check-row">
                <input
                  type="checkbox"
                  checked={replan || Boolean(hasExistingPlan)}
                  disabled={Boolean(hasExistingPlan)}
                  onChange={(e) => setReplan(e.target.checked)}
                />
                <span>Keep done tasks on replan ({capacity}h)</span>
              </label>
            )}
            {inFlightUpstream.length > 0 && (
              <>
                <div className="warn-box">
                  Waiting on: {inFlightUpstream.map((r) => `${r.stage} (${r.run_id})`).join(", ")}
                </div>
                <label className="check-row">
                  <input
                    type="checkbox"
                    checked={allowInFlight}
                    onChange={(e) => setAllowInFlight(e.target.checked)}
                  />
                  <span>Run anyway without waiting</span>
                </label>
              </>
            )}
            <div className="actions">
              <button
                className="primary"
                disabled={inFlightUpstream.length > 0 && !allowInFlight}
              >
                <span>Start {stageToRun}</span>
                <IconArrowRight />
              </button>
              <button type="button" onClick={() => setDrawer("none")}>Cancel</button>
            </div>
          </form>
        )}

        {drawer === "attach" && current && (
          <form className="drawer-card" onSubmit={attach}>
            <div className="drawer-head">
              <h3>Attach existing run</h3>
              <button type="button" className="text-btn" onClick={() => setDrawer("none")}>
                Close
              </button>
            </div>
            <div className="grid-2">
              <label>
                <span>Stage</span>
                <select value={attachStage} onChange={(e) => setAttachStage(e.target.value)}>
                  {[...STAGES, "fix"].map((s) => (
                    <option key={s}>{s}</option>
                  ))}
                </select>
              </label>
              <label>
                <span>Run ID</span>
                <input
                  required
                  value={attachId}
                  onChange={(e) => setAttachId(e.target.value)}
                  placeholder="Paste run ID"
                />
              </label>
            </div>
            <div className="actions">
              <button className="primary">Attach</button>
              <button type="button" onClick={() => setDrawer("none")}>Cancel</button>
            </div>
          </form>
        )}
      </div>

      {/* 3x2 Workflow Grid */}
      <section ref={gridRef} aria-label="Choose a workflow">
        <div className="grid-head">
          <div>
            <h2 className="grid-title">Choose a workflow</h2>
            <p className="grid-sub">Start with the outcome you need.</p>
          </div>
          {current && (
            <button
              type="button"
              className="text-btn"
              onClick={() => openDrawer("attach")}
            >
              Attach existing run
            </button>
          )}
        </div>

        <div className="workflow-grid">
          {STAGE_CARDS.map((card) => {
            const Icon = card.Icon;
            const st = stageState(card.id);
            const isSelected = drawer === "stage" && stageToRun === card.id;
            return (
              <button
                type="button"
                key={card.id}
                className={`wf-card ${isSelected ? "on" : ""}`}
                onClick={() => handleSelectStage(card)}
              >
                <div className="wf-card-top">
                  <span className="wf-icon"><Icon /></span>
                  <span className="wf-arrow"><IconArrowRight /></span>
                </div>
                <h3 className="wf-title">{card.title}</h3>
                <p className="wf-desc">{card.desc}</p>
                <div className="wf-foot">
                  <span>{card.outcome}</span>
                  {st && <span className={`wf-state ${st.cls}`}>{st.label}</span>}
                </div>
              </button>
            );
          })}
        </div>
      </section>

      {/* Session Activity (shown when session has runs, evidence, or suggestions) */}
      {current && hasActivity && (
        <section ref={activityRef} className="drawer-card" style={{ marginTop: 8 }}>
          <div className="drawer-head" style={{ marginBottom: 14 }}>
            <div className="tabs" style={{ marginBottom: 0 }}>
              <button
                type="button"
                className={activityTab === "runs" ? "on" : ""}
                onClick={() => setActivityTab("runs")}
              >
                Runs ({current.runs.length})
              </button>
              <button
                type="button"
                className={activityTab === "evidence" ? "on" : ""}
                onClick={() => setActivityTab("evidence")}
              >
                Evidence ({current.evidence.length})
              </button>
              <button
                type="button"
                className={activityTab === "next" ? "on" : ""}
                onClick={() => setActivityTab("next")}
              >
                Next ({current.suggestions.length + current.scrutiny_blockers.length})
              </button>
            </div>
          </div>

          {activityTab === "runs" && (
            current.runs.length === 0 ? (
              <p className="muted" style={{ margin: 0 }}>No runs attached yet.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Stage</th>
                      <th>Run</th>
                      <th>Status</th>
                      <th>Summary</th>
                    </tr>
                  </thead>
                  <tbody>
                    {current.runs.map((r) => (
                      <tr
                        key={r.run_id}
                        className="clickable"
                        onClick={() => onOpenRun(r.run_id)}
                      >
                        <td><span className="mono">{r.stage}</span></td>
                        <td className="mono">
                          <a
                            href={`#/run/${r.run_id}`}
                            onClick={(e) => {
                              e.preventDefault();
                              e.stopPropagation();
                              onOpenRun(r.run_id);
                            }}
                          >
                            {r.run_id}
                          </a>
                        </td>
                        <td>
                          <div className="actions">
                            <StatusBadge status={r.status} />
                            {r.stale && <span className="badge stale">stale</span>}
                          </div>
                        </td>
                        <td className="result-cell">
                          {r.error ? (
                            <span style={{ color: "var(--err)" }}>{r.error}</span>
                          ) : (
                            r.summary ?? "—"
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )
          )}

          {activityTab === "evidence" && (
            current.evidence.length === 0 ? (
              <p className="muted" style={{ margin: 0 }}>No evidence collected yet.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>ID</th>
                      <th>Source</th>
                      <th>Check</th>
                      <th>Detail</th>
                    </tr>
                  </thead>
                  <tbody>
                    {current.evidence.map((ev, i) => (
                      <tr key={`${ev.run_id}-${ev.id}-${i}`}>
                        <td className="mono">{ev.id}</td>
                        <td className="mono muted">{ev.source}</td>
                        <td className="mono" style={{ color: ev.verified ? "var(--ok)" : "var(--err)" }}>
                          {ev.verified ? "verified" : "unverified"}
                        </td>
                        <td>{ev.detail}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )
          )}

          {activityTab === "next" && (
            <div>
              {current.suggestions.map((sug, i) => (
                <div key={i} className="suggestion-row">
                  <div>
                    <strong className="mono" style={{ marginRight: 8 }}>{sug.stage}</strong>
                    <span>{sug.reason}</span>
                  </div>
                  {STAGES.includes(sug.stage) && (
                    <button
                      type="button"
                      className="sm"
                      onClick={() => {
                        setStageToRun(sug.stage);
                        openDrawer("stage");
                      }}
                    >
                      Run {sug.stage}
                    </button>
                  )}
                </div>
              ))}
              {current.scrutiny_blockers.map((b, i) => (
                <div key={`${b.run_id}-${b.title}-${i}`} className="suggestion-row">
                  <div>
                    <strong style={{ marginRight: 8, color: b.severity === "blocker" ? "var(--err)" : "var(--warn)" }}>
                      {b.severity}
                    </strong>
                    <span>{b.title}</span>
                  </div>
                  <button
                    type="button"
                    className="sm"
                    onClick={() => sendBlockerToMentor(b)}
                  >
                    Mentor
                  </button>
                </div>
              ))}
              {current.suggestions.length === 0 && current.scrutiny_blockers.length === 0 && (
                <p className="muted" style={{ margin: 0 }}>Nothing pending.</p>
              )}
            </div>
          )}
        </section>
      )}

      {/* Quiet bottom links matching reference */}
      <footer className="session-footer">
        <span>Looking for guidance or an open-source plan?</span>
        <div className="footer-links">
          <a href="#/mentor" className="footer-link">
            <span>Open Mentor</span>
            <IconArrowRight />
          </a>
          <a href="#/opensource" className="footer-link">
            <span>Open source</span>
            <IconArrowRight />
          </a>
        </div>
      </footer>
    </div>
  );
}
