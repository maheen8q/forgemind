"""Typed contracts for ForgeMind's structured Planning workflow.

Structured Pydantic models are the single source of truth; Markdown is rendered
from these objects, never parsed back into data.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

PLAN_SCHEMA_VERSION = 3
PLAN_PROMPT_VERSION = "plan-v3.0"

EvidenceKind = Literal[
    "extracted_rule",
    "compliant_rule",
    "rule_violation",
    "unassessed_rule",
    "supported_claim",
    "weak_evidence",
    "engineering_assumption",
    "model_inference",
    "unresolved_uncertainty",
    "scrutiny_finding",
    "repository_citation",
]

ScopeStatus = Literal["included", "deferred", "rejected", "blocked", "proposed"]
RuleStatus = Literal["extracted", "compliant", "violation", "at_risk", "unassessed"]
PlanStatus = Literal["valid", "partially_valid", "invalid"]
ValidationSeverity = Literal["error", "warning", "info"]
TaskPriority = Literal["critical", "high", "medium", "low"]
TaskCategory = Literal[
    "setup",
    "implementation",
    "security",
    "testing",
    "integration",
    "deployment",
    "demo",
    "documentation",
    "research",
]
ValidationCategory = Literal[
    "capacity",
    "scope",
    "rulebook",
    "dependencies",
    "deliverables",
    "architecture",
    "tasks",
    "privacy",
    "evidence",
    "schedule",
]


class TeamMember(BaseModel):
    id: str = Field(description="Short member identifier, e.g. M1")
    name: str = Field(description="Display name or role label")
    available_hours: float = Field(gt=0, le=1000, description="Productive person-hours available")
    skills: list[str] = Field(default_factory=list)
    skills_known: bool = True


class EvidenceRef(BaseModel):
    ref_id: str = Field(description="Item ID such as R2, K1, F1, repo:app.py:42")
    run_id: str = Field(default="", description="Source workflow run ID")
    workflow: str = Field(default="", description="Source workflow name")
    kind: EvidenceKind
    summary: str
    verified: bool = False
    confidence: Literal["high", "medium", "low", "unknown"] = "unknown"


class RuleConstraint(BaseModel):
    id: str
    text: str
    disqualifying: bool = False
    verified: bool = False
    status: RuleStatus = "unassessed"
    assessment_note: str = ""
    run_id: str = ""
    quote: str = ""


class ScopeItem(BaseModel):
    id: str
    title: str
    status: ScopeStatus = "included"
    description: str = ""
    keywords: list[str] = Field(default_factory=list)
    mandatory: bool = False
    resolution_condition: str = ""
    source_run_id: str = ""
    evidence_refs: list[str] = Field(default_factory=list)


class ResearchClaimRef(BaseModel):
    id: str
    text: str
    source_id: str = ""
    source_url: str = ""
    support: str = "unchecked"
    quote_verified: bool = False
    kind: EvidenceKind = "weak_evidence"
    limitations: str = ""
    run_id: str = ""


class ScrutinyFindingRef(BaseModel):
    id: str
    severity: Literal["blocker", "major", "minor"] = "major"
    title: str
    claim: str = ""
    action: str = ""
    basis: str = "inference"
    verified: bool = False
    run_id: str = ""


class UpstreamConflict(BaseModel):
    id: str
    topic: str
    description: str
    source_a: str
    source_b: str
    severity: ValidationSeverity = "warning"
    resolution_required: bool = True


class PlanningContext(BaseModel):
    """Normalized, provenance-preserving input context for Planning."""

    project: str
    original_goal: str
    mvp_scope: str = ""
    scope_items: list[ScopeItem] = Field(default_factory=list)
    rules: list[RuleConstraint] = Field(default_factory=list)
    mandatory_deliverables: list[str] = Field(default_factory=list)
    deadlines: list[str] = Field(default_factory=list)
    research_claims: list[ResearchClaimRef] = Field(default_factory=list)
    research_limitations: list[str] = Field(default_factory=list)
    scrutiny_verdict: str | None = None
    scrutiny_summary: str = ""
    scrutiny_findings: list[ScrutinyFindingRef] = Field(default_factory=list)
    required_changes: list[str] = Field(default_factory=list)
    repository_refs: list[EvidenceRef] = Field(default_factory=list)
    team_members: list[TeamMember] = Field(default_factory=list)
    team_info_known: bool = False
    total_person_hours: float | None = Field(default=None, gt=0)
    elapsed_hours: float | None = Field(default=None, gt=0)
    reserve_hours: float | None = Field(default=None, ge=0)
    absolute_deadline: str = ""
    budget_restrictions: list[str] = Field(default_factory=list)
    paid_services_prohibited: bool = False
    infrastructure_restrictions: list[str] = Field(default_factory=list)
    existing_decisions: list[str] = Field(default_factory=list)
    evidence_index: list[EvidenceRef] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)
    conflicts: list[UpstreamConflict] = Field(default_factory=list)
    failed_upstream_runs: list[str] = Field(default_factory=list)
    missing_upstream_stages: list[str] = Field(default_factory=list)
    upstream_run_ids: list[str] = Field(default_factory=list)
    raw_constraints_text: str = ""


class DesignComponent(BaseModel):
    name: str
    responsibility: str
    dependencies: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    assumption_note: str = ""


class ApiEndpointSpec(BaseModel):
    method: str = "GET"
    path: str
    purpose: str = ""
    request_schema: str = ""
    response_schema: str = ""
    auth_or_token: str = ""
    states_exposed: list[str] = Field(default_factory=list)
    error_states: list[str] = Field(default_factory=list)


class DataEntitySpec(BaseModel):
    name: str
    fields: list[str] = Field(default_factory=list)
    purpose: str = ""
    retention: str = ""
    expiry_behavior: str = ""
    pii_classification: str = "none"
    storage_kind: str = "persistent"


class TokenLifecycleSpec(BaseModel):
    generation: str = ""
    storage: str = ""
    lifetime: str = ""
    expiry_handling: str = ""
    duplicate_prevention: str = ""
    rate_limiting: str = ""
    retention: str = ""
    logging_behavior: str = ""
    pii_handling: str = ""
    security_boundary: str = ""


class PrivacySecuritySpec(BaseModel):
    uses_anonymous_or_temp_tokens: bool = False
    stores_temporary_state: bool = False
    token_lifecycle: TokenLifecycleSpec | None = None
    security_boundaries: list[str] = Field(default_factory=list)
    pii_handling: str = ""
    logging_notes: str = ""
    claims: list[str] = Field(default_factory=list)


class FailureStateSpec(BaseModel):
    component: str
    condition: str
    expected_behavior: str
    user_visible_state: str = ""


class RiskItem(BaseModel):
    id: str
    description: str
    probability: Literal["low", "medium", "high", "unknown"] = "medium"
    impact: Literal["low", "medium", "high", "critical"] = "medium"
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    evidence_refs: list[str] = Field(default_factory=list)
    mitigation: str = ""
    owner: str = ""
    contingency: str = ""
    residual_risk: str = ""


class DesignDraft(BaseModel):
    summary: str
    components: list[DesignComponent] = Field(default_factory=list)
    interfaces: list[str] = Field(default_factory=list)
    api_contracts: list[ApiEndpointSpec] = Field(default_factory=list)
    data: list[str] = Field(default_factory=list)
    data_entities: list[DataEntitySpec] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    structured_risks: list[RiskItem] = Field(default_factory=list)
    external_dependencies: list[str] = Field(default_factory=list)
    failure_states: list[FailureStateSpec] = Field(default_factory=list)
    operational_assumptions: list[str] = Field(default_factory=list)
    security_boundaries: list[str] = Field(default_factory=list)
    privacy_spec: PrivacySecuritySpec | None = None
    excluded_scope: list[str] = Field(
        default_factory=list,
        description="Requested features dropped or deferred because of constraints or blockers",
    )
    constraints_applied: list[str] = Field(
        default_factory=list,
        description="IDs or summaries of hard constraints/blockers honored by this design",
    )
    decision_evidence_refs: list[str] = Field(
        default_factory=list,
        description="Evidence IDs or explicit assumption tags backing architecture choices",
    )


class TaskDraft(BaseModel):
    key: str = Field(description="Short unique label, e.g. T1")
    title: str
    description: str = Field(default="", description="Concrete engineering work to perform")
    owner: str = Field(default="", description="Member ID/name or explicit shared ownership")
    acceptance: str = Field(description="How we will know it is finished")
    depends_on: list[str] = Field(default_factory=list, description="Keys of tasks needed first")
    hours: float | None = Field(default=None, gt=0, description="Estimated person-hours")
    elapsed_hours: float | None = Field(
        default=None, gt=0, description="Expected wall-clock duration in hours"
    )
    priority: TaskPriority = "medium"
    category: TaskCategory = "implementation"
    required_tests: list[str] = Field(default_factory=list)
    requirement_refs: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    component_refs: list[str] = Field(default_factory=list)
    risk_refs: list[str] = Field(default_factory=list)
    status: Literal["todo", "doing", "done"] = "todo"


class PlanDraft(BaseModel):
    tasks: list[TaskDraft]


class Task(BaseModel):
    id: int
    project: str
    title: str
    acceptance: str
    status: str
    depends_on: list[int]
    hours: float | None = None
    owner: str = ""
    elapsed_hours: float | None = None
    priority: str = "medium"
    description: str = ""
    category: str = "implementation"
    required_tests: list[str] = Field(default_factory=list)
    requirement_refs: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    component_refs: list[str] = Field(default_factory=list)
    risk_refs: list[str] = Field(default_factory=list)


class ScheduledTask(BaseModel):
    key: str
    title: str
    owner: str
    owners: list[str] = Field(default_factory=list)
    person_hours: float
    elapsed_hours: float
    start_hour: float
    end_hour: float
    depends_on: list[str] = Field(default_factory=list)
    priority: TaskPriority = "medium"
    category: TaskCategory = "implementation"
    on_critical_path: bool = False
    is_parallel: bool = False
    acceptance: str = ""


class MemberAllocation(BaseModel):
    member_id: str
    name: str
    available_hours: float
    allocated_person_hours: float
    remaining_hours: float
    utilization_ratio: float
    overloaded: bool = False
    task_keys: list[str] = Field(default_factory=list)


class IntegrationCheckpoint(BaseModel):
    hour: float
    label: str
    task_keys: list[str] = Field(default_factory=list)


class ScheduleInfeasibility(BaseModel):
    code: str
    reason: str
    details: str = ""


class ScheduleResult(BaseModel):
    feasible: bool = True
    total_person_hours: float = 0.0
    usable_capacity_hours: float | None = None
    total_capacity_hours: float | None = None
    contingency_reserve_hours: float = 0.0
    elapsed_limit_hours: float | None = None
    makespan_hours: float = 0.0
    critical_path: list[str] = Field(default_factory=list)
    critical_path_hours: float = 0.0
    scheduled_tasks: list[ScheduledTask] = Field(default_factory=list)
    member_allocations: list[MemberAllocation] = Field(default_factory=list)
    bottlenecks: list[str] = Field(default_factory=list)
    integration_checkpoints: list[IntegrationCheckpoint] = Field(default_factory=list)
    infeasibilities: list[ScheduleInfeasibility] = Field(default_factory=list)


class ValidationIssue(BaseModel):
    code: str
    category: ValidationCategory
    severity: ValidationSeverity
    message: str
    task_keys: list[str] = Field(default_factory=list)
    refs: list[str] = Field(default_factory=list)
    suggested_fix: str = ""


class ValidationReport(BaseModel):
    status: PlanStatus = "valid"
    passed: bool = True
    error_count: int = 0
    warning_count: int = 0
    info_count: int = 0
    issues: list[ValidationIssue] = Field(default_factory=list)
    checks_run: list[str] = Field(default_factory=list)


class RevisionAttempt(BaseModel):
    attempt: int
    feedback: str
    status_before: PlanStatus
    status_after: PlanStatus
    errors_before: int
    errors_after: int
    warnings_after: int
    model: str = ""
    failed: bool = False
    error: str | None = None


class PlanMetrics(BaseModel):
    constraint_satisfaction_rate: float = 1.0
    requirement_coverage: float = 1.0
    task_ownership_coverage: float = 1.0
    dependency_validity: float = 1.0
    schedule_feasibility: float = 1.0
    resource_allocation_validity: float = 1.0
    evidence_traceability: float = 1.0
    architecture_task_consistency: float = 1.0
    acceptance_criteria_coverage: float = 1.0
    deferred_feature_leakage: int = 0
    mandatory_deliverable_coverage: float = 1.0
    validation_failure_count: int = 0
    revision_count: int = 0
    revision_succeeded: bool | None = None


class PlanVersionDiff(BaseModel):
    previous_run_id: str = ""
    added_tasks: list[str] = Field(default_factory=list)
    removed_tasks: list[str] = Field(default_factory=list)
    modified_tasks: list[str] = Field(default_factory=list)
    hours_delta: float = 0.0
    scope_changes: list[str] = Field(default_factory=list)
    architecture_changes: list[str] = Field(default_factory=list)
    summary: str = ""


class StageExecutionMeta(BaseModel):
    stage: str
    duration_ms: int = 0
    model: str = ""
    error_code: str | None = None
    status: Literal["ok", "failed", "skipped"] = "ok"
    detail: str = ""


class StructuredPlanRecord(BaseModel):
    schema_version: int = PLAN_SCHEMA_VERSION
    prompt_version: str = PLAN_PROMPT_VERSION
    run_id: str
    goal: str
    project: str
    plan_status: PlanStatus = "valid"
    replan: bool = False
    capacity_hours: float | None = None
    total_hours: float = 0.0
    elapsed_hours: float | None = None
    reserve_hours: float | None = None
    planning_context: PlanningContext | None = None
    design: DesignDraft | None = None
    tasks: list[Task] = Field(default_factory=list)
    schedule: ScheduleResult | None = None
    validation_report: ValidationReport | None = None
    metrics: PlanMetrics | None = None
    initial_plan: dict | None = None
    revision_attempts: list[RevisionAttempt] = Field(default_factory=list)
    unresolved_issues: list[str] = Field(default_factory=list)
    version_diff: PlanVersionDiff | None = None
    stage_metadata: list[StageExecutionMeta] = Field(default_factory=list)
    error_codes: list[str] = Field(default_factory=list)
