"""Choose the worker image and refuse a snapshot built with different tool versions.

Settings come from the environment, typically ~/.config/agent-fleet/env:

  AGENT_FLEET_IMAGE           snapshot or image id to boot workers from
  AGENT_FLEET_IMAGE_VERSIONS  versions baked into that snapshot, e.g. node=22.19.0,pi=1.10.0

If AGENT_FLEET_IMAGE is unset, the stock Ubuntu image is used and no check applies, because the
bootstrap runs in full on first boot. If it is set, its version record must match bootstrap.py,
or the run is refused unless the caller explicitly allows a stale image.
"""

from __future__ import annotations

from ..bootstrap import NODE_VERSION, PI_VERSION

DEFAULT_IMAGE = "ubuntu-24-04-x64"


class StaleImageError(RuntimeError):
    pass


def parse_versions(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in text.split(","):
        key, sep, value = part.strip().partition("=")
        if sep and key and value:
            out[key.strip()] = value.strip()
    return out


def expected_versions() -> dict[str, str]:
    return {"node": NODE_VERSION, "pi": PI_VERSION}


def resolve_image(
    explicit: str | None,
    env: dict[str, str],
    *,
    allow_stale: bool = False,
) -> str:
    """Return the image to use. Raises StaleImageError if a recorded snapshot is out of date."""
    if explicit:
        # An explicit --image is the caller's choice. We still warn if it's a known snapshot
        # with a version record that doesn't match, via check_recorded_versions below.
        return explicit
    snapshot = (env.get("AGENT_FLEET_IMAGE") or "").strip()
    if not snapshot:
        return DEFAULT_IMAGE
    check_recorded_versions(env, allow_stale=allow_stale)
    return snapshot


def check_recorded_versions(env: dict[str, str], *, allow_stale: bool = False) -> None:
    recorded_raw = (env.get("AGENT_FLEET_IMAGE_VERSIONS") or "").strip()
    if not recorded_raw:
        if allow_stale:
            return
        raise StaleImageError(
            "AGENT_FLEET_IMAGE is set but AGENT_FLEET_IMAGE_VERSIONS is not, so the snapshot's "
            "tool versions are unknown. Set it, or pass --allow-stale-image."
        )
    recorded = parse_versions(recorded_raw)
    expected = expected_versions()
    mismatched = {k: (recorded.get(k), v) for k, v in expected.items() if recorded.get(k) != v}
    if mismatched and not allow_stale:
        details = ", ".join(f"{k}: snapshot={got} expected={want}" for k, (got, want) in mismatched.items())
        raise StaleImageError(
            f"snapshot tool versions do not match bootstrap.py ({details}). Re-bake the snapshot, "
            "or pass --allow-stale-image to use it anyway."
        )
