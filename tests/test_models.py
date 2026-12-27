"""Backup model: switches on a daily limit only, and says so."""

import pytest
from google.genai.errors import ClientError
from langchain_core.runnables import RunnableLambda
from langchain_google_genai.chat_models import _handle_client_error
from pydantic import BaseModel

from forgemind import nodes
from forgemind.core.context import Context
from forgemind.core.models import backup_names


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


def test_per_minute_limit_retries_the_same_model():
    calls = []
    ctx = context({"a": gemini_429(MINUTE)}, calls, [])
    with pytest.raises(Exception, match="PerMinute"):
        nodes.ask(ctx.model(), Answer, "s", "u")
    assert calls == ["a", "a", "a"]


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
