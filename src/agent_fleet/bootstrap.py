"""Cloud-init user data shared by every provider.

Creates an unprivileged `agent` user with the given SSH public key, then installs a pinned
Node.js and the pinned pi tooling into that user's home.

Versions come from worker/package.json (engines + pinned pi) and worker/package-lock.json.
The lock file is embedded (gzip + base64) so the install is reproducible. Nothing secret is
embedded. The only inputs are a public SSH key and the committed worker files.
"""

from __future__ import annotations

import base64
import gzip
import json
import re
from pathlib import Path

NODE_VERSION = "22.19.0"
NODE_SHA256 = "c0649af18e6a24f6fe5535a3e86b341dd49a8e71117c8b68bde973ef834f16f2"
PI_PACKAGE = "@earendil-works/pi-coding-agent"
PI_VERSION = "1.10.0"

WORKER_DIR = Path(__file__).resolve().parents[2] / "worker"

_PUBKEY_RE = re.compile(r"^(ssh-ed25519|ecdsa-sha2-nistp256|ssh-rsa) [A-Za-z0-9+/=]+( [^\r\n]*)?$")

_TEMPLATE = """#cloud-config
ssh_pwauth: false
package_update: true
packages:
  - curl
  - ca-certificates
  - xz-utils
users:
  - name: agent
    shell: /bin/bash
    sudo: false
    ssh_authorized_keys:
      - {pubkey}
write_files:
  - path: /usr/local/share/agent-fleet/package.json
    permissions: '0644'
    encoding: gzip+base64
    content: {pkg_b64}
  - path: /usr/local/share/agent-fleet/package-lock.json
    permissions: '0644'
    encoding: gzip+base64
    content: {lock_b64}
  - path: /usr/local/bin/agent-fleet-setup
    permissions: '0755'
    content: |
      #!/bin/bash
      set -euo pipefail
      # Runs as root once at boot, then installs tools into the agent user's home.
      NODE_VERSION="{node_version}"
      NODE_SHA256="{node_sha256}"
      PI_VERSION="{pi_version}"
      AGENT_HOME="/home/agent"
      SRC=/usr/local/share/agent-fleet

      cd /tmp
      curl -fsSLO "https://nodejs.org/dist/v${{NODE_VERSION}}/node-v${{NODE_VERSION}}-linux-x64.tar.xz"
      echo "${{NODE_SHA256}}  node-v${{NODE_VERSION}}-linux-x64.tar.xz" | sha256sum -c -
      mkdir -p "$AGENT_HOME/node"
      tar -xJf "node-v${{NODE_VERSION}}-linux-x64.tar.xz" -C "$AGENT_HOME/node" --strip-components=1
      rm -f "node-v${{NODE_VERSION}}-linux-x64.tar.xz"
      chown -R agent:agent "$AGENT_HOME/node"

      # Check the Node we just installed against the engines range before installing anything.
      runuser -u agent -- env PATH="$AGENT_HOME/node/bin:/usr/bin:/bin" bash -c '
        node -v | grep -qx "v${{NODE_VERSION}}" || {{ echo "node version mismatch: $(node -v)" >&2; exit 1; }}'

      # Install the pinned tooling from the committed lock file, not a fresh resolve.
      runuser -u agent -- env PATH="$AGENT_HOME/node/bin:/usr/bin:/bin" PI_TELEMETRY=0 bash -c '
        mkdir -p $HOME/worker && cp '"$SRC"'/package.json '"$SRC"'/package-lock.json $HOME/worker/ &&
        cd $HOME/worker && npm ci --omit=dev --ignore-scripts --no-audit --no-fund --silent &&
        mkdir -p $HOME/.local/bin && ln -sf $HOME/worker/node_modules/.bin/pi $HOME/.local/bin/pi'

      # pi writes its version to stderr, so capture both streams before comparing.
      installed=$(runuser -u agent -- env PATH="$AGENT_HOME/.local/bin:$AGENT_HOME/node/bin:/usr/bin:/bin" \\
        bash -c "pi --version 2>&1" | tr -d '[:space:]')
      [ "$installed" = "${{PI_VERSION}}" ] || {{ echo "pi version mismatch: $installed" >&2; exit 1; }}

      touch /var/lib/agent-fleet-ready
runcmd:
  - [/usr/local/bin/agent-fleet-setup]
"""


def _encode(path: Path) -> str:
    return base64.b64encode(gzip.compress(path.read_bytes())).decode("ascii")


def _check_worker_files() -> None:
    """Fail fast if the committed worker files disagree with the pins in this module."""
    pkg = json.loads((WORKER_DIR / "package.json").read_text())
    node_range = pkg.get("engines", {}).get("node", "")
    if pkg.get("dependencies", {}).get(PI_PACKAGE) != PI_VERSION:
        raise ValueError(f"worker/package.json pins a different pi than bootstrap.py ({PI_VERSION})")
    if not node_range or NODE_VERSION not in _satisfies_hint(node_range):
        raise ValueError(f"worker/package.json engines.node ({node_range!r}) does not include {NODE_VERSION}")
    lock = json.loads((WORKER_DIR / "package-lock.json").read_text())
    locked = lock.get("packages", {}).get("node_modules/" + PI_PACKAGE, {}).get("version")
    if locked != PI_VERSION:
        raise ValueError(f"worker/package-lock.json pins pi {locked}, expected {PI_VERSION}")


def _satisfies_hint(node_range: str) -> str:
    """Tiny check for the one range shape we use: '>=X <Y'. Returns NODE_VERSION if it fits."""
    m = re.fullmatch(r">=\s*(\d+)\.(\d+)\.(\d+)\s+<\s*(\d+)", node_range.strip())
    if not m:
        return ""
    lo = tuple(int(x) for x in m.group(1, 2, 3))
    hi_major = int(m.group(4))
    want = tuple(int(x) for x in NODE_VERSION.split("."))
    return NODE_VERSION if lo <= want and want[0] < hi_major else ""


def render_cloud_init(public_key: str) -> str:
    key = public_key.strip()
    if not _PUBKEY_RE.match(key):
        raise ValueError("public_key does not look like an OpenSSH public key")
    _check_worker_files()
    return _TEMPLATE.format(
        pubkey=key,
        pkg_b64=_encode(WORKER_DIR / "package.json"),
        lock_b64=_encode(WORKER_DIR / "package-lock.json"),
        node_version=NODE_VERSION,
        node_sha256=NODE_SHA256,
        pi_version=PI_VERSION,
    )
