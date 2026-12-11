from agent_fleet.providers.base import Instance


def test_instance_is_frozen():
    inst = Instance(id="1", name="w", public_ip=None, status="new")
    try:
        inst.status = "x"  # type: ignore[misc]
    except Exception:
        return
    raise AssertionError("Instance should be immutable")
