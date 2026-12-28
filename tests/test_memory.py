"""Acceptance: saved in one process, used in a later one, never across projects."""

import json
import os
import subprocess
import sys

import pytest

from forgemind import cli
from forgemind.memory import Store
from forgemind.memory.__main__ import propose, propose_record
from test_forgemind import FakeModel


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "m.db")


def texts(entries):
    return [e.text for e in entries]


def test_projects_are_isolated_and_profile_is_shared(store):
    store.add("use SQLite", "decision", "Alpha")
    store.add("use Postgres", "decision", "beta")
    store.add("explain before coding", "preference", "alpha")  # profile ignores project
    assert texts(store.relevant("database", "alpha")) == ["use SQLite", "explain before coding"]
    assert texts(store.relevant("database", None)) == ["explain before coding"]


def test_unapproved_entries_are_never_retrieved(store):
    new = store.add("maybe a risk", "problem", "a", status="proposed")
    assert store.relevant("risk", "a") == []
    store.approve(new)
    assert texts(store.relevant("risk", "a")) == ["maybe a risk"]


def test_superseded_and_forgotten_entries_disappear(store):
    old = store.add("use Redis", "decision", "a")
    with pytest.raises(ValueError):
        store.add("x", "decision", "b", supersedes=old)  # other project's entry
    new = store.add("no Redis", "decision", "a", supersedes=old)
    assert texts(store.relevant("redis", "a")) == ["no Redis"]
    assert len(store.entries("a", history=True)) == 2
    store.forget(new)
    assert store.relevant("redis", "a") == []


def test_ranking_picks_the_relevant_ones_when_there_are_many(store):
    for i in range(30):
        store.add(f"note about colours {i}", "lesson", "a")
    store.add("the kitchen capacity was miscalculated", "lesson", "a")
    assert texts(store.relevant("kitchen capacity; \"quotes\" AND (odd)", "a", limit=3)) == [
        "the kitchen capacity was miscalculated"]


def test_bad_input_is_refused(store):
    for args in [("  ", "decision", "a"), ("x", "gossip", "a"), ("x", "decision", None)]:
        with pytest.raises(ValueError):
            store.add(*args)


def test_a_later_process_sees_the_decision(tmp_path):
    env = {**os.environ, "FORGEMIND_MEMORY": str(tmp_path / "m.db")}

    def call(*args):
        return subprocess.run([sys.executable, "-m", "forgemind.memory", *args], env=env,
                              capture_output=True, text=True, check=True).stdout

    call("add", "we chose SQLite", "--kind", "decision", "--project", "fm")
    assert "we chose SQLite" in call("recall", "storage", "--project", "fm")
    assert "nothing stored" in call("recall", "storage", "--project", "other")


def test_proposals_come_from_a_run_and_wait_for_approval(store, tmp_path):
    record = tmp_path / "r.json"
    record.write_text(json.dumps({
        "run_id": "r1", "project": "a", "report": {"top_risks": ["t-01", "gone"]},
        "findings": [{"id": "t-01", "title": "Capacity", "claim": "too small"}]}))
    assert len(propose(store, record, None)) == 1
    assert propose(store, record, None) == []  # no duplicates
    assert store.relevant("capacity", "a") == []
    assert store.entries("a")[0].origin == "r1"


def test_propose_record_works_in_memory_and_rejects_bad_payload(store):
    payload = {
        "run_id": "r2", "project": "b", "report": {"top_risks": ["t-01"]},
        "findings": [{"id": "t-01", "title": "Auth", "claim": "missing check"}],
    }
    assert len(propose_record(store, payload, None)) == 1
    assert propose_record(store, payload, None) == []
    with pytest.raises(ValueError):
        propose_record(store, {"not": "scrutiny"}, None)


def test_scrutiny_receives_memory_and_records_it(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FORGEMIND_MEMORY", str(tmp_path / "m.db"))
    Store(tmp_path / "m.db").add("must work offline", "decision", "flood")
    (tmp_path / "flood.md").write_text("A flood routing app.")
    monkeypatch.setattr(cli, "init_chat_model", lambda *a, **k: FakeModel())
    monkeypatch.setattr(sys, "argv", ["x", "flood.md", "--members", "2", "--hours", "5",
                                      "--mode", "panel"])
    cli.main()
    saved = json.loads(next((tmp_path / "runs").glob("*.json")).read_text(encoding="utf-8"))
    assert "must work offline" in saved["context"]
