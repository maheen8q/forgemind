"""Regression tests for ForgeMind repository investigation across repo shapes."""

from pathlib import Path

import pytest
from langchain_core.runnables import RunnableLambda

from forgemind import nodes
from forgemind.repo.graph import (
    MAX_STEPS,
    AnswerDraft,
    CitationDraft,
    ExaminationDraft,
    Opinion,
    Read,
    Step,
    _pack_seen,
    build_repo_graph,
    initial_state,
    is_broad_question,
)
from forgemind.repo.report import markdown
from forgemind.repo.source import MAX_FILE_BYTES, Repo


class ScriptedModel:
    def __init__(self, steps=None, answer_fn=None, examine_fn=None):
        self.steps = list(steps or [])
        self.answer_fn = answer_fn
        self.examine_fn = examine_fn
        self.calls: list[str] = []
        self.seen: list[str] = []

    def with_structured_output(self, schema):
        def reply(messages):
            self.calls.append(schema.__name__)
            self.seen.append(messages[1][1])
            if schema is Step:
                if self.steps:
                    item = self.steps.pop(0)
                    if isinstance(item, Exception):
                        raise item
                    return item
                return Step(searches=[], reads=[], done=True)
            if schema is AnswerDraft:
                if self.answer_fn is not None:
                    return self.answer_fn(messages[1][1])
                return AnswerDraft(findings=[], unsure=["none"])
            if schema is ExaminationDraft:
                if self.examine_fn is not None:
                    result = self.examine_fn(messages[1][1])
                    if isinstance(result, Exception):
                        raise result
                    return result
                return ExaminationDraft(opinions=[
                    Opinion(number=1, verdict="holds", reason="supported by shown lines")
                ])
            raise AssertionError(f"unexpected schema: {schema}")

        return RunnableLambda(reply)


def _run(model, repo, question="check this repo"):
    return build_repo_graph(model, repo).invoke(
        initial_state(question), {"recursion_limit": 15}
    )


