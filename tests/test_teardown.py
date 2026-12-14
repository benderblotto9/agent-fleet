import pytest

from agent_fleet.core import teardown
from agent_fleet.core.teardown import TeardownError, destroy_and_confirm
from agent_fleet.providers.base import Instance, InstanceNotFound, Provider
from agent_fleet.providers.digitalocean import DigitalOceanError, DigitalOceanProvider


class Scripted(Provider):
    """Each lookup pops the next state: 'present' or 'gone'. Lookups after the script say gone."""

    name = "scripted"

    def __init__(self, lookups=(), destroy_error=None, lookup_error=None):
        self.lookups = list(lookups)
        self.destroy_error = destroy_error
        self.lookup_error = lookup_error
        self.destroy_calls = 0
        self.lookup_calls = 0

    def create_instance(self, **kwargs):
        raise NotImplementedError

    def destroy_instance(self, instance_id):
        self.destroy_calls += 1
        if self.destroy_error:
            raise self.destroy_error

    def list_instances(self, tag):
        return []

    def get_instance(self, instance_id):
        self.lookup_calls += 1
        if self.lookup_error:
            raise self.lookup_error
        state = self.lookups.pop(0) if self.lookups else "gone"
        if state == "gone":
            raise InstanceNotFound(instance_id)
        return Instance(id=instance_id, name="x", public_ip=None, status="active")


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(teardown.time, "sleep", lambda s: None)


def test_returns_once_lookup_says_gone(no_sleep):
    p = Scripted(["gone"])
    destroy_and_confirm(p, "1")
    assert p.destroy_calls == 1 and p.lookup_calls == 1


def test_waits_while_instance_is_still_listed(no_sleep):
    p = Scripted(["present", "present", "gone"])
    destroy_and_confirm(p, "1")
    assert p.lookup_calls == 3


def test_raises_when_instance_never_disappears(no_sleep):
    p = Scripted(["present"] * 50)
    with pytest.raises(TeardownError, match="still present"):
        destroy_and_confirm(p, "1", timeout_seconds=0)


def test_already_gone_on_delete_is_success(no_sleep):
    p = Scripted(destroy_error=InstanceNotFound("1"))
    destroy_and_confirm(p, "1")
    assert p.lookup_calls == 0


def test_failed_delete_request_is_reported(no_sleep):
    p = Scripted(destroy_error=OSError("boom"))
    with pytest.raises(TeardownError, match="boom"):
        destroy_and_confirm(p, "1")


def test_lookup_error_is_not_treated_as_gone(no_sleep):
    # A network error during the check must not look like success.
    p = Scripted(lookup_error=OSError("network down"))
    with pytest.raises(TeardownError, match="could not confirm"):
        destroy_and_confirm(p, "1")


def test_do_404_on_delete_counts_as_gone(monkeypatch):
    p = DigitalOceanProvider(token="t")
    monkeypatch.setattr(p, "_request", lambda *a, **k: (_ for _ in ()).throw(DigitalOceanError("gone", status=404)))
    p.destroy_instance("1")  # must not raise


def test_do_404_on_lookup_is_instance_not_found(monkeypatch):
    p = DigitalOceanProvider(token="t")
    monkeypatch.setattr(p, "_request", lambda *a, **k: (_ for _ in ()).throw(DigitalOceanError("gone", status=404)))
    with pytest.raises(InstanceNotFound):
        p.get_instance("1")


def test_do_other_errors_still_propagate(monkeypatch):
    p = DigitalOceanProvider(token="t")
    monkeypatch.setattr(p, "_request", lambda *a, **k: (_ for _ in ()).throw(DigitalOceanError("boom", status=500)))
    with pytest.raises(DigitalOceanError):
        p.destroy_instance("1")
