"""Command-line entry point: create, list, destroy, and reap worker instances."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .bootstrap import render_cloud_init
from .core.ttl import MANAGED_TAG, build_tags, reap
from .providers.digitalocean import DigitalOceanError, DigitalOceanProvider

DEFAULT_KEY = Path("~/.ssh/agent-fleet_ed25519.pub").expanduser()


def _provider(name: str):
    if name == "digitalocean":
        return DigitalOceanProvider()
    raise SystemExit(f"unknown provider: {name}")


def cmd_up(args) -> int:
    provider = _provider(args.provider)
    pubkey = Path(args.ssh_public_key).expanduser().read_text()
    tags = build_tags(args.name, args.ttl_minutes)
    inst = provider.create_instance(
        name=f"{args.name}",
        size=args.size,
        region=args.region,
        image=args.image,
        user_data=render_cloud_init(pubkey),
        tags=tags,
        ssh_key_ids=[],
    )
    print(json.dumps({"id": inst.id, "name": inst.name, "status": inst.status, "expires_at": tags["expires-at"]}))
    return 0


def cmd_list(args) -> int:
    provider = _provider(args.provider)
    for inst in provider.list_instances(MANAGED_TAG):
        print(json.dumps({"id": inst.id, "name": inst.name, "ip": inst.public_ip, "status": inst.status, "tags": inst.tags}))
    return 0


def cmd_destroy(args) -> int:
    provider = _provider(args.provider)
    provider.destroy_instance(args.id)
    print(json.dumps({"destroyed": args.id}))
    return 0


METADATA_ID_URL = "http://169.254.169.254/metadata/v1/id"


def _self_protect_ids() -> frozenset[str]:
    """Ids the reaper must never destroy: this host, if it can read its own metadata."""
    import urllib.request

    ids = set(filter(None, os.environ.get("AGENT_FLEET_PROTECT_IDS", "").split(",")))
    try:
        with urllib.request.urlopen(METADATA_ID_URL, timeout=2) as resp:
            self_id = resp.read().decode().strip()
            if self_id:
                ids.add(self_id)
    except OSError:
        pass  # not on a droplet; the managed-tag rule still applies
    return frozenset(ids)


def cmd_reap(args) -> int:
    provider = _provider(args.provider)
    handled = reap(provider, dry_run=args.dry_run, protect_ids=_self_protect_ids())
    print(json.dumps({"dry_run": args.dry_run, "handled": handled}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agent-fleet")
    parser.add_argument("--provider", default=os.environ.get("AGENT_FLEET_PROVIDER", "digitalocean"))
    sub = parser.add_subparsers(dest="command", required=True)

    up = sub.add_parser("up", help="create a worker instance")
    up.add_argument("--name", required=True, help="job name: lowercase letters, digits, dashes")
    up.add_argument("--size", default="s-1vcpu-2gb")
    up.add_argument("--region", default="nyc1")
    up.add_argument("--image", default="ubuntu-24-04-x64")
    up.add_argument("--ttl-minutes", type=int, default=60)
    up.add_argument("--ssh-public-key", default=str(DEFAULT_KEY))
    up.set_defaults(func=cmd_up)

    ls = sub.add_parser("list", help="list managed instances")
    ls.set_defaults(func=cmd_list)

    de = sub.add_parser("destroy", help="destroy one instance by id")
    de.add_argument("id")
    de.set_defaults(func=cmd_destroy)

    rp = sub.add_parser("reap", help="destroy managed instances past their deadline")
    rp.add_argument("--dry-run", action="store_true")
    rp.set_defaults(func=cmd_reap)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (DigitalOceanError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
