"""Choose the worker image.

Settings come from the environment, typically ~/.config/agent-fleet/env:

  AGENT_FLEET_IMAGE  snapshot or image id to boot workers from

If it is unset, the stock Ubuntu image is used and the bootstrap runs in full on first boot.

The tool versions are NOT checked here. They can't be read from a string you typed. Each run
reads /var/lib/agent-fleet/manifest.json from the booted worker and refuses a mismatch with
bootstrap.py (see core/runner.py: check_worker_manifest). That is the real gate.
"""

from __future__ import annotations

DEFAULT_IMAGE = "ubuntu-24-04-x64"


def resolve_image(explicit: str | None, env: dict[str, str]) -> str:
    """Return the image to boot: --image, else AGENT_FLEET_IMAGE, else the stock image."""
    if explicit:
        return explicit
    snapshot = (env.get("AGENT_FLEET_IMAGE") or "").strip()
    return snapshot or DEFAULT_IMAGE
