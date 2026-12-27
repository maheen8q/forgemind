import { type FormEvent, useEffect, useState } from "react";
import { api, type Run } from "./api";

export function Mentor() {
  const [topic, setTopic] = useState("");
  const [context, setContext] = useState("");
  const [project, setProject] = useState("");
  const [activeId, setActiveId] = useState<string>("");
  const [questionRun, setQuestionRun] = useState<Run | null>(null);
  const [feedbackRun, setFeedbackRun] = useState<Run | null>(null);
  const [answer, setAnswer] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function waitForRun(id: string): Promise<Run> {
    for (let i = 0; i < 60; i++) {
      const r = await api.run(id);
      if (r.status !== "queued" && r.status !== "running") return r;
      await new Promise((ok) => setTimeout(ok, 500));
    }
    throw new Error("Timed out waiting for mentor run");
  }

  useEffect(() => {
    api.runs().then((list) => {
      const latest = list.find((r) => r.workflow === "mentor" && r.status === "succeeded");
      if (latest) {
        api.run(latest.id).then((r) => {
          if (r.record?.stage === "question") { setActiveId(r.id); setQuestionRun(r); }
          else if (r.record?.stage === "feedback") setFeedbackRun(r);
        }, () => {});
      }
    }, () => {});
  }, []);

  async function ask(e: FormEvent) {
    e.preventDefault();
    setError(""); setBusy(true); setFeedbackRun(null); setAnswer("");
    try {
      const { run_id } = await api.start("mentor", {
        topic, context, ...(project ? { project } : {}),
      });
      const done = await waitForRun(run_id);
      if (done.status !== "succeeded") throw new Error(done.error ?? "mentor run failed");
      setActiveId(done.id);
      setQuestionRun(done);
    } catch (err) {
      setError((err as Error).message);
    } finally { setBusy(false); }
  }

  async function submitAnswer(e: FormEvent) {
    e.preventDefault();
    if (!activeId) return;
    setError(""); setBusy(true);
    try {
      const { run_id } = await api.start("mentor", {
        question_run_id: activeId, user_answer: answer,
      });
      const done = await waitForRun(run_id);
      if (done.status !== "succeeded") throw new Error(done.error ?? "feedback run failed");
      setFeedbackRun(done);
    } catch (err) {
      setError((err as Error).message);
    } finally { setBusy(false); }
  }

  const fb = feedbackRun?.record?.feedback;

  return (
    <div>
      <form className="card" onSubmit={ask}>
        <h2>Mentor — Stage 1: Question</h2>
        <p className="muted">No reference answer or explanation is generated until you submit your own attempt. No web search.</p>
        <div className="grid-2">
          <label><span>Topic or concept</span>
            <input required value={topic} onChange={(e) => setTopic(e.target.value)}
                   placeholder="e.g. SQLite transactions vs WAL" /></label>
          <label><span>Project (optional)</span>
            <input value={project} onChange={(e) => setProject(e.target.value)} /></label>
        </div>
        <label><span>Context (optional repo or session notes)</span>
          <textarea value={context} onChange={(e) => setContext(e.target.value)} /></label>
        <button className="primary" disabled={busy}>{busy ? "Working…" : "Ask me a question"}</button>
      </form>

      {error && <p className="error">{error}</p>}

      {questionRun?.record && (
        <form className="card" onSubmit={submitAnswer}>
          <h2>Question <span className="badge">{questionRun.record.focus}</span></h2>
          <p className="muted mono">{questionRun.id}</p>
          <p><strong>{questionRun.record.question}</strong></p>
          {questionRun.record.hint && <p className="muted"><em>Hint: {questionRun.record.hint}</em></p>}
          <label><span>Your answer</span>
            <textarea required value={answer} onChange={(e) => setAnswer(e.target.value)}
                      placeholder="Explain your reasoning before requesting feedback…" /></label>
          <button className="primary" disabled={busy}>{busy ? "Evaluating…" : "Submit answer for feedback"}</button>
        </form>
      )}

      {fb && feedbackRun && (
        <div className="card">
          <h2>Feedback <span className={`badge ${fb.assessment}`}>{fb.assessment}</span></h2>
          <p className="muted mono">{feedbackRun.id}</p>
          {fb.what_you_got_right.length > 0 && (
            <><h3>What you got right</h3><ul>{fb.what_you_got_right.map((x, i) => <li key={i}>{x}</li>)}</ul></>
          )}
          {fb.gaps.length > 0 && (
            <><h3>Gaps to address</h3><ul>{fb.gaps.map((x, i) => <li key={i}>{x}</li>)}</ul></>
          )}
          <h3>Explanation</h3>
          <p>{fb.explanation}</p>
          <h3>Follow-up</h3>
          <p>{fb.follow_up}</p>
        </div>
      )}
    </div>
  );
}
