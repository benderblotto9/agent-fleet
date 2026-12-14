import pytest

from agent_fleet.core import runner
from agent_fleet.core.runner import (
    RunError,
    parse_env_file,
    render_env_file,
    render_remote_script,
    select_forwarded_env,
)
from agent_fleet.providers.base import Instance, InstanceNotFound, Provider


def test_parse_env_file_handles_quotes_comments_and_blanks():
    text = "# comment\n\nDIGITALOCEAN_TOKEN=dop_x\nOPENCODE_API_KEY='abc=def'\nBAD LINE\n"
    env = parse_env_file(text)
    assert env == {"DIGITALOCEAN_TOKEN": "dop_x", "OPENCODE_API_KEY": "abc=def"}


def test_only_allowlisted_keys_are_forwarded():
    env = {"DIGITALOCEAN_TOKEN": "secret-do", "OPENCODE_API_KEY": "k1"}
    assert select_forwarded_env(env, ("OPENCODE_API_KEY",)) == {"OPENCODE_API_KEY": "k1"}


def test_invalid_env_names_are_rejected():
    with pytest.raises(RunError):
        select_forwarded_env({"x": "1"}, ("lowercase",))


def test_env_file_quotes_values_safely():
    text = render_env_file({"OPENCODE_API_KEY": "a b;$(rm -rf /)'"})
    assert text == "OPENCODE_API_KEY='a b;$(rm -rf /)'\"'\"''\n"


def test_remote_script_contains_no_secret_values():
    script = render_remote_script("opencode-go/claude-haiku-5-5")
    assert "OPENCODE_API_KEY" not in script
    assert "pi -p --no-context-files --no-prompt-templates --model" in script
    assert "rm -f env" in script


def test_worker_run_ignores_untrusted_context_files():
    script = render_remote_script("opencode-go/claude-haiku-5-5")
    assert "--no-context-files" in script
    assert "--no-prompt-templates" in script


def test_model_name_is_validated():
    with pytest.raises(RunError):
        render_remote_script("x; rm -rf /")


class FakeProvider(Provider):
    name = "fake"

    def __init__(self):
        self.destroyed = []

    def create_instance(self, **kwargs):
        return Instance(id="42", name=kwargs["name"], public_ip=None, status="new", tags=kwargs["tags"])

    def destroy_instance(self, instance_id):
        self.destroyed.append(instance_id)

    def list_instances(self, tag):
        return []

    def get_instance(self, instance_id):
        # Once destroyed, the instance is gone, so teardown confirmation succeeds at once.
        if instance_id in self.destroyed:
            raise InstanceNotFound(instance_id)
        return Instance(id=instance_id, name="x", public_ip="203.0.113.7", status="active")


@pytest.fixture
def pubkey_file(tmp_path):
    key = tmp_path / "k"
    (tmp_path / "k.pub").write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAItest t@x\n")
    key.write_text("private")
    return key


def test_droplet_is_destroyed_even_when_the_task_fails(monkeypatch, pubkey_file, tmp_path):
    provider = FakeProvider()
    monkeypatch.setattr(runner, "_wait_for_ready", lambda *a, **k: None)

    def boom(*a, **k):
        raise RunError("ssh exploded")

    monkeypatch.setattr(runner, "_ssh", boom)
    with pytest.raises(RunError, match="ssh exploded"):
        runner.run_task(
            provider,
            job_name="t1",
            task="hi",
            model="opencode-go/claude-haiku-5-5",
            env={"OPENCODE_API_KEY": "k"},
            ssh_key_path=str(pubkey_file),
            known_hosts=str(tmp_path / "kh"),
            output_root=tmp_path / "out",
        )
    assert provider.destroyed == ["42"]


def test_failed_destroy_is_reported_with_the_droplet_id(monkeypatch, pubkey_file, tmp_path):
    provider = FakeProvider()
    monkeypatch.setattr(runner, "_wait_for_ready", lambda *a, **k: None)
    monkeypatch.setattr(runner, "_ssh", lambda *a, **k: type("R", (), {"returncode": 0, "stdout": b""})())

    def fail_destroy(instance_id):
        raise OSError("network down")

    provider.destroy_instance = fail_destroy
    with pytest.raises(RunError, match="droplet 42"):
        runner.run_task(
            provider,
            job_name="t2",
            task="hi",
            model="opencode-go/claude-haiku-5-5",
            env={},
            ssh_key_path=str(pubkey_file),
            known_hosts=str(tmp_path / "kh"),
            output_root=tmp_path / "out",
        )


def test_empty_task_is_rejected_before_creating_anything(pubkey_file, tmp_path):
    provider = FakeProvider()
    with pytest.raises(RunError, match="empty"):
        runner.run_task(
            provider,
            job_name="t3",
            task="   ",
            model="opencode-go/claude-haiku-5-5",
            env={},
            ssh_key_path=str(pubkey_file),
            known_hosts=str(tmp_path / "kh"),
            output_root=tmp_path / "out",
        )
    assert provider.destroyed == []
