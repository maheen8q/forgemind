import { type FormEvent, useState } from "react";
import { api } from "./api";

interface Field {
  name: string;
  label: string;
  type: "text" | "area" | "number" | "select" | "check";
  required?: boolean;
  options?: string[];
  default?: string;
}

const FORMS: Record<string, { title: string; cost: string; fields: Field[] }> = {
  scrutiny: {
    title: "Scrutiny (proposal check)",
    cost: "5 to 8 model calls. Computed capacity checks + optional critic.",
    fields: [
      { name: "proposal", label: "Proposal", type: "area", required: true },
      { name: "context", label: "Context or constraints", type: "area" },
      { name: "members", label: "Team size", type: "number", required: true, default: "3" },
      { name: "hours", label: "Productive hours per person", type: "number", required: true, default: "12" },
      { name: "skills", label: "Skills (comma separated)", type: "text" },
      { name: "project", label: "Project name (for memory)", type: "text", default: "default" },
      { name: "mode", label: "Mode", type: "select", options: ["panel", "critic", "baseline"], default: "panel" },
    ],
  },
  rulebook: {
    title: "Rulebook and idea check",
    cost: "1 model call (2 if you include your idea). Code verifies quotes and point totals.",
    fields: [
      { name: "rulebook", label: "Rulebook or project brief (paste text)", type: "area", required: true },
      { name: "idea", label: "Your idea (optional)", type: "area" },
      { name: "project", label: "Project name", type: "text" },
    ],
  },
  research: {
    title: "Research with sources",
    cost: "3 model calls plus web and paper search. Reports exact yield and rejection reasons.",
    fields: [
      { name: "question", label: "Question", type: "text", required: true },
      { name: "context", label: "Context", type: "area" },
      { name: "project", label: "Project name", type: "text" },
    ],
  },
  repository: {
    title: "Investigate a repository",
    cost: "3 to 6 model calls. Read-only GitHub URL; local folders stay CLI-only.",
    fields: [
      { name: "target", label: "GitHub URL (https://github.com/owner/repo)", type: "text", required: true },
      { name: "question", label: "Question", type: "area", required: true },
      { name: "ref", label: "Branch, tag or commit (optional)", type: "text" },
      { name: "project", label: "Project name", type: "text" },
    ],
  },
  plan: {
    title: "Design and plan tasks",
    cost: "2 model calls (design -> tasks) plus deterministic cycle and capacity checks.",
    fields: [
      { name: "goal", label: "Engineering goal", type: "area", required: true },
      { name: "project", label: "Project name", type: "text", required: true },
      { name: "capacity_hours", label: "Available person-hours (optional)", type: "number" },
      { name: "replan", label: "Replan (replace unfinished tasks, keep done tasks)", type: "check" },
    ],
  },
};

export function NewRun({ onStarted }: { onStarted: (id: string) => void }) {
  const [workflow, setWorkflow] = useState("scrutiny");
  const [values, setValues] = useState<Record<string, string>>({});
  const [checks, setChecks] = useState<Record<string, boolean>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const form = FORMS[workflow];

  const value = (f: Field) => values[workflow + f.name] ?? f.default ?? "";
  const set = (f: Field, v: string) => setValues((old) => ({ ...old, [workflow + f.name]: v }));

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(""); setBusy(true);
    const inputs: Record<string, unknown> = {};
    for (const f of form.fields) {
      if (f.type === "check") {
        inputs[f.name] = Boolean(checks[workflow + f.name]);
        continue;
      }
      const raw = value(f).trim();
      if (!raw) continue;
      inputs[f.name] = f.type === "number" ? Number(raw)
        : f.name === "skills" ? raw.split(",").map((s) => s.trim()).filter(Boolean)
        : raw;
    }
    try {
      onStarted((await api.start(workflow, inputs)).run_id);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="card">
      <h2>New run</h2>
      <div className="tabs">
        {Object.entries(FORMS).map(([name, spec]) => (
          <button type="button" key={name} className={name === workflow ? "on" : ""}
                  onClick={() => { setWorkflow(name); setError(""); }}>
            {spec.title.split(" (")[0]}
          </button>
        ))}
      </div>
      <p className="muted">{form.cost}</p>
      <form onSubmit={submit}>
        {form.fields.map((f) => f.type === "check" ? (
          <label key={workflow + f.name} className="check-row">
            <input type="checkbox" checked={Boolean(checks[workflow + f.name])}
                   onChange={(e) => setChecks((old) => ({ ...old, [workflow + f.name]: e.target.checked }))} />
            <span>{f.label}</span>
          </label>
        ) : (
          <label key={workflow + f.name}>
            <span>{f.label}</span>
            {f.type === "area" ? (
              <textarea required={f.required} value={value(f)} onChange={(e) => set(f, e.target.value)} />
            ) : f.type === "select" ? (
              <select value={value(f)} onChange={(e) => set(f, e.target.value)}>
                {f.options!.map((o) => <option key={o}>{o}</option>)}
              </select>
            ) : (
              <input type={f.type} step={f.type === "number" ? "any" : undefined}
                     required={f.required} value={value(f)} onChange={(e) => set(f, e.target.value)} />
            )}
          </label>
        ))}
        {error && <p className="error">{error}</p>}
        <button className="primary" disabled={busy}>{busy ? "Starting…" : "Run"}</button>
      </form>
    </div>
  );
}
