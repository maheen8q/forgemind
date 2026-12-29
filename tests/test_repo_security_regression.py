"""Regression tests for question-aware security investigations, coverage, conflicts, and .env redaction."""

from pathlib import Path

from langchain_core.runnables import RunnableLambda

from forgemind import nodes
from forgemind.repo.graph import (
    AnswerDraft,
    CitationDraft,
    ExaminationDraft,
    Opinion,
    Read,
    Step,
    build_repo_graph,
    initial_state,
)
from forgemind.repo.report import markdown
from forgemind.repo.source import Repo, redact_env_template
from forgemind.repo.strategy import build_investigation_plan, classify_strategy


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
                return self.steps.pop(0) if self.steps else Step(done=True)
            if schema is AnswerDraft:
                if self.answer_fn is not None:
                    return self.answer_fn(messages[1][1])
                return AnswerDraft(findings=[], unsure=[])
            if schema is ExaminationDraft:
                if self.examine_fn is not None:
                    return self.examine_fn(messages[1][1])
                return ExaminationDraft(opinions=[
                    Opinion(number=1, verdict="holds", reason="supported by shown lines")
                ])
            raise AssertionError(f"unexpected schema: {schema}")

        return RunnableLambda(reply)


def _run(model, repo, question):
    return build_repo_graph(model, repo).invoke(
        initial_state(question), {"recursion_limit": 15}
    )


