# agent-fleet

Spawn short-lived AI worker agents on cloud VMs, run a task on each, collect the result, and destroy the VM.

> **Status: early.** One task per worker works end to end on DigitalOcean. There is no mailbox,
> no scheduled reaper, and no AWS, Azure, or GCP adapter yet.

## How it works

```
controller (your machine)                      worker (cloud VM, deleted after the run)
-------------------------                      ----------------------------------------
create VM with tags + expiry  ───────────────►  cloud-init: create `agent` user, install
wait for bootstrap                              Node 22.19.0 + pi 1.10.0 (checksum-pinned)
upload task + allowlisted env  ──── ssh ─────►  task.txt, env (0600)
run pi -p --model ...          ──── ssh ─────►  pi reads task, writes result.txt
fetch result + exit code       ◄──── ssh ─────  result.txt, exit_code
destroy VM (always, in finally)
```

Workers run [pi](https://www.npmjs.com/package/@earendil-works/pi-coding-agent) (MIT).

## Requirements

- Python 3.11+ on the controller
- `ssh` on the controller
- A DigitalOcean API token with **Droplet** (create, read, delete) and **Tag** (read) scopes
- An LLM provider key for the workers, passed through `OPENCODE_API_KEY`
- An SSH keypair dedicated to workers

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# Dedicated worker SSH key (never reused for other purposes)
ssh-keygen -t ed25519 -N "" -f ~/.ssh/agent-fleet_ed25519 -C agent-fleet

# Secrets file, readable only by you
mkdir -p ~/.config/agent-fleet && chmod 700 ~/.config/agent-fleet
umask 077
cat > ~/.config/agent-fleet/env <<'EOF'
DIGITALOCEAN_TOKEN=dop_v1_...
OPENCODE_API_KEY=...
EOF
```

Credentials come only from this file or your environment. They are never stored in the repo.

## Usage

Run one task on a fresh worker:

```bash
echo "Summarize the purpose of the TCP handshake in two sentences." > task.txt
agent-fleet run --name demo-1 --task-file task.txt --model opencode-go/claude-haiku-5-5
```

The command prints a JSON line with `job_id`, `droplet_id`, `exit_code`, and `output_dir`.
The result is in `<output_dir>/result.txt`, and worker errors are in `stderr.txt`.

Other commands:

```bash
agent-fleet list                # droplets tagged managed-by=agent-fleet
agent-fleet destroy <id>        # destroy one droplet by id
agent-fleet reap --dry-run      # show droplets past their deadline
agent-fleet reap                # destroy them
```

Useful options for `run`: `--size`, `--region`, `--image`, `--ttl-minutes` (default 30).

## Security model

- **Least privilege per side.** The provider token stays on the controller. Workers receive only
  `OPENCODE_API_KEY`, and only when a task runs.
- **Secrets never go in cloud-init or argv.** Forwarded values travel over SSH stdin into a
  mode-0600 file on the worker, which is deleted after pi exits. Note that while pi runs, the key
  is visible to processes on that worker.
- **Dedicated SSH key.** Workers accept only the worker key, password login is off, and the
  worker user has no sudo.
- **Host keys are trusted on first use.** Each run uses a fresh known-hosts file with
  `accept-new`. That's normal for throwaway VMs, but it is not verified against anything.
- **Teardown on failure.** The VM is destroyed in a `finally` block. If destroy fails, the error
  names the droplet id so you can run `reap` or delete it by hand.
- **Self-protection for the reaper.** `reap` skips any instance without the `managed-by`
  tag and any id in `AGENT_FLEET_PROTECT_IDS`. On a droplet, it also skips the host's own id.
- **Budget.** Use a provider billing alert, and a separate worker key with its own spend limit.

## Reaper

`reap` is a backstop for runs that crash before teardown. It is not scheduled. Run it by hand
or from cron if you want it. Every managed instance has an `expires-at` tag. An unreadable or
missing deadline counts as expired.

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
`list_instances`, and `get_instance`. Tags are how the reaper finds managed instances, so every
provider must store the `managed-by` and `expires-at` tags and return them from `list_instances`.

## Development

```bash
.venv/bin/python -m pytest -q
```

Tests run without network access or real credentials.

## Contributing

Keep it public-safe: no real hostnames, IPs, account IDs, or keys in code, tests, or docs.
Report security issues as described in [SECURITY.md](SECURITY.md).

## License

MIT. See [LICENSE](LICENSE).
