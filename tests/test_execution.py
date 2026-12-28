"""The test runner is faked: it runs pytest on these tiny files we wrote ourselves."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from langchain_core.runnables import RunnableLambda

from forgemind.core.context import Context
from forgemind.core.runs import RunService, RunStore
from forgemind.execution import __main__ as cli
from forgemind.execution import fix, sandbox
from forgemind.execution.tasks import TaskDraft, TaskStore

DEMO = Path(__file__).parents[1] / "evals" / "demo_bug"


def task(key, *deps):
    return TaskDraft(key=key, title=key, acceptance="a", depends_on=list(deps))


def test_plan_is_ordered_and_blocked_tasks_cannot_start(tmp_path):
    store = TaskStore(tmp_path / "t.db")
    first, second = store.add_plan("p", [task("B", "A"), task("A")])
    assert [t.title for t in store.tasks("P")] == ["A", "B"]
    with pytest.raises(ValueError, match="waiting"):
        store.set_status(second, "doing")
    store.set_status(first, "done")
    store.set_status(second, "doing")


@pytest.mark.parametrize("drafts", [
    [task("A", "B"), task("B", "A")], [task("A", "Z")], [task("A"), task("A")], [],
])
def test_broken_plans_save_nothing(drafts, tmp_path):
    store = TaskStore(tmp_path / "t.db")
    with pytest.raises(ValueError):
        store.add_plan("p", drafts)
    assert store.tasks("p") == []


def local_runner(folder):
    env = {
        **__import__("os").environ,
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
    }
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                           "--rootdir", str(folder), "-c", str(folder / "pytest.ini")],
                          cwd=folder, capture_output=True, text=True, env=env, timeout=60)
    return sandbox.TestRun(passed=done.returncode == 0, exit_code=done.returncode,
                           output=done.stdout)


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    shutil.copytree(DEMO, root, ignore=shutil.ignore_patterns("__pycache__"))
    (root / "pytest.ini").write_text("[pytest]\n")
    source = (root / "capacity.py").read_text().replace("\n", "\r\n")
    (root / "capacity.py").write_bytes(source.encode())  # as saved on Windows
    return root


def fixer(edits):
    class Model:
        def with_structured_output(self, schema):
            return RunnableLambda(lambda _: fix.FixDraft(diagnosis="d", edits=edits))

    return Model()


GOOD = fix.Edit(path="capacity.py",
                old="return math.ceil(workers * window_minutes / minutes_per_job)",
                new="return workers * int(window_minutes // minutes_per_job)")


def test_fix_is_tested_on_a_copy_and_applied_only_on_request(project):
    original = (project / "capacity.py").read_bytes()
    proposal = fix.propose_fix(fixer([GOOD]), project, local_runner)
    assert not proposal.before.passed and proposal.after.passed
    assert (project / "capacity.py").read_bytes() == original  # untouched
    assert "+    return workers * int(" in proposal.diff
    fix.apply(proposal)
    changed = (project / "capacity.py").read_bytes()
    assert local_runner(project).passed
    assert changed.count(b"\r\n") == changed.count(b"\n")  # line endings kept


@pytest.mark.parametrize("path", [
    "test_capacity.py", "pytest.ini", "conftest.py", "../outside.py", ".env",
])
def test_a_fix_cannot_touch_tests_or_other_files(project, path):
    edit = fix.Edit(path=path, old="x", new="y")
    with pytest.raises(ValueError):
        fix.propose_fix(fixer([edit]), project, local_runner)


def test_failing_or_stale_proposals_are_not_applied(project):
    wrong = fix.Edit(path="capacity.py", old="math.ceil(", new="math.floor(1 + ")
    failing = fix.propose_fix(fixer([wrong]), project, local_runner)
    with pytest.raises(ValueError, match="did not pass"):
        fix.apply(failing)
    good = fix.propose_fix(fixer([GOOD]), project, local_runner)
    (project / "capacity.py").write_bytes((project / "capacity.py").read_bytes() + b"# mine\n")
    with pytest.raises(ValueError, match="changed since"):
        fix.apply(good)


def replies(*attempts):
    """A model that gives these edits in turn and keeps what it was shown."""
    seen, queue = [], list(attempts)

    class Model:
        def with_structured_output(self, schema):
            def answer(messages):
                seen.append(messages[1][1])
                return fix.FixDraft(diagnosis="d", edits=queue.pop(0))

            return RunnableLambda(answer)

    return Model(), seen


WRONG = fix.Edit(path="capacity.py", old="math.ceil(", new="math.floor(")


def test_a_failed_fix_gets_one_retry_that_sees_why(project):
    model, seen = replies([WRONG], [GOOD])
    proposal = fix.propose_fix(model, project, local_runner)
    assert proposal.after.passed and len(seen) == 2
    assert "+    return math.floor(" in seen[1] and "assert 20 == 18" in seen[1]
    assert "math.floor" not in proposal.diff  # built from the original, not stacked


def test_retries_are_bounded(project):
    model, seen = replies([WRONG], [WRONG], [GOOD])
    assert not fix.propose_fix(model, project, local_runner).after.passed
    assert len(seen) == 2


def test_an_unusable_retry_keeps_the_tested_attempt(project):
    model, _ = replies([WRONG], [fix.Edit(path="test_capacity.py", old="18", new="20")])
    proposal = fix.propose_fix(model, project, local_runner)
    assert not proposal.after.passed and "math.floor" in proposal.diff


def test_apply_needs_the_word_yes(project, tmp_path, monkeypatch, capsys):
    proposal = fix.propose_fix(fixer([GOOD]), project, local_runner)
    saved = tmp_path / "p.json"
    saved.write_text(proposal.model_dump_json(), encoding="utf-8")
    original = (project / "capacity.py").read_bytes()
    monkeypatch.setattr("builtins.input", lambda _: "y")
    cli.main(["apply", str(saved)])
    assert (project / "capacity.py").read_bytes() == original
    assert "not applied" in capsys.readouterr().out


def test_planning_is_a_recorded_workflow(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEMIND_MEMORY", str(tmp_path / "m.db"))

    from forgemind.execution.tasks import DesignComponent, DesignDraft

    class Planner:
        def with_structured_output(self, schema):
            if schema is DesignDraft:
                return RunnableLambda(lambda _: DesignDraft(
                    summary="Minimal service",
                    components=[DesignComponent(name="api", responsibility="routes")],
                    interfaces=["POST /items"],
                    data=["items table"],
                    risks=["cold start"],
                ))
            return RunnableLambda(lambda _: schema(tasks=[task("B", "A"), task("A")]))

    service = RunService(RunStore(tmp_path / "m.db"),
                         lambda: Context(env={}, model_factory=lambda name: Planner()))
    job, outcome = service.execute("plan", {"goal": "ship the first version", "project": "p"})
    assert service.store.get(job)["status"] == "succeeded"
    assert outcome.summary == "Tasks: 2"
    assert [t.title for t in TaskStore(tmp_path / "m.db").tasks("p")] == ["A", "B"]


def test_sandbox_is_locked_down_and_gets_no_secrets(tmp_path):
    args = " ".join(sandbox.command(tmp_path, "n"))
    for flag in ["--network none", "--cap-drop ALL", "--read-only", "no-new-privileges",
                 "--pids-limit", "--memory", "--user"]:
        assert flag in args
    (tmp_path / "src").mkdir()
    for name in [".env", "forgemind.db", "app.py"]:
        (tmp_path / "src" / name).write_text("x")
    sandbox.copy_project(tmp_path / "src", tmp_path / "copy")
    assert [p.name for p in (tmp_path / "copy").iterdir()] == ["app.py"]


def test_sandbox_excludes_sensitive_directories_and_credential_files(tmp_path):
    src = tmp_path / "src"
    for rel in [
        "app.py",
        "config.json",
        "pkg/mod.py",
        ".ssh/id_rsa",
        ".SSH/config",
        ".aws/credentials",
        ".gnupg/secring.gpg",
        ".kube/config",
        ".azure/accessTokens.json",
        ".config/gcloud/application_default_credentials.json",
        ".docker/config.json",
        "secrets/token.txt",
        ".secrets/prod.env",
        "credentials.json",
        "service-account-prod.json",
        "client_secret.json",
        "kubeconfig",
        "secrets.yaml",
        ".netrc",
        ".npmrc",
        ".pypirc",
        ".git-credentials",
        "id_ecdsa",
        "id_dsa",
        "signing.p8",
        "keystore.jks",
        "vault.kdbx",
        "authorized_keys",
    ]:
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("secret-or-code")

    dest = tmp_path / "copy"
    sandbox.copy_project(src, dest)
    copied = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file())
    assert copied == ["app.py", "config.json", "pkg/mod.py"]


def test_docker_inside_wsl(monkeypatch):
    windows = r"C:\Users\me\AppData\Local\Temp\abc"
    monkeypatch.delenv("FORGEMIND_DOCKER_WSL", raising=False)
    assert sandbox.docker() == ["docker"] and sandbox.mount_path(windows) == windows
    monkeypatch.setenv("FORGEMIND_DOCKER_WSL", "Ubuntu")
    assert sandbox.command(windows, "n")[:6] == ["wsl", "-d", "Ubuntu", "--exec", "docker", "run"]
    assert "/mnt/c/Users/me/AppData/Local/Temp/abc:/work" in sandbox.command(windows, "n")


def test_apply_shows_what_it_will_write_not_the_saved_diff_text(project, tmp_path,
                                                                monkeypatch, capsys):
    proposal = fix.propose_fix(fixer([GOOD]), project, local_runner)
    tampered = proposal.model_copy(update={"diff": "--- harmless looking text ---"})
    saved = tmp_path / "p.json"
    saved.write_text(tampered.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr("builtins.input", lambda _: "no")
    cli.main(["apply", str(saved)])
    shown = capsys.readouterr().out
    assert "harmless" not in shown and "+    return workers * int(" in shown


def test_fix_is_a_recorded_workflow_with_model_per_step(project, tmp_path, monkeypatch):
    import json

    monkeypatch.setenv("FORGEMIND_MEMORY", str(tmp_path / "m.db"))
    monkeypatch.setattr(sandbox, "run_tests", local_runner)
    original = (project / "capacity.py").read_bytes()
    store = RunStore(tmp_path / "m.db")
    service = RunService(
        store,
        lambda: Context(env={"FORGEMIND_MODEL": "fake-fix"},
                        model_factory=lambda name: fixer([GOOD])),
    )
    job, outcome = service.execute("fix", {"folder": str(project), "project": "demo"})
    row = store.get(job)
    assert row["status"] == "succeeded" and row["workflow"] == "fix"
    assert outcome.record["model_calls"] == [{"step": "propose", "model": "fake-fix"}]
    assert "models by step: propose=fake-fix" in row["markdown"]
    assert outcome.record["diff_hash"] == fix.diff_hash(outcome.record["proposal"]["diff"])
    assert (project / "capacity.py").read_bytes() == original  # graph never applies
    stages = [e["stage"] for e in store.events(job)]
    assert stages == ["test_before", "propose", "try_fix"]
    loaded = json.loads(row["record"])
    assert loaded["proposal"]["after"]["passed"] is True


def test_failed_fix_run_is_recorded_in_history(project, tmp_path, monkeypatch):
    monkeypatch.setenv("FORGEMIND_MEMORY", str(tmp_path / "m.db"))
    monkeypatch.setattr(sandbox, "run_tests", local_runner)
    bad = fix.Edit(path="test_capacity.py", old="18", new="20")
    store = RunStore(tmp_path / "m.db")
    service = RunService(
        store,
        lambda: Context(env={"FORGEMIND_MODEL": "fake-fix"},
                        model_factory=lambda name: fixer([bad])),
    )
    with pytest.raises(ValueError):
        service.execute("fix", {"folder": str(project)})
    latest = store.recent(1)[0]
    assert latest["workflow"] == "fix" and latest["status"] == "failed"


def test_fix_cli_records_apply_by_run_id_and_refuses_tampering(project, tmp_path,
                                                               monkeypatch, capsys):
    import json

    monkeypatch.setenv("FORGEMIND_MEMORY", str(tmp_path / "m.db"))
    monkeypatch.setattr(sandbox, "run_tests", local_runner)
    store = RunStore(tmp_path / "m.db")
    service = RunService(
        store,
        lambda: Context(env={"FORGEMIND_MODEL": "fake-fix"},
                        model_factory=lambda name: fixer([GOOD])),
    )
    job, outcome = service.execute("fix", {"folder": str(project)})
    original = (project / "capacity.py").read_bytes()

    # Tampered diff hash in run record must be refused before prompting.
    tampered = dict(outcome.record, diff_hash="0" * 64)
    store._write("UPDATE runs SET record=? WHERE id=?", (json.dumps(tampered), job))
    with pytest.raises(SystemExit, match="recorded hash"):
        cli.main(["apply", job])
    assert (project / "capacity.py").read_bytes() == original

    # Missing diff hash in run record must also be refused.
    stripped = dict(outcome.record)
    stripped.pop("diff_hash")
    store._write("UPDATE runs SET record=? WHERE id=?", (json.dumps(stripped), job))
    with pytest.raises(SystemExit, match="verifiable"):
        cli.main(["apply", job])
    assert (project / "capacity.py").read_bytes() == original

    # Restore valid record: declining leaves files unchanged and records no apply.
    store._write("UPDATE runs SET record=? WHERE id=?", (json.dumps(outcome.record), job))
    monkeypatch.setattr("builtins.input", lambda _: "no")
    cli.main(["apply", job])
    assert (project / "capacity.py").read_bytes() == original
    assert "not applied" in capsys.readouterr().out
    assert not any(r["workflow"] == "fix-apply" for r in store.recent(10))

    # Approving writes the fix, records fix-apply and marks the source run applied.
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    cli.main(["apply", job])
    assert local_runner(project).passed
    assert "applied" in [e["stage"] for e in store.events(job)]
    applies = [r for r in store.recent(10) if r["workflow"] == "fix-apply"]
    assert len(applies) == 1 and applies[0]["status"] == "succeeded"

    # Repeat apply of the same run ID is refused.
    with pytest.raises(SystemExit, match="already applied"):
        cli.main(["apply", job])


def test_replan_preserves_done_tasks_and_refuses_cycles(tmp_path):
    store = TaskStore(tmp_path / "t.db")
    first, second = store.add_plan("p", [task("A"), task("B", "A")])
    store.set_status(first, "done")

    # A cyclic replan must fail without deleting either existing task.
    with pytest.raises(ValueError, match="cycle"):
        store.replan("p", [task("X", "Y"), task("Y", "X")])
    assert [(t.id, t.title, t.status) for t in store.tasks("p")] == [
        (first, "A", "done"), (second, "B", "todo"),
    ]

    # A valid replan keeps done task A's ID/status and drops old unfinished B.
    kept, created = store.replan("p", [
        TaskDraft(key="K1", title="A", acceptance="a", hours=2),
        TaskDraft(key="K2", title="C", acceptance="c", depends_on=["K1"], hours=3),
    ])
    assert kept == [first] and len(created) == 1
    tasks = store.tasks("p")
    assert [(t.id, t.title, t.status) for t in tasks] == [
        (first, "A", "done"), (created[0], "C", "todo"),
    ]
    assert tasks[1].depends_on == [first]
    store.set_status(created[0], "doing")  # allowed because A is already done


def test_plan_graph_records_design_models_and_warns_over_capacity(tmp_path, monkeypatch):
    from forgemind.execution.tasks import DesignComponent, DesignDraft

    monkeypatch.setenv("FORGEMIND_MEMORY", str(tmp_path / "m.db"))

    class OverPlanner:
        def with_structured_output(self, schema):
            if schema is DesignDraft:
                return RunnableLambda(lambda _: DesignDraft(
                    summary="Two-module design",
                    components=[DesignComponent(name="core", responsibility="logic")],
                    interfaces=["CLI"],
                    data=["SQLite"],
                    risks=["scope creep"],
                ))
            return RunnableLambda(lambda _: schema(tasks=[
                TaskDraft(key="T1", title="Core", acceptance="unit tests pass", hours=6),
                TaskDraft(key="T2", title="UI", acceptance="build passes",
                          depends_on=["T1"], hours=8),
            ]))

    store = RunStore(tmp_path / "m.db")
    service = RunService(
        store,
        lambda: Context(env={"FORGEMIND_MODEL": "fake-plan", "FORGEMIND_BACKUP_MODEL": "none"},
                        model_factory=lambda name: OverPlanner()),
    )
    job, outcome = service.execute("plan", {
        "goal": "ship a working release", "project": "p", "capacity_hours": 10,
    })
    assert outcome.summary == "Tasks: 2 | warnings: 1"
    assert outcome.record["total_hours"] == 14
    assert outcome.record["design"]["summary"] == "Two-module design"
    assert outcome.record["model_calls"] == [
        {"step": "design", "model": "fake-plan"},
        {"step": "tasks", "model": "fake-plan"},
    ]
    assert "above team capacity of 10" in outcome.markdown
    assert [e["stage"] for e in store.events(job)] == ["design", "tasks", "check"]


def test_task_store_migrates_legacy_table_without_hours(tmp_path):
    import sqlite3

    db = tmp_path / "legacy.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE tasks (id INTEGER PRIMARY KEY, "
                     "project TEXT NOT NULL, title TEXT, acceptance TEXT, status TEXT)")
        conn.execute("INSERT INTO tasks VALUES (1, 'p', 'Old', 'done', 'done')")
    store = TaskStore(db)
    assert [(t.title, t.hours) for t in store.tasks("p")] == [("Old", None)]
    store.add_plan("p", [TaskDraft(key="N1", title="New", acceptance="ok", hours=1.5)])
    assert [(t.title, t.hours) for t in store.tasks("p")] == [("Old", None), ("New", 1.5)]


def test_sandbox_deps_image_is_hashed_and_validated(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    assert sandbox.image_for(proj) == sandbox.IMAGE

    (proj / "requirements.txt").write_text("# comment\n\nhttpx>=0.27\n", encoding="utf-8")
    tag1 = sandbox.image_for(proj)
    assert tag1.startswith(f"{sandbox.IMAGE}:")
    assert sandbox.image_for(proj) == tag1  # deterministic

    (proj / "requirements.txt").write_text("httpx>=0.27\nnumpy>=2.0\n", encoding="utf-8")
    assert sandbox.image_for(proj) != tag1  # hash changes when deps change

    # Empty / comments-only falls back to base image.
    (proj / "requirements.txt").write_text("# nothing yet\n", encoding="utf-8")
    assert sandbox.image_for(proj) == sandbox.IMAGE


@pytest.mark.parametrize("bad", [
    "--index-url https://evil.example/simple",
    "-e .",
    "-r other.txt",
    "git+https://github.com/org/repo.git",
    "https://evil.example/pkg.whl",
    "pkg @ file:///etc/passwd",
    "../local_pkg",
])
def test_sandbox_refuses_unsafe_requirements_entries(bad):
    with pytest.raises(sandbox.SandboxError, match="unsupported"):
        sandbox.validate_requirements(bad)


def test_sandbox_refuses_symlink_requirements(tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_text("httpx\n")
    proj = tmp_path / "proj"
    proj.mkdir()
    link = proj / "requirements.txt"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable on this Windows account")
    with pytest.raises(sandbox.SandboxError, match="symlink"):
        sandbox.read_requirements(proj)


def test_build_sandbox_uses_binary_only_and_keeps_runtime_lockdown(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "requirements.txt").write_text("httpx>=0.27\n", encoding="utf-8")
    (proj / ".env").write_text("API_KEY=secret\n", encoding="utf-8")
    seen = {}

    def fake_docker(args, **kwargs):
        seen["args"] = args
        if "build" in args and args[-1] != "-":
            ctx = Path(args[-1])
            seen["ctx_files"] = sorted(p.name for p in ctx.iterdir())
            seen["dockerfile"] = (ctx / "Dockerfile").read_text(encoding="utf-8")
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(sandbox, "_docker", fake_docker)
    monkeypatch.delenv("FORGEMIND_DOCKER_WSL", raising=False)
    tag = sandbox.build_image(proj)
    assert tag == sandbox.image_for(proj)
    assert seen["ctx_files"] == ["Dockerfile", "requirements.txt"]  # no .env or source copied
    assert "--only-binary=:all:" in seen["dockerfile"]
    assert seen["args"][:3] == ["docker", "build", "-t"]

    # Test-time command keeps every lockdown flag with the custom deps image.
    args = " ".join(sandbox.command(proj, "n", tag))
    for flag in ["--network none", "--cap-drop ALL", "--read-only", "no-new-privileges",
                 "--pids-limit", "--memory", "--user", tag]:
        assert flag in args


def test_build_sandbox_cli_requires_yes_for_project_deps(tmp_path, monkeypatch, capsys):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "requirements.txt").write_text("httpx>=0.27\n", encoding="utf-8")
    built = []
    monkeypatch.setattr(sandbox, "build_image", lambda p=None: (built.append(p), "tag")[1])

    monkeypatch.setattr("builtins.input", lambda _: "y")
    cli.main(["build-sandbox", str(proj)])
    assert built == []
    out = capsys.readouterr().out
    assert "httpx>=0.27" in out and "not built" in out

    monkeypatch.setattr("builtins.input", lambda _: "yes")
    cli.main(["build-sandbox", str(proj)])
    assert built == [proj.resolve()]
