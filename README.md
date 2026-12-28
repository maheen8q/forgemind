# ForgeMind

A personal multi-agent **engineering intelligence and execution companion** that helps you investigate, reason, plan, build, debug, verify, contribute, and learn.

Hackathon orchestration is the flagship loop, and every underlying workflow (`scrutiny`, `research`, `repository`, `rulebook`, `plan`, `fix`, `mentor`, `opensource`) also runs independently through both the CLI and the local web workspace.

**Last updated:** 28 Dec 2026 · **Version:** `0.4.2` · **Next hard date:** 1 January 2027 · **Automated baseline:** `157 passed, 2 skipped` (`pytest -q`, 72.7s; plus `tests/test_web_e2e.py` `1 passed` in Chromium and `tests/test_hardening.py` `4 passed` after envfix) · **Live stress:** `4/4 passed` (20/20 calls, 0 failovers)

## Status

Levels: **1** implemented and tested · **2** implemented, not adequately tested live · **3** partial · **4** stubbed · **5** not implemented. "Tested" means automated tests with fake models/HTTP unless a live run is explicitly noted.

| Capability | Level | What is really there |
| --- | --- | --- |
| Proposal scrutiny | 1 | Intake, three parallel reviewers (`technical`, `feasibility`, `product`), synthesis. Live runs completed on small cases |
| Critic and revision loop | 2 | Logic tested; has not yet triggered a revision on a real run |
| Specialist independence | 3 | Three prompts on one model; no separate tools or cross-examination between specialists |
| Deterministic verification | 3 | Hours, one capacity formula, quote matching. Capacity inputs are extracted by the model and checked for presence |
| Run records (JSON + Markdown) | 1 | Stored in SQLite and `runs/`, read back by the API, Hackathon sessions, memory proposals, and mentor stage 2 |
| Research: web and papers | 1 | Exact reject reasons (`bad_source_id`, `too_short`, `quote_not_found`), `YieldStats`, `## Yield` report section, neutralized context. **Live verified (28 Dec):** Tavily, arXiv, and OpenAlex all `OK` (`--check-search`); full run `10 sources \| 4 claims \| 0 problems` (`20261228-162115-ef8f`) |
| Citation checking | 2 | Code verifies quotes against the named source; a second model call judges support. Ran live; claims not yet audited by hand |
| Repository intelligence | 2 | Shallow clone, Python symbol index (`ast`), search-and-read loop, checked `file:line` citations, now receives session idea, blockers, and plan design inside sessions. One live run (28 Dec): `multiprocessing-logging` @ `3449c4e`, `1/1 verified \| 0 disputed` |
| Engineering planning & execution | 1 | `plan` graph (`design -> tasks -> check`) with `hours`, `capacity_warnings`, atomic `replan` preserving `done` tasks; `fix` workflow with `diff_hash` verification, expanded sandbox secret exclusions, and explicit `apply <run_id>`. **Live verified (28 Dec, WSL Docker):** `build-sandbox`, `test evals\demo_bug` (`2 failed, 1 passed` in 0.05s), and `fix` retry → `PASS` (`20261228-162143-a985`), and live `apply` (`20261228-163000-e7b4`) |
| Persistent memory | 1 | SQLite with project isolation, approval gate, `timeout=10`, and atomic duplicate-free `add_proposed_unique()` (`BEGIN IMMEDIATE`). One live run (27 Dec) applied and cited a saved decision |
| Mentor mode | 1 | Two-branch LangGraph workflow (`pose_question` or `assess_and_explain`); `QuestionDraft` structurally omits answers/rubrics; zero web search; XML tag neutralization. **Live verified (28 Dec):** `ask` (191 tok, 16s, no leaked answer) → `answer` (`strong`, 453 tok, 6s) |
| Rulebook or brief check | 1 | Extracts rules, deadlines, and judging points; checks an idea; code verifies quotes and flags missed rule sentences. **Live verified (28 Dec):** `sample.md` → `Rules: 2/3 quotes found \| to read yourself: 0` (`20261228-161555-4f2f`) |
| Open-source workflow | 1 | Strict read-only `github.com/<owner>/<repo>/issues/<n>` parser and GET fetcher (HTTP `429` & bad-JSON safe), safe relative-path check, min 6-char quote length, tight line-span & excerpt `read_ranges` checks, AST `line_kind` classification (`code` first, `docstring`/`comment` labeled), prompt-injection neutralization, zero write-back calls. **Live verified (28 Dec):** `psf/requests#6860` @ `411597aec6`, verified `src/requests/adapters.py:169` (23,041 tok, 9s) |
| Hackathon session orchestration | 2 | SQLite sessions linking `rulebook`, `research`, `scrutiny`, `repository`, `plan`, and `fix` runs with atomic `create_and_attach`, full structured handoffs (rules, research claims, blockers, repo citations, design), `research`/`scrutiny` → `plan` invalidation, and UI `replan` + `capacity_hours`. Not yet run live end-to-end on a real past rulebook |
| Run service and API | 1 | 8 registered workflows with `read_only`/`requires_approval` flags, injected single-DB path (`service.store.path`), typed SSE events (`kind`, `duration_ms`, `payload`, `is_error`), temp-file-free `/api/memory/propose`, allow-listed Fix Approval API (single-use code printed server-side only + `diff_hash`). Local only; one live scrutiny run succeeded (27 Dec) |
| Web interface | 1 | Redesigned light/dark React + Vite + TypeScript workspace (`web/src/`, `Geist` / `Geist Mono`, dark rail, split Hackathon session view, Recent Runs table) covering New Run, Run View, Hackathon Session, Tasks, Fix Approval, Mentor, Open Source, and Memory. **Playwright E2E verified (28 Dec):** `tests/test_web_e2e.py` `1 passed` in Chromium (13.6s, 0 page errors) |
| Evaluation | 3 | Paced sequential `evals/runner.py` checks schema/structure, completion, `models_used`, and `failover_events` (not `expected.md` issue recall yet; proposal files are local-only, not committed). Live paced run succeeded `4/4` (`eval-20261228-171100.json`) |
| Observability | 1 | Typed step/tool/error events (`kind`, real elapsed `duration_ms`, `payload`, `is_error`), per-step `model_calls`, run history, token counts, and SSE missing-row/no-buffer guards |

