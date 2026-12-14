import pytest

from agent_fleet.bootstrap import NODE_VERSION, PI_VERSION
from agent_fleet.core.image import (
    DEFAULT_IMAGE,
    StaleImageError,
    parse_versions,
    resolve_image,
)

GOOD = f"node={NODE_VERSION},pi={PI_VERSION}"


def test_defaults_to_stock_image_when_nothing_is_set():
    assert resolve_image(None, {}) == DEFAULT_IMAGE


def test_uses_snapshot_from_env_when_versions_match():
    env = {"AGENT_FLEET_IMAGE": "123", "AGENT_FLEET_IMAGE_VERSIONS": GOOD}
    assert resolve_image(None, env) == "123"


def test_explicit_image_overrides_env():
    env = {"AGENT_FLEET_IMAGE": "123", "AGENT_FLEET_IMAGE_VERSIONS": GOOD}
    assert resolve_image("999", env) == "999"


def test_refuses_stale_snapshot_by_default():
    env = {"AGENT_FLEET_IMAGE": "123", "AGENT_FLEET_IMAGE_VERSIONS": "node=22.12.0,pi=0.73.1"}
    with pytest.raises(StaleImageError, match="do not match"):
        resolve_image(None, env)


def test_stale_snapshot_allowed_with_flag():
    env = {"AGENT_FLEET_IMAGE": "123", "AGENT_FLEET_IMAGE_VERSIONS": "node=22.12.0,pi=0.73.1"}
    assert resolve_image(None, env, allow_stale=True) == "123"


def test_refuses_snapshot_with_no_version_record():
    env = {"AGENT_FLEET_IMAGE": "123"}
    with pytest.raises(StaleImageError, match="tool versions are unknown"):
        resolve_image(None, env)


def test_snapshot_without_record_allowed_with_flag():
    env = {"AGENT_FLEET_IMAGE": "123"}
    assert resolve_image(None, env, allow_stale=True) == "123"


def test_parse_versions_ignores_junk():
    assert parse_versions("node=1,,pi= ,bad,x=y") == {"node": "1", "x": "y"}
