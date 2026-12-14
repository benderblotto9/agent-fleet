import json

import pytest

from agent_fleet.tools import search as s

ALLOWED = frozenset({"api.tavily.com", "api.search.brave.com"})


# --- allowlist -------------------------------------------------------------------------

def test_allowlisted_https_host_passes():
    s.check_allowed("https://api.tavily.com/search", ALLOWED)


@pytest.mark.parametrize("url", [
    "http://api.tavily.com/search",           # not https
    "https://evil.example/search",            # not on the list
    "https://api.tavily.com.evil.example/",   # lookalike suffix
    "https://user:pw@api.tavily.com/search",  # credentials in URL
    "https://api.tavily.com:8443/search",     # non-standard port
    "https://169.254.169.254/metadata",       # metadata service, never allowed
    "https://localhost/",                     # loopback
])
def test_disallowed_urls_are_refused(url):
    with pytest.raises(s.HostNotAllowed):
        s.check_allowed(url, ALLOWED)


def test_search_refuses_before_any_network_if_host_removed():
    # Removing the host from the allowlist must block the call with no request made.
    with pytest.raises(s.HostNotAllowed):
        s.search("hello", allowed_hosts=frozenset({"api.search.brave.com"}), api_key="k")


def test_search_needs_a_key_and_says_so_without_leaking(monkeypatch):
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    with pytest.raises(s.SearchError, match="TAVILY_API_KEY is not set"):
        s.search("hello", allowed_hosts=ALLOWED)


# --- request body ----------------------------------------------------------------------

def test_body_collapses_whitespace_and_sets_fields():
    body = json.loads(s.build_request_body("  weather   in  London ", 3))
    assert body == {"query": "weather in London", "max_results": 3, "include_answer": False}


def test_empty_query_is_rejected():
    with pytest.raises(s.SearchError, match="empty"):
        s.build_request_body("   ", 3)


def test_overlong_query_is_rejected():
    with pytest.raises(s.SearchError, match="longer"):
        s.build_request_body("x" * (s.MAX_QUERY_CHARS + 1), 3)


@pytest.mark.parametrize("n", [0, s.MAX_RESULTS + 1])
def test_result_count_is_bounded(n):
    with pytest.raises(s.SearchError, match="max_results"):
        s.build_request_body("q", n)


# --- response parsing ------------------------------------------------------------------

def test_parses_results_and_drops_empty_urls():
    raw = json.dumps({"results": [
        {"title": " A  title ", "url": "https://wttr.in/x", "content": "line\none", "score": 0.5},
        {"title": "no url", "url": "", "content": "x", "score": 0.1},
    ]}).encode()
    results = s.parse_response(raw)
    assert [r.url for r in results] == ["https://wttr.in/x"]
    assert results[0].title == "A title" and results[0].snippet == "line one"


def test_oversized_response_is_refused():
    with pytest.raises(s.SearchError, match="larger"):
        s.parse_response(b"x" * (s.MAX_RESPONSE_BYTES + 1))


def test_non_json_response_is_refused():
    with pytest.raises(s.SearchError, match="not valid JSON"):
        s.parse_response(b"<html>nope</html>")


def test_snippets_and_titles_are_capped():
    raw = json.dumps({"results": [{"title": "t" * 900, "url": "https://x", "content": "c" * 5000}]}).encode()
    r = s.parse_response(raw)[0]
    assert len(r.title) <= 300 and len(r.snippet) <= 1200
