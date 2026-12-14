from agent_fleet.core.image import DEFAULT_IMAGE, resolve_image


def test_defaults_to_stock_image_when_nothing_is_set():
    assert resolve_image(None, {}) == DEFAULT_IMAGE


def test_uses_snapshot_from_env():
    assert resolve_image(None, {"AGENT_FLEET_IMAGE": "123"}) == "123"


def test_explicit_image_overrides_env():
    assert resolve_image("999", {"AGENT_FLEET_IMAGE": "123"}) == "999"


def test_blank_env_value_falls_back_to_stock_image():
    assert resolve_image(None, {"AGENT_FLEET_IMAGE": "   "}) == DEFAULT_IMAGE
