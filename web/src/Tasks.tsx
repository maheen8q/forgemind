import { useEffect, useState } from "react";
import { api, type TaskItem } from "./api";
import { StatusBadge } from "./icons";

export function Tasks() {
  const [projects, setProjects] = useState<string[]>([]);
  const [project, setProject] = useState("");
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    api.taskProjects().then(
      (ps) => {
        setProjects(ps);
        if (ps.length > 0) setProject((cur) => cur || ps[0]);
      },
      (e) => setError(e.message),
    );
  }, []);

  const loadTasks = (p: string) =>
    p ? api.tasks(p).then(setTasks, (e) => setError(e.message)) : Promise.resolve();

  useEffect(() => {
    loadTasks(project);
  }, [project]);

  async function setStatus(id: number, status: TaskItem["status"]) {
    setError("");
    try {
      await api.setTaskStatus(id, status);
      await loadTasks(project);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const doneIds = new Set(tasks.filter((t) => t.status === "done").map((t) => t.id));
  const totalHours = tasks.reduce((sum, t) => sum + (t.hours ?? 0), 0);

  return (
    <div>
      <header className="page-head">
        <p className="page-kicker">Execution board</p>
        <h1 className="page-title">Tasks & dependencies</h1>
        <p className="page-sub">
          Track planned tasks, dependency readiness, and estimated person-hours by project.
        </p>
      </header>

      <div className="card">
        <div className="row">
          <div>
            <h2>Project plans</h2>
            {totalHours > 0 && (
              <p className="card-desc">
                Total estimated effort: <strong className="mono">{totalHours}h</strong>
              </p>
            )}
          </div>
        </div>
        {projects.length === 0 ? (
          <p className="muted" style={{ marginBottom: 0 }}>
            No plans saved yet. Run the Plan workflow from New run or a session.
          </p>
        ) : (
          <div className="tabs" style={{ marginTop: 14, marginBottom: 0 }}>
            {projects.map((p) => (
              <button
                type="button"
                key={p}
                className={p === project ? "on" : ""}
                onClick={() => setProject(p)}
              >
                {p}
              </button>
            ))}
          </div>
        )}
        {error && <p className="error">{error}</p>}
      </div>

      {tasks.length > 0 && (
        <div className="table-card">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Task</th>
                  <th>Deps</th>
                  <th>Hours</th>
                  <th>Status</th>
                  <th>Update</th>
                </tr>
              </thead>
              <tbody>
                {tasks.map((t) => {
                  const ready =
                    t.status === "todo" && t.depends_on.every((d) => doneIds.has(d));
                  return (
                    <tr key={t.id}>
                      <td className="mono">{t.id}</td>
                      <td>
                        <strong>{t.title}</strong>{" "}
                        {ready && <span className="badge ok">ready</span>}
                        <div className="muted" style={{ marginTop: 2 }}>
                          Done when: {t.acceptance}
                        </div>
                      </td>
                      <td className="mono muted">
                        {t.depends_on.length ? t.depends_on.join(", ") : "—"}
                      </td>
                      <td className="mono">{t.hours != null ? `${t.hours}h` : "—"}</td>
                      <td>
                        <StatusBadge status={t.status} />
                      </td>
                      <td>
                        <div className="actions">
                          {(["todo", "doing", "done"] as const).map((st) => (
                            <button
                              key={st}
                              className="sm"
                              disabled={t.status === st}
                              onClick={() => setStatus(t.id, st)}
                            >
                              {st}
                            </button>
                          ))}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
