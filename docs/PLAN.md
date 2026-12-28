# Implementation plan to 1 January 2027

Written 27 Dec. The release is finished on 31 Dec.

## 1. Audit (27 Dec, before today's changes)

45 tests passed with a fake model and fake HTTP. Three workflows existed: scrutiny, research
and repository investigation, plus approved project memory. See the README table for what
has and has not been run against live services.

| Gap against the vision | Consequence | When |
| --- | --- | --- |
| Command line only; no run history | Nothing to inspect or watch | API and history: done 27 Dec. UI: 28 |
| Workflows do not feed each other | Three tools, not one platform | 29 |
| Specialists are prompts with no tools; no cross-examination | Weak "multi-agent" claim | 29 |
| Deterministic checks cover one capacity formula | Little real technical verification | 29 |
| Evaluation is one hand-scored case | Cannot tell whether a change helps | 28 |
| No planning, execution, mentor, hackathon or open-source workflow | Missing capabilities | 29 to 31 |
| No checkpointing | A quota error loses finished work | 30 |

## 2. Architecture

```mermaid
flowchart TD
    CLI[Command lines] --> RS
    UI[Web UI] --> API[FastAPI] --> RS[RunService: validate, record, run]
    RS --> REG[Workflow registry]
    REG --> WF[One LangGraph graph per workflow]
    WF --> SH[Shared: model access, memory, evidence, deterministic checks, read-only tools]
    RS --> DB[(SQLite: runs, events, memory)]
```

**How a run moves** (`core/runs.py`):

```mermaid
stateDiagram-v2
    [*] --> queued: inputs validated
    queued --> running
    running --> succeeded: report and record stored
    running --> failed: error stored, keys removed
    queued --> interrupted: server restarted
    running --> interrupted: server restarted or Ctrl+C
```

Each finished graph step is written to `events`; the API streams those to the browser.
`Context.drive` gets them from LangGraph's `stream(..., stream_mode=["updates", "values"])`:
`updates` says which node finished, `values` is the state so far.

**Changed now, because later work depends on it:** one workflow contract (input model and
run function), one execution path, one run history, progress events.

**Extended later without a rewrite:** new workflows (register one function), new tools, a
checkpointer, PostgreSQL (replace `RunStore` and `memory.Store`), embeddings, MCP.

**Still uneven:** each workflow keeps its own record format. Unify the evidence inside them
on 29 Dec, when research results start feeding scrutiny.

## 3. Technology (versions read from PyPI and npm on 27 Dec)

| Choice | Version | Decision |
| --- | --- | --- |
| LangGraph | 1.3.6 | Keep. Checkpoints and interrupts cover resume and approval |
| LangChain | 1.7.1 | Only model creation and structured output |
| langchain-google-genai | 4.6.1 | Keep |
| Pydantic | 2.14.4 | Keep |
| FastAPI, uvicorn | 0.168.5, 0.58.0 | Added. Plain `StreamingResponse` is enough for events |
| langgraph-checkpoint-sqlite | 3.2.0 | Add on 30 Dec |
| SQLite | built in | Keep. One user on one computer |
| PostgreSQL, pgvector, Redis | | Not now. Nothing needs a second server yet |
| Embeddings, reranking | | Only if a retrieval test fails with full-text search |
| React, Vite, TypeScript | 19.3.1, 8.4.6, 7.1.2 | UI built 27 Dec. Fall back to TypeScript 6 if tooling lags |
| MCP (`mcp`) | 2.4.1 | After 1 Jan, wrapping the existing tools |
| LangSmith | optional | Run history covers the basics |
| Docker | | For running tests in isolation, 30 Dec |

The model stays configurable through `FORGEMIND_MODEL`. Change the default only after the
evaluation set shows another model does better within your free limits.

## 4. Days

Each day ends with tests passing and one live run by you.

| Day | Build | Deliverable you can test |
| --- | --- | --- |
| 27 ✅ | Registry, run service, run history, API, event stream | `python -m forgemind.api`, then `/docs` |
| 27 ✅ | React UI: submit, live steps, findings with evidence, memory approval (pulled forward) | Every workflow from the browser |
| 28 | Evaluation runner with 3 cases; live checks of research and repository | One eval report |
| 29 | Specialists with tools, cross-examination, contradiction check, calculator. Research feeds scrutiny. Rulebook input (hackathon first: it is on 4 Jan) | One "evaluate this idea" run that cites rules and sources |
| 30 | Planning (tasks and dependencies), Docker test runner, diff approval, checkpoints, mentor mode | A planted bug: found, approved, fixed, tests pass |
| 31 | Open-source workflow (issue to contribution plan), full evaluation, clean install, documentation | Tagged 0.9 |

