"""The run service and the API, with a fake model. No network."""

import time
from pathlib import Path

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
    services: list[RunService] = []

    def build(model_factory=lambda name: FakeModel(), env=None):
        svc = RunService(RunStore(tmp_path / "m.db"),
                         lambda: Context(env=env or {}, model_factory=model_factory))
        services.append(svc)
        return svc

    yield build
    for svc in services:
        svc.shutdown(wait=True)


def wait(client, run_id, timeout: float = 20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] not in ("queued", "running"):
            return run
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not finish within {timeout:.0f}s")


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


def test_workflows_expose_capability_metadata(make):
    client = TestClient(create_app(make()))
    by_name = {w["name"]: w for w in client.get("/api/workflows").json()}
    assert by_name["fix"]["read_only"] is False
    assert by_name["fix"]["requires_approval"] is True
    for ro in ("scrutiny", "research", "repository", "rulebook", "mentor", "opensource"):
        assert by_name[ro]["read_only"] is True


def test_sse_stream_includes_typed_fields_and_is_error(make):
    def broken(name):
        raise RuntimeError("boom")

    client = TestClient(create_app(make(broken, {})))
    run_id = client.post("/api/runs", json={"workflow": "scrutiny", "inputs": SCRUTINY}).json()["run_id"]
    run = wait(client, run_id)
    assert run["status"] == "failed"
    stream = client.get(f"/api/runs/{run_id}/events").text
    assert "event: error" in stream
    assert '"is_error": true' in stream


def test_tasks_api_lists_and_enforces_dependency_order(make, tmp_path):
    from forgemind.execution.tasks import TaskDraft, TaskStore

    ts = TaskStore(tmp_path / "m.db")
    t1, t2 = ts.add_plan("demo", [
        TaskDraft(key="A", title="First", acceptance="ok", hours=1),
        TaskDraft(key="B", title="Second", acceptance="ok", depends_on=["A"], hours=2),
    ])
    client = TestClient(create_app(make()))
    assert client.get("/api/tasks/projects").json() == ["demo"]
    assert [t["title"] for t in client.get("/api/tasks", params={"project": "demo"}).json()] == [
        "First", "Second"
    ]
    assert client.patch(f"/api/tasks/{t2}", json={"status": "doing"}).status_code == 409
    assert client.patch(f"/api/tasks/{t1}", json={"status": "done"}).status_code == 200
    assert client.patch(f"/api/tasks/{t2}", json={"status": "doing"}).status_code == 200


def test_fix_browser_approval_allowlist_hash_and_one_time_code(tmp_path, monkeypatch, capsys, request):
    import re
    import shutil
    from forgemind.execution import sandbox
    from test_execution import GOOD, fixer, local_runner

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FORGEMIND_MEMORY", str(tmp_path / "m.db"))
    monkeypatch.setattr(sandbox, "run_tests", local_runner)
    demo = Path(__file__).parents[1] / "evals" / "demo_bug"
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    proj = allowed / "proj"
    shutil.copytree(demo, proj, ignore=shutil.ignore_patterns("__pycache__"))
    (proj / "pytest.ini").write_text("[pytest]\n")
    outside = tmp_path / "outside"
    outside.mkdir()

    store = RunStore(tmp_path / "m.db")
    service = RunService(
        store,
        lambda: Context(env={"FORGEMIND_MODEL": "fake-fix", "FORGEMIND_BACKUP_MODEL": "none"},
                        model_factory=lambda name: fixer([GOOD])),
    )
    request.addfinalizer(lambda: service.shutdown(wait=True))
    monkeypatch.setenv("FORGEMIND_ALLOWED_FOLDERS", str(allowed))
    client = TestClient(create_app(service))

    # Unlisted folder refused.
    assert client.post("/api/fixes/propose", json={"folder": str(outside)}).status_code == 403

    # Allowed folder creates a recorded fix run without editing files.
    original = (proj / "capacity.py").read_bytes()
    resp = client.post("/api/fixes/propose", json={"folder": str(proj), "project": "demo"})
    assert resp.status_code == 202
    run_id = resp.json()["run_id"]
    run = wait(client, run_id)
    assert run["status"] == "succeeded" and (proj / "capacity.py").read_bytes() == original
    dhash = run["record"]["diff_hash"]

    # Request one-time code: code is printed server-side ONLY, never in JSON response.
    capsys.readouterr()
    req = client.post(f"/api/fixes/{run_id}/request-code", json={})
    assert req.status_code == 200
    body = req.json()
    assert body["diff_hash"] == dhash and "code" not in body
    assert "+    return workers * int(" in body["diff"]
    printed = capsys.readouterr().out
    match = re.search(r"code=([A-Za-z0-9_-]+)", printed)
    assert match, f"approval code not printed: {printed}"
    code = match.group(1)

    # Wrong code or mismatched diff_hash refused without changing files.
    assert client.post(f"/api/fixes/{run_id}/apply",
                       json={"diff_hash": dhash, "code": "wrong-code"}).status_code == 403
    assert client.post(f"/api/fixes/{run_id}/apply",
                       json={"diff_hash": "0" * 64, "code": code}).status_code == 409
    assert (proj / "capacity.py").read_bytes() == original

    # Valid hash + one-time code applies fix and records fix-apply.
    applied = client.post(f"/api/fixes/{run_id}/apply",
                          json={"diff_hash": dhash, "code": code})
    assert applied.status_code == 200 and local_runner(proj).passed
    assert any(r["workflow"] == "fix-apply" for r in store.recent(10))

    # Reusing the same run/code is refused.
    assert client.post(f"/api/fixes/{run_id}/apply",
                       json={"diff_hash": dhash, "code": code}).status_code == 409


