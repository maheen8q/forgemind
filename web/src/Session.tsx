import { type FormEvent, useEffect, useState } from "react";
import { api, type RunSummary, type SessionView } from "./api";
import { IconArrowRight, IconTerminal, ProjectSetupDiagram, StatusBadge } from "./icons";
import { RecentRuns } from "./RecentRuns";

const STAGES = ["rulebook", "research", "scrutiny", "repository", "plan"];

export function Session({
  onOpenRun,
  runs = [],
}: {
  onOpenRun: (id: string) => void;
  runs?: RunSummary[];
}) {
  const [sessions, setSessions] = useState<SessionView[]>([]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [name, setName] = useState("");
  const [project, setProject] = useState("");
  const [idea, setIdea] = useState("");
  const [attachId, setAttachId] = useState("");
  const [attachStage, setAttachStage] = useState("rulebook");
  const [stageToRun, setStageToRun] = useState("scrutiny");
  const [stageInput, setStageInput] = useState("");
  const [members, setMembers] = useState("3");
  const [hours, setHours] = useState("12");
  const [replan, setReplan] = useState(false);
  const [target, setTarget] = useState("");
  const [error, setError] = useState("");
  const [note, setNote] = useState("");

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

  async function create(e: FormEvent) {
    e.preventDefault();
    setError("");
    setNote("");
    try {
      const created = await api.createSession({ name, project, idea });
      setName("");
      setProject("");
      setIdea("");
      await load();
      setSelectedId(created.session.id);
      setNote(`Created session "${created.session.name}" (${created.session.project}).`);
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function attach(e: FormEvent) {
    e.preventDefault();
    if (!current) return;
    setError("");
    setNote("");
    try {
      await api.attachRun(current.session.id, { stage: attachStage, run_id: attachId.trim() });
      setAttachId("");
      setNote("Run attached; downstream stale flags recalculated.");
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
      inputs.target = target;
      inputs.question = stageInput;
    } else if (stageToRun === "plan") {
      inputs.goal = stageInput || current.session.idea;
      const cap = Number(members) * Number(hours);
      if (Number.isFinite(cap) && cap > 0) inputs.capacity_hours = cap;
      if (replan || hasExistingPlan) inputs.replan = true;
    }
    try {
      const res = await api.runStage(current.session.id, { stage: stageToRun, inputs });
      setNote(
        `Started ${stageToRun} run ${res.run_id}` +
          (res.input_run_ids.length ? ` using [${res.input_run_ids.join(", ")}]` : ""),
      );
      setStageInput("");
      await load();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  return (
    <div>
      <header className="page-head">
        <p className="page-kicker">Hackathon workspace</p>
        <h1 className="page-title">New hackathon session</h1>
        <p className="page-sub">
          Set up a workspace for your hackathon project and capture your starting idea.
        </p>
      </header>

      <div className="session-split">
        <form className="card" onSubmit={create}>
          <div className="card-header">
            <h2>Session details</h2>
            <p className="card-desc">Give your session a name and a short project key.</p>
          </div>
          <div className="grid-2">
            <label>
              <span>Session name</span>
              <input
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. Spring Hack 2027"
              />
            </label>
            <label>
              <span>Project key</span>
              <input
                required
                value={project}
                onChange={(e) => setProject(e.target.value)}
                placeholder="e.g. flood"
              />
            </label>
          </div>
          <label>
            <span>
              Working idea <em className="opt">(optional)</em>
            </span>
            <textarea
              value={idea}
              onChange={(e) => setIdea(e.target.value)}
              placeholder="What are you thinking of building?"
            />
          </label>
          <button className="primary">
            <span>Create session</span>
            <IconArrowRight />
          </button>
        </form>

        <aside className="guide-card" aria-label="Project setup guide">
          <div className="guide-kicker">
            <IconTerminal />
            <span>Project setup</span>
          </div>
          <h2 className="guide-title">Choose a project key</h2>
          <p className="guide-copy">
            Use a short identifier that’s easy to recognize in runs and tasks.
          </p>
          <div className="example-chip">
            <span className="example-label">Example</span>
            <span className="example-value">flood</span>
          </div>
          <div className="guide-diagram">
            <ProjectSetupDiagram />
          </div>
        </aside>
      </div>

      {error && <p className="error">{error}</p>}
      {note && <p className="notice">{note}</p>}

      <RecentRuns runs={runs} onOpenRun={onOpenRun} />

      {sessions.length > 0 && (
        <div className="card">
          <div className="card-header">
            <h2>Active sessions</h2>
            <p className="card-desc">Switch between saved hackathon sessions.</p>
          </div>
          <div className="tabs">
            {sessions.map((s) => (
              <button
                type="button"
                key={s.session.id}
                className={s.session.id === selectedId ? "on" : ""}
                onClick={() => setSelectedId(s.session.id)}
              >
                {s.session.name} <span className="muted">({s.session.project})</span>
              </button>
            ))}
          </div>
        </div>
      )}

      {current && (
        <>
          <div className="card">
            <div className="row">
              <div>
                <h2>
                  {current.session.name}{" "}
                  <span className="badge">{current.session.project}</span>
                </h2>
                <p className="muted mono" style={{ margin: "2px 0 0" }}>{current.session.id}</p>
              </div>
            </div>
            {current.session.idea && <p style={{ marginTop: 12 }}>{current.session.idea}</p>}

            <h3>Suggested next steps</h3>
            {current.suggestions.length === 0 ? (
              <p className="muted">No suggestions right now.</p>
            ) : (
              <div>
                {current.suggestions.map((sug, i) => (
                  <div key={i} className="suggestion-row">
                    <div>
                      <span className="badge">{sug.stage}</span>{" "}
                      <span>{sug.reason}</span>{" "}
                      {sug.based_on_run_ids.length > 0 && (
                        <span className="muted mono">
                          from {sug.based_on_run_ids.join(", ")}
                        </span>
                      )}
                    </div>
                    {STAGES.includes(sug.stage) && (
                      <button type="button" className="sm" onClick={() => setStageToRun(sug.stage)}>
                        Select {sug.stage}
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}

            <h3>Attached runs</h3>
            {current.runs.length === 0 ? (
              <p className="muted">No runs attached yet.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Stage</th>
                      <th>Run ID</th>
                      <th>Status</th>
                      <th>Inputs</th>
                      <th>Summary / State</th>
                    </tr>
                  </thead>
                  <tbody>
                    {current.runs.map((r) => (
                      <tr key={r.run_id}>
                        <td><span className="badge">{r.stage}</span></td>
                        <td className="mono">
                          <a
                            href={`#/run/${r.run_id}`}
                            onClick={(e) => {
                              e.preventDefault();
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
                            {r.superseded && <span className="badge">superseded</span>}
                          </div>
                        </td>
                        <td className="mono muted">{r.input_run_ids.join(", ") || "—"}</td>
                        <td>
                          {r.stale && r.stale_reason && (
                            <div className="warn-box">{r.stale_reason}</div>
                          )}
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
            )}
          </div>

          <form className="card" onSubmit={startStage}>
            <div className="card-header">
              <h2>Run stage with session context</h2>
              <p className="card-desc">
                Execute the next stage using upstream outputs attached to this session.
              </p>
            </div>
            <div className="tabs">
              {STAGES.map((st) => (
                <button
                  type="button"
                  key={st}
                  className={st === stageToRun ? "on" : ""}
                  onClick={() => setStageToRun(st)}
                >
                  {st}
                </button>
              ))}
            </div>
            {stageToRun === "repository" && (
              <label>
                <span>GitHub URL</span>
                <input
                  required
                  value={target}
                  onChange={(e) => setTarget(e.target.value)}
                  placeholder="https://github.com/owner/repo"
                />
              </label>
            )}
            <label>
              <span>
                {stageToRun === "rulebook"
                  ? "Rulebook text"
                  : stageToRun === "research"
                    ? "Research question"
                    : stageToRun === "repository"
                      ? "Repository question"
                      : stageToRun === "plan"
                        ? "Goal (defaults to session idea)"
                        : "Proposal (defaults to session idea)"}
              </span>
              <textarea
                value={stageInput}
                onChange={(e) => setStageInput(e.target.value)}
                required={
                  stageToRun === "rulebook" ||
                  stageToRun === "research" ||
                  stageToRun === "repository"
                }
              />
            </label>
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
                    min={1}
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
                <span>
                  {hasExistingPlan
                    ? `Replace unfinished tasks and keep done tasks (${Number(members) * Number(hours) || 0}h capacity)`
                    : `Replace unfinished tasks if a plan already exists (${Number(members) * Number(hours) || 0}h capacity)`}
                </span>
              </label>
            )}
            <button className="primary">
              <span>Run {stageToRun}</span>
              <IconArrowRight />
            </button>
          </form>

          <form className="card" onSubmit={attach}>
            <div className="card-header">
              <h2>Attach existing run</h2>
              <p className="card-desc">Link a previously completed run ID into this session.</p>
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
            <button>Attach run</button>
          </form>

          <div className="card">
            <div className="card-header">
              <h2>Cross-run evidence ({current.evidence.length})</h2>
              <p className="card-desc">Quotes, checks, and sources collected across attached runs.</p>
            </div>
            {current.evidence.length === 0 ? (
              <p className="muted">No evidence collected yet.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>ID</th>
                      <th>Run</th>
                      <th>Source</th>
                      <th>Verified</th>
                      <th>Detail</th>
                    </tr>
                  </thead>
                  <tbody>
                    {current.evidence.map((ev, i) => (
                      <tr key={`${ev.run_id}-${ev.id}-${i}`}>
                        <td className="mono">{ev.id}</td>
                        <td className="mono">{ev.run_id}</td>
                        <td className="mono muted">{ev.source}</td>
                        <td>
                          <span className={`badge ${ev.verified ? "succeeded" : "failed"}`}>
                            {ev.verified ? "code-checked" : "unverified"}
                          </span>
                          {ev.support ? (
                            <div className="muted" style={{ marginTop: 4 }}>{ev.support}</div>
                          ) : null}
                        </td>
                        <td>{ev.detail}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
