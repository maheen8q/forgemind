"""The registry. To add a workflow: an input model and a run function, then @register."""

import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from langchain_core.runnables import RunnableLambda
from pydantic import BaseModel, ConfigDict, Field

from .. import logic, memory, nodes, record, render
from ..execution import fix, sandbox
from ..execution.graph import build_fix_graph
from ..execution.graph import initial_state as fix_state
from ..execution.plan_graph import build_plan_graph
from ..execution.plan_graph import initial_state as plan_state
from ..execution.plan_render import render_plan_markdown
from ..execution.plan_validator import diff_plan_versions
from ..execution.planning_context import normalize_planning_context
from ..execution.planning_schemas import (
    PLAN_PROMPT_VERSION,
    PLAN_SCHEMA_VERSION,
    PlanningContext,
    ScopeItem,
    TeamMember,
)
from ..execution.tasks import TaskStore, order as order_tasks
from ..graph import build_graph, initial_state
from ..mentor.graph import build_mentor_graph
from ..mentor.graph import initial_state as mentor_state
from ..opensource.graph import build_opensource_graph
from ..opensource.graph import initial_state as opensource_state
from ..opensource.issues import fetch_issue, parse_issue_url, repo_url_for
from ..opensource.schemas import IssueData
from ..repo.graph import build_repo_graph
from ..repo.graph import initial_state as repo_state
from ..repo.report import markdown as repo_markdown
from ..repo.source import Repo, fetch, head_commit, parse_github
from ..research import report as research_report
from ..research.graph import build_research_graph
from ..research.graph import initial_state as research_state
from ..research.search import providers_from_env
from ..rulebook.graph import build_rulebook_graph
from ..rulebook.graph import initial_state as rulebook_state
from ..rulebook.report import markdown as rulebook_markdown
from ..schemas import TeamContext
from .context import Context


