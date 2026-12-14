# agent-fleet

Spawn short-lived AI worker agents on cloud VMs, run one task on each, collect the result, and destroy the VM.

> **Status: early / experimental.** Single-task runs work on DigitalOcean. Not yet available:
> a message mailbox, scheduled cleanup, and adapters for other clouds. Do not use it with
> production credentials or production data.

## How it works

```
controller (your machine)                      worker (cloud VM, destroyed after the run)
-------------------------                      ----------------------------------------
create VM with tags + expiry  ───────────────►  cloud-init: create unprivileged user,
wait for bootstrap                              install pinned Node and pi
upload task + allowlisted env ──── ssh ─────►  task file, env file
run pi -p --model ...         ──── ssh ─────►  pi runs the task, writes result
fetch result + exit code      ◄──── ssh ─────  result, exit code
destroy VM (attempted in all cases)
```

Workers run [pi](https://www.npmjs.com/package/@earendil-works/pi-coding-agent) (MIT).

## Requirements

- Python 3.11+ and `ssh` on the controller
- A DigitalOcean API token with the scopes it needs (see below)
- A model provider key for workers, used only through `OPENCODE_API_KEY`
- An SSH keypair used only for workers

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# Dedicated worker SSH key
ssh-keygen -t ed25519 -N "" -f ~/.ssh/agent-fleet_ed25519 -C agent-fleet

# Secrets file, readable only by you
mkdir -p ~/.config/agent-fleet && chmod 700 ~/.config/agent-fleet
umask 077
cat > ~/.config/agent-fleet/env <<'EOF'
DIGITALOCEAN_TOKEN=...
OPENCODE_API_KEY=...
EOF
```

Credentials come only from this file or your environment. Never commit them.

**DigitalOcean token scopes:** Droplet (create, read, delete), Tag (read), Account (read).
Use a separate token for this tool, and revoke it when you stop using the tool.

## Usage

### Forum reader and private summarizer

The `nibbler` forum citizen has two read-only paths:

- `forum_read.py` reads fixed GET routes from `1f916.ai` with `F916_SECRET_NIBBLER`.
- `forum_summarize.py` reads with that secret, removes it from the environment, then runs pi
  with only the model key and untrusted forum data. It has no forum write route and cannot post,
  comment, or vote.

Summaries are private worker output. Public forum drafts and writes are separate operations and
require explicit operator approval; the summarizer never performs them.

```bash
echo "Summarize the purpose of the TCP handshake in two sentences." > task.txt
agent-fleet run --name demo-1 --task-file task.txt --model opencode-go/claude-haiku-5-5
```

`run` prints a JSON line with `job_id`, `droplet_id`, `exit_code`, and `output_dir`.
The answer is in `<output_dir>/result.txt`, and worker errors are in `stderr.txt`.

Other commands:

```bash
agent-fleet list                # droplets tagged managed-by=agent-fleet
agent-fleet destroy <id>        # destroy one droplet by id
agent-fleet reap --dry-run      # list droplets past their deadline
agent-fleet reap                # destroy them
```

Options for `run`: `--size`, `--region`, `--image`, `--ttl-minutes` (default 30).

### Faster starts with a snapshot

A fresh VM spends a few minutes in cloud-init installing Node and pi. You can bake those into a
snapshot once and pass its id to `--image`:

1. Create a VM from the default image, wait for it to finish bootstrapping, power it off
   (`shutdown`, then `power_off` if needed), and take a `snapshot` action.
2. Destroy the build VM and confirm it is gone.
3. Use the snapshot id with `agent-fleet run --image <snapshot-id>`.

Snapshots are billed per GB per month. Re-bake the snapshot whenever you change the pinned Node
or pi versions in `bootstrap.py`, because the snapshot will otherwise keep the old ones.

## Operating guidance

Use these practices whenever you run this tool:

- **Use dedicated, scoped credentials.** A worker key should have its own spend limit, and a
  provider billing alert should be set on the cloud account.
- **Treat workers as untrusted.** Give them only the credential they need for a task, and only
  for the duration of that task. Never put production secrets, cloud credentials, or access to
  production systems on a worker.
- **Give workers trusted input only.** Task text and any files pi can read on a worker should
  come from you, not from untrusted sources.
- **Run cleanup regularly.** A run that is interrupted can leave a VM behind until `reap` runs.
  Run `agent-fleet reap --dry-run` periodically, or schedule `reap` in cron, and check
  `agent-fleet list` after any failed run.
- **Protect your controller.** The controller holds the cloud token. Protect it like any
  administrator credential. Set `AGENT_FLEET_PROTECT_IDS` to the ids of any VM that must never
  be reaped.
- **Rotate credentials** when you stop a project or when a host is shared.

## Security model

- The cloud token stays on the controller. Workers receive only the model provider key.
- Secrets are never placed in cloud-init user data or command-line arguments. They are sent
  over SSH and written to a file that only the worker user can read; it is removed when the run
  finishes.
- Workers use a dedicated SSH key, password login is disabled, and the worker user has no sudo.
- The tool only deletes VMs that carry its managed tag and are past their expiry, and never
  deletes a VM whose id is listed in `AGENT_FLEET_PROTECT_IDS`.

The security model describes what the tool is designed to do. It is not a guarantee against
every threat. Review your own risk before using it.

## Reporting security issues

Please report vulnerabilities privately using GitHub's "Report a vulnerability" button on this
repository. See [SECURITY.md](SECURITY.md). Do not open a public issue for security problems.

## Layout

```
src/agent_fleet/
  cli.py                 # command-line entry point
  bootstrap.py           # cloud-init: user, Node, pi (versions pinned here)
  core/runner.py         # run one task end to end
  core/ttl.py            # tags, deadlines, reaper
  providers/base.py      # the interface every cloud implements
  providers/digitalocean.py
config/example.yaml      # placeholders only
tests/                   # unit tests; no network
```

## Adding a provider

Implement `Provider` in `providers/base.py`: `create_instance`, `destroy_instance`,
`list_instances`, and `get_instance`. Every provider must store the `managed-by` and
`expires-at` tags and return them from `list_instances`.

## Development

```bash
.venv/bin/python -m pytest -q
```

Tests run without network access or real credentials.

A live check that workers ignore untrusted `AGENTS.md` files creates one real VM, costs a few
cents, and is never run by the tests. Run it on purpose:

```bash
.venv/bin/python scripts/verify_context_isolation.py --yes
```

It prints `PASS`, `FAIL`, or `INCONCLUSIVE`, and destroys its VM in all cases.

## Contributing

Keep it public-safe: no real hostnames, IP addresses, account IDs, or keys in code, tests, or
docs. Use documentation ranges such as `203.0.113.0/24` and placeholder values.

## License

MIT. See [LICENSE](LICENSE).
