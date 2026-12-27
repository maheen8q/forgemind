# ForgeMind

A personal multi-agent **engineering intelligence and execution system** that also teaches.
It should research, analyse, argue with itself, work inside real repositories, remember
what was decided, and make its owner a stronger engineer.

It is not only a proposal checker. Proposal scrutiny is the first workflow.

**Last updated:** 27 Dec 2026 · **Target:** a working release on 31 Dec 2026 · **Next hard date:** 1 January 2027

## Status

Levels: **1** implemented and tested · **2** implemented, not adequately tested · **3** partial · **4** stubbed · **5** not implemented. "Tested" means automated tests with a fake model, unless a live run is mentioned.

| Capability | Level | What is really there |
| --- | --- | --- |
| Proposal scrutiny (first workflow) | 1 | Intake, three parallel reviewers, synthesis. Live runs on two small cases |
| Critic and revision loop | 2 | Logic tested. Has never triggered a revision on a real run, so its value is unproven |
| Specialist independence | 3 | Three prompts on one model. No separate tools, no cross-examination between specialists |
| Deterministic verification | 3 | Hours, one capacity formula, quote matching. Capacity inputs are extracted by the model and only checked for presence |
| Run records (JSON + Markdown) | 1 | Written, never read back |
| Research: web and papers | 2 | Exact reject reasons (`bad_source_id`, `too_short`, `quote_not_found`), `YieldStats`, `## Yield` report section, neutralized context. arXiv and OpenAlex run live 27 Dec; Tavily not yet run live |
| Citation checking | 2 | Code checks the quote is in the named source; a second model call judges support. Ran live; no claim has been checked by hand yet |
| Repository intelligence | 2 | Clone, Python symbol index, search and read loop, checked `file:line`. Cloning tried on a real repository; no live model run yet. No imports map, issues or pull requests |
| Engineering planning and execution | 2 | `plan` graph (`design -> tasks -> check`) with `hours`, `capacity_warnings`, atomic `replan` preserving `done` tasks; `fix` is a recorded LangGraph workflow with `diff_hash` verification and `apply <run_id>`; hash-keyed Python sandbox image build from validated `requirements.txt` (`--only-binary=:all:`, explicit `yes`, `--network none` at test time). Python only; live Docker Desktop test still pending |
| Persistent memory | 1 | SQLite, approval, project isolation tested across processes. One live run (27 Dec) applied a saved decision and cited it |
| Mentor mode | 2 | Two-branch LangGraph workflow (`pose_question` or `assess_and_explain`); `QuestionDraft` structurally omits answer/explanation/rubric; zero web search; XML tag neutralization. Tested with fake models |
| Rulebook or brief check (any event or project) | 2 | Extracts rules, deadlines, judging points; checks an idea; code verifies quotes, adds points and lists missed rule sentences. No live model run yet |
| Open-source workflow | 2 | Strict read-only `github.com/<owner>/<repo>/issues/<n>` URL parser & GET fetcher, verified `file:line`+quote citations, prompt-injection neutralization, zero write-back calls. Tested with fake HTTP/models |
| Run service and API | 1 | 8 registered workflows with `read_only`/`requires_approval` flags, typed SSE events (`kind`, `duration_ms`, `payload`, `is_error`), Hackathon Sessions API, Tasks API (enforces dependency order), allow-listed Fix Approval API (single-use code printed to server terminal only + `diff_hash`). Local only; one live scrutiny run succeeded (27 Dec) |
| Web interface | 2 | Plain-CSS light/dark React+Vite UI (`web/src/`, built cleanly with `tsc --noEmit && vite build`, 0 npm vulnerabilities) covering New Run, Run View (typed SSE, model calls, yield stats, safe markdown), Hackathon Session, Tasks, Fix Approval, Mentor, OpenSource, and Memory. No automated browser UI tests yet |
| Evaluation | 2 | Paced sequential `evals/runner.py` (configurable delay, JSON reports under `runs/evals/`, never reads `expected.md`) plus offline end-to-end `tests/test_integration.py` covering the full connected loop |
| Observability | 2 | Typed step/tool/error events (`kind`, `duration_ms`, `payload`, `is_error`), per-step `model_calls` (including `fix`, `mentor`, `opensource`), run history, token and time counts |