## P0 stabilization guarantees

The following correctness, security, and reliability fixes are verified on `main` (`v0.4.2` + envfix):

- **Open Source citation checks:** rejects traversal/absolute paths, quotes shorter than 6 characters (`logic.MIN_QUOTE_CHARS`), quotes not anchored on the cited line (multi-line allowed only when crossing the cited line within `±1`), and lines not present in the excerpts passed to the model.
- **Docker sandbox exclusions:** `copy_project()` skips sensitive directories case-insensitively (`.ssh`, `.aws`, `.gnupg`, `.kube`, `.azure`, `.config`, `.docker`, `.gcloud`, `.secrets`, `secrets`, plus heavy/VCS dirs) and excludes additional credential files (`credentials*.json`, `service-account*.json`, `client_secret*.json`, `kubeconfig`, `secrets.{yaml,yml,json,toml,ini,conf,txt,env}`, `.netrc`, `.npmrc`, `.pypirc`, `.git-credentials`, `id_dsa`, `id_ecdsa`, `*.p8`, `*.jks`, `*.keystore`, `*.kdbx`, `authorized_keys`, `known_hosts`, `.env*`, `*.db`/`*.sqlite*`, keys/certs).
- **Consistent database path:** `RunService` injects `self.store.path` into `Context.db_path`, and `recall()`, `run_plan()`, `run_mentor()`, `/api/memory`, and `/api/tasks` all use the injected database path instead of silently falling back to `memory.default_path()`.
- **Race-free memory proposals:** `POST /api/memory/propose` parses `row["record"]` in memory via `propose_record()` (eliminating the shared `.forgemind/propose.json` temp file) and inserts deduplicated proposals inside a SQLite `BEGIN IMMEDIATE` transaction with `timeout=10`.
- **Atomic session submission (`v0.4.1`):** `POST /api/sessions/{session_id}/run-stage` validates inputs and inserts into both `runs` and `session_runs` inside one `BEGIN IMMEDIATE` transaction (`RunStore.create_and_attach` + `RunService.prepare_for_session`), rolling back on enqueue failure so orphaned queued runs cannot be created.
- **SQLite concurrency (`v0.4.1`):** shared `src/forgemind/core/db.py` enables `WAL`, `synchronous=NORMAL`, and `busy_timeout=10000` across `RunStore`, `SessionStore`, `MemoryStore`, and `TaskStore` (preventing `database is locked` under concurrent SSE/API/CLI access).
- **Failover & config hardening (`v0.4.1`–`v0.4.2` + envfix):** empty/`None` output and transient `TimeoutError`/`ConnectionError`/`httpx.TransportError` fail over after retries; all-models-down reports `All models unavailable:` accurately; missing-API-key `ValidationError` fails immediately without wasting 40s in retries; `evals/runner.py` loads `.env` and stops on quota/key errors.
- **Clean test isolation:** `tests/test_execution.py`'s `local_runner()` passes `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` and `timeout=60` (matching the isolated Docker sandbox without weakening pytest execution), and `RunService` worker pools shut down cleanly with `wait=True`.

