"""Run one task on a short-lived worker: create, ship task, run pi, collect output, destroy.

Secrets rules:
  * Only the variables named in `forward_env` are sent to the worker. Anything else in the
    controller's env file (for example the cloud provider token) never leaves this machine.
  * Forwarded values travel over SSH stdin into a 0600 file on the worker, which is removed
    after pi exits. They are never placed in argv, cloud-init user data, or the task file.
  * The droplet is destroyed in a `finally` block. If that fails, the error names the id so
    the TTL reaper can catch it.
"""

from __future__ import annotations

import re
import shlex
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from ..bootstrap import render_cloud_init
from ..providers.base import Provider
from .teardown import TeardownError, destroy_and_confirm
from .ttl import build_tags, make_job_id

_MODEL_RE = re.compile(r"^[A-Za-z0-9._/:-]{1,120}$")
_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
DEFAULT_FORWARD_ENV = ("OPENCODE_API_KEY",)
RESEARCH_FORWARD_ENV = ("TAVILY_API_KEY",)
REMOTE_JOB_DIR = "job"


class RunError(RuntimeError):
    pass


class SshTimeout(RunError):
    """An ssh command did not finish in time."""


@dataclass(frozen=True)
class RunResult:
    job_id: str
    droplet_id: str
    exit_code: int | None
    output: str
    stderr: str
    output_dir: Path


def parse_env_file(text: str) -> dict[str, str]:
    """Parse KEY=VALUE lines. Ignores comments and blank lines; strips one layer of quotes."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key] = value
    return out


def select_forwarded_env(env: dict[str, str], forward_env: tuple[str, ...]) -> dict[str, str]:
    """Return only the requested, valid variable names that are set."""
    selected: dict[str, str] = {}
    for name in forward_env:
        if not _ENV_NAME_RE.match(name):
            raise RunError(f"invalid env var name to forward: {name!r}")
        if env.get(name):
            selected[name] = env[name]
    return selected


def render_env_file(values: dict[str, str]) -> str:
    return "".join(f"{k}={shlex.quote(v)}\n" for k, v in values.items())


# Extensions that research jobs may use. Paths are fixed on the worker, set by bootstrap.py.
WEB_SEARCH_EXTENSION = "$HOME/.local/share/agent-fleet/extensions/web-search/index.js"
WEB_FETCH_EXTENSION = "$HOME/.local/share/agent-fleet/extensions/web-fetch/index.js"


def render_remote_script(model: str, timeout_seconds: int = 600, research: bool = False) -> str:
    """Script that runs on the worker. It contains no secrets; keys come from the env file.

    Normal jobs keep pi's built-in tools and do not load extensions, as before.
    Research jobs turn off the built-in tools (no bash, no file writes) and load only the
    web extensions. The task goes to pi on stdin, not as an argument: Linux limits one argument to
    128 KiB, and pi would read a task starting with "-" or "@" as an option or a file name.
    """
    if not _MODEL_RE.match(model):
        raise RunError("model name contains unexpected characters")
    if not 1 <= timeout_seconds <= 3600:
        raise RunError("timeout_seconds must be between 1 and 3600")
    if research:
        tool_flags = (
            f'--no-builtin-tools --no-extensions -e "{WEB_SEARCH_EXTENSION}" -e "{WEB_FETCH_EXTENSION}" '
            f'--tools web_search,web_fetch'
        )
    else:
        tool_flags = ""
    return f"""#!/bin/bash
