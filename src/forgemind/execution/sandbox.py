"""Run a project's tests on a throwaway copy, inside Docker with no network. No LLM here.

Project code is never run directly on your machine.
"""

import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from pydantic import BaseModel

from ..repo.source import SECRET, SKIP_DIRS

IMAGE = "forgemind-sandbox"
DOCKERFILE = "FROM python:3.13-slim\nRUN pip install --no-cache-dir pytest\n"
TIMEOUT = 120
MAX_COPY_BYTES = 50_000_000
MAX_OUTPUT = 12_000


class SandboxError(RuntimeError):
    pass


class TestRun(BaseModel):
    __test__ = False  # not a pytest class
    passed: bool
    exit_code: int
    output: str


def copy_project(source: Path, destination: Path) -> None:
    """Copy without secrets, links or heavy folders."""
    total = 0
    for folder, dirs, names in os.walk(source, followlinks=False):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not Path(folder, d).is_symlink()]
        target = destination / Path(folder).relative_to(source)
        target.mkdir(parents=True, exist_ok=True)
        for name in names:
            path = Path(folder, name)
            if path.is_symlink() or not path.is_file() or SECRET.search(name.lower()):
                continue
            total += path.stat().st_size
            if total > MAX_COPY_BYTES:
                raise SandboxError("project is larger than 50 MB")
            shutil.copyfile(path, target / name)


def wsl_distro() -> str:
    """Set FORGEMIND_DOCKER_WSL=Ubuntu to use Docker inside WSL instead of Docker Desktop."""
    return os.getenv("FORGEMIND_DOCKER_WSL", "").strip()


def docker() -> list[str]:
    distro = wsl_distro()
    # --exec skips the Linux shell, so arguments cannot be reinterpreted by it.
    return ["wsl", "-d", distro, "--exec", "docker"] if distro else ["docker"]


def mount_path(folder: Path) -> str:
    """Inside WSL, C:\\Users\\x is /mnt/c/Users/x."""
    text = str(folder)
    drive = re.match(r"([A-Za-z]):[\\/](.*)", text)
    if not wsl_distro() or not drive:
        return text
    rest = drive[2].replace("\\", "/")
    return f"/mnt/{drive[1].lower()}/{rest}"


def command(folder: Path, name: str) -> list[str]:
    user = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "1000:1000"
    return [
        *docker(), "run", "--rm", "--name", name,
        "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--memory", "512m", "--cpus", "1", "--pids-limit", "256",
        "--read-only", "--tmpfs", "/tmp", "--user", user,
        "-v", f"{mount_path(folder)}:/work", "-w", "/work",
        "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONPATH=/work:/work/src",
        IMAGE, "python", "-m", "pytest", "-q", "-p", "no:cacheprovider",
    ]


def _docker(args: list[str], **kwargs):
    try:
        return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", **kwargs)
    except FileNotFoundError:
        raise SandboxError(f"{args[0]} was not found. See the README sandbox setup.") from None


def build_image() -> None:
    done = _docker([*docker(), "build", "-t", IMAGE, "-"], input=DOCKERFILE, timeout=600)
    if done.returncode:
        raise SandboxError(f"image build failed: {done.stderr.strip()[-600:]}")


def run_tests(project: Path) -> TestRun:
    if _docker([*docker(), "image", "inspect", IMAGE], timeout=60).returncode:
        raise SandboxError("Docker is not running, or the image is missing: run build-sandbox")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        copy_project(project, Path(temp))
        name = f"forgemind-{uuid.uuid4().hex[:8]}"
        try:
            done = _docker(command(Path(temp), name), timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            _docker([*docker(), "kill", name], timeout=30)  # killing the client is not enough
            return TestRun(passed=False, exit_code=-1, output=f"timed out after {TIMEOUT} s")
    if done.returncode >= 125:
        raise SandboxError(f"container failed to run: {done.stderr.strip()[-600:]}")
    output = (done.stdout + done.stderr)[-MAX_OUTPUT:]
    return TestRun(passed=done.returncode == 0, exit_code=done.returncode, output=output)
