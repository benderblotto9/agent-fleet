"""robots.txt checks for the web_fetch tool.

Rules, in order:
  * Fetch robots.txt from the host over HTTPS, with the honest User-Agent, no redirects.
  * If robots.txt cannot be read (non-200, network error, or too large), the path is DENIED.
    An unreadable file is not treated as permission.
  * A 4xx response means "no rules", as the Robots Exclusion Protocol describes. That is allowed.
  * Pick the most specific group for our agent name. If none, use the "*" group.
  * If that name appears in several groups, their rules are combined.
  * Within a group, the longest matching rule wins. On a tie, Allow beats Disallow.
  * Paths are matched with the usual '*' and '$' wildcards.

Only the matching rule for our own product token and the "*" group are used. We do not try to
impersonate any other crawler.
"""

from __future__ import annotations

import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .search import USER_AGENT

AGENT_TOKEN = "agent-fleet"
MAX_ROBOTS_BYTES = 512 * 1024


@dataclass
class Group:
    agents: list[str] = field(default_factory=list)
    rules: list[tuple[str, str]] = field(default_factory=list)  # ("allow"|"disallow", path)


def parse_robots(text: str) -> list[Group]:
    """Parse robots.txt into groups. Comments and unknown lines are ignored."""
    groups: list[Group] = []
    current: Group | None = None
    last_was_agent = False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field_name, _, value = line.partition(":")
        name = field_name.strip().lower()
        value = value.strip()
        if name == "user-agent":
            if current is None or not last_was_agent:
                current = Group()
                groups.append(current)
            current.agents.append(value.lower())
            last_was_agent = True
            continue
        last_was_agent = False
        if current is None:
            continue
        if name in ("allow", "disallow"):
            if value == "":
                # "Disallow:" with no path means allow everything; keep it as an empty rule.
                current.rules.append(("allow", "/") if name == "disallow" else ("allow", ""))
            else:
                current.rules.append((name, value))
    return groups


def pick_group(groups: list[Group], token: str = AGENT_TOKEN) -> Group | None:
    """Rules for the most specific agent name that matches our token, else for '*'.

    A file may repeat a name in several groups. Their rules are combined (RFC 9309, 2.2.1).
    """
    token = token.lower()
    best: str | None = None
    for g in groups:
        for a in g.agents:
            if a != "*" and a in token and (best is None or len(a) > len(best)):
                best = a
    name = "*" if best is None else best
    matching = [g for g in groups if name in g.agents]
    if not matching:
        return None
    return Group(agents=[name], rules=[rule for g in matching for rule in g.rules])


def _pattern_to_regex(pattern: str) -> re.Pattern:
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = re.escape(body).replace(r"\*", ".*")
    return re.compile("^" + regex + ("$" if anchored else ""))


def is_allowed(groups: list[Group], path: str, token: str = AGENT_TOKEN) -> bool:
    """True if path may be fetched under these rules. No group means everything is allowed."""
    group = pick_group(groups, token)
    if group is None:
        return True
    best_len = -1
    best_allow = True
    for kind, pattern in group.rules:
        if pattern == "":
            continue
        if _pattern_to_regex(pattern).match(path):
            length = len(pattern)
            if length > best_len or (length == best_len and kind == "allow"):
                best_len = length
                best_allow = kind == "allow"
    return best_allow


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str


def check_url(url: str, *, fetch=None, no_rules_hosts: frozenset[str] = frozenset()) -> Decision:
    """Decide whether we may fetch url, reading the host's robots.txt. Fails closed.

    no_rules_hosts lists hosts whose robots.txt answers a server error with no rules published.
    It is an explicit operator decision, read from config, and applies to those hosts only.
    """
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return Decision(False, "only https URLs with a host can be checked")
    robots_url = f"https://{parts.hostname}/robots.txt"
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    fetcher = fetch or _fetch_robots
    status, body = fetcher(robots_url)
    if status is None:
        return Decision(False, "robots.txt could not be read; denied")
    if 400 <= status < 500:
        return Decision(True, f"robots.txt returned {status}; no rules apply")
    if status != 200:
        # A server error normally means unknown, so deny. Only hosts an operator has explicitly
        # listed in no_rules_hosts are treated as "no rules" for this case.
        if parts.hostname.lower() in no_rules_hosts:
            return Decision(True, f"robots.txt returned {status}; host is listed as having no rules")
        return Decision(False, f"robots.txt returned {status}; denied")
    groups = parse_robots(body)
    if is_allowed(groups, path):
        return Decision(True, "allowed by robots.txt")
    return Decision(False, "disallowed by robots.txt")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        raise urllib.error.HTTPError(newurl, code, "redirect refused", headers, fp)


def _fetch_robots(url: str, timeout: int = 15) -> tuple[int | None, str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/plain"})
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_ROBOTS_BYTES + 1)
            if len(raw) > MAX_ROBOTS_BYTES:
                return None, ""
            return resp.status, raw.decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except (urllib.error.URLError, TimeoutError, OSError):
        return None, ""