export PATH="$HOME/.local/bin:$HOME/node/bin:$PATH" PI_TELEMETRY=0
cd "$HOME/{REMOTE_JOB_DIR}" || exit 1
set -a; . ./env; set +a
# --no-context-files: do not load AGENTS.md / CLAUDE.md from the working directory.
# Those files are untrusted input on a worker. --no-prompt-templates likewise stops template discovery.
timeout {timeout_seconds} pi -p --no-context-files --no-prompt-templates {tool_flags} --model {shlex.quote(model)} < task.txt > result.txt 2> stderr.txt
echo $? > exit_code
rm -f env
"""


def _ssh(host: str, key_path: str, known_hosts: str, command: str,
         stdin: bytes | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    args = [
        "ssh", "-i", key_path,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=10",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", f"UserKnownHostsFile={known_hosts}",
        f"agent@{host}", command,
    ]
    try:
        return subprocess.run(args, input=stdin, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise SshTimeout(f"ssh to the worker timed out after {timeout}s") from None


def _wait_for_ip(provider: Provider, droplet_id: str, timeout_seconds: int) -> str:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        inst = provider.get_instance(droplet_id)
        if inst.status == "active" and inst.public_ip:
            return inst.public_ip
        time.sleep(5)
    raise RunError(f"droplet {droplet_id} did not become active in time")


def _wait_for_ready(host: str, key_path: str, known_hosts: str, timeout_seconds: int) -> None:
    """Wait until SSH answers and the worker reports ready.

    A fresh VM (or one booted from a snapshot) can refuse or time out SSH for a while. Those
    failures are retried. Only an explicit cloud-init error is treated as fatal.
    """
    deadline = time.time() + timeout_seconds
    probe = "cloud-init status 2>/dev/null | head -1; test -f /var/lib/agent-fleet-ready && echo READY"
    while time.time() < deadline:
        try:
            r = _ssh(host, key_path, known_hosts, probe, timeout=30)
            out = r.stdout.decode(errors="replace")
            if "status: error" in out:
                raise RunError("bootstrap failed on worker (cloud-init status: error)")
            if r.returncode == 0 and "status: done" in out and "READY" in out:
                return
        except SshTimeout:
            pass
        time.sleep(10)
    raise RunError("worker bootstrap did not finish in time")


def _check(r: subprocess.CompletedProcess, what: str) -> bytes:
    if r.returncode != 0:
        raise RunError(f"{what} failed (ssh exit {r.returncode})")
    return r.stdout


class ManifestError(RuntimeError):
    """The worker's recorded versions do not match what the controller expects."""


def check_worker_manifest(host: str, key_path: str, known_hosts: str) -> dict:
    """Read /var/lib/agent-fleet/manifest.json from the worker and compare it to bootstrap.py.

    Raises ManifestError on a mismatch or if the manifest is missing. The worker is not
    trusted to report its own versions accurately. This only catches drift and stale images.
    """
    import json as _json

    from ..bootstrap import NODE_VERSION, PI_VERSION

    r = _ssh(host, key_path, known_hosts, "cat /var/lib/agent-fleet/manifest.json", timeout=60)
    if r.returncode != 0:
        raise ManifestError("worker has no manifest; the image was not built by this bootstrap")
    try:
        m = _json.loads(r.stdout.decode(errors="replace"))
    except ValueError:
        raise ManifestError("worker manifest is not valid JSON") from None
    problems = []
    if m.get("node") != f"v{NODE_VERSION}":
        problems.append(f"node {m.get('node')!r} != v{NODE_VERSION}")
    if m.get("pi") != PI_VERSION:
        problems.append(f"pi {m.get('pi')!r} != {PI_VERSION}")
    if problems:
        raise ManifestError("worker versions do not match: " + "; ".join(problems))
    return m


