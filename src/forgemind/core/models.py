"""Model access with a backup: when one model's daily quota is gone, use the next."""

import logging
import threading
from collections.abc import Callable

from langchain_core.runnables import RunnableConfig, RunnableLambda

log = logging.getLogger("forgemind")

# Tried in this order after your main model, unless FORGEMIND_BACKUP_MODEL says otherwise.
DEFAULT_BACKUPS = ("google_genai:gemini-3.5-flash-lite", "google_genai:gemini-3.8-flash")


def is_daily_limit(exc: Exception) -> bool:
    """Gemini names the quota in the message. A per-minute limit is retried, not switched."""
    return "PerDay" in str(exc)


def backup_names(setting: str | None) -> list[str]:
    """Empty means the defaults; "none" turns backups off; otherwise a comma list."""
    setting = (setting or "").strip()
    if setting.lower() == "none":
        return []
    names = [n.strip() for n in setting.split(",") if n.strip()]
    return names or list(DEFAULT_BACKUPS)


class Pool:
    """Shared by every model in one run, so a used-up model is not asked again."""

    def __init__(self, factory: Callable, on_switch: Callable[[str], None]):
        self.factory, self.on_switch = factory, on_switch
        self.used: list[str] = []  # models that actually answered, in order
        self.spent: set[str] = set()
        self._cache: dict = {}
        self._lock = threading.Lock()  # reviewers run in parallel

    def get(self, name: str):
        with self._lock:
            if name not in self._cache:
                self._cache[name] = self.factory(name)
            return self._cache[name]


class FallbackModel:
    """Offers the one method the graphs use: with_structured_output."""

    def __init__(self, names: list[str], pool: Pool):
        self.names, self.pool = list(dict.fromkeys(names)), pool

    def with_structured_output(self, schema):
        def call(messages, config: RunnableConfig):
            pool = self.pool
            for name in self.names:
                if name in pool.spent:
                    continue
                try:
                    chain = pool.get(name).with_structured_output(schema)
                    result = chain.invoke(messages, config)  # config carries token counting
                except Exception as exc:
                    if not is_daily_limit(exc):
                        raise
                    with pool._lock:
                        first = name not in pool.spent
                        pool.spent.add(name)
                    if first:
                        message = f"daily limit reached: {name}"
                        log.warning(message)
                        pool.on_switch(message)
                    continue
                with pool._lock:
                    if name not in pool.used:
                        pool.used.append(name)
                return result
            raise RuntimeError(f"PerDay quota used up on: {', '.join(self.names)}")

        return RunnableLambda(call)
