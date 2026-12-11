# agent-fleet

Spawn short-lived AI worker agents on cloud VMs and talk to them through a mailbox.

> **Status:** early scaffold. Nothing runs yet.

## Design

- **Provider-agnostic core.** Spawn, TTL reaping, and the mailbox only talk to the `Provider` interface in `src/agent_fleet/providers/base.py`.
- **Adapters per cloud.** DigitalOcean first. AWS, Azure, and GCP to follow.
- **Tags are the contract.** Every instance is tagged `managed-by=agent-fleet` and `expires-at`, so the reaper can find orphans on any cloud.
- **Abstract sizes.** Config uses tiers such as `small`. Each adapter maps them to its own machine types.
- **Workers run [pi](https://www.npmjs.com/package/@mariozechner/pi-coding-agent)** (`@mariozechner/pi-coding-agent`, MIT).

## Setup (dev)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp config/example.yaml local/config.yaml   # local/ is git-ignored
```

Credentials come from environment variables only, such as `DIGITALOCEAN_TOKEN`. Never commit them.

## Contributing

Keep it public-safe: no real hostnames, IPs, account IDs, or keys in code, tests, or docs.

## License

MIT. See [LICENSE](LICENSE).
