import { useEffect, useState } from "react";
import { api, type TaskItem } from "./api";

export function Tasks() {
  const [projects, setProjects] = useState<string[]>([]);
  const [project, setProject] = useState("");
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    api.taskProjects().then((ps) => {
      setProjects(ps);
      if (ps.length > 0) setProject((cur) => cur || ps[0]);
    }, (e) => setError(e.message));
  }, []);

  const loadTasks = (p: string) =>
    p ? api.tasks(p).then(setTasks, (e) => setError(e.message)) : Promise.resolve();

  useEffect(() => { loadTasks(project); }, [project]);

  async function setStatus(id: number, status: TaskItem["status"]) {
    setError("");
    try {
      await api.setTaskStatus(id, status);
      await loadTasks(project);
    } catch (e) { setError((e as Error).message); }
  }

  const doneIds = new Set(tasks.filter((t) => t.status === "done").map((t) => t.id));
  const totalHours = tasks.reduce((sum, t) => sum + (t.hours ?? 0), 0);

  return (
    <div>
      <div className="card">
        <h2>Tasks & dependencies</h2>
        {projects.length === 0 ? (
          <p className="muted">No plans saved yet. Run the Plan workflow from New run or a session.</p>
        ) : (
          <div className="tabs">
            {projects.map((p) => (
              <button type="button" key={p} className={p === project ? "on" : ""}
                      onClick={() => setProject(p)}>{p}</button>
            ))}
          </div>
        )}
        {totalHours > 0 && <p className="muted">Total estimated hours: <strong>{totalHours}h</strong></p>}
        {error && <p className="error">{error}</p>}
      </div>

      {tasks.length > 0 && (
        <div className="card">
          <div className="table-wrap">
            <table>
              <thead>
                <tr><th>ID</th><th>Task</th><th>Deps</th><th>Hours</th><th>Status</th><th>Update</th></tr>
              </thead>
              <tbody>
                {tasks.map((t) => {
                  const ready = t.status === "todo" && t.depends_on.every((d) => doneIds.has(d));
                  return (
                    <tr key={t.id}>
                      <td className="mono">{t.id}</td>
                      <td>
                        <strong>{t.title}</strong>{" "}
                        {ready && <span className="badge ok">ready</span>}
                        <div className="muted">Done when: {t.acceptance}</div>
                      </td>
                      <td className="mono muted">{t.depends_on.length ? t.depends_on.join(", ") : "—"}</td>
                      <td className="mono">{t.hours != null ? `${t.hours}h` : "—"}</td>
                      <td><span className={`badge ${t.status}`}>{t.status}</span></td>
                      <td className="actions">
                        {(["todo", "doing", "done"] as const).map((st) => (
                          <button key={st} className="sm" disabled={t.status === st}
                                  onClick={() => setStatus(t.id, st)}>{st}</button>
                        ))}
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
