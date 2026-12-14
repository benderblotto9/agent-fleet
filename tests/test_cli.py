import json

import pytest

from agent_fleet import cli
from agent_fleet.providers.base import Instance, InstanceNotFound

MANAGED = {"managed-by": "agent-fleet", "expires-at": "1"}


class FakeProvider:
    def __init__(self, *instances):
        self.instances = {i.id: i for i in instances}
        self.destroyed = []

    def get_instance(self, instance_id):
        if instance_id not in self.instances:
            raise InstanceNotFound(instance_id)
        return self.instances[instance_id]

    def list_instances(self, tag):
        return list(self.instances.values())

    def destroy_instance(self, instance_id):
        self.destroyed.append(instance_id)
        del self.instances[instance_id]


def _inst(id_, tags):
    return Instance(id=id_, name=id_, public_ip=None, status="active", tags=tags)


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    """No real env file, credentials, or metadata service."""
    def refuse(*a, **k):
        raise OSError("no network in tests")

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    monkeypatch.setenv("AGENT_FLEET_ENV_FILE", str(tmp_path / "env"))
    for name in ("DIGITALOCEAN_TOKEN", "AGENT_FLEET_PROTECT_IDS", "AGENT_FLEET_PROVIDER"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def use(monkeypatch):
    def _use(provider):
        monkeypatch.setattr(cli, "_provider", lambda name, settings: provider)
        return provider
    return _use


def test_token_comes_from_env_file():
    assert cli._provider("digitalocean", {"DIGITALOCEAN_TOKEN": "from-file"})._token == "from-file"


def test_process_environment_token_wins(monkeypatch):
    monkeypatch.setenv("DIGITALOCEAN_TOKEN", "from-env")
    assert cli._provider("digitalocean", {"DIGITALOCEAN_TOKEN": "from-file"})._token == "from-env"


def test_missing_token_is_reported(capsys):
    assert cli.main(["list"]) == 1
    assert "DIGITALOCEAN_TOKEN is not set" in capsys.readouterr().err


def test_run_uses_the_token_from_its_env_file(monkeypatch, tmp_path):
    env_file = tmp_path / "other-env"
    env_file.write_text("DIGITALOCEAN_TOKEN=from-run-file\n")
    task = tmp_path / "task.txt"
    task.write_text("hi")
    seen = []

    def fake_run_task(provider, **kwargs):
        seen.append(provider._token)
        raise RuntimeError("stop here")

    monkeypatch.setattr("agent_fleet.core.runner.run_task", fake_run_task)
    assert cli.main(["run", "--name", "x", "--task-file", str(task), "--env-file", str(env_file)]) == 1
    assert seen == ["from-run-file"]


def test_run_honours_the_env_file_variable(monkeypatch, tmp_path):
    # The fixture points AGENT_FLEET_ENV_FILE at tmp_path/env.
    (tmp_path / "env").write_text("DIGITALOCEAN_TOKEN=from-variable\n")
    task = tmp_path / "task.txt"
    task.write_text("hi")
    seen = []

    def fake_run_task(provider, **kwargs):
        seen.append(provider._token)
        raise RuntimeError("stop here")

    monkeypatch.setattr("agent_fleet.core.runner.run_task", fake_run_task)
    assert cli.main(["run", "--name", "x", "--task-file", str(task)]) == 1
    assert seen == ["from-variable"]


def test_destroy_removes_a_managed_instance(use, capsys):
    p = use(FakeProvider(_inst("1", MANAGED)))
    assert cli.main(["destroy", "1"]) == 0
    assert p.destroyed == ["1"]
    assert json.loads(capsys.readouterr().out) == {"destroyed": "1"}


def test_destroy_refuses_an_untagged_instance(use, capsys):
    p = use(FakeProvider(_inst("1", {})))
    assert cli.main(["destroy", "1"]) == 1
    assert p.destroyed == []
    assert "not tagged" in capsys.readouterr().err


@pytest.mark.parametrize("source", ["environment", "env file"])
def test_destroy_and_reap_respect_protected_ids(use, monkeypatch, tmp_path, source):
    if source == "environment":
        monkeypatch.setenv("AGENT_FLEET_PROTECT_IDS", "9, 1")
    else:
        (tmp_path / "env").write_text("AGENT_FLEET_PROTECT_IDS=9, 1\n")
    p = use(FakeProvider(_inst("1", MANAGED)))
    assert cli.main(["destroy", "1"]) == 1
    assert cli.main(["reap"]) == 0
    assert p.destroyed == []


def test_destroy_reports_an_unknown_id(use, capsys):
    use(FakeProvider())
    assert cli.main(["destroy", "404"]) == 1
    assert "no instance with id 404" in capsys.readouterr().err


def test_reap_failure_prints_both_lists_and_exits_nonzero(use, capsys):
    p = use(FakeProvider(_inst("1", MANAGED), _inst("2", MANAGED)))
    real = p.destroy_instance

    def flaky(instance_id):
        if instance_id == "1":
            raise OSError("down")
        real(instance_id)

    p.destroy_instance = flaky
    assert cli.main(["reap"]) == 1
    assert json.loads(capsys.readouterr().out) == {"dry_run": False, "handled": ["2"], "failed": ["1"]}
