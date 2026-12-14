import pytest

from agent_fleet.bootstrap import render_cloud_init
from agent_fleet.core.ttl import EXPIRES_KEY, MANAGED_TAG, ReapError, build_tags, make_job_id, reap
from agent_fleet.providers.base import Instance, InstanceNotFound, Provider


class FakeProvider(Provider):
    name = "fake"

    def __init__(self, instances):
        self.instances = instances
        self.destroyed = []

    def create_instance(self, **kwargs):
        raise NotImplementedError

    def destroy_instance(self, instance_id):
        self.destroyed.append(instance_id)

    def list_instances(self, tag):
        assert tag == MANAGED_TAG
        return list(self.instances)

    def get_instance(self, instance_id):
        if instance_id in self.destroyed:
            raise InstanceNotFound(instance_id)
        return next(i for i in self.instances if i.id == instance_id)


def _inst(id_, expires):
    tags = {"managed-by": "agent-fleet"}
    if expires is not None:
        tags[EXPIRES_KEY] = str(expires)
    return Instance(id=id_, name=id_, public_ip=None, status="active", tags=tags)


def test_reap_destroys_only_expired():
    p = FakeProvider([_inst("old", 100), _inst("new", 10_000), _inst("bad", "nope")])
    handled = reap(p, now=1_000)
    # An unreadable deadline counts as expired (fail closed), so 'bad' is reaped too.
    assert handled == ["old", "bad"]
    assert p.destroyed == ["old", "bad"]


def test_reap_never_touches_protected_ids():
    p = FakeProvider([_inst("controller", 100), _inst("worker", 100)])
    assert reap(p, now=1_000, protect_ids=frozenset({"controller"})) == ["worker"]
    assert p.destroyed == ["worker"]


def test_reap_ignores_instances_without_managed_tag():
    untagged = Instance(id="other", name="other", public_ip=None, status="active", tags={EXPIRES_KEY: "1"})
    p = FakeProvider([untagged])
    assert reap(p, now=1_000) == []
    assert p.destroyed == []


def test_reap_treats_missing_deadline_as_expired():
    p = FakeProvider([_inst("nodeadline", None)])
    assert reap(p, now=1_000) == ["nodeadline"]


def test_dry_run_destroys_nothing():
    p = FakeProvider([_inst("old", 100)])
    assert reap(p, now=1_000, dry_run=True) == ["old"]
    assert p.destroyed == []


def test_reap_continues_after_a_failure_and_reports_it():
    class Flaky(FakeProvider):
        def destroy_instance(self, instance_id):
            if instance_id == "stuck":
                raise OSError("network down")
            super().destroy_instance(instance_id)

    p = Flaky([_inst("stuck", 100), _inst("old", 100)])
    with pytest.raises(ReapError, match="stuck") as info:
        reap(p, now=1_000)
    assert info.value.handled == ["old"]
    assert list(info.value.failed) == ["stuck"]
    assert p.destroyed == ["old"]


def test_build_tags_sets_deadline():
    tags = build_tags("job-1", ttl_minutes=30, now=1_000)
    assert tags[EXPIRES_KEY] == str(1_000 + 1800)
    assert tags["managed-by"] == "agent-fleet"


@pytest.mark.parametrize("bad", ["", "Has Caps", "a b", "x" * 50, "-leading"])
def test_job_id_rejects_unsafe_names(bad):
    with pytest.raises(ValueError):
        make_job_id(bad)


def test_cloud_init_rejects_non_pubkey():
    with pytest.raises(ValueError):
        render_cloud_init("not a key\nruncmd: [rm -rf /]")


def test_cloud_init_embeds_key():
    out = render_cloud_init("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAItest agent-fleet-mvp\n")
    assert "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAItest" in out
    assert "ssh_pwauth: false" in out
