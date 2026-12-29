"""Deterministic question-aware repository investigation planner. No LLM calls here."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from .source import ENV_TEMPLATE, Repo

InvestigationStrategy = Literal["security", "performance", "architecture", "general"]

_SECURITY_Q_RE = re.compile(
    r"\b(security|vulnerab\w*|exploit\w*|xss|csrf|ssrf|sqli|sql\s*injection|injection|"
    r"traversal|symlink|sandbox\w*|secret\w*|credential\w*|token\w*|auth\w*|permission\w*|"
    r"hardening|threat|audit|cve|sanitize|redact\w*|command\s+exec\w*|rce|unsafe|approve|"
    r"allowlist|cors|origin)\b",
    re.IGNORECASE,
)
_PERF_Q_RE = re.compile(
    r"\b(performance|perf|slow|latency|throughput|bottleneck|memory|cpu|cache|caching|"
    r"concurrency|parallel|async|thread\w*|lock\w*|query|queries|n\+1|benchmark|scale|scaling|"
    r"timeout|rate\s*limit)\b",
    re.IGNORECASE,
)
_ARCH_Q_RE = re.compile(
    r"\b(architecture|design|structure|boundar\w*|module\w*|component\w*|workflow\w*|"
    r"state\s+transition\w*|graph|pipeline|api\s+contract\w*|dependency|dependencies|"
    r"data\s+flow|entrypoint\w*|entry\s+point\w*|interaction\w*)\b",
    re.IGNORECASE,
)

# Weighted (regex, weight, label) content patterns for locating relevant source files
# even when filenames are not obvious (e.g. helpers outside auth/ or security/).
_SECURITY_PATTERNS: tuple[tuple[re.Pattern[str], int, str], ...] = (
    (re.compile(r"\b(subprocess|os\.system|os\.popen|shell\s*=\s*True)\b"), 6, "command_exec"),
    (re.compile(r"\b(eval|exec|pickle\.loads?|yaml\.load\s*\(|marshal\.loads?)\b"), 6, "unsafe_eval_or_deserialize"),
    (re.compile(r"\b(docker|sandbox|container|wsl)\b", re.IGNORECASE), 5, "sandboxing"),
    (re.compile(r"\b(sqlite3|cursor\.execute|\.execute\s*\(|SELECT\s+|INSERT\s+|UPDATE\s+|DELETE\s+)\b"), 4, "database_access"),
    (re.compile(r"\b(symlink|is_symlink|followlinks|is_relative_to|\.\./|path_traversal|resolve\()\b"), 5, "filesystem_safety"),
    (re.compile(r"\b(open\(|read_bytes|write_text|write_bytes|unlink|rmtree|shutil\.)\b"), 3, "filesystem_io"),
    (re.compile(r"\b(SECRET|API_KEY|GOOGLE_API_KEY|TAVILY|OPENAI|PASSWORD|TOKEN|CREDENTIAL|os\.environ|getenv|load_dotenv)\b"), 4, "secrets_and_env"),
    (re.compile(r"\b(FastAPI|APIRouter|@app\.(get|post|put|delete|patch)|CORSMiddleware|Request|HTTPException|allow_origins)\b"), 5, "api_routes_and_validation"),
    (re.compile(r"\b(oauth|jwt|bearer|csrf|cookie|session|auth|hmac|hashlib|bcrypt|permission|approve|approval|allowlist|host\s*=\s*\"0\.0\.0\.0\"|host\s*=\s*\"127\.0\.0\.1\")\b", re.IGNORECASE), 4, "auth_or_approval"),
    (re.compile(r"\b(httpx|requests\.|urllib|fetch\(|git\",?\s*\"clone|GITHUB|curl|web_search)\b"), 3, "external_network"),
    (re.compile(r"\b(dangerouslySetInnerHTML|innerHTML|window\.open|document\.write|react-markdown|rehype|sanitiz)\b", re.IGNORECASE), 5, "frontend_security"),
    (re.compile(r"\b(xss|traversal|injection|secret_pattern|hardening|exploit|refuse|denied|blocked)\b", re.IGNORECASE), 4, "security_logic_or_test"),
)

_PERF_PATTERNS: tuple[tuple[re.Pattern[str], int, str], ...] = (
    (re.compile(r"\b(ThreadPoolExecutor|ProcessPoolExecutor|asyncio|gather|Semaphore|Lock|RLock|concurrent)\b"), 5, "concurrency"),
    (re.compile(r"\b(lru_cache|@cache|memo|TTL|cache)\b", re.IGNORECASE), 4, "caching"),
    (re.compile(r"\b(sqlite3|\.execute\(|executemany|INDEX|VACUUM|PRAGMA|WAL)\b"), 4, "db_queries"),
    (re.compile(r"\b(MAX_FILE_BYTES|MAX_FILES|read_bytes|timeout|sleep|retry|backoff|batch|stream)\b"), 3, "resource_bounds"),
    (re.compile(r"\b(benchmark|perf_counter|time\.time|profile|latency)\b", re.IGNORECASE), 4, "timing_or_bench"),
)

_ARCH_PATTERNS: tuple[tuple[re.Pattern[str], int, str], ...] = (
    (re.compile(r"\b(StateGraph|add_node|add_edge|add_conditional_edges|TypedDict)\b"), 5, "state_graph"),
    (re.compile(r"\b(@register|Workflow|FastAPI|APIRouter|create_app|def main\()\b"), 5, "entrypoint_or_router"),
    (re.compile(r"\b(BaseModel|Schema|Contract|Store|Context|Outcome)\b"), 3, "core_contracts"),
)

_PATH_BOOSTS: dict[InvestigationStrategy, tuple[tuple[str, int, str], ...]] = {
    "security": (
        ("sandbox", 7, "path:sandbox"),
        ("auth", 7, "path:auth"),
        ("security", 8, "path:security"),
        ("hardening", 10, "path:hardening"),
        ("test_repo", 8, "path:test_repo"),
        ("permission", 6, "path:permission"),
        ("approve", 6, "path:approve"),
        ("secret", 6, "path:secret"),
        ("source.py", 6, "path:repo_source"),
        ("fix.py", 6, "path:fix"),
        ("app.py", 6, "path:api_app"),
        ("server.py", 6, "path:server"),
        ("db.py", 5, "path:db"),
        ("verify.py", 4, "path:verify"),
        ("api.ts", 4, "path:frontend_api"),
        ("runview", 4, "path:frontend_markdown"),
    ),
    "performance": (
        ("scheduler", 6, "path:scheduler"),
        ("db.py", 6, "path:db"),
        ("cache", 6, "path:cache"),
        ("store.py", 4, "path:store"),
        ("graph.py", 4, "path:graph"),
        ("runner", 4, "path:runner"),
    ),
    "architecture": (
        ("workflows.py", 7, "path:workflows"),
        ("app.py", 6, "path:api_app"),
        ("graph.py", 5, "path:graph"),
        ("models.py", 5, "path:models"),
        ("context.py", 5, "path:context"),
        ("db.py", 5, "path:db"),
        ("main.py", 5, "path:main"),
        ("__main__.py", 4, "path:cli"),
        ("cli.py", 5, "path:cli"),
    ),
    "general": (),
}

_STOP_WORDS = {
    "the", "this", "that", "with", "from", "about", "what", "does", "have", "into",
    "your", "repo", "repository", "project", "codebase", "check", "inspect", "review",
    "analyze", "analyse", "find", "show", "issues", "issue", "please", "here", "make",
    "sure", "code", "files", "file", "over", "under", "when", "where", "which", "would",
}

_DB_TECH_CLAIMS: tuple[tuple[str, re.Pattern[str], re.Pattern[str]], ...] = (
    (
        "PostgreSQL",
        re.compile(r"\b(postgres(?:ql)?|psycopg2?|asyncpg)\b", re.IGNORECASE),
        re.compile(r"\b(psycopg2?|asyncpg|postgresql://|postgres://|sqlalchemy.*postgres|pg_connect)\b", re.IGNORECASE),
    ),
    (
        "Redis",
        re.compile(r"\bredis\b", re.IGNORECASE),
        re.compile(r"\b(import\s+redis|from\s+redis|redis://|Redis\(|aioredis)\b"),
    ),
    (
        "MongoDB",
        re.compile(r"\bmongo(?:db)?\b", re.IGNORECASE),
        re.compile(r"\b(pymongo|motor|mongodb://|MongoClient)\b", re.IGNORECASE),
    ),
    (
        "MySQL",
        re.compile(r"\bmysql\b", re.IGNORECASE),
        re.compile(r"\b(pymysql|mysqlclient|mysql\.connector|mysql://)\b", re.IGNORECASE),
    ),
)
_SQLITE_RE = re.compile(r"\b(sqlite3|sqlite://|\.db\b|sqlite)\b", re.IGNORECASE)
_FUTURE_OR_NEGATED_DOC_RE = re.compile(
    r"\b(no\s+database\s+server|not\s+used|instead\s+of|without|no\s+redis|no\s+postgres|"
    r"dropped|removed|replaced|don't\s+use|do\s+not\s+use|never\s+use|migrated\s+away)\b",
    re.IGNORECASE,
)


class SelectedFile(BaseModel):
    path: str
    kind: str
    score: int
    reasons: list[str] = Field(default_factory=list)


class DocConflict(BaseModel):
    doc_path: str
    doc_line: int
    claim: str
    technology: str
    contradiction: str
    evidence_paths: list[str] = Field(default_factory=list)


class InvestigationPlan(BaseModel):
    strategy: InvestigationStrategy
    selected_files: list[SelectedFile] = Field(default_factory=list)
    seed_paths: list[str] = Field(default_factory=list)
    uninspected_candidates: list[str] = Field(default_factory=list)
    matched_symbols: list[str] = Field(default_factory=list)
    doc_conflicts: list[DocConflict] = Field(default_factory=list)


def _primary_question(question: str) -> str:
    """Ignore appended memory/context sections when classifying user intent."""
    text = question.strip()
    if "\n\n" in text:
        head = text.split("\n\n", 1)[0].strip()
        if head:
            return head
    return text


def classify_strategy(question: str) -> InvestigationStrategy:
    """Deterministically classify the user's investigation intent."""
    q = _primary_question(question)
    sec_hits = len(_SECURITY_Q_RE.findall(q))
    perf_hits = len(_PERF_Q_RE.findall(q))
    arch_hits = len(_ARCH_Q_RE.findall(q))
    if sec_hits and sec_hits >= perf_hits and sec_hits >= arch_hits:
        return "security"
    if perf_hits and perf_hits >= arch_hits:
        return "performance"
    if arch_hits:
        return "architecture"
    return "general"


