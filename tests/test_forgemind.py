"""No network, no API key: a fake model plays every role."""

import pytest
from langchain_core.runnables import RunnableLambda
from pydantic import ValidationError

from forgemind import logic, nodes, record
from forgemind.graph import build_graph, initial_state
from forgemind.schemas import (
    CapacityClaim,
    ChallengeDraft,
    CritiqueDraft,
    FindingDraft,
    ProblemDefinition,
    Resolution,
    Response,
    Review,
    ReviewDraft,
    RevisionDraft,
    SynthesisDraft,
    TeamContext,
)


def draft(title):
    return FindingDraft(
        title=title, severity="major", claim="c", reasoning="r",
        basis="inference", quote="flood routing", action="a",
    )


class FakeModel:
    def __init__(self, critic="quiet", fail_role=None, fail=()):
        self.critic, self.fail_role, self.fail = critic, fail_role, fail
        self.calls = []

    def with_structured_output(self, schema):
        def reply(messages):
            system = messages[0][1]
            self.calls.append(schema.__name__)
            if schema.__name__ in self.fail:
                raise RuntimeError("boom")
            if self.fail_role and f"the {self.fail_role}" in system:
                raise RuntimeError("boom")
            if schema is ProblemDefinition:
                return ProblemDefinition(
                    statement="s", requirements=[], constraints=[],
                    assumptions=[], unknowns=[], success_criteria=[],
                )
            if schema is ReviewDraft:
                return ReviewDraft(findings=[draft("first"), draft("second")])
            if schema is CritiqueDraft:
                return self.critique(messages[1][1])
            if schema is RevisionDraft:
                return RevisionDraft(responses=[
                    Response(challenge_id=f"c{i}", action="revise",
                             explanation="e", new_finding=draft(f"revised {i} {len(self.calls)}"))
                    for i in range(1, 9)
                ])
            return SynthesisDraft(
                verdict="pivot", summary="s",
                top_risks=["technical-01", "made-up-99"], changes=["x"],
            )

        return RunnableLambda(reply)

    def critique(self, user):
        n = self.calls.count("CritiqueDraft")
        challenge = ChallengeDraft(
            target="technical", finding_id="technical-01",
            kind="math", question="why?", blocking=True,
        )
        if self.critic == "quiet":
            return CritiqueDraft()
        if self.critic == "satisfied":  # objects once, then accepts the fix
            if n == 1:
                return CritiqueDraft(challenges=[challenge])
            return CritiqueDraft(resolutions=[Resolution(challenge_id="c1", resolved=True, reason="ok")])
        # "relentless": resolves one, opens another, forever
        resolved = [Resolution(challenge_id=f"c{n - 1}", resolved=True, reason="ok")] if n > 1 else []
        return CritiqueDraft(resolutions=resolved, challenges=[challenge])


TEAM = TeamContext(members=4, productive_hours_per_person=20)


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))


def run(model, critic=True):
    graph = build_graph(model, critic=critic)
    return graph.invoke(initial_state("A flood routing app.", TEAM), {"recursion_limit": 15})


def test_capacity_is_computed_by_code():
    assert logic.capacity_hours(TEAM) == 80


def test_bad_values_are_rejected():
    with pytest.raises(ValidationError):
        TeamContext(members=0, productive_hours_per_person=1)
    with pytest.raises(ValidationError):
        FindingDraft(**{**draft("t").model_dump(), "severity": "huge"})


def test_quote_check():
    assert logic.quote_found("Flood  ROUTING", "a flood\nrouting app")
    assert not logic.quote_found("teleport", "a flood routing app")


def test_one_review_per_role():
    result = run(FakeModel(), critic=False)
    assert sorted(r.role for r in result["reviews"]) == ["feasibility", "product", "technical"]
    assert result["report"].top_risks == ["technical-01"]  # invented ID dropped
    assert "critic disabled" in result["report"].review_note


def test_failed_reviewer_does_not_sink_the_run():
    result = run(FakeModel(fail_role="product"), critic=False)
    assert result["report"].failed_reviews == ["product"]


def test_no_challenges_means_no_revision():
    model = FakeModel("quiet")
    run(model)
    assert "RevisionDraft" not in model.calls
    assert len(model.calls) == 6