def test_1_broad_security_audit_mixed_python_repo_reads_source_first(tmp_path, monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    root = tmp_path / "proj"
    (root / "app").mkdir(parents=True)
    (root / "tests").mkdir(parents=True)
    (root / "README.md").write_text("# Demo\nHas security hardening.\n")
    (root / "pyproject.toml").write_text('[project]\nname = "demo"\n')
    (root / "test.md").write_text("Random scratch notes about future plans.\n")
    (root / "app" / "api.py").write_text(
        "import subprocess\n"
        "def run_cmd(cmd):\n"
        "    return subprocess.run(cmd, shell=True)\n"
    )
    (root / "tests" / "test_security.py").write_text(
        "from app import api\n"
        "def test_blocks_shell():\n"
        "    assert callable(api.run_cmd)\n"
    )

    repo = Repo(root)
    assert classify_strategy("inspect security issues in this project") == "security"

    def answer_fn(prompt):
        assert "app/api.py" in prompt
        assert "shell=True" in prompt
        return AnswerDraft(
            findings=[
                CitationDraft(
                    path="app/api.py",
                    line=3,
                    end_line=3,
                    quote="return subprocess.run(cmd, shell=True)",
                    title="Shell execution with shell=True",
                    finding_kind="potential_vulnerability",
                    severity="high",
                    confidence="high",
                    explanation="Invokes subprocess.run with shell=True on caller-supplied command.",
                    impact="Command injection if untrusted input reaches run_cmd.",
                    remediation="Pass an argument list with shell=False and allowlist commands.",
                )
            ],
            unsure=["Callers outside app/api.py were not fully verified."],
            summary="Found one potential command-injection risk in app/api.py.",
            repo_status="implemented",
        )

    state = _run(ScriptedModel(answer_fn=answer_fn), repo, "inspect security issues in this project")
    assert state["strategy"] == "security"
    assert state["evidence_sufficient"] is True
    assert state["investigation_status"] == "complete"
    assert "app/api.py" in state["seeded_paths"]
    assert "tests/test_security.py" in state["seeded_paths"]
    assert "test.md" not in state["seeded_paths"]
    assert state["coverage"]["source_files_inspected"] >= 1
    assert state["coverage"]["test_files_inspected"] >= 1

    rep = markdown("https://github.com/example/proj", None, state, repo=repo)
    assert "## Investigation coverage" in rep
    assert "[potential_vulnerability]" in rep
    assert "[severity: high]" in rep
    assert "**Impact:**" in rep
    assert "**Remediation:**" in rep


def test_2_security_docs_alone_cannot_verify_protection(tmp_path, monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    root = tmp_path / "doc_claim"
    root.mkdir(parents=True)
    (root / "README.md").write_text("# App\nAll inputs are strictly sanitized and sandboxed.\n")
    (root / "worker.py").write_text("def handle(data):\n    return data\n")

    repo = Repo(root)

    def answer_fn(_):
        return AnswerDraft(
            findings=[
                CitationDraft(
                    path="README.md",
                    line=2,
                    quote="All inputs are strictly sanitized and sandboxed.",
                    title="Claimed sanitization",
                    finding_kind="verified_protection",
                    explanation="README says inputs are sanitized.",
                )
            ],
            unsure=[],
            summary="All protections verified.",
        )

    state = _run(ScriptedModel(answer_fn=answer_fn), repo, "inspect security issues in this project")
    assert state["findings"][0].verified is True
    assert state["findings"][0].evidence_kind == "documentation"
    # Downgraded deterministically: docs cannot verify protections when source code exists.
    assert state["findings"][0].finding_kind == "doc_only_claim"
    assert state["evidence_sufficient"] is False
    assert state["investigation_status"] == "insufficient_evidence"
    assert "No source-code citations were verified" in state["summary"]


def test_3_security_sensitive_file_outside_obvious_dirs(tmp_path):
    root = tmp_path / "hidden_sec"
    (root / "utils" / "misc").mkdir(parents=True)
    (root / "utils" / "misc" / "helper.py").write_text(
        "import pickle, subprocess\n"
        "def load_and_run(raw, cmd):\n"
        "    obj = pickle.loads(raw)\n"
        "    return subprocess.run(cmd, shell=True), obj\n"
    )
    (root / "pages").mkdir(parents=True)
    (root / "pages" / "home.py").write_text("def greet():\n    return 'hi'\n")

    repo = Repo(root)
    plan = build_investigation_plan(repo, "audit security vulnerabilities")
    assert plan.strategy == "security"
    assert plan.seed_paths[0] == "utils/misc/helper.py"


def test_4_security_investigation_follows_imports_and_callers(tmp_path):
    root = tmp_path / "graph_deps"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "guard.py").write_text("def check_path(p):\n    return '..' not in p\n")
    (root / "pkg" / "entry.py").write_text(
        "import subprocess\n"
        "from pkg.guard import check_path\n"
        "def run_tool(p, cmd):\n"
        "    if check_path(p):\n"
        "        return subprocess.run(cmd)\n"
    )
    (root / "pkg" / "unrelated.py").write_text("def format_name(x):\n    return x.title()\n")

    repo = Repo(root)
    plan = build_investigation_plan(repo, "inspect security issues")
    assert "pkg/entry.py" in plan.seed_paths
    assert "pkg/guard.py" in plan.seed_paths


def test_5_security_tests_included_alongside_implementation(tmp_path, monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    root = tmp_path / "test_pair"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir(parents=True)
    (root / "src" / "files.py").write_text(
        "from pathlib import Path\n"
        "def read_user_file(root, rel):\n"
        "    return (Path(root) / rel).read_text()\n"
    )
    (root / "tests" / "test_files_security.py").write_text(
        "from src.files import read_user_file\n"
        "def test_traversal_blocked():\n"
        "    assert read_user_file('.', '../secret')\n"
    )

    repo = Repo(root)
    state = _run(
        ScriptedModel(answer_fn=lambda _: AnswerDraft(findings=[], unsure=["Possible contradiction"])),
        repo,
        "inspect security issues in file handling",
    )
    assert "src/files.py" in state["seeded_paths"]
    assert "tests/test_files_security.py" in state["seeded_paths"]
    assert state["coverage"]["test_files_inspected"] == 1


def test_6_insufficient_evidence_explains_inspected_and_uninspected(tmp_path, monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    root = tmp_path / "insuff"
    root.mkdir(parents=True)
    for i in range(12):
        (root / f"mod_{i}.py").write_text(
            f"import sqlite3\ndef q_{i}(conn):\n    return conn.execute('SELECT {i}')\n"
        )

    repo = Repo(root)
    state = _run(
        ScriptedModel(answer_fn=lambda _: AnswerDraft(findings=[], unsure=["Need full audit"])),
        repo,
        "inspect security issues in this project",
    )
    assert state["evidence_sufficient"] is False
    assert state["investigation_status"] == "insufficient_evidence"
    assert len(state["uninspected_areas"]) > 0
    rep = markdown("r", None, state, repo=repo)
    assert "## Uninspected areas" in rep
    assert "## Investigation coverage" in rep


def test_7_large_repo_uses_bounded_selection(tmp_path):
    root = tmp_path / "large"
    root.mkdir(parents=True)
    for i in range(90):
        (root / f"feature_{i:02d}.py").write_text(f"def fn_{i}():\n    return {i}\n")
    (root / "sandbox.py").write_text(
        "import subprocess\ndef run_box(cmd):\n    return subprocess.run(cmd)\n"
    )
    repo = Repo(root)
    plan = build_investigation_plan(repo, "inspect security issues in this project", max_source=8)
    src_seeded = [p for p in plan.seed_paths if repo.file_meta[p].kind == "source"]
    assert "sandbox.py" in src_seeded
    assert len(src_seeded) <= 8
    assert len(plan.uninspected_candidates) > 0


def test_8_conflicting_documentation_vs_sqlite_implementation(tmp_path, monkeypatch):
    monkeypatch.setattr(nodes, "RETRY_WAITS", (0, 0))
    root = tmp_path / "stale_docs"
    root.mkdir(parents=True)
    (root / "README.md").write_text("# App\nLocal-only app using SQLite.\n")
    (root / "test.md").write_text("App will store its data in a PostgreSQL server with Redis caching.\n")
    (root / "db.py").write_text("import sqlite3\ndef connect(p):\n    return sqlite3.connect(p)\n")

    repo = Repo(root)
    state = _run(
        ScriptedModel(answer_fn=lambda _: AnswerDraft(findings=[
            CitationDraft(
                path="db.py",
                line=3,
                quote="return sqlite3.connect(p)",
                finding_kind="general",
                explanation="Uses SQLite via sqlite3.",
            )
        ], unsure=[])),
        repo,
        "inspect security issues in this project",
    )
    techs = {c["technology"] for c in state["doc_conflicts"]}
    assert techs == {"PostgreSQL", "Redis"}
    rep = markdown("r", None, state, repo=repo)
    assert "## Conflicting or stale documentation" in rep
    assert "test.md:1" in rep


def test_9_env_example_indexed_with_redaction(tmp_path):
    root = tmp_path / "env_tpl"
    root.mkdir(parents=True)
    (root / ".env.example").write_text(
        "# Copy to .env\n"
        "GOOGLE_API_KEY=\n"
        "OPENAI_API_KEY=sk-1234567890abcdefghij\n"
        "FORGEMIND_MODEL=google_genai:gemini-3.8-flash\n"
        "DB_URL=postgres://admin:supersecret@db.local/app\n"
        "FORGEMIND_CONCURRENCY=3\n"
    )
    repo = Repo(root)
    assert ".env.example" in repo.files
    joined = "\n".join(repo.files[".env.example"])
    assert "sk-1234567890abcdefghij" not in joined
    assert "supersecret" not in joined
    assert "OPENAI_API_KEY=<REDACTED>" in joined
    assert "DB_URL=<REDACTED>" in joined
    assert "FORGEMIND_MODEL=google_genai:gemini-3.8-flash" in joined
    assert "FORGEMIND_CONCURRENCY=3" in joined
    assert repo.redacted_files[".env.example"] == 2

    clean, count = redact_env_template("API_KEY=your_api_key_here\nDEBUG=true\n")
    assert count == 0 and "your_api_key_here" in clean


def test_10_real_secret_files_remain_excluded(tmp_path):
    root = tmp_path / "real_secrets"
    root.mkdir(parents=True)
    (root / ".env").write_text("GOOGLE_API_KEY=REAL_SECRET_123\n")
    (root / ".env.local").write_text("TOKEN=REAL_LOCAL_456\n")
    (root / "server.key").write_text("PRIVATE KEY\n")
    (root / "cert.pem").write_text("CERT\n")
    (root / "app.db").write_text("sqlite data\n")
    (root / ".env.example").write_text("GOOGLE_API_KEY=\n")

    repo = Repo(root)
    reasons = {s.path: s.reason for s in repo.skipped_files}
    assert ".env.example" in repo.files
    for name in (".env", ".env.local", "server.key", "cert.pem", "app.db"):
        assert name not in repo.files
        assert reasons[name] == "secret_pattern"
    assert repo.search("REAL_SECRET_123") == "no matches"


def test_forgemind_self_security_plan_selects_real_source_files():
    repo_root = Path(__file__).resolve().parent.parent
    if not (repo_root / "src" / "forgemind" / "execution" / "sandbox.py").is_file():
        return
    repo = Repo(repo_root)
    plan = build_investigation_plan(repo, "inspect security issues in this project")
    assert plan.strategy == "security"
    src_seeds = [p for p in plan.seed_paths if repo.file_meta[p].kind == "source"]
    assert len(src_seeds) >= 5
    # High-signal ForgeMind security modules must be prioritized over README/test.md.
    expected_any = {
        "src/forgemind/execution/sandbox.py",
        "src/forgemind/repo/source.py",
        "src/forgemind/api/app.py",
        "src/forgemind/execution/fix.py",
    }
    assert len(expected_any & set(src_seeds)) >= 3
    assert "test.md" not in plan.seed_paths
    if (repo_root / ".env.example").is_file():
        assert ".env.example" in repo.files
    if (repo_root / "test.md").is_file():
        conflict_paths = {c.doc_path for c in plan.doc_conflicts}
        assert "test.md" in conflict_paths
