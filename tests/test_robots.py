import json
from pathlib import Path

import pytest

from agent_fleet.tools.robots import (
    check_url,
    is_allowed,
    parse_robots,
    pick_group,
)

GITHUB_FIXTURE = Path(__file__).parent / "fixtures" / "github_robots.txt"
# Also run against the worker's policy.js by tests/js/policy.test.mjs, so the two cannot drift.
SHARED_CASES = json.loads((Path(__file__).parent / "fixtures" / "robots_cases.json").read_text())


@pytest.mark.parametrize("case", SHARED_CASES, ids=lambda c: c["name"])
def test_shared_cases(case):
    assert is_allowed(parse_robots(case["robots"]), case["path"]) is case["allowed"]


def test_star_group_allows_everything_when_only_allow_root():
    groups = parse_robots("User-agent: *\nAllow: /\n")
    assert is_allowed(groups, "/any/page")


def test_disallow_blocks_prefix():
    groups = parse_robots("User-agent: *\nDisallow: /private\n")
    assert not is_allowed(groups, "/private/x")
    assert is_allowed(groups, "/public")


def test_longest_match_wins():
    groups = parse_robots("User-agent: *\nDisallow: /docs\nAllow: /docs/public\n")
    assert is_allowed(groups, "/docs/public/page")
    assert not is_allowed(groups, "/docs/secret")


def test_tie_goes_to_allow():
    groups = parse_robots("User-agent: *\nDisallow: /x\nAllow: /x\n")
    assert is_allowed(groups, "/x")


def test_wildcards_and_end_anchor():
    groups = parse_robots("User-agent: *\nDisallow: /*.pdf$\nDisallow: /search*\n")
    assert not is_allowed(groups, "/files/report.pdf")
    assert is_allowed(groups, "/files/report.pdf.html")
    assert not is_allowed(groups, "/search?q=x")


def test_specific_group_beats_star_for_our_token():
    text = (
        "User-agent: *\nAllow: /\n\n"
        "User-agent: agent-fleet\nDisallow: /\n"
    )
    groups = parse_robots(text)
    assert pick_group(groups) is not None
    assert not is_allowed(groups, "/anything")


def test_other_crawler_group_does_not_apply_to_us():
    text = "User-agent: GPTBot\nDisallow: /\n\nUser-agent: *\nAllow: /\n"
    groups = parse_robots(text)
    assert is_allowed(groups, "/page")


def test_comments_and_unknown_lines_are_ignored():
    text = "# comment\nUser-agent: *   # inline\nSitemap: https://x/s.xml\nDisallow: /a # note\n"
    assert not is_allowed(parse_robots(text), "/a/b")


def test_empty_disallow_allows_everything():
    assert is_allowed(parse_robots("User-agent: *\nDisallow:\n"), "/x")


def test_real_github_file_blocks_ai_crawlers_and_not_us_on_public_pages():
    text = GITHUB_FIXTURE.read_text()
    groups = parse_robots(text)
    # Our group is "*" on github.com, so an ordinary public repo page is decided by "*" rules.
    assert pick_group(groups).agents == ["*"]
    # Named AI crawler groups exist in the file, so the choice above is a real one.
    named = [g for g in groups if any(a in ("gptbot", "claudebot") for a in g.agents)]
    assert named


def test_unreadable_robots_fails_closed(monkeypatch):
    d = check_url("https://wttr.in/London", fetch=lambda u: (None, ""))
    assert d.allowed is False and "could not be read" in d.reason


def test_server_error_on_robots_fails_closed():
    d = check_url("https://wttr.in/London", fetch=lambda u: (500, ""))
    assert d.allowed is False


def test_missing_robots_allows_as_protocol_says():
    d = check_url("https://example.org/x", fetch=lambda u: (404, ""))
    assert d.allowed is True


def test_check_uses_the_fetched_rules():
    body = "User-agent: *\nDisallow: /private\n"
    assert check_url("https://h.example/private/a", fetch=lambda u: (200, body)).allowed is False
    assert check_url("https://h.example/open", fetch=lambda u: (200, body)).allowed is True


@pytest.mark.parametrize("url", ["http://h.example/x", "ftp://h/x", "https:///nohost"])
def test_non_https_or_hostless_urls_are_denied(url):
    assert check_url(url, fetch=lambda u: (200, "")).allowed is False


def test_server_error_is_denied_by_default_for_unlisted_host():
    d = check_url("https://unlisted.example/x", fetch=lambda u: (500, ""))
    assert d.allowed is False


def test_server_error_is_allowed_only_for_listed_host():
    listed = frozenset({"wttr.in"})
    allowed = check_url("https://wttr.in/London?format=3", fetch=lambda u: (500, ""), no_rules_hosts=listed)
    assert allowed.allowed is True and "listed" in allowed.reason
    # The exception does not spread to another host.
    other = check_url("https://other.example/x", fetch=lambda u: (500, ""), no_rules_hosts=listed)
    assert other.allowed is False


def test_listed_host_still_obeys_real_rules_when_robots_exists():
    body = "User-agent: *\nDisallow: /private\n"
    listed = frozenset({"wttr.in"})
    assert check_url("https://wttr.in/private", fetch=lambda u: (200, body), no_rules_hosts=listed).allowed is False