**Parallel once the API exists:** UI, evaluation cases and the calculator do not depend on
each other. **In order:** evidence model, then research-to-scrutiny. Memory and the
repository workflow, then planning, then execution.

**Risk:** 30 Dec is the heaviest day. If it overruns, mentor mode moves to 31 Dec and the
open-source workflow ships as a first version.

## 5. Acceptance criteria

| Capability | Accepted when |
| --- | --- |
| Orchestration | Specialists run in parallel; every loop has a tested limit; one failure does not lose the others |
| Collaboration | On a case with a planted contradiction, the report names it |
| Technical analysis | Every computed number comes from code and shows its inputs |
| Research | Of 10 cited claims you open, at least 8 are fairly stated by the source |
| Repository | Every citation exists; on the agreed bug, the faulty lines are cited |
| Planning and execution | Dependency cycles are rejected; tests run with no network; nothing changes without approval |
| Memory | An approved decision is used in a later run and never in another project |
| Mentor | It does not show its answer before you give yours |
| Hackathon | Rules are quoted exactly from a real rulebook |
| Open source | A real issue gives a plan whose files and lines exist |
| Interface | Start, watch, read and approve from the browser |
| Reliability | Failed runs show why; stored errors contain no keys |
| Extensibility | A new workflow needs no change to the API or run service |

## 6. What cannot be promised

- Automated tests use a fake model. Quality is only shown by live runs on your machine.
- Free-tier limits may be too small to run the whole evaluation on one model in one day.
- The Docker runner needs Docker Desktop on your computer to be tested for real.

## 5. Completed Plan v2 milestones (T1–T10)

| Task | Scope | Verification |
| --- | --- | --- |
| T1 | `fix` as a LangGraph workflow with `diff_hash`, `apply <run_id>`, and HTTP `422` guard on `POST /api/runs {"workflow":"fix"}` | Windows pytest: 97 passed (committed `7f2284b`) |
| T2 | Research `RejectReason`, `YieldStats`, `## Yield` markdown section, neutralized `context` | Windows pytest: passed |
| T3 | Shared `core/evidence.py` + Hackathon sessions (`hackathon/*`, `/api/sessions`) with deterministic stale tracking & rule-based suggestions | Windows pytest: 105 passed |
| T4 | `plan` graph (`design -> tasks -> check`) with `hours`, `capacity_warnings`, atomic `replan` preserving `done` tasks and refusing cycles | Windows pytest: 108 passed |
| T5 | Hash-keyed Docker sandbox image build from validated `requirements.txt` (`--only-binary=:all:`, explicit `yes`, `--network none` at test time) | Windows pytest: 118 passed, 1 skipped |
| T6 | Two-branch `mentor` workflow (structural separation: no answer/explanation/rubric in `QuestionDraft`, zero web search) | Windows pytest: 123 passed, 1 skipped |
| T7 | Strictly read-only `opensource` workflow (strict GitHub issue URL parser, verified `file:line`+quote citations, injection defense) | Windows pytest: 133 passed, 1 skipped (committed `b8b762a`) |
| T8–T9 | Workflow capability flags (`read_only`, `requires_approval`), typed SSE events (`kind`, `duration_ms`, `payload`, `is_error`), Tasks API, allow-listed Fix Approval API (single-use terminal code + `diff_hash`), plain-CSS light/dark `web/src/` UI | Windows pytest: 137 passed, 1 skipped; `tsc --noEmit && vite build` passed (0 vulnerabilities) |
| T10 | Paced sequential `evals/runner.py` (never reads `expected.md`), offline E2E `tests/test_integration.py`, updated `README.md` and `docs/PLAN.md` | Windows pytest: 140 passed, 1 skipped (`0950126`); `2/2` offline evals |
| P0 + UI | PR #1 (`feat/ui-redesign`, `fae03f1`) and PR #2 (`fix/p0-stabilization`, `a931d3b`, 6 P0 fixes + regression tests) | Windows pytest: 146 passed, 1 skipped (86.37s); `tsc --noEmit && vite build` passed |
| Live smoke | Live pass on real Gemini, Tavily, arXiv, OpenAlex, GitHub, and WSL2 Docker (`29.1.3`) | **PASS (28 Dec 2026):** `--check-search` 3/3, `research` 10 src / 4 claims, `rulebook` 2/3, `repo` 1/1, `mentor` ask→answer `strong`, `opensource` `psf/requests#6860`, Docker `build-sandbox` + `test` + `fix` retry→PASS |
| T11 | Release `v0.4.0`: bump `pyproject.toml` (`0.3.0` → `0.4.0`), record live smoke results in `README.md` & `docs/PLAN.md` | Ready to tag `v0.4.0` |

