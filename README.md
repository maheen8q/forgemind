# ForgeMind

Three reviewers (technical, feasibility, product) examine a proposal in parallel, a
critic challenges them, and a synthesis step gives a verdict.

## Setup (Windows PowerShell)

Run these inside this folder. No need to activate the virtual environment.

```powershell
python3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q
Copy-Item .env.example .env
notepad .env          # paste a key from https://aistudio.google.com/apikey
```

The tests need no key.

## Run

```powershell
.\.venv\Scripts\python.exe -m forgemind.cli proposal.pdf --members 3 --hours 12 --mode critic
```

- `--mode baseline` one prompt (1 call)
- `--mode panel` three reviewers, no critic (5 calls)
- `--mode critic` full loop (6 calls when clean, 14 at most, before retries)
- `--context rules.md` event rules, dates, judging criteria

Reports are saved in `runs/`.

## Where to read the code, in order

1. `schemas.py`  the data
2. `state.py`    what the graph remembers
3. `graph.py`    fan-out, fan-in, `Send`
4. `nodes.py`    the model calls
5. `logic.py`    stopping rules and revision, no LLM

## Limits

- No web research: competitor, rule and statistic claims are unverified.
- No memory or checkpointing: a crashed run starts again.
- Free API tiers have rate limits and may use your inputs to improve products. Check
  the terms before sending anything private.