## Known weaknesses

- First live research runs gave only 1–2 claims from 10 paper sources. Cause not yet known.
- Repository exploration: symbols are Python only; other files are text search. A checked citation proves the line exists, not that the explanation is right.
- Memory's live test was one obvious conflict. Not yet tested: a subtle conflict, or whether an unrelated entry gets forced into a report.
- In that test all three reviewers reported the same single point: 5 model calls for one finding.
- Memory in research only shapes the search queries, not claim extraction.
- Memory ranking is by keywords, and only applies above 12 entries.
- A capacity input can appear in the text and still be assigned to the wrong field. Read the computed line.
- Computed figures are attached to the run, not to individual findings. A finding can still state a different number.
- "Quote found" does not mean the quote supports the claim.
- PDF line-break hyphens and curly quotes can cause a false "NOT FOUND".
- Rulebook check: tables and columns in other PDFs may extract badly, and scanned PDFs need OCR. Its "read these yourself" list only catches English wording such as must or prohibited. The web form takes pasted text, not files.
- Sandbox: only the standard library and pytest are installed, so projects with other dependencies need a custom image. A fix that passes tests can still be wrong: read the diff.
- The backup model switches on a daily quota error, or after three temporary failures (overload, per-minute limit). Tested with the Google library's error class and a made-up response body; not yet seen live.
- After a switch, one report can mix two models; the footer lists which model answered each step (`fix`, `mentor`, and `opensource` also record model calls).
- A quota error on every model part-way through a scrutiny loses the finished reviews (no checkpointing).
- `baseline` gets no computed capacity figures, so comparing it with `panel` is not like for like.
- The canteen and clinic cases and their answer keys are not in this folder, so those results cannot be reproduced.

**Earlier test results** (kept as history, not reproducible from here): canteen flaws found, baseline 5/10, panel 6/10, critic 7/10; clinic 5/9, 6/9, 6/9. Panel and critic used about 7–9 times the baseline's tokens. The reviewers missed safety, unsupported-number and accessibility problems. Use `--mode panel` day to day.

## Architecture

### Today

```mermaid
flowchart LR
    CLI1[forgemind.cli] --> I[intake] --> T[technical] & F[feasibility] & P[product] --> C[critic / revise] --> S[synthesis] --> R[(runs/)]
    M[(memory)] --> CLI1 & CLI2 & CLI3
    CLI3[forgemind.repo] --> IX[clone + index] --> X[explore loop] --> AN[answer] --> CK[check citations] --> R
    CLI2[forgemind.research] --> PL[plan] --> Q[parallel search, no LLM] --> G[gather] --> E[extract claims] --> J[judge support] --> R
```

### Target (★ exists today)

```mermaid
flowchart TD
    UI[CLI ★ · web UI] --> API[FastAPI: start run, stream progress, approve]
    API --> WF
    subgraph WF[Workflows: one LangGraph graph each]
        direction LR
        W1[Scrutiny ★] ~~~ W2[Research ★] ~~~ W3[Repository ★] ~~~ W4[Plan and execute] ~~~ W5[Mentor] ~~~ W6[Hackathon / OSS]
    end
    WF --> CORE[Core: typed contracts ★ · evidence ★ · model access · budgets]
    CORE --> DET[Deterministic checks ★]
    CORE --> TOOLS[Tools: web ★ · papers ★ · Git ★ · code index ★ · Docker test runner]
    CORE --> MEM[(SQLite: memory ★ · tasks)]
    CORE --> EVAL[Eval suite · run records ★]
```

**Modules.** Each workflow is a subpackage with `schemas.py`, `graph.py` and its own entry point. Workflows share contracts, evidence and tools; they do not import each other. A workflow may read another's saved results through storage.

**Agents.** A specialist is a role prompt, a typed input and output, and an allowed tool list. Tools are plain Python that the graph calls; a model never gets a shell or write access. A specialist is added only when the eval shows it finds something the others miss.

