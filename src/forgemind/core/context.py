"""What a workflow is given. Tests pass a fake model factory."""

import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from langchain.chat_models import init_chat_model
from langchain_core.callbacks import UsageMetadataCallbackHandler

from .. import memory
from .models import FallbackModel, Pool, backup_names

DEFAULT_MODEL = "google_genai:gemini-3.8-flash"
log = logging.getLogger("forgemind")


def _default_http():
    return httpx.Client(timeout=30, headers={"User-Agent": "ForgeMind/0.3"})


def _default_factory(name: str):
    return init_chat_model(name, max_retries=1)


@dataclass
class Context:
    env: Mapping[str, str] = field(default_factory=lambda: os.environ)
    model_factory: Callable = _default_factory
    http: Callable = _default_http
    emit: Callable[[str], None] = lambda stage: None
    workdir: Path = Path(".forgemind")
    run_id: str = ""  # set by the run service, so history, report and record agree
    db_path: Path | None = None  # injected by RunService so workflows share one database
    usage: UsageMetadataCallbackHandler = field(default_factory=UsageMetadataCallbackHandler)

    @property
    def model_name(self) -> str:
        return self.env.get("FORGEMIND_MODEL") or DEFAULT_MODEL

    _pool: Pool | None = None

    def model(self, name: str | None = None):
        """The named model, with your backups behind it."""
        if self._pool is None:
            self._pool = Pool(self.model_factory, lambda message: self.emit(message))
        backups = backup_names(self.env.get("FORGEMIND_BACKUP_MODEL"))
        return FallbackModel([name or self.model_name, *backups], self._pool)

    def answered_by(self) -> str:
        """What actually produced the output, which may not be the configured model."""
        used = self._pool.used if self._pool else []
        return ", ".join(used) or self.model_name

    def model_calls(self) -> list[dict]:
        """Which model answered each step, in the order the answers arrived."""
        calls = self._pool.calls if self._pool else []
        return [{"step": step, "model": name} for step, name in calls]

    def tokens(self) -> int:
        return sum(u.get("total_tokens", 0) for u in self.usage.usage_metadata.values())

    def resolved_db_path(self) -> Path:
        """Database path for this run: injected db_path, ctx.env override, or default."""
        if self.db_path is not None:
            return Path(self.db_path)
        override = self.env.get("FORGEMIND_MEMORY")
        return Path(override) if override else memory.default_path()

    def recall(self, query: str, project: str | None) -> str:
        """Approved memory for this project, as a text block ("" if none)."""
        entries = memory.Store(self.resolved_db_path()).relevant(query, project)
        if entries:
            log.info("memory: %s", ", ".join(f"M{e.id}" for e in entries))
        return memory.context_block(entries)

    def drive(self, graph, state: dict, **config) -> dict:
        """Run a graph, report each finished step, return the final state."""
        config.setdefault("max_concurrency", int(self.env.get("FORGEMIND_CONCURRENCY", "3")))
        config["callbacks"] = [self.usage]
        final = state
        for mode, chunk in graph.stream(state, config, stream_mode=["updates", "values"]):
            if mode == "values":
                final = chunk
            else:
                for node in chunk:
                    self.emit(node)
        return final
