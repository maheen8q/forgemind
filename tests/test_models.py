"""Backup model: daily limits and lasting overload switch; permanent errors do not."""

import pytest
from google.genai.errors import ClientError, ServerError
from langchain_core.runnables import RunnableLambda
from langgraph.graph import START, StateGraph
from langchain_google_genai.chat_models import _handle_client_error, _handle_server_error
from pydantic import BaseModel

from forgemind import nodes
from forgemind.core import workflows
from forgemind.core.context import Context
from forgemind.core.models import backup_names
from forgemind.core.runs import RunService, RunStore
from forgemind.core.workflows import Outcome


class Answer(BaseModel):
    text: str


def gemini_429(quota_id: str) -> Exception:
    """The error the real client library raises for a 429 (body modelled on Google's)."""
    body = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota",
                      "details": [{"violations": [{"quotaId": quota_id}]}]}}
    try:
        _handle_client_error(ClientError(429, body), {"model": "m"})
    except Exception as exc:
        return exc


DAILY = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
MINUTE = "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"


def context(behaviour, calls, events, **env):
    def factory(name):
        class Model:
            def with_structured_output(self, schema):
                def reply(_):
                    calls.append(name)
                    if name in behaviour:
                        raise behaviour[name]
                    return Answer(text=name)

                return RunnableLambda(reply)

        return Model()

    env = {"FORGEMIND_MODEL": "a", "FORGEMIND_BACKUP_MODEL": "b,c", **env}
    return Context(env=env, model_factory=factory, emit=events.append)


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))


def test_daily_limit_switches_once_and_is_remembered():
    calls, events = [], []
    ctx = context({"a": gemini_429(DAILY)}, calls, events)
    model = ctx.model()
    assert nodes.ask(model, Answer, "s", "u").text == "b"
    assert nodes.ask(ctx.model(), Answer, "s", "u").text == "b"
    assert calls == ["a", "b", "b"]  # the used-up model is not asked twice
    assert events == ["daily limit reached: a"]
    assert ctx.answered_by() == "b"


def server_503() -> Exception:
    body = {"error": {"code": 503, "status": "UNAVAILABLE", "message": "overloaded"}}
    try:
        _handle_server_error(ServerError(503, body))
    except Exception as exc:
        return exc


def client_error(code: int) -> Exception:
    body = {"error": {"code": code, "status": "X", "message": "no"}}
    try:
        _handle_client_error(ClientError(code, body), {"model": "m"})
    except Exception as exc:
        return exc


@pytest.mark.parametrize("error", [gemini_429(MINUTE), server_503()])
def test_a_lasting_temporary_error_is_retried_then_moves_to_the_backup(error):
    calls, events = [], []
    ctx = context({"a": error}, calls, events)
    assert nodes.ask(ctx.model(), Answer, "s", "u").text == "b"
    assert nodes.ask(ctx.model(), Answer, "s", "u").text == "b"
    assert calls == ["a", "a", "a", "b", "b"]  # not asked again in this run
    assert events == ["model unavailable: a"]
    assert ctx.model_calls() == [{"step": "Answer", "model": "b"}] * 2


def test_when_every_model_is_overloaded_the_real_error_is_raised():
    calls = []
    ctx = context({n: server_503() for n in "abc"}, calls, [])
    with pytest.raises(Exception, match="UNAVAILABLE|overloaded"):
        nodes.ask(ctx.model(), Answer, "s", "u")
    assert calls == ["a"] * 3 + ["b"] * 3 + ["c"] * 3


@pytest.mark.parametrize("code", [400, 401, 403, 404])
def test_a_permanent_error_is_not_retried_or_switched(code):
    calls = []
    ctx = context({"a": client_error(code)}, calls, [])
    with pytest.raises(type(client_error(code))):
        nodes.ask(ctx.model(), Answer, "s", "u")
    assert calls == ["a"]


def test_run_history_names_the_model_for_each_step(tmp_path):
    def run(inputs, ctx):
        builder = StateGraph(dict)
        builder.add_node("first", lambda s: nodes.ask(ctx.model(), Answer, "s", "u") and {})
        builder.add_edge(START, "first")
        builder.compile().invoke({"x": 1})
        return Outcome(ctx.run_id, "t", "ok", "body\n", {})

    workflows.register("attribution-test", "t", workflows.Inputs)(run)
    try:
        service = RunService(RunStore(tmp_path / "db"),
                             lambda: context({}, [], []))
        job, outcome = service.execute("attribution-test", {})
    finally:
        del workflows.REGISTRY["attribution-test"]
    assert outcome.record["model_calls"] == [{"step": "first", "model": "a"}]
    assert "models by step: first=a" in service.store.get(job)["markdown"]


def test_every_model_used_up_stops_the_run():
    calls = []
    ctx = context({n: gemini_429(DAILY) for n in "abc"}, calls, [])
    with pytest.raises(nodes.QuotaExhausted):
        nodes.ask(ctx.model(), Answer, "s", "u")
    assert calls == ["a", "b", "c"]


def test_backup_setting():
    assert backup_names("none") == []
    assert backup_names(" x , y ") == ["x", "y"]
    assert len(backup_names(None)) == 2 and backup_names("") == backup_names(None)