def test_doc_only_repo_like_telekinesis_arm(tmp_path, monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    root = tmp_path / "telekinesis"
    for d in ("docs", "firmware", "sim", "src"):
        (root / d).mkdir(parents=True)
        (root / d / ".gitkeep").write_text("")
    (root / ".gitignore").write_text("__pycache__/\n.venv/\n")
    (root / "LICENSE").write_text("MIT License\n")
    (root / "README.md").write_text(
        "# Telekinesis Arm\n\n"
        "> **Status:** planning. Nothing is built yet.\n\n"
        "Planned stack: MediaPipe Hands, PyBullet, Arduino + PCA9685.\n"
    )

    repo = Repo(root)
    assert len(repo.files) == 7
    assert len(repo.symbols) == 0
    assert repo.repo_kind == "documentation_only"
    assert repo.is_doc_only
    assert repo.has_meaningful_content

    def answer_fn(prompt):
        assert "README.md" in prompt
        assert "Status:** planning. Nothing is built yet." in prompt
        return AnswerDraft(
            findings=[
                CitationDraft(
                    path="README.md",
                    line=3,
                    quote="> **Status:** planning. Nothing is built yet.",
                    explanation="Repository explicitly states it is in the planning stage with no implementation yet.",
                )
            ],
            unsure=["No source code exists to verify planned robotics components."],
            summary="Documentation-only planning repository for a hand-tracked robotic arm.",
            repo_status="planning_only",
        )

    model = ScriptedModel(steps=[Step(done=True)], answer_fn=answer_fn)
    state = _run(model, repo, "check this repo")

    assert state["investigation_status"] == "complete"
    assert state["evidence_sufficient"] is True
    assert state["repo_kind"] == "documentation_only"
    assert state["repo_status"] == "planning_only"
    assert "README.md" in state["seeded_paths"]
    assert len(state["findings"]) == 1
    assert state["findings"][0].verified is True
    assert state["findings"][0].evidence_kind == "documentation"

    report = markdown("https://github.com/example/telekinesis-arm", None, state, repo=repo)
    assert "Investigation status:** complete" in report
    assert "Evidence sufficient:** yes" in report
    assert "Implementation status:** planning_only" in report
    assert "[documentation]" in report
    assert "## Files inspected" in report
    assert "`README.md:1-5` (readme, 5 lines, 1 cited)" in report
    assert "No supported answer" not in report


def test_source_only_repo_preserves_targeted_unread_guard(tmp_path, monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    root = tmp_path / "src_only"
    root.mkdir()
    (root / "app.py").write_text("def run():\n    return 42\n")
    (root / "helper.js").write_text("export function add(a, b) { return a + b; }\n")

    repo = Repo(root)
    assert repo.repo_kind == "source_only"
    assert repo.has_source_code
    assert len(repo.symbols) == 1

    # Targeted question where model keeps searching and never reads.
    model = ScriptedModel(
        steps=[Step(searches=["run"], done=False) for _ in range(MAX_STEPS)]
    )
    state = _run(model, repo, "why does run fail?")
    assert model.calls == ["Step"] * MAX_STEPS
    assert state["findings"] == []
    assert state["evidence_sufficient"] is False
    assert state["investigation_status"] == "insufficient_evidence"
    assert "no code was read" in state["errors"][-1]


def test_source_only_broad_query_falls_back_to_priority_reads(tmp_path, monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    root = tmp_path / "src_broad"
    root.mkdir()
    (root / "main.py").write_text("def main():\n    print('hello')\n")

    repo = Repo(root)
    assert is_broad_question("check this repo")
    model = ScriptedModel(
        steps=[Step(done=True)],
        answer_fn=lambda _: AnswerDraft(
            findings=[
                CitationDraft(
                    path="main.py",
                    line=1,
                    quote="def main():",
                    explanation="Defines entry function main.",
                )
            ],
            unsure=[],
            repo_status="implemented",
        ),
    )
    state = _run(model, repo, "check this repo")
    assert state["evidence_sufficient"] is True
    assert state["findings"][0].verified is True
    assert state["findings"][0].evidence_kind == "implementation"


def test_mixed_source_and_docs_repo(tmp_path, monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    root = tmp_path / "mixed"
    root.mkdir()
    (root / "README.md").write_text("# Demo App\nImplements an adder.\n")
    (root / "pyproject.toml").write_text('[project]\nname = "demo"\n')
    (root / "main.py").write_text("def add(a, b):\n    return a + b\n")

    repo = Repo(root)
    assert repo.repo_kind == "mixed"

    model = ScriptedModel(
        steps=[Step(reads=[Read(path="main.py", start=1, end=2)], done=True)],
        answer_fn=lambda _: AnswerDraft(
            findings=[
                CitationDraft(path="README.md", line=1, quote="# Demo App", explanation="Project title."),
                CitationDraft(path="pyproject.toml", line=2, quote='name = "demo"', explanation="Package name."),
                CitationDraft(path="main.py", line=2, quote="return a + b", explanation="Adds two numbers."),
            ],
            unsure=[],
            repo_status="implemented",
        ),
    )
    state = _run(model, repo, "check this repo")
    kinds = {f.path: f.evidence_kind for f in state["findings"]}
    assert all(f.verified for f in state["findings"])
    assert kinds == {
        "README.md": "documentation",
        "pyproject.toml": "configuration",
        "main.py": "implementation",
    }


def test_empty_readme_not_seeded_as_evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    root = tmp_path / "empty_readme"
    root.mkdir()
    (root / "README.md").write_text("   \n\n")
    (root / "app.py").write_text("def start():\n    return True\n")

    repo = Repo(root)
    assert repo.file_meta["README.md"].is_empty is True
    assert repo.span("README.md", 1, 10) is None
    assert "README.md" not in [m.path for m in repo.priority_files(include_empty=False)]

    model = ScriptedModel(steps=[Step(reads=[Read(path="app.py", start=1, end=2)], done=True)])
    state = _run(model, repo, "check this repo")
    assert "README.md" not in state["seeded_paths"]


def test_unsupported_binary_and_secret_files_record_reasons(tmp_path):
    root = tmp_path / "bins"
    root.mkdir()
    (root / "README.md").write_text("# Media Repo\nContains assets.\n")
    (root / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (root / "raw.dat").write_bytes(b"hello\x00world")
    (root / ".env").write_text("API_KEY=topsecret\n")

    repo = Repo(root)
    reasons = {s.path: s.reason for s in repo.skipped_files}
    assert reasons["image.png"] == "binary_extension"
    assert reasons["raw.dat"] == "binary_content"
    assert reasons[".env"] == "secret_pattern"
    assert "README.md" in repo.files


def test_pack_seen_preserves_file_reads_under_limited_budget():
    readme_read = "README.md [readme]:\n   1| # Important Project\n   2| Status: planning"
    noisy_searches = [f"search 'q{i}':\n" + ("match line\n" * 40) for i in range(15)]
    packed = _pack_seen([readme_read, *noisy_searches], limit=1000)
    assert "Important Project" in packed
    assert len(packed) <= 1000


def test_unreadable_and_oversized_files_do_not_break_indexing(tmp_path, monkeypatch):
    root = tmp_path / "unreadable"
    root.mkdir()
    (root / "README.md").write_text("# Partial Repo\nStill readable.\n")
    (root / "huge.txt").write_text("x" * (MAX_FILE_BYTES + 10))
    bad = root / "denied.py"
    bad.write_text("print('nope')\n")

    orig_read_bytes = Path.read_bytes

    def guarded_read_bytes(self):
        if self.name == "denied.py":
            raise PermissionError("access denied")
        return orig_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", guarded_read_bytes)

    repo = Repo(root)
    reasons = {s.path: s.reason for s in repo.skipped_files}
    assert "README.md" in repo.files
    assert reasons["huge.txt"].startswith("too_large")
    assert reasons["denied.py"] == "read_error: PermissionError"

    report = markdown("r", None, initial_state("check this repo"), repo=repo)
    assert "## Files skipped" in report
    assert "denied.py" in report
    assert "PermissionError" in report


def test_empty_repo_with_only_gitkeep_short_circuits(tmp_path, monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    root = tmp_path / "empty"
    (root / "src").mkdir(parents=True)
    (root / "src" / ".gitkeep").write_text("")

    repo = Repo(root)
    assert repo.has_meaningful_content is False
    assert repo.repo_kind == "empty"

    model = ScriptedModel()
    state = _run(model, repo, "check this repo")
    assert model.calls == []
    assert state["investigation_status"] == "empty_repo"
    assert state["evidence_sufficient"] is False
    assert state["repo_status"] == "empty_or_minimal"
    assert "No supported answer" in markdown("r", None, state, repo=repo)


def test_cross_examination_failure_preserves_verified_findings(tmp_path, monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    root = tmp_path / "xexam_fail"
    root.mkdir()
    (root / "README.md").write_text("# Keep Findings\nDocumented fact.\n")

    repo = Repo(root)
    model = ScriptedModel(
        steps=[Step(done=True)],
        answer_fn=lambda _: AnswerDraft(
            findings=[
                CitationDraft(
                    path="README.md",
                    line=2,
                    quote="Documented fact.",
                    explanation="README records a documented fact.",
                )
            ],
            unsure=[],
            repo_status="planning_only",
        ),
        examine_fn=lambda _: RuntimeError("critic timeout"),
    )
    state = _run(model, repo, "check this repo")
    assert state["investigation_status"] == "partial"
    assert state["evidence_sufficient"] is True
    assert len(state["findings"]) == 1
    assert state["findings"][0].verified is True
    assert state["findings"][0].review == "unreviewed"
    assert any("cross-examination failed" in e for e in state["errors"])
