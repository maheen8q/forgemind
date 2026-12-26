# ForgeMind

A personal multi-agent **engineering intelligence and execution system** that also teaches.
It should research, analyse, argue with itself, work inside real repositories, remember
what was decided, and make its owner a stronger engineer.

It is not only a proposal checker. Proposal scrutiny is the first workflow.

**Last updated:** 27 Dec 2026 · **Stage:** 1 in progress · **Target:** a basic version of each capability by 31 Dec

## Vision

| Capability | What it means | Status |
| --- | --- | --- |
| Multi-agent collaboration | Independent specialists, cross-examination, critic loops, evidence-backed synthesis | Partly built |
| Engineering intelligence | Architecture, algorithms, maths checks, complexity, technical decisions | Partly built (review of proposals, one capacity check) |
| Research intelligence | Web, papers, documentation, competitors, source verification | Not built |
| Repository intelligence | Explore codebases, dependencies, debugging, tests | Not built |
| Engineering execution | Task breakdown, implementation plans, code help, testing | Not built |
| Persistent memory | Projects, decisions, learning progress, mistakes, preferences | Not built |
| Hackathon and open source | Rulebooks, judging strategy, GSoC research, contribution plans | Not built (rules can be passed with `--context`) |
| Teaching | Challenges your reasoning, explains decisions and code | Not built |

## Where we stand

**Works today**

- Scrutiny of one `.md`, `.txt` or `.pdf` proposal.
- Intake, three reviewers in parallel, optional critic with bounded revision, synthesis.
- Capacity arithmetic and quote matching done by code, not by the model.
- Each finding carries evidence that only code can create.
- Every run is saved as Markdown and as JSON (full proposal, all rounds, token count).
- Three modes for comparison: `baseline`, `panel`, `critic`.

**What testing showed** (two small proposals with planted flaws, written for this purpose)

| Proposal | Baseline | Panel | Critic |
| --- | --- | --- | --- |
| Canteen, flaws found (before the code check) | 5/10 | 6/10 | 7/10 |
| Clinic, flaws found | 5/9 | 6/9 | 6/9 |

- The extra canteen flaw in critic mode did not come from the critic.
- The critic has never triggered a revision on a real run.
- On the clinic run, panel and critic used about 7 to 9 times the baseline's tokens.
- Use `--mode panel` day to day until the critic shows it helps.

**Known weaknesses**

- Runs are saved but nothing reads them back yet: no comparison or memory.
- The reviewers missed safety, unsupported-number and accessibility problems on the clinic case.
- No web research: competitor, rule and statistic claims are unverified.

## Architecture today

```mermaid
flowchart TD
    A[Proposal + team] --> I[Intake]
    I --> T[Technical]
    I --> F[Feasibility]
    I --> P[Product]
    T & F & P --> C{Critic}
    C -->|blocking challenge| R[Revise]
    R --> C
    C -->|done or limit reached| S[Synthesis]
    S --> M[Markdown report]
```

In `panel` mode the reviewers go straight to synthesis.

## Target architecture

```mermaid
flowchart TD
    UI[Command line now, API and UI later] --> W
    subgraph W[Workflows, one graph each]
        direction LR
        W1[Scrutiny] ~~~ W2[Research] ~~~ W3[Repository] ~~~ W4[Execution and mentor]
    end
    W --> K[Shared core: agent contract, evidence, deterministic checks, model access]
    K --> L[Tools: web, papers, Git, sandboxed tests]
    K --> D[Storage: run records, project memory, your profile]
```

Of this, only the command line, Scrutiny and part of the core exist.

## Rules that do not change

- Agent findings are claims, not facts. Code marks what code verified.
- Nothing enters long-term memory without your approval.
- Reviewed files, web pages and repositories are untrusted input.
- Changing a repository, committing or opening a pull request needs your approval.
- No new agent or debate round without a test showing it helps.

## Roadmap

A stage is done only when it passes its test.

| Stage | Adds | Passes when |
| --- | --- | --- |
| 1. Prototype ✅ | Scrutiny graph, baseline, capacity check | Runs end to end on two cases |
| 2. Evidence and research | Search with citations | Sampled claims match their sources |
| 3. Memory | Profile, project records, resume | A later session uses an earlier decision correctly |
| 4. Repository intelligence | Read-only exploration and tracing | Explains a real issue with correct files and lines |
| 5. Execution and mentoring | Plans, sandboxed tests, approvals | Fixes are verified by tests |
| 6. Hackathon and GSoC | Rulebooks, judging practice, contributions | Relied on for a real event or contribution |

### Stage 1, step by step

- [x] 1.1 Save every run as structured JSON beside the report
- [x] 1.2 Record each finding's evidence and whether code verified it
- [x] 1.3 Only code may mark something as computed
- [ ] 1.4 Run it on a real hackathon idea and note what it got wrong
- [ ] 1.5 Fix the most important of those gaps

## Setup (Windows PowerShell)

Run these inside this folder. No need to activate the virtual environment.

```powershell
python3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q
Copy-Item .env.example .env   # first time only: this overwrites .env
notepad .env                  # paste a key from https://aistudio.google.com/apikey
```

The tests need no key.

## Run

```powershell
.\.venv\Scripts\python.exe -m forgemind.cli proposal.pdf --members 3 --hours 12 --mode panel
```

| Mode | Model calls |
| --- | --- |
| `baseline` | 1 |
| `panel` | 5 |
| `critic` (default) | 6 when clean, 14 at most, before retries |

`--context rules.md` adds event rules, dates and judging criteria. `--project name` groups runs (default: file name). Each run writes a `.md` report and a
`.json` record to `runs/`. The record includes the whole proposal, so treat `runs/` as private.

Free API tiers have daily limits and may use your inputs to improve products. Check the
terms before sending anything private.

## Reading the code

1. `schemas.py`: the data
2. `state.py`: what the graph remembers
3. `graph.py`: fan-out, fan-in, `Send`
4. `nodes.py`: the model calls
5. `logic.py`: checks, stopping rules and revision, no LLM

## Plan to 31 December

Basic versions only. Each still has to pass its roadmap test before it counts as done.

| Date | Build |
| --- | --- |
| 27 Dec | Run records and evidence (done) |
| 28 Dec | Web research with sources |
| 29 Dec | Memory: your profile and project records |
| 30 Dec | Read-only repository exploration |
| 31 Dec | Mentor mode and implementation planning |

Not in this version: running code in a sandbox, automatic code changes, an API or web UI.

## How we update this file

After each step: tick the box, update the status table and weaknesses, change the date.
