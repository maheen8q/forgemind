"""Fetch a repository and read it safely. No LLM here."""

import ast
import os
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

GITHUB = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?")
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "runs", "dist", "build",
             ".forgemind"}
# Keep SECRET strict: sandbox.py reuses SECRET.pattern to exclude all .env* files from Docker copies.
SECRET = re.compile(r"^\.env(\..*)?$|\.(pem|key|pfx|p12|db|sqlite3?)$|^id_(rsa|ed25519)$")
# Safe environment templates eligible ONLY for read-only inspection with value redaction.
ENV_TEMPLATE = re.compile(r"^\.env\.(example|sample|template|dist)$")
_ENV_LINE_RE = re.compile(r"^(\s*(?:export\s+)?[A-Za-z_][A-Za-z0-9_]*\s*=\s*)(.*)$")
_SENSITIVE_KEY_RE = re.compile(
    r"(KEY|SECRET|TOKEN|PASS|PWD|CREDENTIAL|AUTH|PRIVATE|WEBHOOK|DSN|URI|URL)",
    re.IGNORECASE,
)
_SAFE_PLACEHOLDER_RE = re.compile(
    r"^$|^(true|false|yes|no|\d+(?:\.\d+)?|localhost|127\.0\.0\.1|0\.0\.0\.0|"
    r"none|null|example|changeme|change_me|your[_-].*|<.*>|\$\{.*\}|"
    r"google_genai:[A-Za-z0-9_.:-]+|openai:[A-Za-z0-9_.:-]+|anthropic:[A-Za-z0-9_.:-]+)$",
    re.IGNORECASE,
)
BINARY_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp", ".tiff",
    ".mp3", ".wav", ".ogg", ".flac", ".mp4", ".mov", ".avi", ".mkv", ".webm",
    ".pdf", ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar",
    ".whl", ".egg", ".so", ".dll", ".dylib", ".exe", ".bin", ".o", ".a", ".pyc", ".pyo",
    ".class", ".jar", ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".stl", ".obj", ".fbx", ".glb", ".gltf", ".step", ".stp", ".blend", ".pkl", ".pt", ".onnx",
}
DOC_EXTS = {".md", ".markdown", ".rst", ".adoc", ".txt"}
DOC_NAMES = {"license", "licence", "copying", "notice", "authors", "changelog",
             "contributing", "roadmap", "architecture", "todo", "security"}
