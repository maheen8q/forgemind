export type Status = "queued" | "running" | "succeeded" | "failed" | "interrupted";

export interface WorkflowInfo {
  name: string;
  title: string;
  read_only: boolean;
  requires_approval: boolean;
}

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

export interface EvidenceItem {
  id: string;
  run_id: string;
  workflow: string;
  kind: string;
  detail: string;
  source: string;
  verified: boolean;
  support: string | null;
}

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

export interface RunEvent {
  seq: number;
  stage: string;
  at: string;
  kind?: string;
  duration_ms?: number | null;
  payload?: Record<string, unknown> | null;
}

export interface YieldStats {
  raw_hits: number;
  sources_selected: number;
  claims_drafted: number;
  claims_capped: number;
  rejected_by_reason: Record<string, number>;
  usable_claims: number;
}

export interface Run extends RunSummary {
  markdown: string | null;
  record: {
    findings?: unknown[];
    checks?: Evidence[];
    commit?: string | null;
    model_calls?: { step: string; model: string }[];
    yield_stats?: YieldStats;
    report?: { verdict: string; summary: string; changes: string[] } | null;
    stage?: string;
    topic?: string;
    question?: string;
    focus?: string;
    hint?: string;
    user_answer?: string | null;
    feedback?: {
      assessment: "strong" | "partial" | "needs_work";
      what_you_got_right: string[];
      gaps: string[];
      explanation: string;
      follow_up: string;
    } | null;
  } | null;
  events: RunEvent[];
}

export interface Entry {
  id: number;
  project: string | null;
  kind: string;
  text: string;
  status: "proposed" | "active" | "superseded";
  origin: string;
}

export interface SessionInfo {
  id: string;
  name: string;
  project: string;
  idea: string;
  members?: number | null;
  hours?: number | null;
  deadline?: string;
  repo_url?: string;
  created_at: string;
}
export interface ScrutinyBlocker {
  run_id: string;
  title: string;
  severity: string;
  claim: string;
  action: string;
}

export interface AttachedRun {
  seq: number;
  session_id: string;
  stage: string;
  run_id: string;
  input_run_ids: string[];
  attached_at: string;
  status: string;
  summary: string | null;
  error: string | null;
  stale: boolean;
  stale_reason: string | null;
  superseded: boolean;
}

export interface Suggestion {
  stage: string;
  reason: string;
  based_on_run_ids: string[];
}

export interface SessionView {
  session: SessionInfo;
  runs: AttachedRun[];
  latest_by_stage: Record<string, AttachedRun>;
  stale_runs: AttachedRun[];
  suggestions: Suggestion[];
  evidence: EvidenceItem[];
  scrutiny_blockers: ScrutinyBlocker[];
}

export interface TaskItem {
  id: number;
  project: string;
  title: string;
  acceptance: string;
  status: "todo" | "doing" | "done";
  depends_on: number[];
  hours: number | null;
}

export interface FixSummary {
  run_id: string;
  status: Status;
  project: string | null;
  created_at: string;
  root: string | null;
  passed: boolean | null;
  diff_hash: string | null;
  applied: boolean;
  diagnosis: string | null;
  error: string | null;
}

export interface FixPreview {
  run_id: string;
  diff_hash: string;
  diff: string;
  root: string;
  expires_in_seconds: number;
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
        ? detail.map((d: { loc?: string[]; msg?: string }) => `${d.loc?.join(".")}: ${d.msg}`).join("; ")
        : detail ?? `request failed (${response.status})`,
    );
  }
  return data as T;
}

export interface ExtractedDocument {
  filename: string;
  pages: number;
  text: string;
  chars: number;
}

export const api = {
  workflows: () => request<WorkflowInfo[]>("/workflows"),
  extractDocument: (filename: string, content_base64: string) =>
    request<ExtractedDocument>("/documents/extract", "POST", { filename, content_base64 }),
  runs: () => request<RunSummary[]>("/runs"),
  run: (id: string) => request<Run>(`/runs/${encodeURIComponent(id)}`),
  start: (workflow: string, inputs: object) =>
    request<{ run_id: string }>("/runs", "POST", { workflow, inputs }),
  memory: () => request<Entry[]>("/memory"),
  addMemory: (entry: object) => request<{ id: number }>("/memory", "POST", entry),
  propose: (run_id: string) => request<{ proposed: number[] }>("/memory/propose", "POST", { run_id }),
  approve: (id: number) => request(`/memory/${id}/approve`, "POST", {}),
  forget: (id: number) => request(`/memory/${id}`, "DELETE"),
  sessions: () => request<SessionView[]>("/sessions"),
  createSession: (body: {
    name: string;
    project: string;
    idea?: string;
    members?: number | null;
    hours?: number | null;
    deadline?: string;
    repo_url?: string;
  }) => request<SessionView>("/sessions", "POST", body),
  updateSession: (
    sid: string,
    body: {
      idea?: string;
      members?: number | null;
      hours?: number | null;
      deadline?: string;
      repo_url?: string;
    },
  ) => request<SessionView>(`/sessions/${encodeURIComponent(sid)}`, "PATCH", body),
  attachRun: (sid: string, body: { stage: string; run_id: string; input_run_ids?: string[] }) =>
    request<SessionView>(`/sessions/${encodeURIComponent(sid)}/attach`, "POST", body),
  runStage: (sid: string, body: { stage: string; inputs: object; allow_in_flight?: boolean }) =>
    request<{ run_id: string; input_run_ids: string[] }>(
      `/sessions/${encodeURIComponent(sid)}/run-stage`, "POST", body,
    ),
  taskProjects: () => request<string[]>("/tasks/projects"),
  tasks: (project: string) => request<TaskItem[]>(`/tasks?project=${encodeURIComponent(project)}`),
  setTaskStatus: (id: number, status: TaskItem["status"]) =>
    request<{ id: number; status: string }>(`/tasks/${id}`, "PATCH", { status }),
  allowedFolders: () => request<string[]>("/fixes/allowed-folders"),
  fixes: () => request<FixSummary[]>("/fixes"),
  proposeFix: (folder: string, project?: string) =>
    request<{ run_id: string }>("/fixes/propose", "POST", project ? { folder, project } : { folder }),
  requestFixCode: (runId: string) =>
    request<FixPreview>(`/fixes/${encodeURIComponent(runId)}/request-code`, "POST", {}),
  applyFix: (runId: string, diff_hash: string, code: string) =>
    request<{ run_id: string; apply_id: string; changed: string[] }>(
      `/fixes/${encodeURIComponent(runId)}/apply`, "POST", { diff_hash, code },
    ),
};

export const isDone = (s: Status) => s !== "queued" && s !== "running";