## Known weaknesses

- Earlier live research runs gave only 1–2 claims from 10 paper sources; the 28 Dec live run produced 4 claims (`0 problems`) with Tavily + arXiv + OpenAlex, though claim yield should still be evaluated across diverse queries.
- Live Docker **Desktop** has not been tested (WSL2 Docker `29.1.3` passed `build-sandbox`, `test`, and `fix`). Live `fix apply` passed on a temp copy of `evals/demo_bug` (`20261228-163000-e7b4`).
- Repository symbols are Python-only (`ast`); other languages rely on text search. A verified citation confirms the line exists verbatim (now classified as `code`, `docstring`, `comment`, or `other` with executable code lines sorted first), not that the explanation is complete.
- Memory ranking uses keyword matching and applies only above 12 entries; subtle cross-entry conflicts are not yet eval-tested.
- Capacity figures are attached to the run rather than individual findings, and model-extracted inputs can still be mapped to the wrong field.
- PDF line-break hyphens and curly quotes can cause false quote mismatches; scanned PDFs need OCR.
- The Docker sandbox base image includes only Python stdlib + `pytest` (projects with `requirements.txt` use a validated, hash-keyed image built with `--only-binary=:all:`).
- Quota fallback switches models automatically, so a single report can mix models (recorded in `model_calls` and the report footer). Checkpointing mid-run is not implemented yet.
- *(Fixed in `v0.4.1`)* `runs` and `session_runs` now commit in a single atomic `BEGIN IMMEDIATE` transaction (`RunStore.create_and_attach`), and all four SQLite stores enable `WAL` + `busy_timeout=10000`.
- Pattern-based sandbox exclusions cannot catch arbitrary custom secret filenames (e.g., `my_prod_token.txt`); Docker's `--network none` isolation remains the primary boundary.
- Optional Playwright browser E2E suite lives in `tests/test_web_e2e.py` (skipped automatically unless `playwright` + Chromium are installed).

## Architecture

```mermaid
flowchart TD
    UI[CLI · React/Vite Web UI] --> API[FastAPI: 24 local routes + SSE]
    API --> SVC[RunService: single SQLite DB path + worker pool]
    SVC --> WF
    subgraph WF[Workflows: 8 independent LangGraph graphs]
        direction LR
        W1[Scrutiny] ~~~ W2[Research] ~~~ W3[Repository] ~~~ W4[Rulebook]
        W5[Plan] ~~~ W6[Fix] ~~~ W7[Mentor] ~~~ W8[Open Source]
    end
    SES[Hackathon Sessions] --> SVC
    WF --> CORE[Core: typed contracts · evidence · model fallback · budgets]
    CORE --> DET[Deterministic checks: quotes · capacity · citations · diffs]
    CORE --> TOOLS[Tools: Tavily · arXiv · OpenAlex · Git · AST index · Docker sandbox]
    CORE --> DB[(SQLite: runs · events · memory FTS5 · tasks · sessions)]
    DB --> FILES[(runs/*.md + *.json)]
```

**Design rules that do not change:**
- Agent findings are claims, not facts; code marks what code verified.
- Nothing enters long-term memory without explicit approval.
- Reviewed files, web pages, issues, and repositories are untrusted input.
- Changing a repository, applying a fix, committing, or opening a PR requires explicit approval.
- No new agent, dependency, or debate round without an evaluation showing it helps.

## Stack

