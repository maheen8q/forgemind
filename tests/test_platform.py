"""The run service and the API, with a fake model. No network."""

import time

import httpx
import pytest
from fastapi.testclient import TestClient

from forgemind import nodes
from forgemind.api.app import create_app
from forgemind.core import workflows
from forgemind.core.context import Context
from forgemind.core.runs import RunService, RunStore
from test_forgemind import FakeModel
from test_research import FakeModel as ResearchModel
from test_research import handler

SCRUTINY = {"proposal": "A flood routing app.", "members": 3, "hours": 12, "project": "flood"}


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FORGEMIND_MEMORY", str(tmp_path / "m.db"))
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))

    def build(model_factory=lambda name: FakeModel(), env=None):
        return RunService(RunStore(tmp_path / "m.db"),
                          lambda: Context(env=env or {}, model_factory=model_factory))

    return build


def wait(client, run_id):
    for _ in range(200):
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] not in ("queued", "running"):
            return run
        time.sleep(0.02)
    raise AssertionError("run did not finish")


def test_registry_lists_every_workflow(make):
    client = TestClient(create_app(make()))
    listed = client.get("/api/workflows").json()
    assert [w["name"] for w in listed] == ["scrutiny", "research", "repository", "rulebook", "plan", "fix", "mentor", "opensource"]
    assert "proposal" in listed[0]["inputs"]["properties"]


def test_api_run_reports_steps_result_and_history(make):
    client = TestClient(create_app(make()))
    started = client.post("/api/runs", json={"workflow": "scrutiny", "inputs": SCRUTINY})
    assert started.status_code == 202
    run = wait(client, started.json()["run_id"])
    assert run["status"] == "succeeded" and run["record"]["project"] == "flood"
    assert run["record"]["run_id"] == run["id"] and f"run={run['id']}" in run["markdown"]
    stages = [e["stage"] for e in run["events"]]
    assert stages[0] == "intake" and stages[-1] == "synthesize"
    assert {"technical", "feasibility", "product"} <= set(stages)
    assert client.get(f"/api/runs/{run['id']}/report").text.startswith("# ForgeMind report")
    stream = client.get(f"/api/runs/{run['id']}/events").text
    assert stream.count("event: stage") == len(stages) and "event: end" in stream
    assert client.get("/api/runs").json()[0]["id"] == run["id"]


def test_failure_is_recorded_without_leaking_the_key(make):
    def broken(name):
        raise RuntimeError("bad key sk-secret-123456")

    client = TestClient(create_app(make(broken, {"GOOGLE_API_KEY": "sk-secret-123456"})))
    run_id = client.post("/api/runs", json={"workflow": "scrutiny", "inputs": SCRUTINY}).json()
    run = wait(client, run_id["run_id"])
    assert run["status"] == "failed"
    assert "[redacted]" in run["error"] and "sk-secret" not in run["error"]


def test_bad_requests_are_refused(make):
    client = TestClient(create_app(make()))

    def post(workflow, inputs):
        return client.post("/api/runs", json={"workflow": workflow, "inputs": inputs})

    assert post("nope", {}).status_code == 422
    assert post("scrutiny", {**SCRUTINY, "members": 0}).status_code == 422
    assert post("scrutiny", {**SCRUTINY, "memebrs": 3}).status_code == 422
    assert post("repository", {"target": "C:/Users/me", "question": "keys?"}).status_code == 422
    assert post("fix", {"folder": "C:/Users/me"}).status_code == 422
    assert post("opensource", {"target": "C:/Users/me", "issue_text": "bug"}).status_code == 422
    dotted = {"target": "https://github.com/../..", "question": "keys?"}
    assert post("repository", dotted).status_code == 422
    assert client.get("/api/runs/missing").status_code == 404
    assert client.get("/api/runs").json() == []


def test_other_websites_cannot_use_the_server(make):
    client = TestClient(create_app(make()))
    body = {"text": "x", "kind": "preference"}
    assert client.post("/api/memory", json=body,
                       headers={"origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/memory", content="{}",
                       headers={"content-type": "text/plain"}).status_code == 415
    assert client.get("/api/runs", headers={"host": "evil.example"}).status_code == 400
    assert client.get("/api/memory").json() == []


def test_memory_needs_approval_before_a_run_sees_it(make):
    client = TestClient(create_app(make()))
    first = client.post("/api/runs", json={"workflow": "scrutiny", "inputs": SCRUTINY}).json()
    wait(client, first["run_id"])
    proposed = client.post("/api/memory/propose", json={"run_id": first["run_id"]}).json()
    entry = proposed["proposed"][0]

    def context_of_new_run():
        new = client.post("/api/runs", json={"workflow": "scrutiny", "inputs": SCRUTINY}).json()
        return wait(client, new["run_id"])["record"]["context"]

    assert f"[M{entry}]" not in context_of_new_run()
    assert client.post(f"/api/memory/{entry}/approve", json={}).status_code == 200
    assert f"[M{entry}]" in context_of_new_run()


def test_a_restart_marks_unfinished_api_runs(make):
    service = make()
    job = service.store.create("scrutiny", SCRUTINY, "api")
    create_app(service)
    assert service.store.get(job)["status"] == "interrupted"


def test_a_workflow_name_cannot_be_registered_twice():
    with pytest.raises(ValueError):
        workflows.register("scrutiny", "again", workflows.ScrutinyInputs)(lambda i, c: None)


def test_research_and_repository_run_through_the_same_service(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FORGEMIND_MEMORY", str(tmp_path / "m.db"))
    (tmp_path / "code").mkdir()
    (tmp_path / "code" / "a.py").write_text("def f():\n    return 1\n")
    store = RunStore(tmp_path / "m.db")

    def research_context():
        return Context(env={"TAVILY_API_KEY": "secret-key"},
                       model_factory=lambda _: ResearchModel(),
                       http=lambda: httpx.Client(transport=httpx.MockTransport(handler)))

    job, outcome = RunService(store, research_context).execute(
        "research", {"question": "hybrid retrieval?"})
    assert outcome.record["sources"] and store.get(job)["status"] == "succeeded"
    assert outcome.run_id == job
    assert "search" in [e["stage"] for e in store.events(job)]

    def repo_context():
        def reply(schema):
            from langchain_core.runnables import RunnableLambda
            from forgemind.repo.graph import AnswerDraft, Read, Step

            answer = (Step(reads=[Read(path="a.py", start=1, end=2)], done=True)
                      if schema is Step else AnswerDraft(findings=[], unsure=["x"]))
            return RunnableLambda(lambda _: answer)

        model = type("M", (), {"with_structured_output": staticmethod(reply)})()
        return Context(env={}, model_factory=lambda _: model)

    job, outcome = RunService(store, repo_context).execute(
        "repository", {"target": str(tmp_path / "code"), "question": "what does f do?"})
    assert outcome.record["ranges"] == [["a.py", 1, 2]] or outcome.record["ranges"] == [("a.py", 1, 2)]
    assert [r["workflow"] for r in store.recent()].count("repository") == 1


def test_the_interface_is_served_without_hiding_the_api(make):
    client = TestClient(create_app(make()))
    assert '<div id="root">' in client.get("/").text
    assert client.get("/api/runs").json() == []
