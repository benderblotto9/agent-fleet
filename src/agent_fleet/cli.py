"""Command-line entry point: create, list, destroy, and reap worker instances."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .bootstrap import render_cloud_init
from .core.teardown import destroy_and_confirm
from .core.ttl import MANAGED_KEY, MANAGED_TAG, MANAGED_VALUE, ReapError, build_tags, reap
from .providers.base import InstanceNotFound
from .providers.digitalocean import DigitalOceanError, DigitalOceanProvider

DEFAULT_KEY = Path("~/.ssh/agent-fleet_ed25519.pub").expanduser()


def _provider(name: str, settings: dict[str, str]):
    """Build the adapter. A token in the process environment wins over the env file."""
    if name == "digitalocean":
        return DigitalOceanProvider(
            token=os.environ.get("DIGITALOCEAN_TOKEN") or settings.get("DIGITALOCEAN_TOKEN")
        )
    raise SystemExit(f"unknown provider: {name}")


def _env_file_path(explicit: str | None = None) -> Path:
    """The env file to use: --env-file, else AGENT_FLEET_ENV_FILE, else the default path."""
    path = explicit or os.environ.get("AGENT_FLEET_ENV_FILE") or "~/.config/agent-fleet/env"
    return Path(path).expanduser()


def _load_env_settings() -> dict[str, str]:
    """Read the env file. Returns {} if absent."""
    from .core.runner import parse_env_file

    path = _env_file_path()
    if not path.exists():
        return {}
    return parse_env_file(path.read_text())


def cmd_up(args) -> int:
    from .core.image import resolve_image

    settings = _load_env_settings()
    provider = _provider(args.provider, settings)
    pubkey = Path(args.ssh_public_key).expanduser().read_text()
    image = resolve_image(args.image, settings)
    tags = build_tags(args.name, args.ttl_minutes)
    inst = provider.create_instance(
        name=f"{args.name}",
        size=args.size,
        region=args.region,
        image=image,
        user_data=render_cloud_init(pubkey),
        tags=tags,
        ssh_key_ids=[],
    )
    print(json.dumps({"id": inst.id, "name": inst.name, "status": inst.status, "expires_at": tags["expires-at"]}))
    return 0


def cmd_list(args) -> int:
    provider = _provider(args.provider, _load_env_settings())
    for inst in provider.list_instances(MANAGED_TAG):
        print(json.dumps({"id": inst.id, "name": inst.name, "ip": inst.public_ip, "status": inst.status, "tags": inst.tags}))
    return 0


def cmd_destroy(args) -> int:
    """Destroy one instance, but only if this tool manages it and it is not protected."""
    settings = _load_env_settings()
    provider = _provider(args.provider, settings)
    if args.id in _protect_ids(settings):
        raise RuntimeError(f"refusing to destroy {args.id}: it is a protected id")
    try:
        inst = provider.get_instance(args.id)
    except InstanceNotFound:
        raise RuntimeError(f"no instance with id {args.id}") from None
    if inst.tags.get(MANAGED_KEY) != MANAGED_VALUE:
        raise RuntimeError(f"refusing to destroy {args.id}: it is not tagged {MANAGED_TAG}")
    destroy_and_confirm(provider, args.id)
    print(json.dumps({"destroyed": args.id}))
    return 0


METADATA_ID_URL = "http://169.254.169.254/metadata/v1/id"


def _protect_ids(settings: dict[str, str]) -> frozenset[str]:
    """Ids that must never be destroyed.

    Combines AGENT_FLEET_PROTECT_IDS from the process environment and from the env file, plus
    this host's own id if it can read its own metadata.
    """
    import urllib.request

    ids: set[str] = set()
    for source in (os.environ, settings):
        ids.update(i.strip() for i in source.get("AGENT_FLEET_PROTECT_IDS", "").split(",") if i.strip())
    try:
        with urllib.request.urlopen(METADATA_ID_URL, timeout=2) as resp:
            self_id = resp.read().decode().strip()
            if self_id:
                ids.add(self_id)
    except OSError:
        pass  # not on a droplet; the managed-tag rule still applies
    return frozenset(ids)


def cmd_reap(args) -> int:
    settings = _load_env_settings()
    provider = _provider(args.provider, settings)
    try:
        handled = reap(provider, dry_run=args.dry_run, protect_ids=_protect_ids(settings))
    except ReapError as exc:
        # Still report what was destroyed, then fail with the ids that were not.
        print(json.dumps({"dry_run": args.dry_run, "handled": exc.handled, "failed": sorted(exc.failed)}))
        raise
    print(json.dumps({"dry_run": args.dry_run, "handled": handled}))
    return 0


def cmd_run(args) -> int:
    from pathlib import Path as _P

    from .core.runner import RunError, parse_env_file, run_task

    task_text = _P(args.task_file).expanduser().read_text() if args.task_file else sys.stdin.read()
    env_path = _env_file_path(args.env_file)
    if not env_path.exists():
        raise SystemExit(f"env file not found: {env_path}")
    env = parse_env_file(env_path.read_text())
    provider = _provider(args.provider, env)
    from .core.image import resolve_image

    image = resolve_image(args.image, env)
    result = run_task(
        provider,
        job_name=args.name,
        task=task_text,
        model=args.model,
        env=env,
        ssh_key_path=args.ssh_key,
        known_hosts=args.known_hosts,
        output_root=_P(args.output_dir),
        size=args.size,
        region=args.region,
        image=image,
        ttl_minutes=args.ttl_minutes,
        research=args.research,
    )
    print(json.dumps({
        "job_id": result.job_id,
        "droplet_id": result.droplet_id,
        "exit_code": result.exit_code,
        "output_dir": str(result.output_dir),
    }))
    if result.exit_code:
        print(f"worker exited {result.exit_code}; see {result.output_dir}/stderr.txt", file=sys.stderr)
    return 0 if result.exit_code == 0 else 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agent-fleet")
    parser.add_argument("--provider", default=os.environ.get("AGENT_FLEET_PROVIDER", "digitalocean"))
    sub = parser.add_subparsers(dest="command", required=True)

    up = sub.add_parser("up", help="create a worker instance")
    up.add_argument("--name", required=True, help="job name: lowercase letters, digits, dashes")
    up.add_argument("--size", default="s-1vcpu-2gb")
    up.add_argument("--region", default="nyc1")
    up.add_argument("--image", default=None, help="defaults to AGENT_FLEET_IMAGE, else the stock Ubuntu image")
    up.add_argument("--ttl-minutes", type=int, default=60)
    up.add_argument("--ssh-public-key", default=str(DEFAULT_KEY))
    up.set_defaults(func=cmd_up)

    ls = sub.add_parser("list", help="list managed instances")
    ls.set_defaults(func=cmd_list)

    de = sub.add_parser("destroy", help="destroy one managed instance by id")
    de.add_argument("id")
    de.set_defaults(func=cmd_destroy)

    rp = sub.add_parser("reap", help="destroy managed instances past their deadline")
    rp.add_argument("--dry-run", action="store_true")
    rp.set_defaults(func=cmd_reap)

    rn = sub.add_parser("run", help="run one task on a fresh worker and destroy it")
    rn.add_argument("--name", required=True, help="job name: lowercase letters, digits, dashes")
    rn.add_argument("--task-file", help="file with the task text; reads stdin if omitted")
    rn.add_argument("--model", default="opencode-go/claude-haiku-5-5")
    rn.add_argument("--env-file", default=None,
                    help="defaults to AGENT_FLEET_ENV_FILE, else ~/.config/agent-fleet/env; only OPENCODE_API_KEY is sent to the worker, plus TAVILY_API_KEY with --research")
    rn.add_argument("--ssh-key", default="~/.ssh/agent-fleet_ed25519")
    rn.add_argument("--known-hosts", default=None,
                    help="known_hosts file to use; defaults to a fresh temporary file for each run")
    rn.add_argument("--output-dir", default="~/.local/share/agent-fleet/runs")
    rn.add_argument("--size", default="s-1vcpu-2gb")
    rn.add_argument("--region", default="nyc1")
    rn.add_argument("--image", default=None, help="defaults to AGENT_FLEET_IMAGE, else the stock Ubuntu image")
    rn.add_argument("--ttl-minutes", type=int, default=30)
    rn.add_argument("--research", action="store_true",
                    help="research job: web_search and web_fetch only, no shell or file tools; gets TAVILY_API_KEY")
    rn.set_defaults(func=cmd_run)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (DigitalOceanError, ValueError, OSError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
