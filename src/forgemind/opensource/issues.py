"""Read-only GitHub issue parsing and retrieval. Never writes to GitHub."""

import re

import httpx

from .schemas import IssueData

ISSUE_URL = re.compile(
    r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/issues/(\d+)/?$"
)
MAX_BODY_CHARS = 12_000
MAX_COMMENT_CHARS = 2_000
MAX_COMMENTS = 5


class IssueError(RuntimeError):
    pass


def parse_issue_url(url: str) -> tuple[str, str, int] | None:
    """Return (owner, repo, number) for a strict github.com issue URL, else None."""
    match = ISSUE_URL.fullmatch(url.strip())
    if not match:
        return None
    owner, repo, number = match.group(1), match.group(2), int(match.group(3))
    if owner in (".", "..") or repo in (".", "..") or number < 1:
        return None
    return owner, repo, number


def repo_url_for(owner: str, repo: str) -> str:
    return f"https://github.com/{owner}/{repo}"


def _headers(token: str | None) -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def fetch_issue(url: str, client: httpx.Client, token: str | None = None) -> IssueData:
    """Fetch a public GitHub issue (read-only GET). Raises IssueError on refusal/limits."""
    parsed = parse_issue_url(url)
    if parsed is None:
        raise IssueError("give a valid https://github.com/<owner>/<repo>/issues/<number> URL")
    owner, repo, number = parsed
    api = f"https://api.github.com/repos/{owner}/{repo}/issues/{number}"
    try:
        resp = client.get(api, headers=_headers(token))
    except httpx.HTTPError as exc:
        raise IssueError(f"api.github.com: {type(exc).__name__}") from None
    if resp.status_code in (403, 429):
        raise IssueError(f"GitHub rate limit or access denied (HTTP {resp.status_code}); "
                         "paste the issue text or set GITHUB_TOKEN")
    if resp.status_code == 404:
        raise IssueError(f"GitHub issue not found (HTTP 404): {owner}/{repo}#{number}")
    if resp.status_code != 200:
        raise IssueError(f"api.github.com: HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError:
        raise IssueError("api.github.com returned invalid JSON") from None
    if not isinstance(data, dict):
        raise IssueError("api.github.com returned an unexpected response")
    if "pull_request" in data:
        raise IssueError("that URL points to a pull request, not an issue")
    comments: list[str] = []
    if data.get("comments"):
        try:
            c_resp = client.get(f"{api}/comments", params={"per_page": MAX_COMMENTS},
                                headers=_headers(token))
            if c_resp.status_code == 200 and isinstance(c_resp.json(), list):
                comments = [
                    str(c.get("body") or "")[:MAX_COMMENT_CHARS]
                    for c in c_resp.json()[:MAX_COMMENTS]
                    if c.get("body")
                ]
        except httpx.HTTPError:
            pass  # issue body is enough if comments fail
    labels = [
        str(lb.get("name")) for lb in (data.get("labels") or [])
        if isinstance(lb, dict) and lb.get("name")
    ]
    return IssueData(
        url=f"https://github.com/{owner}/{repo}/issues/{number}",
        repo_url=repo_url_for(owner, repo),
        number=number,
        title=str(data.get("title") or f"Issue #{number}")[:300],
        body=str(data.get("body") or "")[:MAX_BODY_CHARS],
        labels=labels,
        comments=comments,
    )


def format_issue(issue: IssueData) -> str:
    parts = [f"Title: {issue.title}"]
    if issue.labels:
        parts.append(f"Labels: {', '.join(issue.labels)}")
    if issue.body.strip():
        parts.append(f"Body:\n{issue.body}")
    for i, c in enumerate(issue.comments, 1):
        parts.append(f"Comment {i}:\n{c}")
    return "\n\n".join(parts)
