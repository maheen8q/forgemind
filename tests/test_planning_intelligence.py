"""Comprehensive tests for ForgeMind's Planning intelligence upgrade.

Covers all 20 required scenarios plus the CampusPulse regression fixture,
plan version diffing, TaskStore migration, and structured Markdown rendering.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

from langchain_core.runnables import RunnableLambda

from forgemind.core.context import Context
from forgemind.core.runs import RunService, RunStore
from forgemind.execution.plan_graph import build_plan_graph, initial_state
from forgemind.execution.plan_render import render_plan_markdown
from forgemind.execution.plan_validator import (
    compute_plan_metrics,
    diff_plan_versions,
    validate_plan,
)
from forgemind.execution.planning_context import normalize_planning_context
from forgemind.execution.planning_schemas import (
    ApiEndpointSpec,
    DataEntitySpec,
    DesignComponent,
    DesignDraft,
    PlanDraft,
    PrivacySecuritySpec,
    RiskItem,
    ScopeItem,
    TaskDraft,
    TeamMember,
    TokenLifecycleSpec,
)
from forgemind.execution.scheduler import schedule_tasks
from forgemind.execution.tasks import TaskStore


def _campus_pulse_context():
    members = [
        TeamMember(id="M1", name="Backend", available_hours=24, skills=["python", "fastapi"]),
        TeamMember(id="M2", name="Frontend", available_hours=24, skills=["react", "ts"]),
        TeamMember(id="M3", name="QA/Deploy", available_hours=24, skills=["pytest", "docker"]),
    ]
    scope = [
        ScopeItem(id="REQ-1", title="Manual and stationary QR occupancy reporting", status="included", mandatory=True),
        ScopeItem(id="REQ-2", title="Expired occupancy reports display UNKNOWN", status="included", mandatory=True),
        ScopeItem(id="REQ-3", title="Temporary anonymous report tokens", status="included", mandatory=True),
        ScopeItem(id="REQ-4", title="Predictive AI forecasting", status="deferred", keywords=["predictive", "forecasting", "lstm"]),
        ScopeItem(id="REQ-5", title="Hardware IoT sensors", status="rejected", keywords=["hardware", "sensor", "iot"]),
        ScopeItem(id="REQ-6", title="Continuous GPS location tracking", status="rejected", keywords=["continuous", "gps", "tracking"]),
    ]
    return normalize_planning_context(
        project="campuspulse",
        goal="CampusPulse: crowd-reported study-space occupancy via manual and stationary QR check-ins.",
        team_members=members,
        elapsed_hours=24,
        reserve_hours=18,
        deadline="Sun 14:00",
        scope_items=scope,
        raw_constraints_text="No paid APIs. No predictive AI, no hardware sensors, no continuous GPS tracking.",
        expected_stages=(),
    )


def _campus_pulse_design():
    return DesignDraft(
        summary="FastAPI + SQLite + React app for manual and stationary QR occupancy reporting with explicit UNKNOWN expiry.",
        components=[
            DesignComponent(name="api", responsibility="report ingestion and status API", evidence_refs=["assumption:mvp"]),
            DesignComponent(name="store", responsibility="SQLite persistence with report TTL", evidence_refs=["assumption:mvp"]),
            DesignComponent(name="web", responsibility="stationary QR check-in and status UI", evidence_refs=["assumption:mvp"]),
        ],
        api_contracts=[
            ApiEndpointSpec(
                method="POST",
                path="/api/reports",
                purpose="Submit manual or stationary QR occupancy report",
                states_exposed=["OCCUPIED", "OPEN", "UNKNOWN"],
            ),
            ApiEndpointSpec(
                method="GET",
                path="/api/spaces",
                purpose="List current space occupancy state or UNKNOWN when expired",
                states_exposed=["OPEN", "BUSY", "UNKNOWN"],
            ),
        ],
        data_entities=[
            DataEntitySpec(
                name="OccupancyReport",
                fields=["space_id", "level", "expires_at", "token_hash"],
                purpose="Record time-bounded manual or QR occupancy reports",
                retention="Purged 2h after expiry",
                expiry_behavior="Expired or missing reports return explicit UNKNOWN state, never zero.",
                pii_classification="pseudonymous_token",
                storage_kind="persistent",
            )
        ],
        privacy_spec=PrivacySecuritySpec(
            uses_anonymous_or_temp_tokens=True,
            stores_temporary_state=True,
            token_lifecycle=TokenLifecycleSpec(
                generation="CSPRNG 128-bit random token issued per check-in",
                storage="SHA-256 hash stored temporarily in SQLite",
                lifetime="30 minutes",
                expiry_handling="Reject expired tokens with HTTP 401 and prune rows on write/sweep",
                duplicate_prevention="Unique index on (space_id, token_hash) per active window",
                rate_limiting="Max 5 reports per token/IP bucket per 10 minutes",
                retention="Delete token hashes 2 hours after expiry",
                logging_behavior="Never log raw tokens or client IP addresses",
                pii_handling="No names, emails, or phone numbers collected",
                security_boundary="Server validates token hash and TTL on every POST",
            ),
            security_boundaries=["Browser <-> FastAPI validates TTL and rate limits"],
        ),
        structured_risks=[
            RiskItem(
                id="RK1",
                description="Stale reports mislead students if TTL is ignored",
                probability="medium",
                impact="high",
                severity="high",
                evidence_refs=["assumption:freshness"],
                mitigation="Return UNKNOWN once report expires",
                owner="M1",
                contingency="Display last-updated timestamp clearly",
                residual_risk="low",
            )
        ],
        excluded_scope=["Predictive AI forecasting", "Hardware IoT sensors", "Continuous GPS location tracking"],
        constraints_applied=["REQ-4", "REQ-5", "REQ-6"],
    )


def _campus_pulse_tasks():
    # Exact 54 person-hours (18h/member across 3 members, 18h reserve kept free out of 72h),
    # mathematically scheduled to finish at exactly 24.0 elapsed hours with realistic parallelism.
    return [
        TaskDraft(
            key="T1", title="Build SQLite store and TTL report schema", owner="M1",
            hours=5, elapsed_hours=5, category="implementation", priority="critical",
            description="Create store tables for spaces, OccupancyReport, and hashed token lifecycle.",
            acceptance="Expired reports query as UNKNOWN, never 0; old hashes purged after 2h.",
            required_tests=["test_expired_returns_unknown", "test_token_purge"],
            requirement_refs=["REQ-1", "REQ-2", "REQ-3"], component_refs=["store"],
        ),
        TaskDraft(
            key="T2", title="Implement POST /api/reports with token validation", owner="M1",
            hours=5, elapsed_hours=5, depends_on=["T1"], category="implementation", priority="critical",
            description="api endpoint for manual and stationary QR occupancy reporting with rate limit and dedup.",
            acceptance="Valid token stores hashed entry; expired token returns 401; duplicate blocked.",
            required_tests=["test_post_reports_dedup", "test_rate_limit"],
            requirement_refs=["REQ-1", "REQ-3"], component_refs=["api"],
        ),
        TaskDraft(
            key="T3", title="Implement GET /api/spaces with UNKNOWN fallback", owner="M1",
            hours=4, elapsed_hours=4, depends_on=["T1"], category="implementation", priority="high",
            description="api endpoint returning space state or UNKNOWN when latest report expired.",
            acceptance="Missing or expired report returns state='UNKNOWN', never numeric 0.",
            required_tests=["test_spaces_unknown_state"],
            requirement_refs=["REQ-2"], component_refs=["api"],
        ),
        TaskDraft(
            key="T4", title="Build stationary QR check-in page in web UI", owner="M2",
            hours=6, elapsed_hours=6, category="implementation", priority="high",
            description="web form for manual and stationary QR check-in submitting to POST /api/reports.",
            acceptance="User scans stationary QR code URL and submits occupancy level.",
            required_tests=["test_qr_checkin_form"],
            requirement_refs=["REQ-1"], component_refs=["web"],
        ),
        TaskDraft(
            key="T5", title="Build live space status view in web UI", owner="M2",
            hours=5, elapsed_hours=5, depends_on=["T4"], category="implementation", priority="high",
            description="Display OPEN, BUSY, and UNKNOWN badge clearly from GET /api/spaces.",
            acceptance="Expired space renders UNKNOWN label, never 0%.",
            required_tests=["test_unknown_badge_render"],
            requirement_refs=["REQ-2"], component_refs=["web"],
        ),
        TaskDraft(
            key="T10", title="Add QR sheet generator and UNKNOWN polish in web UI", owner="M2",
            hours=7, elapsed_hours=7, depends_on=["T5"], category="implementation", priority="medium",
            description="Printable stationary QR codes and accessible stale/UNKNOWN UI states.",
            acceptance="QR sheet renders cleanly and expired spaces show clear UNKNOWN banner.",
            required_tests=["test_qr_sheet_export"],
            requirement_refs=["REQ-1", "REQ-2"], component_refs=["web"],
        ),
        TaskDraft(
            key="T11", title="Create API contract fixtures and test harness", owner="M3",
            hours=4, elapsed_hours=4, category="testing", priority="high",
            description="Shared pytest fixtures for spaces, manual/QR reports, and expiry clocks.",
            acceptance="Fixture suite runs cleanly offline.",
            required_tests=["test_fixtures_load"],
            requirement_refs=["REQ-1", "REQ-2"], component_refs=["api", "store"],
        ),
        TaskDraft(
            key="T6", title="Wire integration tests across web and api", owner="M1",
            hours=4, elapsed_hours=4, depends_on=["T3", "T5"], category="integration", priority="high",
            description="End-to-end check of QR report -> GET /api/spaces -> expiry transition.",
            acceptance="Full flow passes locally with zero console errors.",
            required_tests=["test_e2e_report_to_unknown"],
            requirement_refs=["REQ-1", "REQ-2"], component_refs=["web", "api"],
        ),
        TaskDraft(
            key="T7", title="Write security and token expiry tests", owner="M3",
            hours=8, elapsed_hours=8, depends_on=["T2", "T11"], category="security", priority="critical",
            description="Verify temporary token generation, expiry, duplicate prevention, rate limiting, and log scrubbing.",
            acceptance="All token expiry, duplicate, and rate-limit tests pass; no raw tokens logged.",
            required_tests=["test_token_expiry_401", "test_no_raw_token_in_logs"],
            requirement_refs=["REQ-3"], component_refs=["api", "store"],
        ),
        TaskDraft(
            key="T8", title="Deploy CampusPulse container and smoke check", owner="M3",
            hours=3, elapsed_hours=3, depends_on=["T6", "T7", "T10"], category="deployment", priority="critical",
            description="Package and deploy container with free hosting and verify /api/spaces live.",
            acceptance="Live URL serves UI and returns UNKNOWN on seeded expired space.",
            required_tests=["test_deploy_smoke"],
            requirement_refs=["REQ-1"], component_refs=["api", "web"],
        ),
        TaskDraft(
            key="T9", title="Prepare demo video and final submission", owner="M3",
            hours=3, elapsed_hours=3, depends_on=["T8"], category="demo", priority="high",
            description="Record walkthrough showing stationary QR report, UNKNOWN expiry, and test pass.",
            acceptance="Public repo, README, and demo video ready before deadline.",
            required_tests=["test_submission_checklist"],
            requirement_refs=["REQ-1"], component_refs=["web"],
        ),
    ]


# 1. CampusPulse feasible 3-member hackathon plan (72h total, 54h allocated, 18h reserve, 24h elapsed)
def test_01_campuspulse_feasible_three_member_plan():
    ctx = _campus_pulse_context()
    design = _campus_pulse_design()
    tasks = _campus_pulse_tasks()
    sched = schedule_tasks(tasks, ctx)
    report = validate_plan(ctx=ctx, design=design, tasks=tasks, schedule=sched)
    metrics = compute_plan_metrics(ctx=ctx, design=design, tasks=tasks, schedule=sched, report=report)

    assert ctx.total_person_hours == 72.0
    assert ctx.reserve_hours == 18.0
    assert ctx.elapsed_hours == 24.0
    assert sched.total_person_hours == 54.0
    assert sched.usable_capacity_hours == 54.0
    assert sched.contingency_reserve_hours == 18.0
    assert sched.feasible is True
    assert sched.makespan_hours <= 24.0
    assert len(sched.critical_path) >= 3
    assert any(st.is_parallel for st in sched.scheduled_tasks)
    assert all(ma.allocated_person_hours == 18.0 and not ma.overloaded for ma in sched.member_allocations)
    assert report.passed is True
    assert report.status == "valid"
    assert metrics.task_ownership_coverage == 1.0
    assert metrics.deferred_feature_leakage == 0
    assert metrics.mandatory_deliverable_coverage == 1.0
    assert metrics.schedule_feasibility == 1.0


# 2. Insufficient person-hour capacity / reserve intrusion
def test_02_insufficient_person_hour_capacity_and_reserve_intrusion():
    ctx = _campus_pulse_context()
    tasks = _campus_pulse_tasks()
    tasks.append(TaskDraft(
        key="T12", title="Extra analytics view", owner="M2", hours=10, elapsed_hours=2,
        acceptance="renders chart", category="implementation", component_refs=["web"],
    ))
    sched = schedule_tasks(tasks, ctx)
    assert sched.feasible is False
    assert any(i.code == "RESERVE_INTRUDED" for i in sched.infeasibilities)

    # Exceeding total 72h triggers CAPACITY_EXCEEDED.
    tasks.append(TaskDraft(
        key="T13", title="Extra export job", owner="M1", hours=12, elapsed_hours=2,
        acceptance="exports CSV", category="implementation", component_refs=["api"],
    ))
    sched2 = schedule_tasks(tasks, ctx)
    assert any(i.code == "CAPACITY_EXCEEDED" for i in sched2.infeasibilities)


# 3. Individual member overload
def test_03_individual_member_overload():
    ctx = _campus_pulse_context()
    tasks = [
        TaskDraft(key="T1", title="Big task A", owner="M1", hours=15, elapsed_hours=4, acceptance="ok"),
        TaskDraft(key="T2", title="Big task B", owner="M1", hours=15, elapsed_hours=4, acceptance="ok"),
    ]
    sched = schedule_tasks(tasks, ctx)
    assert sched.feasible is False
    assert any(i.code == "MEMBER_OVERLOADED" for i in sched.infeasibilities)
    m1 = next(m for m in sched.member_allocations if m.member_id == "M1")
    assert m1.overloaded is True and m1.allocated_person_hours == 30.0


# 4. Missing team information
def test_04_missing_team_information_preserves_uncertainty():
    ctx = normalize_planning_context(project="p", goal="Ship app", expected_stages=())
    assert ctx.team_info_known is False
    assert any("unknown" in u.lower() for u in ctx.uncertainties)
    report = validate_plan(ctx=ctx, design=None, tasks=[
        TaskDraft(key="T1", title="Build thing", owner="M1", hours=4, acceptance="works")
    ], schedule=schedule_tasks([], ctx))
    assert any(i.code == "CTX_MISSING_TEAM" for i in report.issues)


# 5. Unassessed rulebook items stay unresolved
def test_05_unassessed_rulebook_items_remain_unresolved():
    class FakeRun:
        def __init__(self, stage, run_id, status="succeeded"):
            self.stage, self.run_id, self.status = stage, run_id, status

    rows = {
        "rb-1": {"record": json.dumps({
            "rules": [{"id": "R9", "text": "License must be MIT", "disqualifying": True, "verified": True}],
            "rule_checks": [],
        })}
    }
    ctx = normalize_planning_context(project="p", goal="Goal", runs=[FakeRun("rulebook", "rb-1")], run_rows=rows)
    assert ctx.rules[0].status == "unassessed"
    report = validate_plan(ctx=ctx, design=None, tasks=[
        TaskDraft(key="T1", title="Setup", owner="M1", hours=2, acceptance="done", category="setup")
    ], schedule=schedule_tasks([TaskDraft(key="T1", title="Setup", owner="M1", hours=2, acceptance="done")], ctx))
    assert any(i.code == "RULE_UNASSESSED_R9" for i in report.issues)


# 6. Conflicting scrutiny findings & verdict vs blockers
def test_06_conflicting_scrutiny_and_rulebook_findings():
    class FakeRun:
        def __init__(self, stage, run_id, status="succeeded"):
            self.stage, self.run_id, self.status = stage, run_id, status

    rows = {
        "rb-1": {"record": json.dumps({
            "rules": [{"id": "R2", "text": "No pre-written backend code", "disqualifying": True, "verified": True}],
            "rule_checks": [{"id": "R2", "status": "ok", "why": "looks fine"}],
        })},
        "sc-1": {"record": json.dumps({
            "findings": [{"id": "F1", "severity": "blocker", "title": "R2 violation",
                          "claim": "Reuses pre-written backend code", "action": "Start fresh"}],
            "report": {"verdict": "proceed", "summary": "ok"},
        })},
    }
    ctx = normalize_planning_context(
        project="p", goal="Goal",
        runs=[FakeRun("rulebook", "rb-1"), FakeRun("scrutiny", "sc-1")],
        run_rows=rows,
    )
    topics = {c.topic for c in ctx.conflicts}
    assert "scrutiny_verdict_vs_blockers" in topics
    assert "rule_vs_scrutiny:R2" in topics


# 7. Weak or duplicated research evidence
def test_07_weak_and_duplicated_research_evidence():
    class FakeRun:
        def __init__(self, stage, run_id, status="succeeded"):
            self.stage, self.run_id, self.status = stage, run_id, status

    rows = {
        "rs-1": {"record": json.dumps({
            "sources": [{"id": "S1", "url": "https://example.com"}],
            "claims": [
                {"id": "K1", "source_id": "S1", "text": "SQLite handles single-writer loads",
                 "quote_verified": True, "support": "supported"},
                {"id": "K2", "source_id": "S1", "text": "SQLite handles single-writer loads",
                 "quote_verified": True, "support": "supported"},
                {"id": "K3", "source_id": "S1", "text": "Unverified claim",
                 "quote_verified": False, "support": "unchecked"},
            ],
        })}
    }
    ctx = normalize_planning_context(project="p", goal="Goal", runs=[FakeRun("research", "rs-1")], run_rows=rows)
    assert len(ctx.research_claims) == 2
    assert ctx.research_claims[0].kind == "supported_claim"
    assert ctx.research_claims[1].kind == "weak_evidence"
    assert any("Duplicate" in l for l in ctx.research_limitations)


# 8. Circular dependencies
def test_08_circular_dependencies_detected():
    tasks = [
        TaskDraft(key="T1", title="A", owner="M1", hours=2, depends_on=["T2"], acceptance="ok"),
        TaskDraft(key="T2", title="B", owner="M1", hours=2, depends_on=["T1"], acceptance="ok"),
    ]
    sched = schedule_tasks(tasks, _campus_pulse_context())
    assert sched.feasible is False
    assert any(i.code == "DEPENDENCY_CYCLE" for i in sched.infeasibilities)


# 9. Impossible deadlines
def test_09_impossible_deadline_detected():
    ctx = _campus_pulse_context().model_copy(update={"elapsed_hours": 10.0})
    tasks = [
        TaskDraft(key="T1", title="Step 1", owner="M1", hours=6, elapsed_hours=6, acceptance="ok"),
        TaskDraft(key="T2", title="Step 2", owner="M2", hours=6, elapsed_hours=6, depends_on=["T1"], acceptance="ok"),
    ]
    sched = schedule_tasks(tasks, ctx)
    assert sched.feasible is False
    assert any(i.code == "DEADLINE_EXCEEDED" for i in sched.infeasibilities)


# 10. Deferred features reintroduced by the model
def test_10_deferred_and_rejected_features_flagged_on_leakage():
    ctx = _campus_pulse_context()
    design = _campus_pulse_design()
    tasks = _campus_pulse_tasks() + [
        TaskDraft(
            key="T12", title="Add predictive AI forecasting LSTM", owner="M2", hours=3,
            elapsed_hours=2, description="predictive forecasting model",
            acceptance="predicts crowd", component_refs=["web"],
        ),
        TaskDraft(
            key="T13", title="Integrate continuous GPS tracking", owner="M2", hours=2,
            elapsed_hours=2, description="continuous gps tracking",
            acceptance="tracks user", component_refs=["web"],
        ),
    ]
    report = validate_plan(ctx=ctx, design=design, tasks=tasks, schedule=schedule_tasks(tasks, ctx))
    leaks = [i for i in report.issues if i.code == "SCOPE_DEFERRED_LEAK"]
    assert len(leaks) >= 2


# 11. Missing deployment tasks
def test_11_missing_deployment_task_flagged():
    ctx = _campus_pulse_context()
    design = _campus_pulse_design()
    tasks = [t for t in _campus_pulse_tasks() if t.category != "deployment"]
    report = validate_plan(ctx=ctx, design=design, tasks=tasks, schedule=schedule_tasks(tasks, ctx))
    assert any(i.code == "DELIV_MISSING_DEPLOYMENT" for i in report.issues)


# 12. Missing acceptance criteria
def test_12_missing_acceptance_criteria_flagged():
    ctx = _campus_pulse_context()
    tasks = [TaskDraft(key="T1", title="Init", owner="M1", hours=2, acceptance="   ")]
    report = validate_plan(ctx=ctx, design=None, tasks=tasks, schedule=schedule_tasks(tasks, ctx))
    assert any(i.code == "TASK_NO_ACCEPTANCE" for i in report.issues)


# 13. Inconsistent architecture and task definitions
def test_13_inconsistent_architecture_and_api_contracts_flagged():
    ctx = _campus_pulse_context()
    design = _campus_pulse_design().model_copy(update={
        "components": _campus_pulse_design().components + [
            DesignComponent(name="notifier", responsibility="sends push alerts", evidence_refs=["assumption:x"])
        ],
        "api_contracts": _campus_pulse_design().api_contracts + [
            ApiEndpointSpec(method="DELETE", path="/api/admin/purge", purpose="purge all rows")
        ],
    })
    report = validate_plan(ctx=ctx, design=design, tasks=_campus_pulse_tasks(), schedule=schedule_tasks(_campus_pulse_tasks(), ctx))
    codes = {i.code for i in report.issues}
    assert "ARCH_COMPONENT_ORPHAN" in codes
    assert "ARCH_API_UNIMPLEMENTED" in codes


# 14. Invalid resource allocations (unknown owner + unassigned)
def test_14_invalid_resource_allocation_flagged():
    ctx = _campus_pulse_context()
    tasks = [
        TaskDraft(key="T1", title="Orphan owner", owner="M99", hours=2, acceptance="ok"),
        TaskDraft(key="T2", title="Unassigned task", owner="", hours=2, acceptance="ok"),
    ]
    sched = schedule_tasks(tasks, ctx)
    report = validate_plan(ctx=ctx, design=None, tasks=tasks, schedule=sched)
    codes = {i.code for i in report.issues}
    assert "SCHED_UNKNOWN_OWNER" in codes
    assert "TASK_NO_OWNER" in codes


# 15. Expired anonymous tokens (incomplete lifecycle + missing security test + false storage claim)
def test_15_incomplete_anonymous_token_lifecycle_and_false_claims_flagged():
    ctx = _campus_pulse_context()
    bad_design = _campus_pulse_design().model_copy(update={
        "privacy_spec": PrivacySecuritySpec(
            uses_anonymous_or_temp_tokens=True,
            stores_temporary_state=True,
            token_lifecycle=TokenLifecycleSpec(generation="uuid4"),
            claims=["Temporary storage is not storage"],
        )
    })
    tasks_no_sec = [t for t in _campus_pulse_tasks() if t.category not in ("security", "testing", "integration") and "token" not in t.title.lower()]
    report = validate_plan(ctx=ctx, design=bad_design, tasks=tasks_no_sec, schedule=schedule_tasks(tasks_no_sec, ctx))
    codes = {i.code for i in report.issues}
    assert "PRIVACY_TOKEN_LIFECYCLE_INCOMPLETE" in codes
    assert "PRIVACY_FALSE_ASSURANCE" in codes
    assert "PRIVACY_MISSING_SECURITY_TESTS" in codes


# 16. Unknown occupancy states (expired treated as zero)
def test_16_expired_occupancy_treated_as_zero_flagged():
    ctx = _campus_pulse_context()
    bad_design = _campus_pulse_design().model_copy(update={
        "data_entities": [
            DataEntitySpec(
                name="OccupancyReport",
                fields=["level"],
                purpose="Store reports",
                retention="1h",
                expiry_behavior="Expired reports default to 0 occupancy.",
            )
        ]
    })
    report = validate_plan(ctx=ctx, design=bad_design, tasks=_campus_pulse_tasks(), schedule=schedule_tasks(_campus_pulse_tasks(), ctx))
    assert any(i.code == "DATA_EXPIRED_TREATED_AS_ZERO" for i in report.issues)


# 17. Missing evidence references & unknown refs
def test_17_missing_and_unknown_evidence_references_flagged():
    class FakeRun:
        def __init__(self, stage, run_id, status="succeeded"):
            self.stage, self.run_id, self.status = stage, run_id, status

    rows = {"rb-1": {"record": json.dumps({"rules": [{"id": "R1", "text": "Open repo", "verified": True}]})}}
    ctx = normalize_planning_context(project="p", goal="Goal", runs=[FakeRun("rulebook", "rb-1")], run_rows=rows)
    design = _campus_pulse_design().model_copy(update={
        "components": [
            DesignComponent(name="api", responsibility="routes", evidence_refs=["FAKE-99"]),
            DesignComponent(name="store", responsibility="db"),
        ]
    })
    report = validate_plan(ctx=ctx, design=design, tasks=_campus_pulse_tasks(), schedule=schedule_tasks(_campus_pulse_tasks(), ctx))
    codes = {i.code for i in report.issues}
    assert "EVID_UNKNOWN_REF" in codes
    assert "EVID_ARCH_UNGROUNDED" in codes


# 18. Provider failures during revision keep plan invalid & record error code
def test_18_provider_failure_during_revision_preserves_invalid_status():
    ctx = _campus_pulse_context()
    design = _campus_pulse_design()
    bad_tasks = [TaskDraft(key="T1", title="Unassigned", owner="", hours=2, acceptance="")]

    class FailingReviseModel:
        calls = 0

        def with_structured_output(self, schema):
            def run(_):
                self.calls += 1
                if schema is DesignDraft:
                    return design
                if self.calls == 2:
                    return PlanDraft(tasks=bad_tasks)
                raise RuntimeError("transient provider outage")
            return RunnableLambda(run)

    out = build_plan_graph(FailingReviseModel()).invoke(initial_state(
        ctx.original_goal, planning_context=ctx, max_revisions=2, strict_validation=True,
    ))
    assert out["plan_status"] == "invalid"
    assert "REVISION_PROVIDER_ERROR" in out["error_codes"]
    assert out["revision_attempts"][0].failed is True
    assert out["initial_plan"] is not None


# 19. Revision-limit exhaustion caps iterations & returns invalid
def test_19_revision_limit_exhaustion():
    ctx = _campus_pulse_context()
    design = _campus_pulse_design()
    bad_tasks = [TaskDraft(key="T1", title="Complete backend", owner="", hours=12, acceptance="")]

    class StubbornModel:
        def __init__(self):
            self.task_calls = 0

        def with_structured_output(self, schema):
            def run(_):
                if schema is DesignDraft:
                    return design
                self.task_calls += 1
                return PlanDraft(tasks=bad_tasks)
            return RunnableLambda(run)

    m = StubbornModel()
    out = build_plan_graph(m).invoke(initial_state(
        ctx.original_goal, planning_context=ctx, max_revisions=2, strict_validation=True,
    ))
    assert m.task_calls == 3  # 1 initial + 2 bounded revisions
    assert len(out["revision_attempts"]) == 2
    assert out["plan_status"] == "invalid"
    assert out["validation_report"].passed is False
    assert out["unresolved_issues"]


# 20. Full end-to-end serialization, TaskStore migration, version diff, and Markdown rendering
def test_20_serialization_migration_diff_and_markdown(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEMIND_MEMORY", str(tmp_path / "m.db"))
    db = tmp_path / "m.db"

    # Legacy TaskStore table migrates cleanly without dropping rows.
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "CREATE TABLE tasks (id INTEGER PRIMARY KEY, project TEXT NOT NULL, "
            "title TEXT, acceptance TEXT, status TEXT)"
        )
        conn.execute(
            "INSERT INTO tasks (project, title, acceptance, status) "
            "VALUES ('old', 'Legacy task', 'works', 'done')"
        )
    ts = TaskStore(db)
    assert ts.tasks("old")[0].title == "Legacy task"
    assert ts.tasks("old")[0].owner == ""

    ctx = _campus_pulse_context()
    design = _campus_pulse_design()
    tasks = _campus_pulse_tasks()

    class GoodModel:
        def with_structured_output(self, schema):
            if schema is DesignDraft:
                return RunnableLambda(lambda _: design)
            return RunnableLambda(lambda _: PlanDraft(tasks=tasks))

    service = RunService(RunStore(db), lambda: Context(env={}, model_factory=lambda _: GoodModel()))
    _, outcome = service.execute("plan", {
        "goal": ctx.original_goal,
        "project": "campuspulse",
        "planning_context": ctx.model_dump(mode="json"),
        "max_revisions": 1,
    })
    rec = outcome.record
    assert rec["schema_version"] == 3
    assert rec["plan_status"] == "valid"
    assert rec["schedule"]["feasible"] is True
    assert rec["schedule"]["total_person_hours"] == 54.0
    assert rec["schedule"]["contingency_reserve_hours"] == 18.0
    assert rec["metrics"]["task_ownership_coverage"] == 1.0
    assert "## Schedule & Resource Allocation" in outcome.markdown
    assert "## Privacy & Token Lifecycle" in outcome.markdown
    assert "## Quality Metrics" in outcome.markdown

    # Version diff detects changes cleanly.
    prev = {"run_id": "old-run", "total_hours": 40, "tasks": [{"title": "Init", "hours": 4}],
            "excluded_scope": [], "design": {"components": [{"name": "api"}]}}
    diff = diff_plan_versions(prev, rec)
    assert diff is not None and diff.hours_delta == 14.0
    assert "+ component: store" in diff.architecture_changes

    # Paid API violation check works cleanly when prohibited.
    bad_paid_tasks = tasks + [TaskDraft(
        key="T12", title="Call Google Maps API", owner="M1", hours=2, acceptance="returns route"
    )]
    paid_rep = validate_plan(ctx=ctx, design=design, tasks=bad_paid_tasks, schedule=schedule_tasks(bad_paid_tasks, ctx))
    assert any(i.code == "RULE_PAID_SERVICE" for i in paid_rep.issues)

    # render_plan_markdown stays pure even without persisted tasks.
    md = render_plan_markdown(
        run_id="r1", goal="g", plan_status="invalid", design=design, created=[],
        draft_tasks=tasks[:1], kept_done_ids=[], warnings=["ERROR: bad"], enhanced=True,
    )
    assert "**Status:** `invalid`" in md
