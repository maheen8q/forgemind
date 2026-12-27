import { type FormEvent, useState } from "react";
import { api } from "./api";

interface Field {
  name: string;
  label: string;
  type?: "area" | "number" | "select";
  required?: boolean;
  options?: string[];
  initial?: string;
  hint?: string;
}

const PROJECT: Field = { name: "project", label: "Project", hint: "Groups runs and selects memory" };

const FORMS: Record<string, { title: string; cost: string; fields: Field[] }> = {
  scrutiny: {
    title: "Scrutinise a proposal",
    cost: "About 5 model calls in panel mode, 6 to 14 with the critic.",
    fields: [
      { name: "proposal", label: "Proposal", type: "area", required: true },
      { name: "members", label: "Team members", type: "number", required: true, initial: "3" },
      { name: "hours", label: "Productive hours each", type: "number", required: true, initial: "12" },
      { name: "mode", label: "Mode", type: "select", options: ["panel", "critic", "baseline"] },
      { name: "skills", label: "Skills", hint: "Comma separated" },
      { name: "context", label: "Rules and judging criteria", type: "area" },
      PROJECT,
    ],
  },
  rulebook: {
    title: "Check a rulebook",
    cost: "1 model call, or 2 with an idea. Works for any event or project brief.",
    fields: [
      { name: "rulebook", label: "Rulebook or brief (paste the text)", type: "area", required: true },
      { name: "idea", label: "Your idea (optional)", type: "area" },
      PROJECT,
    ],
  },
  research: {
    title: "Research a question",
    cost: "About 3 model calls, plus your search allowance.",
    fields: [
      { name: "question", label: "Question", type: "area", required: true },
      { name: "context", label: "Background", type: "area" },
      PROJECT,
    ],
  },
  repository: {
    title: "Investigate a repository",
    cost: "3 to 6 model calls. Read-only: nothing from the repository is executed.",
    fields: [
      { name: "target", label: "GitHub URL", required: true, hint: "https://github.com/owner/name" },
      { name: "question", label: "Question", type: "area", required: true },
      { name: "ref", label: "Commit, tag or branch" },
      PROJECT,
    ],
  },
};

export function NewRun({ onStarted }: { onStarted: (id: string) => void }) {
  const [workflow, setWorkflow] = useState("scrutiny");
  const [values, setValues] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const form = FORMS[workflow];

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError("");
    setBusy(true);
    const inputs: Record<string, unknown> = {};
    for (const field of form.fields) {
      const value = (values[field.name] ?? field.initial ?? field.options?.[0] ?? "").trim();
      if (!value) continue;
      if (field.name === "skills") inputs.skills = value.split(",").map((s) => s.trim()).filter(Boolean);
      else inputs[field.name] = field.type === "number" ? Number(value) : value;
    }
    try {
      onStarted((await api.start(workflow, inputs)).run_id);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card" onSubmit={submit}>
      <div className="tabs">
        {Object.entries(FORMS).map(([name, f]) => (
          <button type="button" key={name} className={name === workflow ? "on" : ""}
            onClick={() => { setWorkflow(name); setError(""); }}>
            {f.title}
          </button>
        ))}
      </div>
      <p className="muted">{form.cost}</p>
      {form.fields.map((field) => {
        const value = values[field.name] ?? field.initial ?? "";
        const set = (v: string) => setValues({ ...values, [field.name]: v });
        return (
          <label key={workflow + field.name}>
            <span>{field.label}{field.required ? " *" : ""}</span>
            {field.type === "area" ? (
              <textarea rows={field.required ? 8 : 3} required={field.required} value={value}
                onChange={(e) => set(e.target.value)} />
            ) : field.type === "select" ? (
              <select value={value || field.options![0]} onChange={(e) => set(e.target.value)}>
                {field.options!.map((o) => <option key={o}>{o}</option>)}
              </select>
            ) : (
              <input type={field.type === "number" ? "number" : "text"} step="any"
                required={field.required} value={value} placeholder={field.hint}
                onChange={(e) => set(e.target.value)} />
            )}
          </label>
        );
      })}
      {error && <p className="error">{error}</p>}
      <button className="primary" disabled={busy}>{busy ? "Starting…" : "Start run"}</button>
    </form>
  );
}
