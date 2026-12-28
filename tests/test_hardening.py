"""v0.4.2 hardening tests: quota storms, failover metrics, and stress early-stop."""

import importlib.util
import sys
from pathlib import Path

import httpx
import pytest
from google.genai.errors import ClientError
from langchain_core.runnables import RunnableLambda
from langchain_google_genai.chat_models import _handle_client_error

from forgemind import nodes
from forgemind.core.context import Context
from forgemind.core.runs import RunService, RunStore
from forgemind.schemas import (
    CritiqueDraft,
    FindingDraft,
    ProblemDefinition,
    ReviewDraft,
    SynthesisDraft,
    TeamContext,
)


def _daily_429() -> Exception:
    body = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota",
                      "details": [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}}
    try:
        _handle_client_error(ClientError(429, body), {"model": "m"})
    except Exception as exc:
        return exc


def _load_runner():
    runner_path = Path(__file__).parents[1] / "evals" / "runner.py"
    spec = importlib.util.spec_from_file_location("forgemind_eval_runner_hardening", runner_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _good_reply(schema):
    if schema is ProblemDefinition:
        return ProblemDefinition(statement="s", requirements=[], constraints=[],
                                 assumptions=[], unknowns=[], success_criteria=[])
    if schema is ReviewDraft:
        return ReviewDraft(findings=[FindingDraft(
            title="Scope", severity="minor", claim="c", reasoning="r",
            basis="inference", quote=None, action="a",
        )])
    if schema is CritiqueDraft:
        return CritiqueDraft(resolutions=[], challenges=[])
    if schema is SynthesisDraft:
        return SynthesisDraft(verdict="proceed", summary="ok", top_risks=[], changes=[])
    if schema is TeamContext:
        return TeamContext(members=2, productive_hours_per_person=8.0, skills=[])
    return schema()


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))


def test_quota_storm_switches_past_perday_and_transient_timeouts(tmp_path):
    """Model A hits PerDay, Model B keeps timing out, Model C answers cleanly."""
    calls = []

    def factory(name):
        class _M:
            def with_structured_output(self, schema):
                def reply(_):
                    calls.append(name)
                    if name == "a":
                        raise _daily_429()
                    if name == "b":
                        raise httpx.ReadTimeout("slow")
                    return _good_reply(schema)
                return RunnableLambda(reply)
        return _M()

    runner = _load_runner()
    service = RunService(
        RunStore(tmp_path / "m.db"),
        lambda: Context(
            env={"FORGEMIND_MODEL": "a", "FORGEMIND_BACKUP_MODEL": "b,c"},
            model_factory=factory,
        ),
    )
    results = runner.run_stress_cases(
        service,
        [("storm", "A small hackathon MVP for 2 people over 8 hours.")],
        mode="panel",
        repeats=1,
    )
    assert len(results) == 1
    assert results[0].passed is True
    assert results[0].failover_events == 2
    assert results[0].models_used.get("c", 0) > 0
    assert "a" in calls and "b" in calls and "c" in calls
    table = runner.format_table(results)
    assert "Failovers" in table and "c:" in table


def test_stress_runner_stops_immediately_on_all_models_quota_exhausted(tmp_path):
    attempts = []

    def factory(name):
        class _M:
            def with_structured_output(self, schema):
                def reply(_):
                    attempts.append(name)
                    raise _daily_429()
                return RunnableLambda(reply)
        return _M()

    runner = _load_runner()
    service = RunService(
        RunStore(tmp_path / "m.db"),
        lambda: Context(
            env={"FORGEMIND_MODEL": "a", "FORGEMIND_BACKUP_MODEL": "b"},
            model_factory=factory,
        ),
    )
    results = runner.run_stress_cases(
        service,
        [("case1", "Proposal one"), ("case2", "Proposal two")],
        mode="panel",
        repeats=3,
        stop_on_quota=True,
    )
    # Stops after the very first exhausted run instead of burning 6 attempts.
    assert len(results) == 1
    assert results[0].passed is False
    assert "QuotaExhausted" in (results[0].error or "") or "PerDay" in (results[0].error or "")


def test_missing_api_key_validation_error_fails_immediately_without_retries(monkeypatch):
    from pydantic import BaseModel, ValidationError

    slept = []
    monkeypatch.setattr(nodes.time, "sleep", slept.append)
    monkeypatch.setattr(nodes, "RETRY_WAITS", (10, 30))

    class _BadModel:
        def with_structured_output(self, schema):
            def boom(_):
                raise ValidationError.from_exception_data(
                    "ChatGoogleGenerativeAI",
                    [{"type": "value_error", "loc": ("api_key",), "input": {},
                      "ctx": {"error": ValueError("API key required")}}],
                )
            return RunnableLambda(boom)

    class _Dummy(BaseModel):
        text: str

    with pytest.raises(Exception, match="API key required"):
        nodes.ask(_BadModel(), _Dummy, "s", "u")
    assert slept == []


def test_eval_runner_stops_immediately_on_missing_api_key(tmp_path):
    runner = _load_runner()
    calls = []

    def bad_factory(_name):
        class _Bad:
            def with_structured_output(self, schema):
                def boom(_):
                    calls.append(1)
                    raise ValueError("API key required for Gemini Developer API")
                return RunnableLambda(boom)
        return _Bad()

    service = RunService(
        RunStore(tmp_path / "m.db"),
        lambda: Context(env={"FORGEMIND_MODEL": "a", "FORGEMIND_BACKUP_MODEL": "none"},
                        model_factory=bad_factory),
    )
    results = runner.run_stress_cases(
        service,
        [("canteen", "Proposal 1"), ("clinic", "Proposal 2")],
        mode="panel",
        repeats=2,
        stop_on_quota=True,
    )
    assert len(results) == 1
    assert "API key required" in (results[0].error or "")