### Architectural decisions from external review (`microsoft/agentic-factory-hack`)

- **Adopted / adapted:** lightweight `read_only` / `requires_approval` metadata on `Workflow`; typed SSE events with `is_error`, `duration_ms`, and `payload`; paced sequential `evals/runner.py` for free-tier quota stability.
- **Deferred beyond 1 Jan 2027:** node-level LangGraph checkpointing/resume, non-Python test execution in Docker sandbox, mentor web search, optional MCP wrapper.
- **Rejected:** Microsoft Foundry, Aspire, Cosmos DB, Azure Monitor/OTel collector, A2A Starlette/JSON-RPC, sequential text-only pipeline, keyword routing, unapproved raw chat-history dumps.

### `v0.4.1` — Hackathon stability release

- Shared `src/forgemind/core/db.py` enables `WAL`, `synchronous=NORMAL`, and `busy_timeout=10000` across all 4 SQLite stores (`RunStore`, `SessionStore`, `MemoryStore`, `TaskStore`—fixing missing `timeout` in `tasks.py`).
- Single atomic `BEGIN IMMEDIATE` transaction for `runs` + `session_runs` (`RunStore.create_and_attach` + `RunService.prepare_for_session`) eliminates orphaned queued runs on mid-request crashes.
- SSE stream guards against missing run rows and sets `Cache-Control: no-cache` and `X-Accel-Buffering: no`.
- Backup model failover now triggers after retries on `None`/unparsable output and transient `TimeoutError` / `ConnectionError` / `httpx.TransportError`, and reports `All models unavailable:` instead of misleadingly blaming `PerDay` quota.
- `RunService._run` records real elapsed `duration_ms` on every emitted stage event.
- Recorded live `fix apply` (`20261228-163000-e7b4`) in `README.md`.

### `v0.4.2` — Quota-storm hardening, executable-code citations, and browser E2E

- `opensource`: deterministic AST-based `line_kind` (`code`, `comment`, `docstring`, `other`), prompt preference for executable code lines, report sorting (`code` first, non-code labeled), plus HTTP `429` and invalid-JSON safety in `issues.py`.
- `evals/runner.py`: `--repeats`, `--stop-on-quota` early stop on exhausted quota, `models_used` breakdown, and `failover_events` counter.
- `tests/test_hardening.py`: quota-storm failover regression tests (`PerDay` + repeated timeouts + early stop).
- `tests/test_web_e2e.py`: optional Playwright Chromium E2E covering theme toggle, nav routes, Memory add, and live SSE Scrutiny run (skips cleanly when Playwright is absent).

### Live verification & `evals/runner.py` envfix (28 Dec 2026)

- Full default suite on `v0.4.2`: `157 passed, 2 skipped` (`72.66s`).
- Real-browser Playwright E2E (`tests/test_web_e2e.py`): `1 passed` in Chromium (`13.63s`, 0 page errors).
- Fixed two bugs caught by the first live stress run: `evals/runner.py` now calls `load_dotenv()` and stops on missing-API-key errors; `nodes.ask()` fails immediately on permanent missing-API-key `ValidationError` instead of sleeping 40s in retries. `tests/test_hardening.py`: `4 passed` (`3.67s`).
- Live paced quota stress test (`evals/runner.py --repeats 2 --delay-seconds 6 --stop-on-quota`): **`4/4 passed`** (`20/20` calls on `google_genai:gemini-3.5-flash-lite`, `0` failovers, `16`/`17` findings consistently, `10.35s–54.63s`, saved to `runs/evals/eval-20261228-171100.json`).

