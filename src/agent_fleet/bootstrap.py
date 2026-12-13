"""Cloud-init user data shared by every provider. Installs an SSH key and creates a worker user.

Secrets never go in user data. The only input is a public SSH key.
"""

from __future__ import annotations

import re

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
runcmd:
  - [touch, /var/lib/agent-fleet-ready]
"""


def render_cloud_init(public_key: str) -> str:
    key = public_key.strip()
    if not _PUBKEY_RE.match(key):
        raise ValueError("public_key does not look like an OpenSSH public key")
    return _TEMPLATE.format(pubkey=key)