def test_only_challenged_finding_changes():
    model = FakeModel("satisfied")
    result = run(model)
    assert model.calls.count("RevisionDraft") == 1
    before = [r for r in result["reviews"] if r.role == "technical" and r.round == 0][0]
    after = logic.latest_reviews(result["reviews"])["technical"]
    assert after.round == 1
    assert after.findings[0].title != before.findings[0].title
    assert after.findings[1] == before.findings[1]
    assert result["report"].unresolved == []


def test_relentless_critic_still_terminates():
    model = FakeModel("relentless")
    result = run(model)
    assert model.calls.count("CritiqueDraft") == 1 + logic.MAX_REVISION_ROUNDS
    assert result["report"].unresolved  # reported, not hidden


def test_critic_failure_is_disclosed():
    result = run(FakeModel(fail=("CritiqueDraft",)))
    assert "incomplete" in result["report"].review_note


def test_synthesis_failure_keeps_findings():
    result = run(FakeModel(fail=("SynthesisDraft",)), critic=False)
    assert result["report"] is None
    assert len(result["reviews"]) == 3


def test_daily_quota_stops_the_run_at_once():
    class OutOfQuota(FakeModel):
        def with_structured_output(self, schema):
            def reply(_):
                self.calls.append(schema.__name__)
                raise RuntimeError("429 quotaId: GenerateRequestsPerDayPerProject")

            return RunnableLambda(reply)

    model = OutOfQuota()
    with pytest.raises(nodes.QuotaExhausted):
        run(model)
    assert len(model.calls) == 1


def test_critic_can_use_its_own_model():
    main, critic = FakeModel(), FakeModel("quiet")
    graph = build_graph(main, critic_model=critic)
    graph.invoke(initial_state("A flood routing app.", TEAM), {"recursion_limit": 15})
    assert critic.calls == ["CritiqueDraft"]
    assert "CritiqueDraft" not in main.calls


def test_capacity_counts_whole_jobs_only():
    claim = CapacityClaim(what="kitchen", workers=3, minutes_per_job=3,
                          window_minutes=20, demand=200)
    text = logic.check_capacity(claim)
    assert "at most 18 jobs" in text
    assert "needs 201 min" in text
    assert "DOES NOT FIT" in text


def test_model_cannot_claim_a_computation():
    with pytest.raises(ValidationError):
        FindingDraft(**{**draft("t").model_dump(), "basis": "calculation"})


def test_code_records_whether_a_quote_was_found():
    found = logic.make_finding(draft("t"), "x-01", "A flood routing app.")
    missing = logic.make_finding(draft("t"), "x-01", "Something else.")
    assert found.evidence[0].verified
    assert not missing.evidence[0].verified


def test_run_record_round_trips(tmp_path):
    state = initial_state("A flood routing app.", TEAM)
    result = run(FakeModel("satisfied"))
    findings = [f for r in logic.latest_reviews(result["reviews"]).values() for f in r.findings]
    saved = record.build(
        state, result, findings, result["report"], project="demo", mode="critic",
        models={"main": "fake"}, checks=[], tokens=5, seconds=1.0,
    )
    out = record.save(saved, "# report", tmp_path)
    loaded = record.RunRecord.model_validate_json(out.with_suffix(".json").read_text(encoding="utf-8"))
    assert loaded == saved
    assert loaded.proposal == "A flood routing app."
    assert len(loaded.reviews) == 4  # original three plus one revision
    assert loaded.challenges[0].id == "c1"


def test_blank_or_tiny_quotes_are_not_verified():
    assert not logic.quote_found("   ", "a flood routing app")
    assert not logic.quote_found("a", "a flood routing app")


def test_computation_on_invented_inputs_is_not_verified():
    claim = CapacityClaim(what="k", workers=3, minutes_per_job=3, window_minutes=20, demand=200)
    good = logic.capacity_evidence(claim, "Three cooks, 3 minutes each, a 20-minute break, 200 orders.")
    bad = logic.capacity_evidence(claim, "Some cooks serve 200 orders.")
    assert good.verified
    assert not bad.verified and "workers=3" in bad.detail


def test_later_rounds_only_see_what_was_just_revised():
    def review(role, rnd, title):
        finding = logic.make_finding(draft(title), f"{role}-01", "x")
        return Review(role=role, round=rnd, status="ok", findings=[finding])

    history = [review("technical", 0, "a"), review("product", 0, "a"),
               review("technical", 1, "b"), review("product", 1, "b"),
               review("product", 2, "c")]
    assert logic.changed_finding_ids(history, since=4) == {"product-01"}
