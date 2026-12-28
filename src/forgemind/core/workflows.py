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
from ..execution.tasks import TaskStore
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
    ctx.emit(f"indexed {len(repo.files)} files, {len(repo.symbols)} symbols")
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
    body = repo_markdown(inputs.target, inputs.ref, state)
    saved = {**state, "findings": [f.model_dump() for f in state["findings"]],
             "schema_version": 1, "run_id": run_id, "target": inputs.target,
             "ref": inputs.ref, "commit": commit, "model": ctx.answered_by(), "tokens": tokens}
    verified = sum(f.verified for f in state["findings"])
    disputed = sum(f.review in ("overstated", "wrong") for f in state["findings"])
    summary = f"Citations checked: {verified}/{len(state['findings'])} | disputed: {disputed}"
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


@register("plan", "Design and plan tasks", PlanInputs)
def run_plan(inputs: PlanInputs, ctx: Context) -> Outcome:
    notes = ctx.recall(inputs.goal, inputs.project)
    store = TaskStore(ctx.resolved_db_path())
    existing_done = (
        [t.title for t in store.tasks(inputs.project) if t.status == "done"]
        if inputs.replan else []
    )
    start = time.time()
    state = ctx.drive(
        build_plan_graph(ctx.model()),
        plan_state(inputs.goal, notes, inputs.capacity_hours, existing_done),
    )
    ordered = state["ordered_tasks"]
    if inputs.replan:
        kept_done_ids, active_ids = store.replan(inputs.project, ordered)
    else:
        kept_done_ids, active_ids = [], store.add_plan(inputs.project, ordered)
    all_tasks = store.tasks(inputs.project)
    created = [t for t in all_tasks if t.id in active_ids]
    run_id, tokens = ctx.run_id or new_run_id(), ctx.tokens()
    seconds = time.time() - start
    design = state["design"]
    warnings = state["warnings"]
    lines = ["# ForgeMind plan", "", f"**Goal:** {inputs.goal}", ""]
    if design:
        lines += ["## Design", design.summary, ""]
        if design.components:
            lines.append("### Components")
            for c in design.components:
                deps = f" (depends on: {', '.join(c.dependencies)})" if c.dependencies else ""
                lines.append(f"- **{c.name}**{deps}: {c.responsibility}")
            lines.append("")
        for heading, items in (("Interfaces", design.interfaces),
                               ("Data", design.data),
                               ("Risks", design.risks)):
            if items:
                lines += [f"### {heading}", *[f"- {item}" for item in items], ""]
    if warnings:
        lines += ["## Warnings", *[f"- {w}" for w in warnings], ""]
    lines.append("## Tasks")
    if kept_done_ids:
        lines.append(f"_Preserved {len(kept_done_ids)} done task(s): "
                     f"{', '.join(map(str, kept_done_ids))}._")
    for t in created:
        needs = f" (after {', '.join(map(str, t.depends_on))})" if t.depends_on else ""
        hrs = f" [{t.hours:g}h]" if t.hours is not None else ""
        lines += [f"- **{t.id}. {t.title}**{hrs}{needs}", f"  - Done when: {t.acceptance}"]
    lines += [
        "", "---",
        f"run={run_id} model={ctx.answered_by()} tokens={tokens} seconds={seconds:.0f}",
    ]
    saved = {
        "schema_version": 2,
        "run_id": run_id,
        "goal": inputs.goal,
        "project": inputs.project,
        "replan": inputs.replan,
        "capacity_hours": inputs.capacity_hours,
        "total_hours": state["total_hours"],
        "warnings": warnings,
        "kept_done_ids": kept_done_ids,
        "design": design.model_dump() if design else None,
        "model": ctx.answered_by(),
        "tokens": tokens,
        "tasks": [t.model_dump() for t in created],
    }
    summary = f"Tasks: {len(created)}" + (f" | warnings: {len(warnings)}" if warnings else "")
    return Outcome(run_id, "plan", summary, "\n".join(lines) + "\n", saved)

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
