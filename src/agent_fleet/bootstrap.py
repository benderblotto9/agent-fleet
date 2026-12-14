"""Cloud-init user data shared by every provider.

Creates an unprivileged `agent` user with the given SSH public key, then installs a pinned
Node.js and the pinned pi tooling into that user's home.

The setup logic lives in real scripts under worker/ (root-setup.sh and user-install.sh), not
inside YAML, so each can be syntax-checked and tested on its own. They are embedded here as
gzip + base64, together with worker/package.json, worker/package-lock.json and worker/.npmrc.
Nothing secret is embedded. The only per-droplet input is a public SSH key.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import re
from pathlib import Path

NODE_VERSION = "22.19.0"
NODE_SHA256 = "c0649af18e6a24f6fe5535a3e86b341dd49a8e71117c8b68bde973ef834f16f2"
PI_PACKAGE = "@earendil-works/pi-coding-agent"
PI_VERSION = "1.10.0"

WORKER_DIR = Path(__file__).resolve().parents[2] / "worker"
EXT_DIR = WORKER_DIR / "extensions"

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
    encoding: gzip+base64
    content: {root_setup}
  - path: /usr/local/share/agent-fleet/user-install.sh
    permissions: '0644'
    encoding: gzip+base64
    content: {user_install}
  - path: /usr/local/share/agent-fleet/package.json
    permissions: '0644'
    encoding: gzip+base64
    content: {package_json}
  - path: /usr/local/share/agent-fleet/package-lock.json
    permissions: '0644'
    encoding: gzip+base64
    content: {package_lock}
  - path: /usr/local/share/agent-fleet/.npmrc
    permissions: '0644'
    encoding: gzip+base64
    content: {npmrc}
  - path: /usr/local/share/agent-fleet/extensions/web-search/index.js
    permissions: '0644'
    encoding: gzip+base64
    content: {web_search_js}
  - path: /usr/local/share/agent-fleet/extensions/web-search/package.json
    permissions: '0644'
    encoding: gzip+base64
    content: {web_search_pkg}
  - path: /usr/local/share/agent-fleet/extensions/web-fetch/index.js
    permissions: '0644'
    encoding: gzip+base64
    content: {web_fetch_index_js}
  - path: /usr/local/share/agent-fleet/extensions/web-fetch/policy.js
    permissions: '0644'
    encoding: gzip+base64
    content: {web_fetch_policy_js}
  - path: /usr/local/share/agent-fleet/extensions/web-fetch/package.json
    permissions: '0644'
    encoding: gzip+base64
    content: {web_fetch_package_json}
  - path: /usr/local/share/agent-fleet/forum/forum_read.py
    permissions: '0755'
    encoding: gzip+base64
    content: {forum_read}
  - path: /usr/local/share/agent-fleet/forum/forum_summarize.py
    permissions: '0755'
    encoding: gzip+base64
    content: {forum_summarize}
runcmd:
  - [/usr/local/bin/agent-fleet-setup]
"""


def lock_sha256() -> str:
    """SHA-256 of the committed lock file. The worker records the same value in its manifest."""
    return hashlib.sha256((WORKER_DIR / "package-lock.json").read_bytes()).hexdigest()


def root_setup_script() -> bytes:
    """root-setup.sh with the pinned versions inserted after the shebang."""
    text = (WORKER_DIR / "root-setup.sh").read_text()
    shebang, _, rest = text.partition("\n")
    if not shebang.startswith("#!"):
        raise ValueError("worker/root-setup.sh must start with a shebang line")
    header = f"NODE_VERSION={NODE_VERSION}\nNODE_SHA256={NODE_SHA256}\nPI_VERSION={PI_VERSION}\n"
    return (shebang + "\n" + header + rest).encode()


def _b64_gz(data: bytes) -> str:
    return base64.b64encode(gzip.compress(data)).decode("ascii")


def _check_worker_files() -> None:
    """Fail fast if the committed worker files disagree with the pins in this module."""
    pkg = json.loads((WORKER_DIR / "package.json").read_text())
    node_range = pkg.get("engines", {}).get("node", "")
    if pkg.get("dependencies", {}).get(PI_PACKAGE) != PI_VERSION:
        raise ValueError(f"worker/package.json pins a different pi than bootstrap.py ({PI_VERSION})")
    if NODE_VERSION not in _satisfying(node_range):
        raise ValueError(f"worker/package.json engines.node ({node_range!r}) does not include {NODE_VERSION}")
    lock = json.loads((WORKER_DIR / "package-lock.json").read_text())
    locked = lock.get("packages", {}).get("node_modules/" + PI_PACKAGE, {}).get("version")
    if locked != PI_VERSION:
        raise ValueError(f"worker/package-lock.json pins pi {locked}, expected {PI_VERSION}")
    if "engine-strict=true" not in (WORKER_DIR / ".npmrc").read_text():
        raise ValueError("worker/.npmrc must set engine-strict=true")


def _satisfying(node_range: str) -> str:
    """Tiny check for the one range shape we use: '>=X.Y.Z <N'. Returns NODE_VERSION if it fits."""
    m = re.fullmatch(r">=\s*(\d+)\.(\d+)\.(\d+)\s+<\s*(\d+)", node_range.strip())
    if not m:
        return ""
    lo = tuple(int(x) for x in m.group(1, 2, 3))
    want = tuple(int(x) for x in NODE_VERSION.split("."))
    return NODE_VERSION if lo <= want and want[0] < int(m.group(4)) else ""


def render_cloud_init(public_key: str) -> str:
    key = public_key.strip()
    if not _PUBKEY_RE.match(key):
        raise ValueError("public_key does not look like an OpenSSH public key")
    _check_worker_files()
    return _TEMPLATE.format(
        pubkey=key,
        root_setup=_b64_gz(root_setup_script()),
        user_install=_b64_gz((WORKER_DIR / "user-install.sh").read_bytes()),
        package_json=_b64_gz((WORKER_DIR / "package.json").read_bytes()),
        package_lock=_b64_gz((WORKER_DIR / "package-lock.json").read_bytes()),
        npmrc=_b64_gz((WORKER_DIR / ".npmrc").read_bytes()),
        web_search_js=_b64_gz((EXT_DIR / "web-search" / "index.js").read_bytes()),
        web_search_pkg=_b64_gz((EXT_DIR / "web-search" / "package.json").read_bytes()),
        forum_read=_b64_gz((WORKER_DIR / "forum" / "forum_read.py").read_bytes()),
        forum_summarize=_b64_gz((WORKER_DIR / "forum" / "forum_summarize.py").read_bytes()),
        web_fetch_index_js=_b64_gz((EXT_DIR / "web-fetch" / "index.js").read_bytes()),
        web_fetch_policy_js=_b64_gz((EXT_DIR / "web-fetch" / "policy.js").read_bytes()),
        web_fetch_package_json=_b64_gz((EXT_DIR / "web-fetch" / "package.json").read_bytes()),
    )
