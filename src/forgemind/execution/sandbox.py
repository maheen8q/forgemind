"""Run a project's tests on a throwaway copy, inside Docker with no network. No LLM here.

Project code is never run directly on your machine.
"""

import hashlib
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
DOCKERFILE = "FROM python:3.13-slim\nRUN pip install --no-cache-dir --only-binary=:all: pytest\n"
DEPS_DOCKERFILE = (
    "FROM python:3.13-slim\n"
    "COPY requirements.txt /tmp/requirements.txt\n"
    "RUN pip install --no-cache-dir --only-binary=:all: pytest -r /tmp/requirements.txt "
    "&& rm /tmp/requirements.txt\n"
)
TIMEOUT = 120
MAX_COPY_BYTES = 50_000_000
MAX_OUTPUT = 12_000
MAX_REQ_BYTES = 20_000
MAX_REQ_LINES = 100

SANDBOX_SKIP_DIRS = {d.lower() for d in SKIP_DIRS} | {
    ".ssh", ".aws", ".gnupg", ".kube", ".azure", ".config",
    ".docker", ".gcloud", ".secrets", "secrets",
}
SANDBOX_SECRET = re.compile(
    "|".join([
        SECRET.pattern,
        r"^id_(rsa|ed25519|dsa|ecdsa)$",
        r"\.(p8|jks|keystore|kdbx|ovpn|ppk)$",
        r"^\.(netrc|pypirc|npmrc|htpasswd|pgpass|git-credentials|dockercfg)$",
        r"^(credentials|service[-_]account|client[-_]secret|gcp[-_]key|kubeconfig)([._-].*)?\.(json|ya?ml|toml|ini|conf|xml)$",
        r"^kubeconfig$",
        r"^secrets?\.(json|ya?ml|toml|ini|conf|txt|env)$",
        r"^(authorized_keys|known_hosts)$",
    ])
)

_UNSAFE_REQ = re.compile(
    r"(^\s*-|\b(git|hg|svn|bzr)\+|https?://|file://|ssh://|@)",
    re.IGNORECASE,
)


class SandboxError(RuntimeError):
    pass


class TestRun(BaseModel):
    __test__ = False  # not a pytest class
    passed: bool
    exit_code: int
    output: str


def validate_requirements(text: str) -> str:
    """Allow plain PyPI package specs only; refuse pip options, URLs, VCS and local paths."""
    if len(text.encode("utf-8")) > MAX_REQ_BYTES:
        raise SandboxError("requirements.txt is too large (max 20 KB)")
    clean: list[str] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if _UNSAFE_REQ.search(line) or line.startswith((".", "/", "\\")):
            raise SandboxError(f"unsupported requirement entry: {line[:80]}")
        clean.append(line)
    if len(clean) > MAX_REQ_LINES:
        raise SandboxError(f"too many requirements ({len(clean)} > {MAX_REQ_LINES})")
    return "\n".join(clean)


def read_requirements(project: Path) -> str:
    """Return validated requirements lines, or '' if the project has no requirements.txt."""
    req = project / "requirements.txt"
    if not req.exists() and not req.is_symlink():
        return ""
    if req.is_symlink() or not req.is_file():
        raise SandboxError("requirements.txt must be a regular file, not a symlink")
    try:
        text = req.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise SandboxError("requirements.txt must be UTF-8") from None
    return validate_requirements(text)


def deps_hash(normalized: str) -> str:
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]


def image_for(project: Path | None = None) -> str:
    """Base image for stdlib projects, or a hash-keyed image for validated requirements.txt."""
    if project is None:
        return IMAGE
    normalized = read_requirements(project)
    return f"{IMAGE}:{deps_hash(normalized)}" if normalized else IMAGE


def copy_project(source: Path, destination: Path) -> None:
    """Copy without secrets, links or heavy folders."""
    total = 0
    for folder, dirs, names in os.walk(source, followlinks=False):
        dirs[:] = [
            d for d in dirs
            if d.lower() not in SANDBOX_SKIP_DIRS and not Path(folder, d).is_symlink()
        ]
        target = destination / Path(folder).relative_to(source)
        target.mkdir(parents=True, exist_ok=True)
        for name in names:
            path = Path(folder, name)
            if path.is_symlink() or not path.is_file() or SANDBOX_SECRET.search(name.lower()):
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


def command(folder: Path, name: str, image: str = IMAGE) -> list[str]:
    user = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "1000:1000"
    return [
        *docker(), "run", "--rm", "--name", name,
        "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--memory", "512m", "--cpus", "1", "--pids-limit", "256",
        "--read-only", "--tmpfs", "/tmp", "--user", user,
        "-v", f"{mount_path(folder)}:/work", "-w", "/work",
        "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONPATH=/work:/work/src",
        image, "python", "-m", "pytest", "-q", "-p", "no:cacheprovider",
    ]


def _docker(args: list[str], **kwargs):
    try:
        return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", **kwargs)
    except FileNotFoundError:
        raise SandboxError(f"{args[0]} was not found. See the README sandbox setup.") from None


def build_image(project: Path | None = None) -> str:
    """Build the base image, or a hash-keyed image with binary-only deps from requirements.txt.

    The caller must already have user approval before building project dependencies.
    """
    if project is None:
        done = _docker([*docker(), "build", "-t", IMAGE, "-"], input=DOCKERFILE, timeout=600)
        if done.returncode:
            raise SandboxError(f"image build failed: {done.stderr.strip()[-600:]}")
        return IMAGE
    normalized = read_requirements(project)
    if not normalized:
        return build_image(None)
    tag = f"{IMAGE}:{deps_hash(normalized)}"
    # Isolated build context: only validated requirements.txt and Dockerfile, never project files.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        ctx = Path(temp)
        (ctx / "requirements.txt").write_text(normalized + "\n", encoding="utf-8")
        (ctx / "Dockerfile").write_text(DEPS_DOCKERFILE, encoding="utf-8")
        done = _docker([*docker(), "build", "-t", tag, mount_path(ctx)], timeout=600)
    if done.returncode:
        raise SandboxError(f"image build failed: {done.stderr.strip()[-600:]}")
    return tag


def run_tests(project: Path, image: str | None = None) -> TestRun:
    target_image = image or image_for(project)
    if _docker([*docker(), "image", "inspect", target_image], timeout=60).returncode:
        if target_image == IMAGE:
            raise SandboxError("Docker is not running, or the image is missing: run build-sandbox")
        raise SandboxError(
            f"Sandbox image {target_image} is missing: run build-sandbox for this project first"
        )
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        copy_project(project, Path(temp))
        name = f"forgemind-{uuid.uuid4().hex[:8]}"
        try:
            done = _docker(command(Path(temp), name, target_image), timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            _docker([*docker(), "kill", name], timeout=30)  # killing the client is not enough
            return TestRun(passed=False, exit_code=-1, output=f"timed out after {TIMEOUT} s")
    if done.returncode >= 125:
        raise SandboxError(f"container failed to run: {done.stderr.strip()[-600:]}")
    output = (done.stdout + done.stderr)[-MAX_OUTPUT:]
    return TestRun(passed=done.returncode == 0, exit_code=done.returncode, output=output)
