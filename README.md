# ForgeMind

A personal multi-agent **engineering intelligence and execution system** that also teaches.
It should research, analyse, argue with itself, work inside real repositories, remember
what was decided, and make its owner a stronger engineer.

It is not only a proposal checker. Proposal scrutiny is the first workflow.

**Last updated:** 27 Dec 2026 · **Target:** a working release on 1 Jan 2027 · **Next hard date:** hackathon, 4–5 Jan

## Status

Levels: **1** implemented and tested · **2** implemented, not adequately tested · **3** partial · **4** stubbed · **5** not implemented. "Tested" means automated tests with a fake model, unless a live run is mentioned.

| Capability | Level | What is really there |
| --- | --- | --- |
| Proposal scrutiny (first workflow) | 1 | Intake, three parallel reviewers, synthesis. Live runs on two small cases |
| Critic and revision loop | 2 | Logic tested. Has never triggered a revision on a real run, so its value is unproven |
| Specialist independence | 3 | Three prompts on one model. No separate tools, no cross-examination between specialists |
| Deterministic verification | 3 | Hours, one capacity formula, quote matching. Capacity inputs are extracted by the model and only checked for presence |
| Run records (JSON + Markdown) | 1 | Written, never read back |
| Research: web and papers | 2 | arXiv and OpenAlex run live 27 Dec. Web search (Tavily) not yet run live |
| Citation checking | 2 | Code checks the quote is in the named source; a second model call judges support. Ran live; no claim has been checked by hand yet |
| Repository intelligence | 2 | Clone, Python symbol index, search and read loop, checked `file:line`. Cloning tried on a real repository; no live model run yet. No imports map, issues or pull requests |
| Engineering planning and execution | 5 | |
| Persistent memory | 1 | SQLite, approval, project isolation tested across processes. One live run (27 Dec) applied a saved decision and cited it |
| Mentor mode | 5 | |
| Hackathon and open-source workflows | 5 | Event rules can be passed with `--context` |
| Web interface / API | 5 | |
| Evaluation | 3 | One answer key (`rasta`), scored by hand. No automated scoring |
| Observability | 3 | Logs, token and time counts |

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
- A quota error part-way through a scrutiny loses the finished reviews (no checkpointing).
- Model errors that cannot succeed on retry (bad key) are still retried twice.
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

Each day ends with tests passing, one live run, and this file updated. A milestone counts only when its acceptance test passes.

### 27 Dec: foundations and research (code done, live check open)
- **Files:** `logic.py`, `research/`, `tests/`
- **Accept:** `--check-search` passes for all three providers; on 3 questions, you open 10 cited claims and at least 8 are fairly stated by the source
- **Risk:** provider response formats are taken from documentation, not yet seen live

### 28 Dec: project memory ✅ passed 27 Dec
- **Files:** new `memory/`; small changes to both entry points
- **Depends on:** run records
- **Tasks:** SQLite schema; propose → approve → save; retrieve by project; `decide`, `recall`, `forget`; give relevant entries to scrutiny and research
- **Accept:** a decision saved in one process is used correctly in a later one; another project's entries never appear
- **Tests:** schema, isolation between projects, superseding, unapproved entries never retrieved
- **Deliverable:** `python -m forgemind.memory`
- **Risk:** irrelevant entries polluting prompts

### 29 Dec: repository intelligence (first version 27 Dec, live check open)
- **Files:** new `repo/`
- **Depends on:** shared claim checking
- **Tasks:** clone, file map, symbol and import index, search, question and issue investigation with `file:line` citations
- **Accept:** on `jruere/multiprocessing-logging` before fix #58, cites the faulty `except` clause in `_receive`; every citation exists. (It has one source file, so naming files alone would prove nothing)
- **Still to build after this:** imports and dependency map, reading issues and pull requests from GitHub
- **Tests:** fixture repository, path escape, symlinks, huge and binary files
- **Deliverable:** `python -m forgemind.repo <url> "question"`
- **Risk:** large repositories exceed context or quota

### 30 Dec: planning and safe execution
- **Files:** new `execution/`, `Dockerfile.sandbox`
- **Depends on:** memory, repo
- **Tasks:** goal → tasks with dependencies; track status; run pytest in Docker; explain failures; propose a diff; apply on approval
- **Accept:** a planted bug is found from a failing test, and the approved diff makes it pass
- **Tests:** dependency cycles, no network inside sandbox, timeout, nothing changes without approval
- **Deliverable:** `python -m forgemind.execution`
- **Risk:** Docker on Windows; dependency installation inside a sandbox with no network. First version: Python projects only

### 31 Dec: interface and mentor mode
- **Files:** new `api/`, `web/`, `mentor/`
- **Depends on:** the four workflows above
- **Tasks:** start a run, watch progress, read reports, approve memory and diffs; mentor asks for your approach before showing its own
- **Accept:** every workflow usable from the browser; the mentor never reveals its answer first
- **Tests:** API with fake model, approval cannot be bypassed, local-only binding
- **Deliverable:** `uvicorn` command and a page
- **Risk:** largest day. Cut polish, not function

### 1 Jan: hackathon and open-source workflows, evaluation, release
- **Files:** new `hackathon/`, `evals/run.py`
- **Depends on:** research, repo, memory
- **Tasks:** rulebook → requirements with quoted rules; judging-criteria review; GitHub issue → contribution plan; eval runner over all workflows; clean install from scratch
- **Accept:** rules are quoted correctly from a real rulebook; eval report shows pass rate, tokens, time, failures
- **Deliverable:** tagged 0.9 release
- **Risk:** free-tier quota may not cover a full eval run

### Parallel work
Repository indexing, memory schema and the web page shell do not depend on each other.

### Proposed to leave until after 1 Jan (not yet agreed)
Autonomous multi-file code changes; posting to GitHub (comments, pull requests); full-text PDF paper parsing; embeddings and reranking; MCP; cloud deployment; running non-Python test suites; free-form debate between specialists.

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

# scrutiny
.\.venv\Scripts\python.exe -m forgemind.cli proposal.pdf --members 3 --hours 12 --mode panel
```

| Command | Model calls, before retries |
| --- | --- |
| research | 3 |
| scrutiny `baseline` | 1 |
| scrutiny `panel` | 5 |
| scrutiny `critic` (default) | 6 when clean, 14 at most |

`--context file` adds background. `--project name` groups runs and selects that project's memory (scrutiny defaults to the file name; `--no-memory` turns it off for scrutiny, useful when comparing modes). Memory lives in `forgemind.db`, which is private and ignored by Git; approved entries are sent to the model. Each run writes `.md` and `.json` to `runs/`, including the full input and retrieved text, so treat `runs/` as private. Free API tiers may use your inputs to improve products; your search queries also go to Tavily, arXiv and OpenAlex.

## Reading the code

Scrutiny: `schemas.py` → `state.py` → `graph.py` (fan-out, fan-in, `Send`) → `nodes.py` (model calls) → `logic.py` (no LLM).

Memory: `memory/store.py` (no LLM).

Repository: `repo/source.py` (no LLM) → `repo/graph.py` (a LangGraph loop: the conditional edge either returns to `explore` or moves to `answer`).

Research: `research/graph.py` → `search.py` (no LLM) → `verify.py` (no LLM) → `report.py`.

## How we update this file

After each step: update the status table, weaknesses and plan, change the date.