| Choice | Why | Notes |
| --- | --- | --- |
| Python 3.13/3.14 (`>=3.11`), LangGraph `>=1.3,<2`, Pydantic `>=2.12` | Core orchestration and typed contracts | Zero extra framework lock-in |
| LangChain (`init_chat_model`) | Swap model providers without rewriting workflows | Optional `.[groq]` extra available |
| Gemini `gemini-3.8-flash` | Default model with free tier | Daily quotas apply; configurable backup chain |
| Tavily, arXiv, OpenAlex | Web and paper search | arXiv/OpenAlex work without a Tavily key |
| SQLite (FTS5) | Single-user local DB on Windows (`forgemind.db`) | Stores runs, events, memory, tasks, and sessions |
| Docker | Isolated `--network none`, read-only test execution | Docker Desktop or WSL Docker |
| FastAPI + React/TypeScript (Vite) | Thin local API + prebuilt web workspace | Node only needed to modify `web/` |

## Setup (Windows PowerShell)

Run inside `C:\Users\Hack3r\forgemind`:

```powershell
python3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q
Copy-Item .env.example .env   # first time only
notepad .env
```

| Environment variable | Needed for | Notes |
| --- | --- | --- |
| `GOOGLE_API_KEY` | Every model call | https://aistudio.google.com/apikey |
| `FORGEMIND_MODEL` | Default model | Default: `google_genai:gemini-3.8-flash` |
| `FORGEMIND_CRITIC_MODEL` | Optional critic override | Defaults to `FORGEMIND_MODEL` |
| `FORGEMIND_BACKUP_MODEL` | Quota/error fallback order | Comma list, or `none` to disable |
| `FORGEMIND_CONCURRENCY` | Max parallel model calls | Default `3`; set to `1` if rate-limited |
| `FORGEMIND_MEMORY` | Custom SQLite DB path | Default: `forgemind.db` |
| `FORGEMIND_ALLOWED_FOLDERS` | Browser fix approval allowlist | Disabled unless set (comma/semicolon separated) |
| `FORGEMIND_DOCKER_WSL` | Docker inside WSL | e.g., `Ubuntu` |
| `TAVILY_API_KEY` | Web search in research | Papers work without it |
| `OPENALEX_API_KEY` | Optional higher paper quota | https://openalex.org/settings/api |

Tests require no API keys.

## How the pieces fit (there is only one ForgeMind)

- **PowerShell** runs the ForgeMind engine (and optional CLI commands).
- **The browser (`http://127.0.0.1:8000`)** is just a screen connected to that same engine and `forgemind.db`.
- **Docker** is **not** another copy of ForgeMind—it is an offline, locked-down safety box borrowed briefly only when running `test` or `fix` on Python code.

Day to day, just run `.\.venv\Scripts\python.exe -m forgemind.api` and open `http://127.0.0.1:8000`.

## Run

```powershell
# Web workspace (http://127.0.0.1:8000 — local only, no login)
.\.venv\Scripts\python.exe -m forgemind.api

# Research (check search keys first without spending model quota)
.\.venv\Scripts\python.exe -m forgemind.research "hybrid retrieval" --check-search
.\.venv\Scripts\python.exe -m forgemind.research "When does hybrid retrieval beat pure vector search?"

# Memory (no model calls)
.\.venv\Scripts\python.exe -m forgemind.memory add "We use SQLite only" --kind decision --project forgemind
.\.venv\Scripts\python.exe -m forgemind.memory recall "database" --project forgemind
.\.venv\Scripts\python.exe -m forgemind.memory propose runs\<run>.json   # then: approve <ids>
.\.venv\Scripts\python.exe -m forgemind.memory list --history

# Repository analysis (read-only)
.\.venv\Scripts\python.exe -m forgemind.repo https://github.com/jruere/multiprocessing-logging "Which lines handle receiver thread shutdown?"

# Rulebook or brief check
.\.venv\Scripts\python.exe -m forgemind.rulebook rules.pdf --idea idea.md --project my-event

# Planning, sandboxed tests, and approved fixes (Docker required)
.\.venv\Scripts\python.exe -m forgemind.execution plan "Add CSV export with tests" --project demo
.\.venv\Scripts\python.exe -m forgemind.execution build-sandbox   # once
.\.venv\Scripts\python.exe -m forgemind.execution test evals\demo_bug
.\.venv\Scripts\python.exe -m forgemind.execution fix evals\demo_bug    # then: apply <run_id>

# Proposal scrutiny
.\.venv\Scripts\python.exe -m forgemind.cli proposal.pdf --members 3 --hours 12 --mode panel

# Hackathon session orchestrator
.\.venv\Scripts\python.exe -m forgemind.hackathon --help

# Mentor (two-stage: question first, feedback after your answer)
.\.venv\Scripts\python.exe -m forgemind.mentor ask "Docker sandbox isolation"
# then: .\.venv\Scripts\python.exe -m forgemind.mentor answer <run_id> "your answer"

# Open-source issue plan (strictly read-only)
.\.venv\Scripts\python.exe -m forgemind.opensource https://github.com/owner/repo/issues/123

# Evaluation & live quota stress runner (loads .env; never reads expected.md)
.\.venv\Scripts\python.exe evals\runner.py --offline --no-write
.\.venv\Scripts\python.exe evals\runner.py --repeats 2 --delay-seconds 6 --stop-on-quota

# Optional real-browser Chromium E2E test (requires playwright + chromium)
.\.venv\Scripts\python.exe -m pytest -q tests\test_web_e2e.py
```

