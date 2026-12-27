"""End-to-end offline integration tests across ForgeMind's connected workflows.

No network, no API keys, no Docker required: verifies workflow handoffs,
deterministic stale tracking, citation propagation, task replanning,
hash-locked fix apply, two-stage mentor, read-only opensource, and eval runner.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import httpx
import pytest
from langchain_core.runnables import RunnableLambda

from forgemind import nodes
from forgemind.core.context import Context
from forgemind.core.runs import RunService, RunStore
from forgemind.execution import fix, sandbox
from forgemind.execution.__main__ import record_apply
from forgemind.execution.tasks import (
    DesignComponent,
    DesignDraft,
    PlanDraft,
    TaskDraft,
    TaskStore,
)
from forgemind.hackathon import graph as session_graph
from forgemind.hackathon.store import SessionStore
from forgemind.mentor.schemas import FeedbackDraft, QuestionDraft
from forgemind.opensource.schemas import CitationDraft, PlanOutputDraft, SearchPlanDraft
from forgemind.research import search as research_search
from forgemind.research.schemas import (
    ClaimDraft,
    ExtractDraft as ResearchExtract,
    JudgeDraft,
    Judgement,
    PlanDraft as ResearchPlan,
    Query,
)
from forgemind.rulebook.graph import (
    AssessDraft,
    Criterion,
    CriterionCheck,
    Deadline,
    ExtractDraft as RulebookExtract,
    Rule,
    RuleCheck,
)
from forgemind.schemas import (
    CritiqueDraft,
    FindingDraft,
    ProblemDefinition,
    ReviewDraft,
    SynthesisDraft,
    TeamContext,
)
from test_execution import GOOD, local_runner

RULES = (
    "All project-specific work must be produced during the event.\n"
    "Submit the repository by 12:00 PM on Day 2.\n"
    "Design 60\nDemo 40\n"
)
PAGE = "Vector search alone misses exact identifiers, so hybrid retrieval adds keyword matching."
ATOM = (
    f'<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
    f'<id>http://arxiv.org/abs/2401.00001v1</id><title>Hybrid retrieval</title>'
    f'<summary>{PAGE}</summary><published>2024-01-01T00:00:00Z</published>'
    f'</entry></feed>'
)


def _research_transport(request: httpx.Request) -> httpx.Response:
    if request.url.host == "export.arxiv.org":
        return httpx.Response(200, text=ATOM)
    return httpx.Response(200, json={"results": [{
        "doi": "https://doi.org/10.1/x",
        "display_name": "Hybrid Note",
        "abstract_inverted_index": {"hybrid": [0], "retrieval": [1], "helps": [2]},
    }]})


class UnifiedFakeModel:
    """Single router dispatching structured output across all ForgeMind workflows."""

    def __init__(self, *, scrutiny_blocker: bool = True, fix_edits=()):
        self.scrutiny_blocker = scrutiny_blocker
        self.fix_edits = list(fix_edits)
        self.seen_prompts: list[tuple[str, str]] = []
        self._fix_idx = 0

    def with_structured_output(self, schema):
        def reply(messages):
            prompt = str(messages[1][1]) if len(messages) > 1 else ""
            self.seen_prompts.append((schema.__name__, prompt))

            # Rulebook
            if schema is RulebookExtract:
                return RulebookExtract(
                    rules=[Rule(
                        text="Fresh work only",
                        disqualifying=True,
                        quote="All project-specific work must be produced during the event.",
                    )],
                    criteria=[
                        Criterion(name="Design", points=60, quote="Design 60"),
                        Criterion(name="Demo", points=40, quote="Demo 40"),
                    ],
                    deadlines=[Deadline(
                        what="repository",
                        when="12:00 PM Day 2",
                        quote="Submit the repository by 12:00 PM on Day 2.",
                    )],
                    stated_total=100,
                    unclear=[],
                )
            if schema is AssessDraft:
                return AssessDraft(
                    rules=[RuleCheck(id="R1", status="ok", why="built at event", action="keep")],
                    criteria=[CriterionCheck(id="C1", strength="clear", gap="none", action="demo")],
                )

            # Research
            if schema is ResearchPlan:
                return ResearchPlan(queries=[Query(text="hybrid retrieval", kind="paper")])
            if schema is ResearchExtract:
                return ResearchExtract(
                    claims=[ClaimDraft(
                        text="Hybrid retrieval helps exact identifier recall.",
                        source_id="S1",
                        quote=PAGE,
                        kind="reported_fact",
                    )],
                    open_questions=[],
                )
            if schema is JudgeDraft:
                return JudgeDraft(
                    judgements=[Judgement(claim_id="K1", support="supported", note="")],
                    contradictions=[],
                )

            # Scrutiny
            if schema is ProblemDefinition:
                return ProblemDefinition(
                    statement="Flood routing MVP",
                    requirements=["route around floods"],
                    constraints=["12 hours"],
                    assumptions=[],
                    unknowns=[],
                    success_criteria=["working demo"],
                )
            if schema is ReviewDraft:
                sev = "blocker" if self.scrutiny_blocker else "minor"
                return ReviewDraft(findings=[FindingDraft(
                    title="Scope risk",
                    severity=sev,
                    claim="Full city routing exceeds 12h." if self.scrutiny_blocker else "Trim polish.",
                    reasoning="Limited team hours.",
                    basis="inference",
                    quote="flood routing",
                    action="Narrow to one district.",
                )])
            if schema is CritiqueDraft:
                return CritiqueDraft(resolutions=[], challenges=[])
            if schema is SynthesisDraft:
                return SynthesisDraft(
                    verdict="reduce_scope" if self.scrutiny_blocker else "proceed",
                    summary="Narrow scope first." if self.scrutiny_blocker else "Ready to build.",
                    top_risks=[],
                    changes=["Cut extras."],
                )
            if schema is TeamContext:
                return TeamContext(members=3, productive_hours_per_person=12.0, skills=[])

            # Plan
            if schema is DesignDraft:
                return DesignDraft(
                    summary="Single-district routing prototype",
                    components=[DesignComponent(name="api", responsibility="routing endpoint")],
                    interfaces=["POST /route"],
                    data=["roads table"],
                    risks=["map data size"],
                )
            if schema is PlanDraft:
                return PlanDraft(tasks=[
                    TaskDraft(key="A", title="Build graph loader", acceptance="loads JSON", hours=3),
                    TaskDraft(key="B", title="Expose route API", acceptance="returns path",
                              depends_on=["A"], hours=4),
                ])

            # Fix
            if schema is fix.FixDraft:
                edit = self.fix_edits[min(self._fix_idx, len(self.fix_edits) - 1)]
                self._fix_idx += 1
                return fix.FixDraft(diagnosis="Missing cast", edits=[edit])

            # Mentor
            if schema is QuestionDraft:
                return QuestionDraft(
                    question="Why use --network none in a test sandbox?",
                    focus="isolation",
                    hint="Think about untrusted tests.",
                )
            if schema is FeedbackDraft:
                return FeedbackDraft(
                    assessment="strong",
                    what_you_got_right=["Blocks outbound calls and exfiltration."],
                    gaps=[],
                    explanation="Disabling networking prevents tests from reaching APIs or hosts.",
                    follow_up="What stops a test from modifying host files?",
                )

            # OpenSource
            if schema is SearchPlanDraft:
                return SearchPlanDraft(terms=["avg"], reads=["calc.py"])
            if schema is PlanOutputDraft:
                return PlanOutputDraft(
                    issue_summary="Empty input crashes avg",
                    scope="Guard len(items) == 0",
                    citations=[CitationDraft(
                        path="calc.py",
                        line=2,
                        quote="return sum(items) / len(items)",
                        why="ZeroDivisionError on empty list",
                    )],
                    steps=["Handle empty list explicitly."],
                    tests_to_add_or_run=["test_avg_empty"],
                    questions_for_maintainers=["Return 0.0 or raise ValueError?"],
                )

            raise AssertionError(f"Unhandled schema in UnifiedFakeModel: {schema}")

        return RunnableLambda(reply)


@pytest.fixture(autouse=True)
def _fast_retries(monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    monkeypatch.setattr(research_search.time, "sleep", lambda _: None)


def test_full_hackathon_loop_end_to_end(tmp_path, monkeypatch):
    """rulebook -> research -> scrutiny (blocker) -> research -> scrutiny -> plan/replan -> fix -> apply."""
    monkeypatch.chdir(tmp_path)
    db = tmp_path / "m.db"
    monkeypatch.setenv("FORGEMIND_MEMORY", str(db))
    monkeypatch.setattr(sandbox, "run_tests", local_runner)

    demo = Path(__file__).parents[1] / "evals" / "demo_bug"
    proj = tmp_path / "proj"
    shutil.copytree(demo, proj, ignore=shutil.ignore_patterns("__pycache__"))
    (proj / "pytest.ini").write_text("[pytest]\n")

    model = UnifiedFakeModel(scrutiny_blocker=True, fix_edits=[GOOD])
    runs = RunStore(db)
    sessions = SessionStore(db)
    service = RunService(
        runs,
        lambda: Context(
            env={"FORGEMIND_MODEL": "fake-e2e", "FORGEMIND_BACKUP_MODEL": "none"},
            model_factory=lambda _name: model,
            http=lambda: httpx.Client(transport=httpx.MockTransport(_research_transport)),
        ),
    )

    session = sessions.create("Spring Hack", "flood", idea="A flood routing app.")

    def run_stage(stage: str, raw: dict) -> str:
        prepared, input_ids = session_graph.prepare_stage_inputs(stage, raw, session.id, sessions, runs)
        job, _ = service.execute(stage, prepared, source="test")
        sessions.attach(session.id, stage, job, input_ids)
        return job

    # 1. Rulebook
    rb1 = run_stage("rulebook", {"rulebook": RULES, "idea": "A flood routing app."})
    assert runs.get(rb1)["status"] == "succeeded"

    # 2. Research (receives rulebook context)
    res1 = run_stage("research", {"question": "hybrid retrieval for road search"})
    assert runs.get(res1)["status"] == "succeeded"

    # 3. Scrutiny (blocker finding, receives verified [run=<id>] evidence)
    sc1 = run_stage("scrutiny", {
        "proposal": "A flood routing app.", "members": 3, "hours": 12, "mode": "panel",
    })
    sc1_row = runs.get(sc1)
    assert sc1_row["status"] == "succeeded"
    sc1_rec = json.loads(sc1_row["record"])
    assert any(f["severity"] == "blocker" for f in sc1_rec["findings"])
    # Confirm upstream run IDs were injected into scrutiny context.
    assert any(f"run={rb1}" in p or f"run={res1}" in p for name, p in model.seen_prompts if name == "ProblemDefinition")

    # Failed child run must NOT mark prior succeeded runs stale.
    bad_job = runs.create("research", {"project": "flood"}, "test")
    runs.start(bad_job)
    runs.fail(bad_job, "temporary quota error")
    sessions.attach(session.id, "research", bad_job)
    assert session_graph.load_session_view(session.id, sessions, runs).stale_runs == []

    # 4. Second research run DOES mark earlier scrutiny run stale.
    res2 = run_stage("research", {"question": "flood routing simplifications"})
    assert runs.get(res2)["status"] == "succeeded"
    view = session_graph.load_session_view(session.id, sessions, runs)
    assert sc1 in [r.run_id for r in view.stale_runs]

    # 5. Re-run scrutiny (clean verdict)
    model.scrutiny_blocker = False
    sc2 = run_stage("scrutiny", {
        "proposal": "A flood routing app.", "members": 3, "hours": 12, "mode": "panel",
    })
    assert json.loads(runs.get(sc2)["record"])["report"]["verdict"] == "proceed"

    # 6. Plan (creates tasks with hours), mark A done, then replan preserving done task.
    pl1 = run_stage("plan", {"goal": "Ship single-district flood routing MVP", "capacity_hours": 10})
    assert runs.get(pl1)["status"] == "succeeded"
    ts = TaskStore(db)
    tasks = ts.tasks("flood")
    assert [t.title for t in tasks] == ["Build graph loader", "Expose route API"]
    ts.set_status(tasks[0].id, "done")
    kept, created = ts.replan("flood", [
        TaskDraft(key="A", title="Build graph loader", acceptance="loads JSON", hours=3),
        TaskDraft(key="C", title="Add demo script", acceptance="runs cleanly",
                  depends_on=["A"], hours=2),
    ])
    assert kept == [tasks[0].id] and len(created) == 1
    with pytest.raises(ValueError, match="[Cc]ycle"):
        ts.replan("flood", [
            TaskDraft(key="X", title="X", acceptance="x", depends_on=["Y"]),
            TaskDraft(key="Y", title="Y", acceptance="y", depends_on=["X"]),
        ])

    # 7. Fix (does not modify source files) -> verify diff_hash -> apply -> fix-apply audit row.
    original = (proj / "capacity.py").read_bytes()
    fx_id = run_stage("fix", {"folder": str(proj)})
    fx_row = runs.get(fx_id)
    assert fx_row["status"] == "succeeded"
    assert (proj / "capacity.py").read_bytes() == original
    fx_rec = json.loads(fx_row["record"])
    dhash = fx_rec["diff_hash"]
    proposal = fix.Proposal.model_validate(fx_rec["proposal"])
    diff_text = fix.preview(proposal, dhash)
    assert fix.diff_hash(diff_text) == dhash
    changed = fix.apply(proposal, dhash)
    apply_id = record_apply(runs, proposal, changed, dhash, f"run:{fx_id}", fx_id)
    assert local_runner(proj).passed
    assert runs.get(apply_id)["workflow"] == "fix-apply"


def test_mentor_and_opensource_integration_through_run_service(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    db = tmp_path / "m.db"
    monkeypatch.setenv("FORGEMIND_MEMORY", str(db))
    model = UnifiedFakeModel()
    runs = RunStore(db)
    service = RunService(
        runs,
        lambda: Context(
            env={"FORGEMIND_MODEL": "fake-e2e", "FORGEMIND_BACKUP_MODEL": "none"},
            model_factory=lambda _name: model,
        ),
    )

    # Mentor pose -> assess
    q_id, q_out = service.execute("mentor", {"topic": "Docker sandbox isolation"})
    assert "answer" not in q_out.record and "explanation" not in q_out.record
    a_id, a_out = service.execute("mentor", {
        "question_run_id": q_id,
        "user_answer": "It blocks network exfiltration during tests.",
    })
    assert runs.get(a_id)["status"] == "succeeded"
    assert a_out.record["feedback"]["assessment"] == "strong"

    # OpenSource read-only on local repo
    repo = tmp_path / "oss"
    repo.mkdir()
    (repo / "calc.py").write_text("def avg(items):\n    return sum(items) / len(items)\n")
    o_id, o_out = service.execute("opensource", {
        "target": str(repo),
        "issue_text": "Calling avg([]) raises ZeroDivisionError.",
    })
    assert runs.get(o_id)["status"] == "succeeded"
    assert o_out.record["citations"][0]["verified"] is True


def test_eval_runner_offline_never_leaks_expected_md(tmp_path):
    runner_path = Path(__file__).parents[1] / "evals" / "runner.py"
    spec = importlib.util.spec_from_file_location("forgemind_eval_runner", runner_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.modules.pop(spec.name, None)

    cases_dir = tmp_path / "cases"
    case = cases_dir / "sample"
    case.mkdir(parents=True)
    sentinel = "SECRET_ANSWER_KEY_NEVER_SEND_TO_MODEL"
    (case / "expected.md").write_text(f"# Key\n{sentinel}\n", encoding="utf-8")
    (case / "proposal.md").write_text("A sample flood routing app for 3 people in 12h.", encoding="utf-8")

    model = UnifiedFakeModel(scrutiny_blocker=False)
    results = mod.run_offline_suite(lambda _name: model, cases_dir=cases_dir)
    assert len(results) == 1
    assert results[0].passed is True
    assert results[0].status == "succeeded"
    assert results[0].model_calls > 0
    assert all(sentinel not in prompt for _, prompt in model.seen_prompts)
    table = mod.format_table(results)
    assert "sample" in table and "PASS" in table
    report_path = mod.write_report(results, tmp_path / "reports")
    assert report_path.is_file()
