"""Run the worker extensions' JavaScript tests, and check they agree with the Python side."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from agent_fleet.tools import search

ROOT = Path(__file__).parents[1]
EXTENSIONS = ROOT / "worker/extensions"


def _node_is_usable() -> bool:
    """The tests need module.registerHooks, added in Node 22.15. Workers run 22.19."""
    node = shutil.which("node")
    if not node:
        return False
    version = subprocess.run([node, "-v"], capture_output=True, text=True).stdout
    found = re.match(r"v(\d+)\.(\d+)", version)
    return bool(found) and (int(found[1]), int(found[2])) >= (22, 15)


@pytest.mark.skipif(not _node_is_usable(), reason="needs Node 22.15 or newer")
def test_javascript_suite():
    files = sorted(str(p) for p in (ROOT / "tests/js").glob("*.test.mjs"))
    assert files
    r = subprocess.run(["node", "--test", *files], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


def _js_set(source: str, name: str) -> set[str]:
    body = re.search(rf"const {name} = new Set\(\[(.*?)\]\)", source, re.S)
    assert body, f"{name} not found"
    return set(re.findall(r'"([^"]+)"', body[1]))


def _yaml_list(text: str, key: str) -> set[str]:
    """Read one simple list from example.yaml. Avoids needing a YAML package."""
    block = re.search(rf"^ *{key}:\n((?: +(?:#.*|- .*)\n?)+)", text, re.M)
    assert block, f"{key} not found"
    return set(re.findall(r"^ +- (\S+)", block[1], re.M))


def test_allowlists_match_the_documented_policy():
    fetch = (EXTENSIONS / "web-fetch/policy.js").read_text()
    web_search = (EXTENSIONS / "web-search/index.js").read_text()
    documented = (ROOT / "config/example.yaml").read_text()
    in_code = _js_set(fetch, "ALLOWED_HOSTS") | _js_set(web_search, "ALLOWED_HOSTS")
    assert in_code == _yaml_list(documented, "allowed_hosts")
    assert _js_set(fetch, "NO_RULES_HOSTS") == _yaml_list(documented, "robots_no_rules_hosts")


def test_user_agent_is_the_same_everywhere():
    for path in ("web-fetch/policy.js", "web-search/index.js"):
        assert f'USER_AGENT = "{search.USER_AGENT}"' in (EXTENSIONS / path).read_text()
