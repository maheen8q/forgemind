export type Status = "queued" | "running" | "succeeded" | "failed" | "interrupted";

export interface RunSummary {
  id: string;
  workflow: string;
  project: string | null;
  status: Status;
  created_at: string;
  summary: string | null;
  error: string | null;
}

export interface Evidence { kind: string; detail: string; verified: boolean }

export interface Finding {
  id: string;
  title: string;
  severity: "blocker" | "major" | "minor";
  claim: string;
  reasoning: string;
  basis: string;
  action: string;
  evidence?: Evidence[];
}

export interface Run extends RunSummary {
  markdown: string | null;
  record: {
    findings?: unknown[];
    checks?: Evidence[];
    report?: { verdict: string; summary: string; changes: string[] } | null;
  } | null;
  events: { seq: number; stage: string; at: string }[];
}

export interface Entry {
  id: number;
  project: string | null;
  kind: string;
  text: string;
  status: "proposed" | "active" | "superseded";
  origin: string;
}

async function request<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method,
    headers: method === "GET" ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    throw new Error(
      Array.isArray(detail)
        ? detail.map((d) => `${d.loc?.join(".")}: ${d.msg}`).join("; ")
        : detail ?? `request failed (${response.status})`,
    );
  }
  return data as T;
}

export const api = {
  runs: () => request<RunSummary[]>("/runs"),
  run: (id: string) => request<Run>(`/runs/${encodeURIComponent(id)}`),
  start: (workflow: string, inputs: object) =>
    request<{ run_id: string }>("/runs", "POST", { workflow, inputs }),
  memory: () => request<Entry[]>("/memory"),
  addMemory: (entry: object) => request<{ id: number }>("/memory", "POST", entry),
  propose: (run_id: string) => request<{ proposed: number[] }>("/memory/propose", "POST", { run_id }),
  approve: (id: number) => request(`/memory/${id}/approve`, "POST", {}),
  forget: (id: number) => request(`/memory/${id}`, "DELETE"),
};

export const isDone = (s: Status) => s !== "queued" && s !== "running";