| Workflow / mode | Typical model calls (before retries) |
| --- | --- |
| `research` | 3 |
| `rulebook` | 1 (2 with `--idea`) |
| `repository` | 3 to 6 |
| `scrutiny` (`baseline` / `panel` / `critic`) | 1 / 5 / 6–14 |
| `opensource` | 2 |
| `plan` | 2 (`design` + `tasks`) |
| `fix` | 1 to 2 |
| `mentor` | 1 per stage (`ask` / `answer`) |

Memory lives in `forgemind.db` (private, ignored by Git). Run records in `runs/` include inputs and retrieved text—treat them as private.

## Local API

All routes bind to localhost only and enforce Host/Origin/Content-Type guards. Browser fix approval additionally requires `FORGEMIND_ALLOWED_FOLDERS`, exact `diff_hash`, and a single-use code printed only to the server terminal.

- **Workflows & runs:** `GET /api/workflows`, `POST /api/runs`, `GET /api/runs`, `GET /api/runs/{run_id}`, `GET /api/runs/{run_id}/report`, `GET /api/runs/{run_id}/events` (SSE)
- **Memory:** `GET /api/memory`, `POST /api/memory`, `POST /api/memory/propose`, `POST /api/memory/{entry_id}/approve`, `DELETE /api/memory/{entry_id}`
- **Tasks:** `GET /api/tasks/projects`, `GET /api/tasks`, `PATCH /api/tasks/{task_id}`
- **Fixes:** `GET /api/fixes/allowed-folders`, `GET /api/fixes`, `POST /api/fixes/propose`, `POST /api/fixes/{run_id}/request-code`, `POST /api/fixes/{run_id}/apply`
- **Hackathon sessions:** `GET /api/sessions`, `POST /api/sessions`, `GET /api/sessions/{session_id}`, `POST /api/sessions/{session_id}/attach`, `POST /api/sessions/{session_id}/run-stage`

## Web UI development

The interface is prebuilt into `src/forgemind/api/static/`, so running ForgeMind needs no Node.js. To edit and rebuild:

```powershell
cd web
npm install
npm run build
```

## Reading the code

Start with `core/workflows.py` (registry) → `core/context.py` (inputs & DB path) → `core/runs.py` (SQLite persistence & execution) → `api/app.py` (HTTP/SSE routes).

- **Scrutiny:** `schemas.py` → `state.py` → `graph.py` → `nodes.py` → `logic.py`
- **Research:** `research/graph.py` → `search.py` → `verify.py` → `report.py`
- **Repository:** `repo/source.py` → `repo/graph.py`
- **Open source:** `opensource/issues.py` → `opensource/graph.py`
- **Execution & fixes:** `execution/tasks.py` → `execution/sandbox.py` → `execution/fix.py`
- **Hackathon sessions:** `hackathon/store.py` → `hackathon/graph.py`
- **Memory:** `memory/store.py` → `memory/__main__.py`
- **Mentor:** `mentor/schemas.py` → `mentor/graph.py`

## Roadmap

Daily milestones and risks are tracked in [docs/PLAN.md](docs/PLAN.md). **`v0.4.2` + envfix** completes T1–T11, P0 stabilization (`#2`), the UI redesign (`#1`), `v0.4.1` SQLite WAL/atomic-session/SSE/failover hardening, `v0.4.2` AST code-first citations/quota-stress/Playwright E2E, the full 28 Dec live smoke pass (including live `fix apply`), and the 4/4 live quota stress test. Deferred beyond 1 January 2027: node-level LangGraph checkpointing/resume, non-Python Docker sandboxes, live Docker **Desktop** verification (WSL2 Docker `29.1.3` verified), subtle memory-conflict evals, mentor web search, and an optional MCP wrapper.