def _query_terms(question: str) -> list[str]:
    q = _primary_question(question).lower()
    raw = re.findall(r"[a-z][a-z0-9_]{2,}", q)
    seen: set[str] = set()
    out: list[str] = []
    for tok in raw:
        if tok not in _STOP_WORDS and tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out[:12]


def _python_imports(repo: Repo) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Return (imports_by_file, imported_by_file) across indexed Python modules."""
    module_to_path: dict[str, str] = {}
    stem_to_paths: dict[str, list[str]] = {}
    for path in repo.files:
        if not path.endswith(".py"):
            continue
        norm = path.removeprefix("src/").removesuffix(".py").replace("/", ".")
        if norm.endswith(".__init__"):
            norm = norm[: -len(".__init__")]
        module_to_path[norm] = path
        stem = Path(path).stem
        if stem != "__init__":
            stem_to_paths.setdefault(stem, []).append(path)

    imports: dict[str, set[str]] = {}
    callers: dict[str, set[str]] = {}

    for path in repo.files:
        if not path.endswith(".py"):
            continue
        try:
            tree = ast.parse("\n".join(repo.files[path]))
        except (SyntaxError, ValueError, RecursionError):
            continue
        pkg_parts = path.removeprefix("src/").split("/")[:-1]
        targets: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                base_parts = list(pkg_parts)
                if node.level > 0:
                    trim = node.level - 1
                    base_parts = base_parts[: len(base_parts) - trim] if trim else base_parts
                mod_parts = node.module.split(".") if node.module else []
                candidates = [".".join(base_parts + mod_parts)] if (base_parts + mod_parts) else []
                if node.module:
                    candidates.append(node.module)
                for cand in candidates:
                    if cand in module_to_path and module_to_path[cand] != path:
                        targets.add(module_to_path[cand])
                for alias in node.names:
                    full = ".".join(base_parts + mod_parts + [alias.name])
                    if full in module_to_path and module_to_path[full] != path:
                        targets.add(module_to_path[full])
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in module_to_path and module_to_path[alias.name] != path:
                        targets.add(module_to_path[alias.name])
        if targets:
            imports[path] = targets
            for tgt in targets:
                callers.setdefault(tgt, set()).add(path)

    return imports, callers


def _scannable_text(lines: list[str]) -> str:
    """Exclude regex-literal pattern lines so scanners/validators do not self-match."""
    kept = []
    for line in lines:
        s = line.strip()
        if "re.compile(" in s or s.startswith('(re.compile('):
            continue
        if s.startswith(("r\"", "r'")) and ("\\b(" in s or "|\\" in s):
            continue
        kept.append(line)
    return "\n".join(kept)


def detect_doc_conflicts(repo: Repo) -> list[DocConflict]:
    """Detect obvious technology contradictions between docs and actual code/manifests."""
    non_doc_paths = [
        p for p, m in repo.file_meta.items()
        if m.kind in {"source", "manifest", "config"} and not m.is_empty
    ]
    if not non_doc_paths:
        return []

    non_doc_text = "\n".join(_scannable_text(repo.files[p]) for p in non_doc_paths)
    sqlite_files = [
        p for p in non_doc_paths
        if _SQLITE_RE.search(_scannable_text(repo.files[p]))
    ]
    has_sqlite = bool(sqlite_files)

    conflicts: list[DocConflict] = []
    seen_keys: set[tuple[str, str]] = set()
    for path, meta in sorted(repo.file_meta.items()):
        if meta.kind not in {"doc", "readme"} or meta.is_empty:
            continue
        for line_no, raw_line in enumerate(repo.files[path], 1):
            line = raw_line.strip()
            if not line or _FUTURE_OR_NEGATED_DOC_RE.search(line):
                continue
            for tech, doc_re, code_re in _DB_TECH_CLAIMS:
                if not doc_re.search(line):
                    continue
                if code_re.search(non_doc_text):
                    continue
                # Skip speculative README comparison tables / "vs" mentions unless clearly asserting usage.
                if " vs " in line.lower() or line.startswith("|"):
                    continue
                key = (path, tech)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                if has_sqlite:
                    contradiction = (
                        f"Doc mentions {tech}, but indexed source/manifests show no {tech} driver "
                        f"and instead use SQLite ({', '.join(sqlite_files[:3])})."
                    )
                else:
                    contradiction = (
                        f"Doc mentions {tech}, but no {tech} dependency or import was found "
                        "in indexed source/manifests."
                    )
                conflicts.append(DocConflict(
                    doc_path=path,
                    doc_line=line_no,
                    claim=line[:180],
                    technology=tech,
                    contradiction=contradiction,
                    evidence_paths=sqlite_files[:3],
                ))
    return conflicts


def _score_file(
    repo: Repo,
    path: str,
    strategy: InvestigationStrategy,
    terms: list[str],
) -> tuple[int, list[str]]:
    meta = repo.file_meta[path]
    if meta.is_empty or meta.kind == "other":
        return 0, []
    lower_path = path.lower()
    full_text = "\n".join(repo.files[path])
    text = _scannable_text(repo.files[path])
    score = 0
    reasons: list[str] = []

    if strategy == "security":
        patterns = _SECURITY_PATTERNS
    elif strategy == "performance":
        patterns = _PERF_PATTERNS
    elif strategy == "architecture":
        patterns = _ARCH_PATTERNS
    else:
        patterns = ()

    for rx, weight, label in patterns:
        hits = len(rx.findall(text))
        if hits:
            score += weight + min(hits - 1, 3)
            reasons.append(label)

    for token, weight, label in _PATH_BOOSTS.get(strategy, ()):
        if token in lower_path:
            score += weight
            reasons.append(label)

    for term in terms:
        if term in lower_path:
            score += 4
            reasons.append(f"query:{term}")
        elif term in full_text.casefold():
            score += 2
            reasons.append(f"match:{term}")

    if strategy == "security" and ENV_TEMPLATE.match(Path(path).name.lower()):
        score += 8
        reasons.append("env_template")

    # Small bonus for Python files with meaningful symbols when doing targeted code investigations.
    if strategy != "general" and meta.kind == "source" and any(s.path == path for s in repo.symbols):
        score += 1

    # Deduplicate reasons while preserving order.
    dedup_reasons = list(dict.fromkeys(reasons))
    return score, dedup_reasons


def build_investigation_plan(
    repo: Repo,
    question: str,
    *,
    max_source: int = 8,
    max_tests: int = 2,
    max_docs: int = 2,
    max_config: int = 2,
    max_candidates: int = 24,
) -> InvestigationPlan:
    """Build a deterministic, question-aware file selection plan."""
    strategy = classify_strategy(question)
    terms = _query_terms(question)
    doc_conflicts = detect_doc_conflicts(repo)

    if strategy == "general":
        # Preserve general repo behavior: README -> manifests -> docs -> config -> source -> tests.
        prioritized = repo.priority_files(include_empty=False, limit=max_candidates)
        selected = [
            SelectedFile(path=m.path, kind=m.kind, score=max(1, 30 - i), reasons=["general_priority"])
            for i, m in enumerate(prioritized)
        ]
        seed_kinds = {"readme", "doc", "manifest", "config"}
        seed_paths = [
            m.path for m in repo.priority_files(kinds=seed_kinds, include_empty=False, limit=6)
        ]
        if not seed_paths and prioritized:
            seed_paths = [m.path for m in prioritized[:4]]
        uninspected = [s.path for s in selected if s.path not in seed_paths]
        return InvestigationPlan(
            strategy="general",
            selected_files=selected,
            seed_paths=seed_paths,
            uninspected_candidates=uninspected,
            matched_symbols=[],
            doc_conflicts=doc_conflicts,
        )

    scored: dict[str, tuple[int, list[str]]] = {}
    for path in repo.files:
        sc, rs = _score_file(repo, path, strategy, terms)
        if sc > 0:
            scored[path] = (sc, rs)

    # 1-hop import/caller boost for top source modules so investigations follow dependencies.
    imports, callers = _python_imports(repo)
    top_source = sorted(
        (p for p in scored if repo.file_meta[p].kind == "source"),
        key=lambda p: (-scored[p][0], p),
    )[:6]
    for src in top_source:
        for dep in imports.get(src, ()):
            if dep in repo.file_meta and repo.file_meta[dep].kind == "source" and not repo.file_meta[dep].is_empty:
                prev_sc, prev_rs = scored.get(dep, (0, []))
                scored[dep] = (prev_sc + 4, list(dict.fromkeys([*prev_rs, f"imported_by:{Path(src).name}"])))
        for caller in callers.get(src, ()):
            if caller in repo.file_meta and repo.file_meta[caller].kind == "source" and not repo.file_meta[caller].is_empty:
                prev_sc, prev_rs = scored.get(caller, (0, []))
                scored[caller] = (prev_sc + 3, list(dict.fromkeys([*prev_rs, f"calls:{Path(src).name}"])))
            elif caller in repo.file_meta and repo.file_meta[caller].kind == "test" and not repo.file_meta[caller].is_empty:
                prev_sc, prev_rs = scored.get(caller, (0, []))
                scored[caller] = (prev_sc + 5, list(dict.fromkeys([*prev_rs, f"tests:{Path(src).name}"])))

    # Order candidates deterministically within each bucket.
    def ranked(kind_set: set[str]) -> list[SelectedFile]:
        items = [
            SelectedFile(path=p, kind=repo.file_meta[p].kind, score=sc, reasons=rs)
            for p, (sc, rs) in scored.items()
            if repo.file_meta[p].kind in kind_set
        ]
        items.sort(key=lambda x: (-x.score, x.path))
        return items

    src_ranked = ranked({"source"})
    test_ranked = ranked({"test"})
    cfg_ranked = ranked({"manifest", "config"})
    doc_ranked = ranked({"readme", "doc"})

    # Ensure every non-empty source file is eligible as a fallback if signal patterns matched none.
    if not src_ranked:
        src_ranked = [
            SelectedFile(path=m.path, kind=m.kind, score=1, reasons=["source_fallback"])
            for m in repo.priority_files(kinds={"source"}, include_empty=False, limit=max_source)
        ]

    # Budgeted seed selection: SOURCE FIRST, then relevant tests, then compact config/README.
    # Stale scratch docs (like test.md) are intentionally kept out of security seed slots
    # unless they explicitly match high-signal security terms.
    seed_src = [x.path for x in src_ranked[:max_source]]
    seed_tests = [x.path for x in test_ranked[:max_tests]]
    seed_cfg: list[str] = []
    for cand in cfg_ranked:
        if len(seed_cfg) >= max_config:
            break
        if (
            ENV_TEMPLATE.match(Path(cand.path).name.lower())
            or cand.path == "pyproject.toml"
            or cand.path == "package.json"
        ):
            seed_cfg.append(cand.path)
    if len(seed_cfg) < max_config:
        for m in repo.priority_files(kinds={"manifest", "config"}, include_empty=False, limit=4):
            if m.path not in seed_cfg and (
                m.kind == "manifest" or ENV_TEMPLATE.match(Path(m.path).name.lower())
            ):
                seed_cfg.append(m.path)
                if len(seed_cfg) >= max_config:
                    break

    seed_docs: list[str] = []
    for m in repo.priority_files(kinds={"readme"}, include_empty=False, limit=1):
        if len(seed_docs) < max_docs:
            seed_docs.append(m.path)

    # Doc-only repositories fall back cleanly to docs when no source code exists.
    if not seed_src and not seed_tests:
        seed_docs = [
            m.path for m in repo.priority_files(kinds={"readme", "doc"}, include_empty=False, limit=4)
        ]

    seed_paths = list(dict.fromkeys([*seed_src, *seed_tests, *seed_cfg, *seed_docs]))

    all_selected = sorted(
        [*src_ranked, *test_ranked, *cfg_ranked, *doc_ranked],
        key=lambda x: (-x.score, x.path),
    )[:max_candidates]
    # Keep seed files represented in selected_files even if a manifest/README wasn't regex-scored.
    sel_paths = {s.path for s in all_selected}
    for sp in seed_paths:
        if sp not in sel_paths:
            all_selected.append(SelectedFile(
                path=sp, kind=repo.file_meta[sp].kind, score=1, reasons=["context_seed"]
            ))

    # Candidate files worth noting as uninspected if they stay unread.
    uninspected = [
        x.path for x in [*src_ranked, *test_ranked, *cfg_ranked]
        if x.path not in seed_paths
    ][:20]

    # Collect high-signal symbols from top source files.
    top_set = set(seed_src[:6])
    sym_terms = {
        "auth", "secret", "token", "sandbox", "fetch", "clone", "run", "fix",
        "check", "validate", "parse", "read", "write", "execute", "approve", "create_app",
        "handler", "route", "api", "query", "sql", "redacted", "redact", "filter",
    }
    matched_symbols: list[str] = []
    for s in repo.symbols:
        if s.path in top_set and any(t in s.name.lower() for t in sym_terms):
            matched_symbols.append(f"{s.path}:{s.start} {s.name}")
    matched_symbols = matched_symbols[:24]

    return InvestigationPlan(
        strategy=strategy,
        selected_files=all_selected,
        seed_paths=seed_paths,
        uninspected_candidates=uninspected,
        matched_symbols=matched_symbols,
        doc_conflicts=doc_conflicts,
    )


def build_coverage(
    repo: Repo,
    plan: InvestigationPlan,
    ranges: list[tuple[str, int, int]],
    *,
    budget_chars_limit: int,
    budget_chars_used: int,
) -> dict:
    """Summarize exact investigation coverage for state and Markdown reports."""
    read_paths = list(dict.fromkeys(p for p, _, _ in ranges if p in repo.file_meta))
    src_indexed = sum(1 for m in repo.file_meta.values() if m.kind == "source")
    test_indexed = sum(1 for m in repo.file_meta.values() if m.kind == "test")
    src_read = [p for p in read_paths if repo.file_meta[p].kind == "source"]
    test_read = [p for p in read_paths if repo.file_meta[p].kind == "test"]
    doc_read = [p for p in read_paths if repo.file_meta[p].kind in {"readme", "doc"}]
    cfg_read = [p for p in read_paths if repo.file_meta[p].kind in {"manifest", "config"}]

    symbols_examined: list[str] = []
    for s in repo.symbols:
        if any(p == s.path and not (b < s.start or a > s.end) for p, a, b in ranges):
            symbols_examined.append(f"{s.path}:{s.name}")

    read_set = set(read_paths)
    uninspected_relevant = [
        p for p in plan.uninspected_candidates if p not in read_set
    ]
    return {
        "strategy": plan.strategy,
        "files_indexed": len(repo.files),
        "source_files_indexed": src_indexed,
        "test_files_indexed": test_indexed,
        "symbols_indexed": len(repo.symbols),
        "skipped_count": len(repo.skipped_files),
        "files_selected": len(plan.selected_files),
        "files_read": len(read_paths),
        "source_files_inspected": len(src_read),
        "test_files_inspected": len(test_read),
        "doc_files_inspected": len(doc_read),
        "config_files_inspected": len(cfg_read),
        "symbols_examined": len(symbols_examined),
        "budget_chars_limit": budget_chars_limit,
        "budget_chars_used": budget_chars_used,
        "uninspected_relevant_files": uninspected_relevant,
    }
