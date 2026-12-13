"""Cloud-init user data shared by every provider.

Creates an unprivileged `agent` user with the given SSH public key, then installs a pinned
Node.js and a pinned pi version into that user's home. Nothing secret is embedded here.
The only input is a public SSH key. The worker LLM key is delivered separately.
"""

from __future__ import annotations

import re

NODE_VERSION = "22.19.0"
NODE_SHA256 = "c0649af18e6a24f6fe5535a3e86b341dd49a8e71117c8b68bde973ef834f16f2"
# pi 1.10.0 is the current, MIT-licensed package (renamed from @mariozechner/pi-coding-agent).
# Older builds omit the x-opencode-session header, which OpenCode Go requires.
PI_PACKAGE = "@earendil-works/pi-coding-agent"
PI_VERSION = "1.10.0"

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
  - path: /usr/local/bin/agent-fleet-setup
    permissions: '0755'
    content: |
      #!/bin/bash
      set -euo pipefail
      # Runs as root once at boot, then installs tools into the agent user's home.
      NODE_VERSION="{node_version}"
      NODE_SHA256="{node_sha256}"
      PI_PACKAGE="{pi_package}"
      PI_VERSION="{pi_version}"
      AGENT_HOME="/home/agent"

      cd /tmp
      curl -fsSLO "https://nodejs.org/dist/v${{NODE_VERSION}}/node-v${{NODE_VERSION}}-linux-x64.tar.xz"
      echo "${{NODE_SHA256}}  node-v${{NODE_VERSION}}-linux-x64.tar.xz" | sha256sum -c -
      mkdir -p "$AGENT_HOME/node"
      tar -xJf "node-v${{NODE_VERSION}}-linux-x64.tar.xz" -C "$AGENT_HOME/node" --strip-components=1
      rm -f "node-v${{NODE_VERSION}}-linux-x64.tar.xz"
      chown -R agent:agent "$AGENT_HOME/node"

      # Install pi as the agent user, with telemetry off and a pinned version.
      runuser -u agent -- env PATH="$AGENT_HOME/node/bin:/usr/bin:/bin" PI_TELEMETRY=0 \\
        bash -c "npm install -g --prefix \\$HOME/.local ${{PI_PACKAGE}}@${{PI_VERSION}} --silent"
      # pi writes its version to stderr, so capture both streams before comparing.
      installed=$(runuser -u agent -- env PATH="$AGENT_HOME/.local/bin:$AGENT_HOME/node/bin:/usr/bin:/bin" \\
        bash -c "pi --version 2>&1" | tr -d '[:space:]')
      [ "$installed" = "${{PI_VERSION}}" ] || {{ echo "pi version mismatch: $installed" >&2; exit 1; }}

      touch /var/lib/agent-fleet-ready
runcmd:
  - [/usr/local/bin/agent-fleet-setup]
"""


def render_cloud_init(public_key: str) -> str:
    key = public_key.strip()
    if not _PUBKEY_RE.match(key):
        raise ValueError("public_key does not look like an OpenSSH public key")
    return _TEMPLATE.format(
        pubkey=key,
        node_version=NODE_VERSION,
        node_sha256=NODE_SHA256,
        pi_package=PI_PACKAGE,
        pi_version=PI_VERSION,
    )
