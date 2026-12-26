"""Search providers. Each turns a query into Hits, or raises SearchError. No LLM here."""

import threading
import time
import xml.etree.ElementTree as ET

import httpx

from .schemas import Hit

MAX_TEXT_CHARS = 6000  # per source; keeps the model call within free-tier budgets
PER_QUERY = 4


class SearchError(RuntimeError):
    pass


def _request(client: httpx.Client, method: str, url: str, **kwargs) -> httpx.Response:
    """One retry on rate limit or server error. Messages never include keys or query strings."""
    host = httpx.URL(url).host
    for attempt in (1, 2):
        try:
            response = client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise SearchError(f"{host}: {type(exc).__name__}") from None
        if response.status_code == 200:
            return response
        if attempt == 1 and (response.status_code == 429 or response.status_code >= 500):
            after = response.headers.get("retry-after", "")
            time.sleep(min(int(after), 15) if after.isdigit() else 5)
            continue
        raise SearchError(f"{host}: HTTP {response.status_code}")


def _hit(provider, url, title, text, published=None) -> Hit | None:
    url, text = (url or "").strip(), (text or "").strip()
    if not url.startswith(("https://", "http://")) or not text:
        return None
    return Hit(
        url=url,
        title=" ".join((title or url).split())[:200],
        text=text[:MAX_TEXT_CHARS],
        provider=provider,
        published=published,
    )


class Tavily:
    name, kind = "tavily", "web"

    def __init__(self, client: httpx.Client, api_key: str):
        self.client, self.api_key = client, api_key

    def search(self, query: str) -> list[Hit]:
        data = _request(
            self.client,
            "POST",
            "https://api.tavily.com/search",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={"query": query, "max_results": PER_QUERY, "include_raw_content": "text"},
        ).json()
        hits = (
            _hit(self.name, r.get("url"), r.get("title"),
                 r.get("raw_content") or r.get("content"), r.get("published_date"))
            for r in data.get("results", [])
        )
        return [h for h in hits if h]


class Arxiv:
    name, kind = "arxiv", "paper"
    INTERVAL = 3.0  # arXiv terms: one request every three seconds, one at a time
    _lock = threading.Lock()
    _last = 0.0

    def __init__(self, client: httpx.Client):
        self.client = client

    def search(self, query: str) -> list[Hit]:
        words = [w for w in query.replace('"', " ").replace(":", " ").split() if len(w) > 2][:5]
        if not words:
            return []
        with Arxiv._lock:
            time.sleep(max(0.0, Arxiv._last + self.INTERVAL - time.monotonic()))
            try:
                response = _request(
                    self.client,
                    "GET",
                    "https://export.arxiv.org/api/query",
                    params={
                        "search_query": " AND ".join(f"all:{w}" for w in words),
                        "max_results": PER_QUERY,
                        "sortBy": "relevance",
                    },
                )
            finally:
                Arxiv._last = time.monotonic()
        ns = {"a": "http://www.w3.org/2005/Atom"}
        try:
            root = ET.fromstring(response.text)
        except ET.ParseError:
            raise SearchError("export.arxiv.org: unreadable response") from None
        hits = (
            _hit(
                self.name,
                e.findtext("a:id", "", ns).replace("http://", "https://"),
                e.findtext("a:title", "", ns),
                " ".join(e.findtext("a:summary", "", ns).split()),
                e.findtext("a:published", None, ns),
            )
            for e in root.findall("a:entry", ns)
        )
        return [h for h in hits if h]


class OpenAlex:
    """Works without a key on a small daily allowance; a free key raises it."""

    name, kind = "openalex", "paper"

    def __init__(self, client: httpx.Client, api_key: str | None = None):
        self.client, self.api_key = client, api_key

    def search(self, query: str) -> list[Hit]:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        data = _request(
            self.client,
            "GET",
            "https://api.openalex.org/works",
            params={"search": query, "per_page": PER_QUERY},
            headers=headers,
        ).json()
        hits = (
            _hit(
                self.name,
                w.get("doi") or w.get("id"),
                w.get("display_name"),
                _abstract(w.get("abstract_inverted_index")),
                w.get("publication_date"),
            )
            for w in data.get("results", [])
        )
        return [h for h in hits if h]


def _abstract(index: dict | None) -> str:
    """OpenAlex stores abstracts as word -> positions."""
    words = sorted((pos, word) for word, places in (index or {}).items() for pos in places)
    return " ".join(word for _, word in words)


def providers_from_env(env, client: httpx.Client) -> list:
    found = [Arxiv(client), OpenAlex(client, env.get("OPENALEX_API_KEY") or None)]
    if env.get("TAVILY_API_KEY"):
        found.insert(0, Tavily(client, env["TAVILY_API_KEY"]))
    return found