@dataclass
class Outcome:
    run_id: str
    label: str  # file suffix
    summary: str
    markdown: str
    record: dict

    def save(self, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / f"{self.run_id}-{self.label}.md"
        out.write_text(self.markdown, encoding="utf-8")
        out.with_suffix(".json").write_text(json.dumps(self.record, indent=1), encoding="utf-8")
        return out


@dataclass(frozen=True)
class Workflow:
    name: str
    title: str
    inputs: type[BaseModel]
    run: Callable[[BaseModel, Context], Outcome]
    read_only: bool = True
    requires_approval: bool = False


REGISTRY: dict[str, Workflow] = {}


def register(name: str, title: str, inputs: type[BaseModel], *,
             read_only: bool = True, requires_approval: bool = False):
    def wrap(run):
        if name in REGISTRY:
            raise ValueError(f"workflow {name} is already registered")
        REGISTRY[name] = Workflow(name, title, inputs, run,
                                  read_only=read_only, requires_approval=requires_approval)
        return run
    return wrap

def get(name: str) -> Workflow:
    if name not in REGISTRY:
        raise ValueError(f"unknown workflow {name!r}; known: {', '.join(sorted(REGISTRY))}")
    return REGISTRY[name]


class Inputs(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelt field must not be ignored
    project: str | None = Field(None, max_length=100)


def new_run_id() -> str:
    return f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"


class ScrutinyInputs(Inputs):
    proposal: str = Field(min_length=1, max_length=200_000)
    members: int = Field(ge=1, le=100)
    hours: float = Field(gt=0, le=1000, description="Productive hours per person")
    skills: list[str] = []
    context: str = Field("", max_length=100_000, description="Event rules, dates, criteria")
    mode: str = Field("panel", pattern="^(baseline|panel|critic)$")
    use_memory: bool = True


@register("scrutiny", "Proposal scrutiny", ScrutinyInputs)
def run_scrutiny(inputs: ScrutinyInputs, ctx: Context) -> Outcome:
    project = inputs.project or "default"
    context = inputs.context
    if inputs.use_memory:
        recalled = ctx.recall(inputs.proposal, project)
        if recalled:
            context = f"{context}\n\n{recalled}".strip()
    team = TeamContext(members=inputs.members, productive_hours_per_person=inputs.hours,
                       skills=inputs.skills)
    state = initial_state(inputs.proposal, team, context)
    model = ctx.model()
    critic_name = ctx.env.get("FORGEMIND_CRITIC_MODEL") or ctx.model_name
    start = time.time()
    challenges, checks, result = [], [], {}
    if inputs.mode == "baseline":
        runner = RunnableLambda(lambda s: nodes.baseline(model, s))
        findings, report = runner.invoke(state, {"callbacks": [ctx.usage]})
    else:
        critic = inputs.mode == "critic"
        graph = build_graph(model, critic=critic,
                            critic_model=ctx.model(critic_name) if critic else None)
        result = ctx.drive(graph, state, recursion_limit=15)
        challenges = logic.all_challenges(result["critiques"])
        latest = logic.latest_reviews(result["reviews"])
        findings = [f for r in latest.values() for f in r.findings]
        report = result["report"]
        checks = logic.computed_evidence(
            result["problem"].capacity_claims, f"{state['proposal']}\n{state['context']}")
    seconds, tokens = time.time() - start, ctx.tokens()
    models = {"main": ctx.model_name, "answered_by": ctx.answered_by()}
    if inputs.mode == "critic":
        models["critic"] = critic_name
    saved = record.build(state, result, findings, report, project=project, mode=inputs.mode,
                         models=models, checks=checks, tokens=tokens, seconds=seconds)
    saved = saved.model_copy(update={"run_id": ctx.run_id or saved.run_id})
    used_critic = f" critic_model={critic_name}" if inputs.mode == "critic" else ""
    footer = (f"\n---\nrun={saved.run_id} mode={inputs.mode} model={ctx.answered_by()}"
              f"{used_critic} seconds={seconds:.0f} tokens={tokens}\n")
    body = render.markdown(findings, report, challenges, [e.detail for e in checks])
    summary = f"Verdict: {report.verdict if report else 'none'} | findings: {len(findings)}"
    return Outcome(saved.run_id, inputs.mode, summary, body + footer,
                   saved.model_dump(mode="json"))


class ResearchInputs(Inputs):
    question: str = Field(min_length=3, max_length=2000)
    context: str = Field("", max_length=100_000)


@register("research", "Research with sources", ResearchInputs)
def run_research(inputs: ResearchInputs, ctx: Context) -> Outcome:
    context = inputs.context
    recalled = ctx.recall(inputs.question, inputs.project)
    if recalled:
        context = f"{context}\n\n{recalled}".strip()
    start = time.time()
    with ctx.http() as client:
        graph = build_research_graph(ctx.model(), providers_from_env(ctx.env, client))
        state = ctx.drive(graph, research_state(inputs.question, context))
    run = research_report.build(state, model=ctx.answered_by(), tokens=ctx.tokens(),
                                seconds=time.time() - start)
    run = run.model_copy(update={"run_id": ctx.run_id or run.run_id})
    summary = (f"Sources: {len(run.sources)} | claims: {len(run.claims)} | "
               f"problems: {len(run.errors)}")
    return Outcome(run.run_id, "research", summary, research_report.markdown(run),
                   run.model_dump(mode="json"))


class RepoInputs(Inputs):
    target: str = Field(description="https://github.com/<owner>/<name>, or a local folder "
                                    "when started from the command line")
    question: str = Field(min_length=3, max_length=4000)
    ref: str | None = None


@register("repository", "Repository investigation", RepoInputs)
def run_repository(inputs: RepoInputs, ctx: Context) -> Outcome:
    ctx.emit("clone")
    folder = fetch(inputs.target, inputs.ref, ctx.workdir / "repos")
    commit = head_commit(folder) if is_remote_target(inputs.target) else None
    if commit:
        ctx.emit(f"commit {commit[:10]}")
    repo = Repo(folder)
    meta = repo.summary_metadata()
    kinds_note = ", ".join(f"{k}={v}" for k, v in meta["by_kind"].items()) or "none"
    ctx.emit(
        f"indexed {meta['total_files']} files ({kinds_note}), "
        f"{meta['total_symbols']} symbols, {meta['skipped_count']} skipped"
    )
    question = inputs.question
    recalled = ctx.recall(question, inputs.project)
    if recalled:
        question += "\n\n" + recalled
    start = time.time()
    critic = ctx.env.get("FORGEMIND_CRITIC_MODEL")
    examiner = ctx.model(critic) if critic else None
    state = ctx.drive(build_repo_graph(ctx.model(), repo, examiner), repo_state(question),
                      recursion_limit=15)
    run_id, tokens = ctx.run_id or new_run_id(), ctx.tokens()
    at = f" commit={commit[:10]}" if commit else ""
    footer = (f"\n---\nrun={run_id}{at} model={ctx.answered_by()} tokens={tokens} "
              f"seconds={time.time() - start:.0f}\n")
    body = repo_markdown(inputs.target, inputs.ref, state, repo=repo)
    inv_status = state.get("investigation_status", "insufficient_evidence")
    evidence_ok = bool(state.get("evidence_sufficient"))
    repo_kind = state.get("repo_kind", meta["repo_kind"])
    saved = {
        **state,
        "findings": [f.model_dump() for f in state["findings"]],
        "schema_version": 1,
        "run_id": run_id,
        "target": inputs.target,
        "ref": inputs.ref,
        "commit": commit,
        "model": ctx.answered_by(),
        "tokens": tokens,
        "repo_metadata": meta,
        "investigation_status": inv_status,
        "evidence_sufficient": evidence_ok,
        "skipped_files": [s.model_dump() for s in repo.skipped_files],
        "strategy": state.get("strategy", "general"),
        "coverage": state.get("coverage", {}),
        "doc_conflicts": state.get("doc_conflicts", []),
        "uninspected_areas": state.get("uninspected_areas", []),
    }
    verified = sum(f.verified for f in state["findings"])
    disputed = sum(f.review in ("overstated", "wrong") for f in state["findings"])
    strategy = state.get("strategy", "general")
    cov = state.get("coverage") or {}
    src_note = (
        f" | source: {cov.get('source_files_inspected', 0)}/{cov.get('source_files_indexed', 0)}"
        if cov else ""
    )
    summary = (
        f"Status: {inv_status} [{strategy}/{repo_kind}]{src_note} | "
        f"citations: {verified}/{len(state['findings'])} | disputed: {disputed}"
    )
    if not evidence_ok and state.get("errors"):
        summary += f" | note: {str(state['errors'][-1])[:120]}"
    return Outcome(run_id, "repo", summary,
                   body + footer, saved)


class RulebookInputs(Inputs):
    rulebook: str = Field(min_length=50, max_length=150_000, description="Rules or project brief")
    idea: str = Field("", max_length=50_000, description="What you plan to build")


@register("rulebook", "Rulebook and idea check", RulebookInputs)
def run_rulebook(inputs: RulebookInputs, ctx: Context) -> Outcome:
    idea = inputs.idea
    if idea.strip():
        recalled = ctx.recall(idea, inputs.project)
        if recalled:
            idea = f"{idea}\n\n{recalled}"
    start = time.time()
    state = ctx.drive(build_rulebook_graph(ctx.model()),
                      rulebook_state(inputs.rulebook, idea))
    run_id, tokens = ctx.run_id or new_run_id(), ctx.tokens()
    footer = (f"\n---\nrun={run_id} model={ctx.answered_by()} tokens={tokens} "
              f"seconds={time.time() - start:.0f}\n")
    saved = {**state, "schema_version": 1, "run_id": run_id, "model": ctx.answered_by(),
             "tokens": tokens,
             "rule_checks": [c.model_dump() for c in state["rule_checks"]],
             "criterion_checks": [c.model_dump() for c in state["criterion_checks"]]}
    verified = sum(r["verified"] for r in state["rules"])
    summary = (f"Rules: {verified}/{len(state['rules'])} quotes found | "
               f"to read yourself: {len(state['missed'])}")
    return Outcome(run_id, "rulebook", summary, rulebook_markdown(state) + footer, saved)


class PlanInputs(Inputs):
    goal: str = Field(min_length=10, max_length=20_000)
    project: str = Field(min_length=1, max_length=100)
    capacity_hours: float | None = Field(
        default=None, gt=0, description="Available team person-hours"
    )
    replan: bool = Field(
        default=False, description="Replace unfinished tasks while preserving done tasks"
    )
    constraints: str = Field(
        default="", max_length=50_000,
        description="Binding upstream rulebook/scrutiny constraints separated from goal",
    )
    required_constraints: list[str] = Field(
        default_factory=list,
        description="Mandatory rule breaks and scrutiny blockers to track in validation",
    )
    upstream_run_ids: list[str] = Field(
        default_factory=list,
        description="Run IDs that supplied the constraints block",
    )
    planning_context: dict | None = Field(
        default=None,
        description="Serialized PlanningContext from a session or caller",
    )
    team_members: list[TeamMember] = Field(default_factory=list)
    elapsed_hours: float | None = Field(default=None, gt=0)
    reserve_hours: float | None = Field(default=None, ge=0)
    deadline: str = Field(default="", max_length=120)
    scope_items: list[ScopeItem] = Field(default_factory=list)
    existing_decisions: list[str] = Field(default_factory=list)
    strict_validation: bool = Field(default=False)
    max_revisions: int = Field(default=0, ge=0, le=5)
    previous_plan_id: str | None = Field(default=None)


def _load_previous_plan_record(db_path: Path, project: str, previous_id: str | None) -> dict | None:
    try:
        from .runs import RunStore
        rs = RunStore(db_path)
        row = rs.get(previous_id) if previous_id else None
        if row is None:
            for item in rs.list(limit=30):
                if item.get("workflow") == "plan" and item.get("project") == project.casefold() and item.get("status") == "succeeded":
                    row = rs.get(item["id"])
                    break
        if row and row.get("record"):
            raw = row["record"]
            return json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return None
    return None


@register("plan", "Design and plan tasks", PlanInputs)
def run_plan(inputs: PlanInputs, ctx: Context) -> Outcome:
    notes = ctx.recall(inputs.goal, inputs.project)
    db_path = ctx.resolved_db_path()
    store = TaskStore(db_path)
    existing_done = (
        [t.title for t in store.tasks(inputs.project) if t.status == "done"]
        if inputs.replan else []
    )
    enhanced = (
        inputs.planning_context is not None
        or inputs.strict_validation
        or inputs.max_revisions > 0
        or inputs.elapsed_hours is not None
        or inputs.reserve_hours is not None
        or bool(inputs.team_members)
        or bool(inputs.scope_items)
    )
    pctx: PlanningContext | None = None
    if inputs.planning_context is not None:
        pctx = PlanningContext.model_validate(inputs.planning_context)
        if inputs.team_members and not pctx.team_members:
            pctx = pctx.model_copy(update={
                "team_members": inputs.team_members,
                "team_info_known": True,
                "total_person_hours": round(sum(m.available_hours for m in inputs.team_members), 2),
            })
        if inputs.elapsed_hours is not None:
            pctx = pctx.model_copy(update={"elapsed_hours": inputs.elapsed_hours})
        if inputs.reserve_hours is not None:
            pctx = pctx.model_copy(update={"reserve_hours": inputs.reserve_hours})
        if inputs.scope_items:
            pctx = pctx.model_copy(update={"scope_items": inputs.scope_items})
    elif enhanced:
        pctx = normalize_planning_context(
            project=inputs.project,
            goal=inputs.goal,
            team_members=inputs.team_members or None,
            elapsed_hours=inputs.elapsed_hours,
            reserve_hours=inputs.reserve_hours,
            deadline=inputs.deadline,
            scope_items=inputs.scope_items or None,
            existing_decisions=inputs.existing_decisions or None,
            raw_constraints_text=inputs.constraints,
            expected_stages=(),
        )

    prev_record = (
        _load_previous_plan_record(db_path, inputs.project, inputs.previous_plan_id)
        if (inputs.replan or inputs.previous_plan_id) else None
    )

    start = time.time()
    state = ctx.drive(
        build_plan_graph(ctx.model()),
        plan_state(
            inputs.goal,
            notes,
            inputs.capacity_hours,
            existing_done,
            constraints=inputs.constraints,
            required_constraints=inputs.required_constraints,
            planning_context=pctx,
            elapsed_hours=inputs.elapsed_hours,
            reserve_hours=inputs.reserve_hours,
            strict_validation=inputs.strict_validation,
            max_revisions=inputs.max_revisions,
        ),
    )
    ordered = state["ordered_tasks"]
    persisted = True
    kept_done_ids: list[int] = []
    active_ids: list[int] = []
    if enhanced:
        try:
            order_tasks(ordered)
        except ValueError:
            persisted = False
    if persisted:
        if inputs.replan:
            kept_done_ids, active_ids = store.replan(inputs.project, ordered)
        else:
            kept_done_ids, active_ids = [], store.add_plan(inputs.project, ordered)
    all_tasks = store.tasks(inputs.project) if persisted else []
    created = [t for t in all_tasks if t.id in active_ids]
    run_id, tokens = ctx.run_id or new_run_id(), ctx.tokens()
    seconds = time.time() - start
    design = state["design"]
    warnings = state["warnings"]
    schedule = state.get("schedule")
    report = state.get("validation_report")
    metrics = state.get("metrics")
    revisions = state.get("revision_attempts") or []
    plan_status = state.get("plan_status") or "valid"
    unresolved = state.get("unresolved_issues") or []
    error_codes = state.get("error_codes") or []

    saved = {
        "schema_version": PLAN_SCHEMA_VERSION,
        "prompt_version": PLAN_PROMPT_VERSION,
        "run_id": run_id,
        "goal": inputs.goal,
        "project": inputs.project,
        "plan_status": plan_status,
        "replan": inputs.replan,
        "persisted": persisted,
        "capacity_hours": inputs.capacity_hours,
        "total_hours": state["total_hours"],
        "elapsed_hours": inputs.elapsed_hours or (pctx.elapsed_hours if pctx else None),
        "reserve_hours": inputs.reserve_hours or (pctx.reserve_hours if pctx else None),
        "warnings": warnings,
        "constraints": inputs.constraints,
        "required_constraints": inputs.required_constraints,
        "upstream_run_ids": inputs.upstream_run_ids or (pctx.upstream_run_ids if pctx else []),
        "excluded_scope": design.excluded_scope if design else [],
        "constraints_applied": design.constraints_applied if design else [],
        "kept_done_ids": kept_done_ids,
        "design": design.model_dump() if design else None,
        "model": ctx.answered_by(),
        "tokens": tokens,
        "tasks": [t.model_dump() for t in created],
        "draft_tasks": [t.model_dump() for t in ordered],
        "planning_context": pctx.model_dump(mode="json") if pctx else None,
        "schedule": schedule.model_dump(mode="json") if schedule else None,
        "validation_report": report.model_dump(mode="json") if report else None,
        "metrics": metrics.model_dump(mode="json") if metrics else None,
        "initial_plan": state.get("initial_plan"),
        "revision_attempts": [r.model_dump(mode="json") for r in revisions],
        "unresolved_issues": unresolved,
        "stage_metadata": [m.model_dump(mode="json") for m in (state.get("stage_metadata") or [])],
        "error_codes": error_codes,
    }
    version_diff = diff_plan_versions(prev_record, saved) if prev_record else None
    saved["version_diff"] = version_diff.model_dump(mode="json") if version_diff else None

    body = render_plan_markdown(
        run_id=run_id,
        project=inputs.project,
        goal=inputs.goal,
        plan_status=plan_status,
        design=design,
        created=created,
        draft_tasks=ordered,
        kept_done_ids=kept_done_ids,
        warnings=warnings,
        ctx=pctx if enhanced else None,
        schedule=schedule,
        report=report,
        metrics=metrics,
        revisions=revisions,
        version_diff=version_diff,
        unresolved_issues=unresolved,
        answered_by=ctx.answered_by(),
        tokens=tokens,
        seconds=seconds,
        enhanced=enhanced,
    )
    if enhanced:
        err_part = f" | errors: {report.error_count}" if report and report.error_count else ""
        warn_part = f" | warnings: {report.warning_count}" if report and report.warning_count else ""
        task_count = len(created) if persisted else 0
        summary = f"Tasks: {task_count} [{plan_status}]{err_part}{warn_part}"
        if not persisted:
            summary += " (not persisted: dependency error)"
    else:
        summary = f"Tasks: {len(created)}" + (f" | warnings: {len(warnings)}" if warnings else "")
    return Outcome(run_id, "plan", summary, body, saved)

class FixInputs(Inputs):
    folder: str = Field(min_length=1, max_length=500, description="Local project folder")


@register("fix", "Propose a tested fix", FixInputs, read_only=False, requires_approval=True)
def run_fix(inputs: FixInputs, ctx: Context) -> Outcome:
    root = Path(inputs.folder).resolve()
    if not root.is_dir():
        raise ValueError("fix needs a local folder")
    start = time.time()
    state = ctx.drive(build_fix_graph(ctx.model(), sandbox.run_tests), fix_state(root))
    run_id, tokens = ctx.run_id or new_run_id(), ctx.tokens()
    seconds = time.time() - start
    footer = (f"\n---\nrun={run_id} model={ctx.answered_by()} tokens={tokens} "
              f"seconds={seconds:.0f}\n")
    proposal = state["proposal"]
    if proposal is None:
        saved = {"schema_version": 1, "run_id": run_id, "root": str(root),
                 "before": state["before"].model_dump(), "proposal": None,
                 "diff_hash": None, "passed": True, "attempts": state["attempt"],
                 "model": ctx.answered_by(), "tokens": tokens}
        body = f"# ForgeMind fix\n\n**Project:** {root}\n\nTests already pass. Nothing changed.\n"
        return Outcome(run_id, "fix", "Tests already pass", body + footer, saved)
    dhash = fix.diff_hash(proposal.diff)
    status = "PASS" if proposal.after.passed else "STILL FAILING"
    saved = {"schema_version": 1, "run_id": run_id, "root": str(root),
             "proposal": proposal.model_dump(mode="json"), "diff_hash": dhash,
             "passed": proposal.after.passed, "attempts": state["attempt"],
             "model": ctx.answered_by(), "tokens": tokens}
    action = (f"Nothing changed yet. To apply: python -m forgemind.execution apply {run_id}"
              if proposal.after.passed else "Nothing changed, and this fix cannot be applied.")
    body = (f"# ForgeMind fix\n\n**Project:** {root}\n"
            f"**Tests with this fix:** {status}\n**Diff hash:** `{dhash[:12]}`\n\n"
            f"{proposal.diagnosis}\n\n```diff\n{proposal.diff}```\n\n{action}\n")
    summary = f"Tests with fix: {status} | files: {len(proposal.edits)}"
    return Outcome(run_id, "fix", summary, body + footer, saved)


class MentorInputs(Inputs):
    topic: str = Field("", max_length=2000, description="Concept or decision to practice")
    context: str = Field("", max_length=50_000, description="Optional repo or session context")
    question: str = Field("", max_length=4000, description="Stage 1 question when answering")
    question_run_id: str | None = Field(None, description="Stage 1 mentor run ID to answer")
    user_answer: str = Field("", max_length=20_000, description="Your attempt before feedback")


@register("mentor", "Mentor (question then feedback)", MentorInputs)
def run_mentor(inputs: MentorInputs, ctx: Context) -> Outcome:
    topic = inputs.topic.strip()
    context = inputs.context
    question = inputs.question.strip()
    user_answer = inputs.user_answer.strip()
    source_qid = inputs.question_run_id

    if source_qid:
        if not user_answer:
            raise ValueError("user_answer is required when answering a mentor question run")
        from .runs import RunStore

        row = RunStore(ctx.resolved_db_path()).get(source_qid)
        if row is None or row["workflow"] != "mentor" or row["status"] != "succeeded":
            raise ValueError(f"run {source_qid} is not a finished mentor question run")
        rec = json.loads(row["record"] or "{}")
        if rec.get("stage") != "question" or not rec.get("question"):
            raise ValueError(f"run {source_qid} does not contain a mentor question")
        topic = topic or str(rec.get("topic") or "")
        question = str(rec["question"])
        if not context.strip():
            context = str(rec.get("context") or "")
    elif user_answer:
        if not question:
            raise ValueError("question or question_run_id is required to evaluate user_answer")
        if not topic:
            topic = question
    else:
        if len(topic) < 3:
            raise ValueError("topic must be at least 3 characters")
        recalled = ctx.recall(topic, inputs.project)
        if recalled:
            context = f"{context}\n\n{recalled}".strip()

    start = time.time()
    state = ctx.drive(
        build_mentor_graph(ctx.model()),
        mentor_state(topic=topic, context=context, question=question, user_answer=user_answer),
    )
    run_id, tokens = ctx.run_id or new_run_id(), ctx.tokens()
    seconds = time.time() - start
    footer = (f"\n---\nrun={run_id} model={ctx.answered_by()} tokens={tokens} "
              f"seconds={seconds:.0f}\n")

    if state["feedback"] is None:
        dq = state["draft_question"]
        saved = {
            "schema_version": 1,
            "run_id": run_id,
            "stage": "question",
            "topic": topic,
            "context": context,
            "question": dq.question,
            "focus": dq.focus,
            "hint": dq.hint,
            "user_answer": None,
            "feedback": None,
            "model": ctx.answered_by(),
            "tokens": tokens,
        }
        lines = [
            "# ForgeMind mentor — question",
            "",
            f"**Topic:** {topic}",
            f"**Focus:** {dq.focus}",
            "",
            dq.question,
        ]
        if dq.hint:
            lines += ["", f"_Hint: {dq.hint}_"]
        lines += ["", "_No answer or explanation has been generated yet._"]
        return Outcome(run_id, "mentor", f"Question: {dq.focus}",
                       "\n".join(lines) + "\n" + footer, saved)

    fb = state["feedback"]
    saved = {
        "schema_version": 1,
        "run_id": run_id,
        "stage": "feedback",
        "question_run_id": source_qid,
        "topic": topic,
        "question": question,
        "user_answer": user_answer,
        "feedback": fb.model_dump(),
        "model": ctx.answered_by(),
        "tokens": tokens,
    }
    lines = [
        "# ForgeMind mentor — feedback",
        "",
        f"**Topic:** {topic}",
        f"**Assessment:** {fb.assessment}",
        "",
        f"**Question:** {question}",
        "",
        f"**Your answer:** {user_answer}",
        "",
    ]
    if fb.what_you_got_right:
        lines += ["## What you got right", *[f"- {x}" for x in fb.what_you_got_right], ""]
    if fb.gaps:
        lines += ["## Gaps to address", *[f"- {x}" for x in fb.gaps], ""]
    lines += [
        "## Explanation",
        fb.explanation,
        "",
        "## Follow-up",
        fb.follow_up,
    ]
    return Outcome(run_id, "mentor", f"Feedback: {fb.assessment}",
                   "\n".join(lines) + "\n" + footer, saved)


class OpenSourceInputs(Inputs):
    target: str = Field(
        min_length=1, max_length=500,
        description="GitHub issue URL, or GitHub repo URL / local folder (CLI) with issue_text",
    )
    issue_text: str = Field("", max_length=20_000, description="Pasted issue text (optional)")
    ref: str | None = None


@register("opensource", "Open-source contribution plan", OpenSourceInputs)
def run_opensource(inputs: OpenSourceInputs, ctx: Context) -> Outcome:
    parsed_issue = parse_issue_url(inputs.target)
    if parsed_issue is not None:
        owner, repo_name, _ = parsed_issue
        repo_target = repo_url_for(owner, repo_name)
        if inputs.issue_text.strip():
            issue = IssueData(
                url=inputs.target, repo_url=repo_target, number=parsed_issue[2],
                title=f"Issue #{parsed_issue[2]}", body=inputs.issue_text.strip(),
            )
        else:
            ctx.emit("fetch_issue")
            with ctx.http() as client:
                issue = fetch_issue(inputs.target, client, ctx.env.get("GITHUB_TOKEN") or None)
    else:
        if not inputs.issue_text.strip():
            raise ValueError("give a GitHub issue URL, or pass issue_text with a repository target")
        repo_target = inputs.target
        issue = IssueData(
            repo_url=repo_target if is_remote_target(repo_target) else "",
            title=inputs.issue_text.strip().splitlines()[0][:120],
            body=inputs.issue_text.strip(),
        )

    ctx.emit("clone")
    folder = fetch(repo_target, inputs.ref, ctx.workdir / "repos")
    commit = head_commit(folder) if is_remote_target(repo_target) else None
    if commit:
        ctx.emit(f"commit {commit[:10]}")
    repo = Repo(folder)
    ctx.emit(f"indexed {len(repo.files)} files")

    start = time.time()
    state = ctx.drive(build_opensource_graph(ctx.model(), repo), opensource_state(issue))
    run_id, tokens = ctx.run_id or new_run_id(), ctx.tokens()
    seconds = time.time() - start

    citations = state["citations"]
    verified = [c for c in citations if c.verified]
    unverified = [c for c in citations if not c.verified]
    lines = [
        "# ForgeMind open-source contribution plan",
        "",
        f"**Issue:** {issue.title}" + (f" ({issue.url})" if issue.url else ""),
        f"**Repository:** {repo_target}" + (f" @ `{commit[:10]}`" if commit else ""),
        "",
        "_Read-only plan: ForgeMind never comments, pushes, or opens pull requests._",
        "",
        "## Summary",
        state["summary"],
        "",
        "## Suggested scope",
        state["scope"],
        "",
    ]
    if verified:
        rank = {"code": 0, "other": 1, "docstring": 2, "comment": 3}
        ordered_verified = sorted(verified, key=lambda c: (rank.get(c.line_kind, 1), c.path, c.line))
        lines.append("## Verified citations")
        for c in ordered_verified:
            tag = "" if c.line_kind in ("code", "other") else f" _({c.line_kind} line)_"
            lines.append(f"- **{c.path}:{c.line}**{tag} — {c.why}")
            lines.append(f"  - `{' '.join(c.quote.split()).replace('`', chr(39))}`")
        lines.append("")
    if unverified:
        lines.append("## Unverified citations (check manually)")
        for c in unverified:
            lines.append(f"- {c.path}:{c.line} ({c.check_note}) — {c.why}")
        lines.append("")
    if state["steps"]:
        lines += ["## Contribution plan", *[f"{i}. {s}" for i, s in enumerate(state["steps"], 1)], ""]
    if state["tests_to_add_or_run"]:
        lines += ["## Tests to add or run", *[f"- {t}" for t in state["tests_to_add_or_run"]], ""]
    if state["questions_for_maintainers"]:
        lines += ["## Questions for maintainers",
                  *[f"- {q}" for q in state["questions_for_maintainers"]], ""]
    at = f" commit={commit[:10]}" if commit else ""
    footer = (f"\n---\nrun={run_id}{at} model={ctx.answered_by()} tokens={tokens} "
              f"seconds={seconds:.0f}\n")
    saved = {
        "schema_version": 1,
        "run_id": run_id,
        "target": repo_target,
        "ref": inputs.ref,
        "commit": commit,
        "issue": issue.model_dump(),
        "terms": state["terms"],
        "read_paths": state["read_paths"],
        "summary": state["summary"],
        "scope": state["scope"],
        "citations": [c.model_dump() for c in citations],
        "steps": state["steps"],
        "tests_to_add_or_run": state["tests_to_add_or_run"],
        "questions_for_maintainers": state["questions_for_maintainers"],
        "model": ctx.answered_by(),
        "tokens": tokens,
    }
    summary = f"Citations checked: {len(verified)}/{len(citations)} | steps: {len(state['steps'])}"
    return Outcome(run_id, "opensource", summary, "\n".join(lines) + "\n" + footer, saved)

def is_remote_target(target: str) -> bool:
    return parse_github(target) is not None or parse_issue_url(target) is not None