**Tool interface.** Each tool returns typed data or raises a typed error, and its calls are recorded in the run. Search providers already work this way (`search(query) -> list[Hit]`). MCP can wrap the same functions later.

**Memory** (four kinds, kept apart):

| Kind | Stored as | Written when |
| --- | --- | --- |
| Profile and preferences | SQLite rows | You approve a proposed entry |
| Project knowledge: decisions, problems, lessons, milestones | SQLite rows with project, source run, date, superseded-by | You approve |
| Session history | Run records (JSON) | Every run |
| Working state | LangGraph state | Discarded, or checkpointed for resume |

Retrieval is filtered by project first, then ranked with SQLite full-text search. Embeddings are added only if a retrieval test fails without them.

**Repository intelligence.** Shallow clone into a sandbox folder; file map; Python `ast` (tree-sitter for other languages) for symbols and imports; text search; the model reads chosen line ranges and cites `file:line`, which code checks. Read-only. GitHub API for issues and pull requests.

**Execution.** Tasks with dependencies stored in SQLite. Tests run on a copy inside Docker with no network, a non-root user and limits on time and memory. Changes are proposed as diffs and applied only after you approve.

**Evaluation and observability.** Cases with expected results under `evals/`; a runner that records pass rate, tokens, seconds and failures per case; run records as the trace. LangSmith is optional.

## Stack (checked 27 Dec 2026)

| Choice | Why | Cost |
| --- | --- | --- |
| Python 3.13/3.14, LangGraph 1.3, Pydantic 2.14 | Already works; tests pass on both | None |
| LangChain only for `init_chat_model` | Swap providers without code changes | One dependency |
| Gemini `gemini-3.8-flash` | Has a free tier | Daily limits; check yours in AI Studio |
| Tavily, arXiv, OpenAlex | Search grounding is not on Gemini's free tier. Tavily gives 1,000 free credits a month | Tavily key; arXiv allows one request per 3 s |
| SQLite (FTS5) | One user, no server, works on Windows | Not for multi-user. Postgres + pgvector only if that changes |
| Docker for running tests | Real isolation from the host | Docker Desktop must be running |
| FastAPI + React/TypeScript (Vite), thin | A usable interface | Second toolchain (Node) |
| Not adding: Redis, task queues, microservices, a vector database | No requirement needs them yet | |

## Rules that do not change

- Agent findings are claims, not facts. Code marks what code verified.
- Nothing enters long-term memory without your approval.
- Reviewed files, web pages and repositories are untrusted input.
- Changing a repository, committing or opening a pull request needs your approval.
- No new agent or debate round without a test showing it helps.

## Plan to 1 January

Daily milestones, acceptance criteria and risks are in [docs/PLAN.md](docs/PLAN.md).

Proposed to leave until after 1 Jan (not yet agreed): autonomous multi-file code changes;
posting to GitHub; full-text PDF paper parsing; embeddings and reranking; MCP; cloud
deployment; running non-Python test suites; open-ended debate between specialists.

## Setup (Windows PowerShell)

Run these inside this folder. No need to activate the virtual environment.

```powershell
python3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q
Copy-Item .env.example .env   # first time only: this overwrites .env
notepad .env
```

| Key in `.env` | Needed for | Get it |
| --- | --- | --- |
| `GOOGLE_API_KEY` | every model call | https://aistudio.google.com/apikey |
| `TAVILY_API_KEY` | web search (papers work without it) | https://app.tavily.com |
| `OPENALEX_API_KEY` | optional, larger paper-search allowance | https://openalex.org/settings/api |

The tests need no key.

## Run

