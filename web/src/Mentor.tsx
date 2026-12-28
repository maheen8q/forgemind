import { type FormEvent, useEffect, useState } from "react";
import { api, type Run } from "./api";
import { IconArrowRight } from "./icons";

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
    try {
      const raw = sessionStorage.getItem("forgemind-mentor-prefill");
      if (raw) {
        sessionStorage.removeItem("forgemind-mentor-prefill");
        const prefill = JSON.parse(raw) as {
          topic?: string;
          context?: string;
          project?: string;
        };
        if (prefill && typeof prefill.topic === "string" && prefill.topic.trim()) {
          setTopic(prefill.topic);
          setContext(typeof prefill.context === "string" ? prefill.context : "");
          setProject(typeof prefill.project === "string" ? prefill.project : "");
          setActiveId("");
          setQuestionRun(null);
          setFeedbackRun(null);
          setAnswer("");
          return;
        }
      }
    } catch {
      // Ignore malformed prefill payloads and continue with normal load.
    }
    api.runs().then((list) => {
      const latest = list.find((r) => r.workflow === "mentor" && r.status === "succeeded");
      if (latest) {
        api.run(latest.id).then((r) => {
          if (r.record?.stage === "question") {
            setActiveId(r.id);
            setQuestionRun(r);
          }
        }, () => {});
      }
    }, () => {});
  }, []);

  async function ask(e: FormEvent) {
    e.preventDefault();
    setError("");
    setBusy(true);
    setFeedbackRun(null);
    setAnswer("");
    try {
      const { run_id } = await api.start("mentor", {
        topic,
        context,
        ...(project ? { project } : {}),
      });
      const done = await waitForRun(run_id);
      if (done.status !== "succeeded") throw new Error(done.error ?? "mentor run failed");
      setActiveId(done.id);
      setQuestionRun(done);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function submitAnswer(e: FormEvent) {
    e.preventDefault();
    if (!activeId) return;
    setError("");
    setBusy(true);
    try {
      const { run_id } = await api.start("mentor", {
        question_run_id: activeId,
        user_answer: answer,
      });
      const done = await waitForRun(run_id);
      if (done.status !== "succeeded") throw new Error(done.error ?? "feedback run failed");
      setFeedbackRun(done);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const fb = feedbackRun?.record?.feedback;

  return (
    <div>
      <header className="page-head">
        <p className="page-kicker">Teaching workflow</p>
        <h1 className="page-title">Mentor</h1>
        <p className="page-sub">
          Two-stage active recall: no reference answer or explanation is generated until you submit your own attempt.
        </p>
      </header>

      <form className="card" onSubmit={ask}>
        <div className="card-header">
          <h2>Stage 1: Question</h2>
          <p className="card-desc">No web search. Pick a topic to test your reasoning.</p>
        </div>
        <div className="grid-2">
          <label>
            <span>Topic or concept</span>
            <input
              required
              value={topic}
              onChange={(e) => setTopic(e.target.value)}
              placeholder="e.g. SQLite transactions vs WAL"
            />
          </label>
          <label>
            <span>Project <em className="opt">(optional)</em></span>
            <input value={project} onChange={(e) => setProject(e.target.value)} />
          </label>
        </div>
        <label>
          <span>Context <em className="opt">(optional repo or session notes)</em></span>
          <textarea value={context} onChange={(e) => setContext(e.target.value)} />
        </label>
        <button className="primary" disabled={busy}>
          <span>{busy ? "Working…" : "Ask me a question"}</span>
          {!busy && <IconArrowRight />}
        </button>
      </form>

      {error && <p className="error">{error}</p>}

      {questionRun?.record && (
        <form className="card" onSubmit={submitAnswer}>
          <div className="card-header">
            <h2>
              Question <span className="badge">{questionRun.record.focus}</span>
            </h2>
            <p className="card-desc mono">{questionRun.id}</p>
          </div>
          <p style={{ fontSize: 15, fontWeight: 500, color: "var(--ink)" }}>
            {questionRun.record.question}
          </p>
          {questionRun.record.hint && (
            <p className="muted">Hint: {questionRun.record.hint}</p>
          )}
          <label>
            <span>Your answer</span>
            <textarea
              required
              value={answer}
              onChange={(e) => setAnswer(e.target.value)}
              placeholder="Explain your reasoning before requesting feedback…"
            />
          </label>
          <button className="primary" disabled={busy}>
            <span>{busy ? "Evaluating…" : "Submit answer for feedback"}</span>
            {!busy && <IconArrowRight />}
          </button>
        </form>
      )}

      {fb && feedbackRun && (
        <div className="card">
          <div className="card-header">
            <h2>
              Feedback <span className={`badge ${fb.assessment}`}>{fb.assessment}</span>
            </h2>
            <p className="card-desc mono">{feedbackRun.id}</p>
          </div>
          {fb.what_you_got_right.length > 0 && (
            <>
              <h3>What you got right</h3>
              <ul>{fb.what_you_got_right.map((x, i) => <li key={i}>{x}</li>)}</ul>
            </>
          )}
          {fb.gaps.length > 0 && (
            <>
              <h3>Gaps to address</h3>
              <ul>{fb.gaps.map((x, i) => <li key={i}>{x}</li>)}</ul>
            </>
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
