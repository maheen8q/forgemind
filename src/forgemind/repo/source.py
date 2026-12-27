"""Fetch a repository and read it safely. No LLM here."""

import ast
import os
import re
import subprocess
from pathlib import Path

from pydantic import BaseModel

GITHUB = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?")
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "runs", "dist", "build",
             ".forgemind"}
SECRET = re.compile(r"^\.env(\..*)?$|\.(pem|key|pfx|p12|db|sqlite3?)$|^id_(rsa|ed25519)$")
MAX_FILE_BYTES = 200_000
MAX_FILES = 2000
MAX_READ_LINES = 150
MAX_MATCHES = 30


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


class Symbol(BaseModel):
    name: str
    path: str
    start: int
    end: int


class Repo:
    """An in-memory snapshot. Only files indexed here can be searched or read."""

    def __init__(self, root: Path):
        self.files: dict[str, list[str]] = {}
        self.skipped = 0
        for folder, dirs, names in os.walk(root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.endswith(".egg-info")
                             and not Path(folder, d).is_symlink())
            for name in sorted(names):
                path = Path(folder, name)
                text = self._text(path)
                if text is None or len(self.files) >= MAX_FILES:
                    self.skipped += 1
                    continue
                self.files[path.relative_to(root).as_posix()] = text.split("\n")
        self.symbols = [s for p in self.files if p.endswith(".py") for s in self._symbols(p)]

    @staticmethod
    def _text(path: Path) -> str | None:
        """None for anything we should not send to a model: links, secrets, binaries."""
        if path.is_symlink() or SECRET.search(path.name.lower()):
            return None
        try:
            if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
                return None
            data = path.read_bytes()
        except OSError:
            return None
        if b"\0" in data:
            return None
        return data.decode("utf-8", errors="replace").replace("\r\n", "\n").removesuffix("\n")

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

    def overview(self, limit: int = 12_000) -> str:
        by_path: dict[str, list[str]] = {}
        for s in self.symbols:
            by_path.setdefault(s.path, []).append(f"  {s.name} {s.start}-{s.end}")
        lines = []
        for path, content in self.files.items():
            lines += [f"{path} ({len(content)} lines)", *by_path.get(path, [])]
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
        if lines is None:
            return None
        start = max(1, start)
        end = min(end, len(lines), start + MAX_READ_LINES - 1)
        return (start, end) if start <= end else None

    def read(self, path: str, start: int, end: int) -> str:
        return "\n".join(f"{n:>4}| {self.files[path][n - 1][:300]}" for n in range(start, end + 1))