def test_memory_propose_uses_no_temp_file_and_handles_concurrency(make, tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    client = TestClient(create_app(make()))
    run_id = client.post("/api/runs", json={"workflow": "scrutiny", "inputs": SCRUTINY}).json()["run_id"]
    wait(client, run_id)

    def call_propose(_):
        return client.post("/api/memory/propose", json={"run_id": run_id})

    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(call_propose, range(4)))
    assert all(r.status_code == 201 for r in responses)
    assert not (tmp_path / ".forgemind" / "propose.json").exists()
    entries = client.get("/api/memory", params={"project": "flood"}).json()
    assert len(entries) >= 1
    assert len({e["text"] for e in entries}) == len(entries)


def test_api_and_workflows_use_injected_store_db_not_default_env(tmp_path, monkeypatch):
    from langchain_core.runnables import RunnableLambda
    from forgemind.core.runs import Outcome
    from forgemind.execution.tasks import DesignComponent, DesignDraft, TaskDraft, TaskStore
    from forgemind.memory import Store
    from forgemind.mentor.schemas import FeedbackDraft

    class MiniModel:
        def with_structured_output(self, schema):
            if schema is DesignDraft:
                return RunnableLambda(lambda _: DesignDraft(
                    summary="Minimal service",
                    components=[DesignComponent(name="api", responsibility="routes")],
                    interfaces=["POST /items"],
                    data=["items table"],
                    risks=["cold start"],
                ))
            if schema is FeedbackDraft:
                return RunnableLambda(lambda _: FeedbackDraft(
                    assessment="strong",
                    what_you_got_right=["backpressure"],
                    gaps=[],
                    explanation="Bounded queues prevent unbounded memory growth.",
                    follow_up="Compare drop-oldest vs blocking producers.",
                ))
            return RunnableLambda(lambda _: schema(tasks=[
                TaskDraft(key="A", title="First", acceptance="ok", hours=1),
                TaskDraft(key="B", title="Second", acceptance="ok", depends_on=["A"], hours=2),
            ]))

    monkeypatch.chdir(tmp_path)
    default_db = tmp_path / "default.db"
    injected_db = tmp_path / "injected.db"
    monkeypatch.setenv("FORGEMIND_MEMORY", str(default_db))

    Store(injected_db).add("prefer SQLite", "decision", "iso")
    run_store = RunStore(injected_db)
    qid = run_store.create("mentor", {"topic": "queues", "project": "iso"}, "api")
    run_store.succeed(qid, Outcome(
        run_id=qid,
        label="mentor",
        summary="Mentor question",
        markdown="# Q",
        record={"stage": "question", "topic": "queues", "question": "Why bound a queue?",
                "context": "bounded memory"},
    ))

    service = RunService(
        run_store,
        lambda: Context(env={"FORGEMIND_BACKUP_MODEL": "none"},
                        model_factory=lambda name: MiniModel()),
    )
    try:
        client = TestClient(create_app(service))
        assert [e["text"] for e in client.get("/api/memory", params={"project": "iso"}).json()] == [
            "prefer SQLite"
        ]
        job, _ = service.execute("plan", {"goal": "ship the first version", "project": "iso"})
        assert service.store.get(job)["status"] == "succeeded"
        assert [t.title for t in TaskStore(injected_db).tasks("iso")] == ["First", "Second"]
        assert [t["title"] for t in client.get("/api/tasks", params={"project": "iso"}).json()] == [
            "First", "Second"
        ]
        mjob, _ = service.execute("mentor", {
            "question_run_id": qid, "user_answer": "To apply backpressure and cap memory."
        })
        assert service.store.get(mjob)["status"] == "succeeded"
        assert not default_db.exists()
    finally:
        service.shutdown(wait=True)
