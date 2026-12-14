import json

import pytest

from agent_fleet.bootstrap import NODE_VERSION, PI_VERSION
from agent_fleet.core import runner
from agent_fleet.core.runner import ManifestError, check_worker_manifest


def _fake_ssh(stdout: str, returncode: int = 0):
    def ssh(host, key, kh, command, stdin=None, timeout=120):
        return type("R", (), {"returncode": returncode, "stdout": stdout.encode(), "stderr": b""})()
    return ssh


def _good():
    return json.dumps({"node": f"v{NODE_VERSION}", "pi": PI_VERSION, "lock_sha256": "a" * 64})


def test_matching_manifest_passes(monkeypatch):
    monkeypatch.setattr(runner, "_ssh", _fake_ssh(_good()))
    assert check_worker_manifest("h", "k", "kh")["pi"] == PI_VERSION


def test_wrong_node_is_refused(monkeypatch):
    bad = json.dumps({"node": "v22.12.0", "pi": PI_VERSION, "lock_sha256": "a" * 64})
    monkeypatch.setattr(runner, "_ssh", _fake_ssh(bad))
    with pytest.raises(ManifestError, match="node"):
        check_worker_manifest("h", "k", "kh")


def test_wrong_pi_is_refused(monkeypatch):
    bad = json.dumps({"node": f"v{NODE_VERSION}", "pi": "0.73.1", "lock_sha256": "a" * 64})
    monkeypatch.setattr(runner, "_ssh", _fake_ssh(bad))
    with pytest.raises(ManifestError, match="pi"):
        check_worker_manifest("h", "k", "kh")


def test_missing_manifest_is_refused(monkeypatch):
    monkeypatch.setattr(runner, "_ssh", _fake_ssh("", returncode=1))
    with pytest.raises(ManifestError, match="no manifest"):
        check_worker_manifest("h", "k", "kh")


def test_invalid_manifest_is_refused(monkeypatch):
    monkeypatch.setattr(runner, "_ssh", _fake_ssh("not json"))
    with pytest.raises(ManifestError, match="not valid JSON"):
        check_worker_manifest("h", "k", "kh")
