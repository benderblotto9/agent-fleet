"""Web search for worker jobs, through the Tavily API.

Safety properties, enforced in code:
  * Only hosts in the allowlist are contacted. The check runs before any socket is opened,
    and on every call, so a config typo cannot widen access silently.
  * HTTPS only. Redirects are not followed, so the request cannot be bounced to another host.
  * The API key comes from the environment (TAVILY_API_KEY), is sent only as a Bearer header,
    and is never returned, logged, or included in an error message.
  * Responses are size-capped and returned as plain text fields, not raw HTML.
  * The request sends an honest User-Agent that names this project.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlsplit

USER_AGENT = "agent-fleet/0.1 (+https://github.com/benderblotto9/agent-fleet)"
TAVILY_URL = "https://api.tavily.com/search"
TAVILY_HOST = "api.tavily.com"
MAX_RESPONSE_BYTES = 256 * 1024
MAX_RESULTS = 10
MAX_QUERY_CHARS = 400
DEFAULT_TIMEOUT_SECONDS = 20


class SearchError(RuntimeError):
    """A search could not be performed. The message never contains the API key."""


class HostNotAllowed(SearchError):
    pass


@dataclass(frozen=True)
class Result:
    title: str
    url: str
    snippet: str
    score: float


def check_allowed(url: str, allowed_hosts: frozenset[str]) -> None:
    """Raise HostNotAllowed unless url is HTTPS to an allowlisted host with no userinfo or port."""
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise HostNotAllowed("only https is allowed")
    if parts.username or parts.password:
        raise HostNotAllowed("URLs with credentials are not allowed")
    if parts.port not in (None, 443):
        raise HostNotAllowed("non-standard ports are not allowed")
    host = (parts.hostname or "").lower()
    if host not in allowed_hosts:
        raise HostNotAllowed(f"host {host!r} is not on the allowlist")


def build_request_body(query: str, max_results: int) -> bytes:
    q = " ".join(query.split())
    if not q:
        raise SearchError("query is empty")
    if len(q) > MAX_QUERY_CHARS:
        raise SearchError(f"query is longer than {MAX_QUERY_CHARS} characters")
    if not 1 <= max_results <= MAX_RESULTS:
        raise SearchError(f"max_results must be between 1 and {MAX_RESULTS}")
    return json.dumps({"query": q, "max_results": max_results, "include_answer": False}).encode()


def parse_response(raw: bytes) -> list[Result]:
    """Turn a Tavily response into plain results. Refuses responses that are too large."""
    if len(raw) > MAX_RESPONSE_BYTES:
        raise SearchError("search response is larger than the allowed size")
    try:
        data = json.loads(raw.decode("utf-8", errors="strict"))
    except (ValueError, UnicodeDecodeError):
        raise SearchError("search response is not valid JSON") from None
    out: list[Result] = []
    for item in data.get("results", []) or []:
        url = str(item.get("url", ""))
        if not url:
            continue
        out.append(Result(
            title=" ".join(str(item.get("title", "")).split())[:300],
            url=url,
            snippet=" ".join(str(item.get("content", "")).split())[:1200],
            score=float(item.get("score") or 0.0),
        ))
    return out


def search(
    query: str,
    *,
    allowed_hosts: frozenset[str],
    api_key: str | None = None,
    max_results: int = 5,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> list[Result]:
    key = api_key if api_key is not None else os.environ.get("TAVILY_API_KEY", "")
    if not key:
        raise SearchError("TAVILY_API_KEY is not set")
    check_allowed(TAVILY_URL, allowed_hosts)
    body = build_request_body(query, max_results)
    req = urllib.request.Request(
        TAVILY_URL,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        # Report the status only. The body can echo request details, so it is not included.
        raise SearchError(f"search API returned HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise SearchError("search request failed (network error or timeout)") from None
    return parse_response(raw)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        raise urllib.error.HTTPError(newurl, code, "redirect refused", headers, fp)