def run_task(
    provider: Provider,
    *,
    job_name: str,
    task: str,
    model: str,
    env: dict[str, str],
    ssh_key_path: str,
    output_root: Path,
    known_hosts: str | None = None,
    size: str = "s-1vcpu-2gb",
    region: str = "nyc1",
    image: str = "ubuntu-24-04-x64",
    ttl_minutes: int = 30,
    forward_env: tuple[str, ...] = DEFAULT_FORWARD_ENV,
    boot_timeout_seconds: int = 900,
    run_timeout_seconds: int = 600,
    research: bool = False,
) -> RunResult:
    job_id = make_job_id(job_name)
    if not task.strip():
        raise RunError("task is empty")
    pubkey = Path(ssh_key_path + ".pub").expanduser().read_text()
    # Research jobs also get the search key, and only that. Normal jobs never see it.
    if research and tuple(forward_env) == DEFAULT_FORWARD_ENV:
        forward_env = DEFAULT_FORWARD_ENV + RESEARCH_FORWARD_ENV
    forwarded = select_forwarded_env(env, forward_env)
    script = render_remote_script(model, run_timeout_seconds, research=research)

    # Clouds reuse IP addresses. A known_hosts file kept between runs would hold a dead VM's key
    # and make ssh refuse the new VM, so by default each run starts with an empty one. The key
    # seen on first contact is still pinned for the rest of the run.
    tmp = tempfile.TemporaryDirectory(prefix="agent-fleet-", ignore_cleanup_errors=True)
    kh = str(Path(known_hosts).expanduser()) if known_hosts else str(Path(tmp.name) / "known_hosts")

    try:
        inst = provider.create_instance(
            name=job_id,
            size=size,
            region=region,
            image=image,
            user_data=render_cloud_init(pubkey),
            tags=build_tags(job_id, ttl_minutes),
            ssh_key_ids=[],
        )
    except BaseException:
        tmp.cleanup()  # the main try below, which normally does this, is never reached
        raise
    droplet_id = inst.id
    key_path = str(Path(ssh_key_path).expanduser())
    out_dir = output_root.expanduser() / job_id
    saved = False
    try:
        host = _wait_for_ip(provider, droplet_id, boot_timeout_seconds)
        _wait_for_ready(host, key_path, kh, boot_timeout_seconds)
        check_worker_manifest(host, key_path, kh)

        _check(_ssh(host, key_path, kh, f"mkdir -p ~/{REMOTE_JOB_DIR} && chmod 700 ~/{REMOTE_JOB_DIR}"), "create job dir")
        _check(_ssh(host, key_path, kh, f"cat > ~/{REMOTE_JOB_DIR}/task.txt", stdin=task.encode()), "upload task")
        _check(_ssh(host, key_path, kh, f"umask 077; cat > ~/{REMOTE_JOB_DIR}/env",
                    stdin=render_env_file(forwarded).encode()), "upload env")
        _check(_ssh(host, key_path, kh, f"cat > ~/{REMOTE_JOB_DIR}/run.sh && chmod 700 ~/{REMOTE_JOB_DIR}/run.sh",
                    stdin=script.encode()), "upload run script")
        _check(_ssh(host, key_path, kh, f"bash ~/{REMOTE_JOB_DIR}/run.sh",
                    timeout=run_timeout_seconds + 60), "run pi")

        output = _check(_ssh(host, key_path, kh, f"cat ~/{REMOTE_JOB_DIR}/result.txt 2>/dev/null"), "fetch result").decode(errors="replace")
        # Save each piece as it arrives, so a later failure (even in teardown) cannot lose it.
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "result.txt").write_text(output)
        saved = True
        stderr = _check(_ssh(host, key_path, kh, f"tail -c 4000 ~/{REMOTE_JOB_DIR}/stderr.txt 2>/dev/null"), "fetch stderr").decode(errors="replace")
        (out_dir / "stderr.txt").write_text(stderr)
        code_raw = _check(_ssh(host, key_path, kh, f"cat ~/{REMOTE_JOB_DIR}/exit_code 2>/dev/null"), "fetch exit code").decode().strip()
        exit_code = int(code_raw) if code_raw.isdigit() else None
    finally:
        try:
            destroy_and_confirm(provider, droplet_id)
        except TeardownError as exc:  # report the id so the reaper can finish the job
            where = f" (the result was saved in {out_dir})" if saved else ""
            raise RunError(
                f"FAILED to confirm droplet {droplet_id} is destroyed; run `agent-fleet reap`: {exc}{where}"
            ) from None
        finally:
            tmp.cleanup()

    return RunResult(job_id, droplet_id, exit_code, output, stderr, out_dir)