MANIFEST_NAMES = {
    "pyproject.toml", "setup.py", "setup.cfg", "pipfile", "poetry.lock", "uv.lock",
    "package.json", "cargo.toml", "go.mod", "go.sum", "pom.xml", "build.gradle",
    "build.gradle.kts", "gemfile", "composer.json", "environment.yml", "environment.yaml",
    "makefile", "cmakelists.txt", "dockerfile", "platformio.ini", "meson.build",
}
CONFIG_EXTS = {".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".envrc"}
CONFIG_NAMES = {".gitignore", ".gitattributes", ".editorconfig", ".dockerignore",
                ".flake8", ".pylintrc", ".pre-commit-config.yaml", "pytest.ini"}
SOURCE_EXTS = {
    ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx",
    ".c", ".h", ".cc", ".cpp", ".cxx", ".hh", ".hpp", ".ino",
    ".rs", ".go", ".java", ".kt", ".kts", ".cs", ".rb", ".php", ".swift", ".scala",
    ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd",
    ".sql", ".html", ".htm", ".css", ".scss", ".sass", ".less", ".vue", ".svelte",
    ".lua", ".r", ".m", ".jl", ".dart", ".zig", ".urdf", ".xacro", ".sdf",
}
ASSET_EXTS = {".svg", ".csv", ".tsv", ".xml"}
MAX_FILE_BYTES = 200_000
MAX_FILES = 2000
MAX_READ_LINES = 150
MAX_MATCHES = 30

FileKind = Literal["readme", "doc", "manifest", "config", "source", "test", "asset", "other"]


class RepoError(RuntimeError):
    pass


def _git(*args: str, cwd: Path | None = None) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1"}
    safe = ["-c", "core.symlinks=false", "-c", f"core.hooksPath={os.devnull}"]
    try:
        done = subprocess.run(["git", *safe, *args], cwd=cwd, env=env, capture_output=True,
                              text=True, errors="replace", timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RepoError(f"git {args[0]}: {type(exc).__name__}") from None
    if done.returncode:
        raise RepoError(f"git {args[0]}: {done.stderr.strip()[-300:]}")
    return done.stdout.strip()


def parse_github(target: str) -> tuple[str, str] | None:
    """(owner, name) for a well-formed GitHub URL, otherwise None."""
    match = GITHUB.fullmatch(target.strip())
    if not match or {".", ".."} & set(match.groups()):
        return None
    return match.group(1), match.group(2)


def fetch(target: str, ref: str | None, cache: Path) -> Path:
    """A local folder is used as it is. A GitHub URL is cloned into the cache."""
    # A URL is never a folder. Windows would resolve "https://github.com/../.." to ".".
    if "://" not in target and Path(target).is_dir():
        if ref:
            raise RepoError("--ref works with GitHub URLs only; it would change your folder")
        return Path(target).resolve()
    repo = parse_github(target)
    if not repo:
        raise RepoError("give a local folder or https://github.com/<owner>/<name>")
    if ref and not re.fullmatch(r"[0-9a-fA-F]{40}|[A-Za-z][\w./-]*", ref):
        raise RepoError("--ref must be a full 40-character commit id, a tag or a branch")
    owner, name = repo
    folder = cache / f"{owner}__{name}__{ref or 'head'}".replace("/", "_")
    if not (folder / ".git").is_dir():
        cache.mkdir(parents=True, exist_ok=True)
        _git("clone", "--depth=1", "--no-checkout", "--",
             f"https://github.com/{owner}/{name}", str(folder))
    # Always ask GitHub again: a cached copy of a branch goes stale as soon as someone pushes.
    # If that fails the run fails, rather than quietly reading old code.
    _git("fetch", "--depth=1", "origin", ref or "HEAD", cwd=folder)
    _git("checkout", "--detach", "--force", "FETCH_HEAD", cwd=folder)
    return folder


def head_commit(folder: Path) -> str:
    return _git("rev-parse", "HEAD", cwd=folder)


def redact_env_template(text: str) -> tuple[str, int]:
    """Redact potentially secret values in .env.example-style files while keeping placeholders."""
    redacted_count = 0
    out_lines: list[str] = []
    for raw_line in text.split("\n"):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            out_lines.append(raw_line)
            continue
        match = _ENV_LINE_RE.match(raw_line)
        if not match:
            out_lines.append(raw_line)
            continue
        prefix, raw_val = match.group(1), match.group(2).strip()
        # Strip inline comment only for unquoted values.
        val = raw_val
        comment = ""
        if val and val[0] not in ("'", '"') and " #" in val:
            val, comment = val.split(" #", 1)
            val = val.strip()
            comment = " #" + comment
        unquoted = val.strip("'\"")
        key_name = prefix.split("=", 1)[0].strip()
        looks_sensitive_val = bool(
            unquoted
            and not _SAFE_PLACEHOLDER_RE.match(unquoted)
            and (
                _SENSITIVE_KEY_RE.search(key_name)
                or re.search(r"://[^/\s]+:[^@\s]+@", unquoted)  # credentials in URL
                or re.match(r"^(sk-|AIza|ghp_|gho_|xoxb-|AKIA)[A-Za-z0-9_-]{8,}", unquoted)
            )
        )
        if looks_sensitive_val:
            redacted_count += 1
            out_lines.append(f"{prefix}<REDACTED>{comment}")
        else:
            out_lines.append(raw_line)
    return "\n".join(out_lines), redacted_count


class Symbol(BaseModel):
    name: str
    path: str
    start: int
    end: int


class FileInfo(BaseModel):
    path: str
    kind: FileKind
    lines: int
    size_bytes: int
    is_empty: bool
    extension: str = ""
    redacted: int = 0


class SkippedFile(BaseModel):
    path: str
    reason: str


def classify_file(rel_path: str) -> FileKind:
    """Classify a repository-relative POSIX path without requiring AST parsing."""
    p = Path(rel_path)
    name = p.name.lower()
    stem = p.stem.lower()
    ext = p.suffix.lower()
    parts = [part.lower() for part in p.parts[:-1]]

    if name in {".gitkeep", ".keep"}:
        return "other"
    if ENV_TEMPLATE.match(name):
        return "config"
    if stem == "readme" and (ext in DOC_EXTS or ext == ""):
        return "readme"
    if (name in MANIFEST_NAMES
            or name.startswith(("requirements", "dockerfile", "docker-compose"))
            and ext in {"", ".txt", ".in", ".yml", ".yaml"}):
        return "manifest"
    is_test_dir = any(part in {"tests", "test", "__tests__", "spec"} for part in parts)
    is_test_name = (name.startswith("test_") or stem.endswith("_test")
                    or ".test." in name or ".spec." in name)
    if ext in SOURCE_EXTS:
        return "test" if (is_test_dir or is_test_name) else "source"
    if ext in DOC_EXTS or stem in DOC_NAMES or name in DOC_NAMES:
        return "doc"
    if name in CONFIG_NAMES or ext in CONFIG_EXTS or name.startswith((".eslintrc", ".prettierrc")):
        return "config"
    if ext in ASSET_EXTS:
        return "asset"
    return "other"


def _file_priority(info: FileInfo) -> tuple[int, int, int, int, str]:
    """Deterministic reading priority: README -> manifests -> docs -> config -> source -> tests."""
    p = Path(info.path)
    depth = len(p.parts) - 1
    stem = p.stem.lower()
    empty_penalty = 1 if info.is_empty else 0

    if info.kind == "readme":
        tier = 0 if depth == 0 else 1
    elif info.kind == "manifest":
        tier = 2 if depth == 0 else 3
    elif info.kind == "doc":
        high_signal = any(k in stem for k in ("arch", "design", "spec", "roadmap", "plan", "overview", "security"))
        low_signal = stem in {"license", "licence", "copying", "changelog"}
        tier = 4 if high_signal else (6 if low_signal else 5)
    elif info.kind == "config":
        tier = 8 if p.name.startswith(".") and not ENV_TEMPLATE.match(p.name.lower()) else 7
    elif info.kind == "source":
        entry = stem in {"main", "__main__", "app", "index", "server", "cli", "run", "init"}
        tier = 9 if entry else 10
    elif info.kind == "test":
        tier = 11
    elif info.kind == "asset":
        tier = 12
    else:
        tier = 13

    return (empty_penalty, tier, depth, 0 if info.lines > 0 else 1, info.path)


class Repo:
    """An in-memory snapshot. Only files indexed here can be searched or read."""

    def __init__(self, root: Path):
        self.files: dict[str, list[str]] = {}
        self.file_meta: dict[str, FileInfo] = {}
        self.skipped_files: list[SkippedFile] = []
        self.redacted_files: dict[str, int] = {}
        self.directories: list[str] = []
        root_resolved = Path(root)

        for folder, dirs, names in os.walk(root_resolved, followlinks=False):
            rel_folder = Path(folder).relative_to(root_resolved)
            kept_dirs = []
            for d in sorted(dirs):
                if d in SKIP_DIRS or d.endswith(".egg-info"):
                    continue
                d_path = Path(folder, d)
                if d_path.is_symlink():
                    rel = d_path.relative_to(root_resolved).as_posix()
                    self.skipped_files.append(SkippedFile(path=rel, reason="symlink"))
                    continue
                kept_dirs.append(d)
                sub_rel = (rel_folder / d).as_posix()
                if sub_rel and sub_rel != ".":
                    self.directories.append(sub_rel)
            dirs[:] = kept_dirs

            for name in sorted(names):
                path = Path(folder, name)
                rel = path.relative_to(root_resolved).as_posix()
                if len(self.files) >= MAX_FILES:
                    self.skipped_files.append(SkippedFile(path=rel, reason="max_files_limit"))
                    continue
                text, reason = self._read_safe(path)
                if text is None:
                    self.skipped_files.append(SkippedFile(path=rel, reason=reason or "unreadable"))
                    continue
                redacted = 0
                if ENV_TEMPLATE.match(name.lower()):
                    text, redacted = redact_env_template(text)
                    if redacted:
                        self.redacted_files[rel] = redacted
                lines = text.split("\n")
                try:
                    size_bytes = path.stat().st_size
                except OSError:
                    size_bytes = len(text.encode("utf-8", errors="replace"))
                is_empty = not any(line.strip() for line in lines)
                self.files[rel] = lines
                self.file_meta[rel] = FileInfo(
                    path=rel,
                    kind=classify_file(rel),
                    lines=0 if is_empty and len(lines) == 1 and lines[0] == "" else len(lines),
                    size_bytes=size_bytes,
                    is_empty=is_empty,
                    extension=path.suffix.lower(),
                    redacted=redacted,
                )

        self.skipped = len(self.skipped_files)
        self.directories.sort()
        # Python AST symbols aid navigation but are never required to read repository content.
        self.symbols = [s for p in self.files if p.endswith(".py") for s in self._symbols(p)]

    @staticmethod
    def _read_safe(path: Path) -> tuple[str | None, str | None]:
        """Return (text, None) for safe readable text, else (None, skip_reason)."""
        if path.is_symlink():
            return None, "symlink"
        lower_name = path.name.lower()
        # Allow safe env templates (.env.example, .env.sample, .env.template, .env.dist);
        # __init__ redacts secret-like values before storing them. Actual .env files stay excluded.
        if SECRET.search(lower_name) and not ENV_TEMPLATE.match(lower_name):
            return None, "secret_pattern"
        if path.suffix.lower() in BINARY_EXTS:
            return None, "binary_extension"
        try:
            if not path.is_file():
                return None, "not_regular_file"
            size = path.stat().st_size
            if size > MAX_FILE_BYTES:
                return None, f"too_large ({size} bytes > {MAX_FILE_BYTES})"
            data = path.read_bytes()
        except OSError as exc:
            return None, f"read_error: {type(exc).__name__}"
        if b"\0" in data:
            return None, "binary_content"
        text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").removesuffix("\n")
        return text, None

    @classmethod
    def _text(cls, path: Path) -> str | None:
        """None for anything we should not send to a model: links, secrets, binaries."""
        text = cls._read_safe(path)[0]
        if text is not None and ENV_TEMPLATE.match(path.name.lower()):
            text, _ = redact_env_template(text)
        return text

    def _symbols(self, path: str) -> list[Symbol]:
        try:
            tree = ast.parse("\n".join(self.files[path]))  # parses only; runs nothing
        except (SyntaxError, ValueError, RecursionError):
            return []
        found: list[Symbol] = []

        def visit(node, prefix):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    name = f"{prefix}{child.name}"
                    found.append(Symbol(name=name, path=path, start=child.lineno,
                                        end=child.end_lineno or child.lineno))
                    visit(child, f"{name}.")
                else:
                    visit(child, prefix)

        visit(tree, "")
        return found

    @property
    def has_source_code(self) -> bool:
        return any(m.kind in {"source", "test"} and not m.is_empty for m in self.file_meta.values())

    @property
    def has_meaningful_content(self) -> bool:
        return any(m.kind != "other" and not m.is_empty for m in self.file_meta.values())

    @property
    def is_doc_only(self) -> bool:
        has_docs = any(m.kind in {"readme", "doc"} and not m.is_empty for m in self.file_meta.values())
        return not self.has_source_code and has_docs

    @property
    def repo_kind(self) -> str:
        if not self.has_meaningful_content:
            return "empty"
        has_src = self.has_source_code
        has_docs = any(m.kind in {"readme", "doc"} and not m.is_empty for m in self.file_meta.values())
        if has_src and has_docs:
            return "mixed"
        if has_src:
            return "source_only"
        if has_docs:
            return "documentation_only"
        return "config_only"

    def priority_files(self, kinds: set[str] | None = None,
                       include_empty: bool = False,
                       limit: int | None = None) -> list[FileInfo]:
        items = [
            m for m in self.file_meta.values()
            if (kinds is None or m.kind in kinds)
            and (include_empty or not m.is_empty)
        ]
        items.sort(key=_file_priority)
        return items[:limit] if limit is not None else items

    def summary_metadata(self) -> dict:
        by_kind = dict(sorted(Counter(m.kind for m in self.file_meta.values()).items()))
        non_empty_by_kind = dict(sorted(
            Counter(m.kind for m in self.file_meta.values() if not m.is_empty).items()
        ))
        return {
            "total_files": len(self.files),
            "total_symbols": len(self.symbols),
            "skipped_count": len(self.skipped_files),
            "redacted_files": dict(self.redacted_files),
            "directories": list(self.directories),
            "by_kind": by_kind,
            "non_empty_by_kind": non_empty_by_kind,
            "repo_kind": self.repo_kind,
            "has_source_code": self.has_source_code,
            "has_meaningful_content": self.has_meaningful_content,
        }

    def overview(self, limit: int = 12_000, focus_paths: list[str] | None = None) -> str:
        by_path: dict[str, list[str]] = {}
        for s in self.symbols:
            by_path.setdefault(s.path, []).append(f"  {s.name} {s.start}-{s.end}")
        meta = self.summary_metadata()
        kinds_str = ", ".join(f"{k}={v}" for k, v in meta["by_kind"].items()) or "none"
        lines = [
            f"Repository kind: {meta['repo_kind']}",
            f"Indexed files: {meta['total_files']} ({kinds_str})",
            f"Python symbols: {meta['total_symbols']} (symbols aid navigation only; docs/config/non-Python files are readable directly)",
            f"Skipped files: {meta['skipped_count']}",
        ]
        if self.redacted_files:
            red_note = ", ".join(f"{p} ({n} redacted)" for p, n in sorted(self.redacted_files.items()))
            lines.append(f"Redacted env templates: {red_note}")
        if self.directories:
            lines.append(f"Directories: {', '.join(self.directories[:40])}")

        ordered = self.priority_files(include_empty=True)
        if focus_paths:
            focus_rank = {p: i for i, p in enumerate(focus_paths)}
            ordered = sorted(
                ordered,
                key=lambda info: (0, focus_rank[info.path]) if info.path in focus_rank else (1, 0),
            )
            lines.append(f"Priority files for this question: {', '.join(focus_paths[:16])}")

        lines.append("")
        lines.append("Files:")
        for info in ordered:
            red_tag = f", {info.redacted} redacted" if info.redacted else ""
            tag = f"{info.kind}, {info.lines} lines{red_tag}" + (", empty" if info.is_empty else "")
            lines.append(f"{info.path} [{tag}]")
            if not focus_paths or info.path in focus_paths:
                lines.extend(by_path.get(info.path, [])[:16])
        if self.skipped_files:
            lines.append("")
            lines.append("Skipped:")
            for s in self.skipped_files[:20]:
                lines.append(f"{s.path} ({s.reason})")
            if len(self.skipped_files) > 20:
                lines.append(f"... {len(self.skipped_files) - 20} more skipped")
        text = "\n".join(lines)
        return text if len(text) <= limit else text[:limit] + "\n... (list cut; use search)"

    def search(self, term: str) -> str:
        """Plain case-insensitive text, not a regex: a model cannot hang it."""
        needle = term.strip().casefold()
        if len(needle) < 2:
            return "search term too short"
        hits = [f"{p}:{n}: {line.strip()[:160]}"
                for p, lines in self.files.items()
                for n, line in enumerate(lines, 1) if needle in line.casefold()]
        more = f"\n... {len(hits) - MAX_MATCHES} more" if len(hits) > MAX_MATCHES else ""
        return "\n".join(hits[:MAX_MATCHES]) + more or "no matches"

    def span(self, path: str, start: int, end: int) -> tuple[int, int] | None:
        """The line range that would actually be read, or None."""
        lines = self.files.get(path)
        meta = self.file_meta.get(path)
        if lines is None or (meta is not None and meta.is_empty):
            return None
        start = max(1, start)
        end = min(end, len(lines), start + MAX_READ_LINES - 1)
        return (start, end) if start <= end else None

    def read(self, path: str, start: int, end: int) -> str:
        return "\n".join(f"{n:>4}| {self.files[path][n - 1][:300]}" for n in range(start, end + 1))