```powershell
# web interface: then open http://127.0.0.1:8000 (this computer only; there is no login)
.\.venv\Scripts\python.exe -m forgemind.api

# research: test the search keys first (uses no model quota)
.\.venv\Scripts\python.exe -m forgemind.research "hybrid retrieval" --check-search
.\.venv\Scripts\python.exe -m forgemind.research "When does hybrid retrieval beat pure vector search?"

# memory (no model calls)
.\.venv\Scripts\python.exe -m forgemind.memory add "We use SQLite only" --kind decision --project forgemind
.\.venv\Scripts\python.exe -m forgemind.memory recall "database" --project forgemind
.\.venv\Scripts\python.exe -m forgemind.memory propose runs\<run>.json   # then: approve <ids>
.\.venv\Scripts\python.exe -m forgemind.memory list --history

# repository (read-only; 2 to 5 model calls)
.\.venv\Scripts\python.exe -m forgemind.repo https://github.com/jruere/multiprocessing-logging "On newer Python versions the receiver thread no longer exits cleanly when its queue is closed. Which lines are responsible, and why?" --ref 3449c4e785bb61c99111c05e69c2dba0c2ab6cd1

# rulebook or project brief (1 model call, 2 with --idea)
.\.venv\Scripts\python.exe -m forgemind.rulebook rules.pdf --idea idea.md --project my-event

# tasks, sandboxed tests and approved fixes (needs Docker Desktop, or Docker in WSL:
# `sudo apt-get install -y docker.io` in Ubuntu, then FORGEMIND_DOCKER_WSL=Ubuntu in .env)
.\.venv\Scripts\python.exe -m forgemind.execution plan "Add CSV export with tests" --project demo
.\.venv\Scripts\python.exe -m forgemind.execution build-sandbox   # once
.\.venv\Scripts\python.exe -m forgemind.execution test evals\demo_bug
.\.venv\Scripts\python.exe -m forgemind.execution fix evals\demo_bug    # then: apply <run_id>
# Browser fix approval is disabled unless FORGEMIND_ALLOWED_FOLDERS is set (comma/semicolon separated).

# scrutiny
.\.venv\Scripts\python.exe -m forgemind.cli proposal.pdf --members 3 --hours 12 --mode panel

# hackathon session (connects rulebook, research, scrutiny, repository, plan, fix).
.\.venv\Scripts\python.exe -m forgemind.hackathon --help

# mentor (two-stage: pose a question first, then assess your answer).
.\.venv\Scripts\python.exe -m forgemind.mentor "Docker sandbox isolation"

# open-source issue plan (strictly read-only).
.\.venv\Scripts\python.exe -m forgemind.opensource https://github.com/owner/repo/issues/123

# evaluation runner (offline smoke test, or paced live runs; never reads expected.md).
.\.venv\Scripts\python.exe evals\runner.py --offline
```

| Command | Model calls, before retries |
| --- | --- |
| research | 3 |
| rulebook | 1, or 2 with an idea |
| repository | 3 to 6 |
| scrutiny `baseline` | 1 |
| scrutiny `panel` | 5 |
| scrutiny `critic` (default) | 6 when clean, 14 at most |

When a model's daily quota is used up, or it keeps failing with a temporary error, the next one in `FORGEMIND_BACKUP_MODEL` takes over (default: 3.5 Flash Lite, then 3.8 Flash), and the report footer names what answered.

`--context file` adds background. `--project name` groups runs and selects that project's memory (scrutiny defaults to the file name; `--no-memory` turns it off for scrutiny, useful when comparing modes). Memory lives in `forgemind.db`, which is private and ignored by Git; approved entries are sent to the model. Each run writes `.md` and `.json` to `runs/`, including the full input and retrieved text, so treat `runs/` as private. Free API tiers may use your inputs to improve products; your search queries also go to Tavily, arXiv and OpenAlex.

The interface is prebuilt, so running it needs no Node. To change it: `cd web`, `npm install`,
`npm run build`.

## Reading the code

Start here: `core/workflows.py` (what can run) → `core/context.py` (what a run is given) →
`core/runs.py` (how it is recorded) → `api/app.py` (HTTP, no logic).

Scrutiny: `schemas.py` → `state.py` → `graph.py` (fan-out, fan-in, `Send`) → `nodes.py` (model calls) → `logic.py` (no LLM).

Memory: `memory/store.py` (no LLM).

Repository: `repo/source.py` (no LLM) → `repo/graph.py` (a LangGraph loop: the conditional edge either returns to `explore` or moves to `answer`).

Research: `research/graph.py` → `search.py` (no LLM) → `verify.py` (no LLM) → `report.py`.

## How we update this file

After each step: update the status table, weaknesses and plan, change the date.
