"""A throwaway repository on disk and a fake model. No network."""

import subprocess

import pytest
from langchain_core.runnables import RunnableLambda

from forgemind import nodes
from forgemind.repo.__main__ import markdown
from forgemind.repo.graph import (
    MAX_STEPS, AnswerDraft, CitationDraft, ExaminationDraft, Opinion, Read, Step,
    build_repo_graph, initial_state,
)
from forgemind.repo.source import Repo, RepoError, fetch

CODE = """class Worker:
    def run(self):
        while True:
            self.step()
"""


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    root = tmp_path / "r"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "worker.py").write_text(CODE, newline="\r\n")
    (root / ".env").write_text("GOOGLE_API_KEY=secret")
    (root / "forgemind.db").write_text("private")
    (root / "blob.bin").write_bytes(b"\0\1")
    (root / "huge.txt").write_text("x" * 300_000)
    (root / "broken.py").write_text("def (:")
    (tmp_path / "outside.txt").write_text("outside the repository")
    try:
        (root / "link.txt").symlink_to(tmp_path / "outside.txt")
    except OSError:
        pass  # Windows needs a privilege to make links
    return Repo(root)


def test_index_skips_secrets_binaries_links_and_huge_files(repo):
    assert sorted(repo.files) == ["broken.py", "pkg/worker.py"]
    assert [(s.name, s.start, s.end) for s in repo.symbols] == [
        ("Worker", 1, 4), ("Worker.run", 2, 4)]


def test_tools_stay_inside_the_snapshot(repo):
    assert repo.span("../outside.txt", 1, 5) is None
    assert repo.span(".env", 1, 1) is None
    assert repo.span("pkg/worker.py", -5, 999) == (1, 4)
    assert repo.search("WHILE TRUE") == "pkg/worker.py:3: while True:"
    assert repo.search("secret") == "no matches"


def test_a_url_is_never_read_as_a_folder(tmp_path, monkeypatch):
    # Behave like Windows, where such a URL can name an existing folder.
    monkeypatch.setattr("pathlib.Path.is_dir", lambda self: True)
    with pytest.raises(RepoError):
        fetch("https://github.com/../..", None, tmp_path)


@pytest.mark.parametrize("target", ["https://evil.test/a/b"])
def test_other_hosts_are_refused_even_if_they_look_like_folders(target, tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.is_dir", lambda self: True)
    with pytest.raises(RepoError):
        fetch(target, None, tmp_path)


@pytest.mark.parametrize("target", [
    "https://evil.test/a/b", "https://github.com/../..", "--upload-pack=x",
    "git@github.com:a/b", "https://github.com/a/b;rm",
])
def test_only_github_urls_are_cloned(target, tmp_path):
    with pytest.raises(RepoError):
        fetch(target, None, tmp_path)


def test_a_local_folder_is_never_checked_out(tmp_path):
    with pytest.raises(RepoError):
        fetch(str(tmp_path), "main", tmp_path)


class FakeModel:
    def __init__(self, steps):
        self.steps, self.calls, self.seen = list(steps), [], []

    def with_structured_output(self, schema):
        def reply(messages):
            self.calls.append(schema.__name__)
            self.seen.append(messages[1][1])
            if schema is Step:
                return self.steps.pop(0) if self.steps else Step(searches=["x y"], done=False)
            if schema is ExaminationDraft:  # also tries to judge a citation code rejected
                return ExaminationDraft(opinions=[
                    Opinion(number=n, verdict="wrong", reason="it breaks out") for n in (1, 2)])
            cite = dict(path="pkg/worker.py", explanation="e")
            return AnswerDraft(findings=[
                CitationDraft(line=3, quote="while True:", **cite),
                CitationDraft(line=3, quote="for ever:", **cite),  # wrong code
                CitationDraft(line=1, quote="class Worker:", **cite),  # never read
            ], unsure=["why"])

        return RunnableLambda(reply)


def run(model, repo):
    return build_repo_graph(model, repo).invoke(initial_state("why loop?"),
                                                {"recursion_limit": 15})


def test_loop_reads_then_answers_and_code_checks_citations(repo):
    model = FakeModel([
        Step(searches=["while"], done=False),
        Step(reads=[Read(path="pkg/worker.py", start=2, end=4)], done=True),
    ])
    state = run(model, repo)
    assert model.calls == ["Step", "Step", "AnswerDraft", "ExaminationDraft"]
    assert "pkg/worker.py:3: while True:" in model.seen[1]  # the search result came back
    assert [f.verified for f in state["findings"]] == [True, False, False]
    assert state["findings"][0].symbol == "Worker.run"
    assert [f.review for f in state["findings"]] == ["wrong", "unreviewed", "unreviewed"]
    text = markdown("r", None, state)
    assert "**pkg/worker.py:3** in `Worker.run`" in text and "## Rejected" in text
    assert "Cross-examination: wrong.** it breaks out" in text


def test_exploration_always_ends_and_never_answers_unread(repo):
    model = FakeModel([])  # keeps searching, never reads, never finishes
    state = run(model, repo)
    assert model.calls == ["Step"] * MAX_STEPS
    assert state["findings"] == [] and "no code was read" in state["errors"][-1]
    assert "No supported answer" in markdown("r", None, state)


def test_a_cached_clone_picks_up_new_commits(tmp_path, monkeypatch):
    """Real git; the GitHub URL is redirected to a local repository."""
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       cwd=upstream, check=True, capture_output=True)

    upstream = tmp_path / "upstream"
    upstream.mkdir()
    git("init", "-q")
    (upstream / "a.py").write_text("x = 1\n")
    git("add", ".")
    git("commit", "-qm", "one")
    url = "https://github.com/someone/project"
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{upstream.as_uri()}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", url)
    cache = tmp_path / "cache"
    first = fetch(url, None, cache)
    assert Repo(first).files["a.py"] == ["x = 1"]
    (upstream / "a.py").write_text("x = 2\n")
    git("commit", "-qam", "two")
    assert Repo(fetch(url, None, cache)).files["a.py"] == ["x = 2"]
    upstream.rename(tmp_path / "gone")
    with pytest.raises(RepoError):  # unreachable: fail, never serve the old copy
        fetch(url, None, cache)
