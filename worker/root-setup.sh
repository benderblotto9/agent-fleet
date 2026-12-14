#!/bin/bash
# Root side of worker setup. cloud-init runs this once per droplet (runcmd).
# bootstrap.py inserts NODE_VERSION, NODE_SHA256 and PI_VERSION after the shebang line.
set -euo pipefail

SRC=/usr/local/share/agent-fleet
AGENT_HOME=/home/agent
STATE=/var/lib/agent-fleet
MANIFEST="$STATE/manifest.json"
expected_lock_sha=$(sha256sum "$SRC/package-lock.json" | cut -c1-64)

# Fast path: a snapshot built by this script already has the tools and a matching manifest.
# cloud-init re-runs runcmd on every new droplet, so skip the reinstall when it matches.
# The manifest does not cover the extensions and forum scripts, so always refresh those.
if [ -f "$MANIFEST" ] && [ -x "$AGENT_HOME/node/bin/node" ] && python3 -c '
import json, sys
m = json.load(open(sys.argv[1]))
sys.exit(0 if m.get("lock_sha256") == sys.argv[2] and m.get("node") == sys.argv[3] else 1)
' "$MANIFEST" "$expected_lock_sha" "v$NODE_VERSION"; then
  echo "agent-fleet: tools already installed and match the lock; refreshing worker files only"
  runuser -u agent -- env HOME="$AGENT_HOME" bash "$SRC/user-install.sh" --files-only
  touch /var/lib/agent-fleet-ready
  exit 0
fi

# 1. Fetch Node and verify its checksum before anything is extracted.
cd /tmp
curl -fsSLO "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.xz"
echo "${NODE_SHA256}  node-v${NODE_VERSION}-linux-x64.tar.xz" | sha256sum -c -
rm -rf "$AGENT_HOME/node"
mkdir -p "$AGENT_HOME/node"
tar -xJf "node-v${NODE_VERSION}-linux-x64.tar.xz" -C "$AGENT_HOME/node" --strip-components=1
rm -f "node-v${NODE_VERSION}-linux-x64.tar.xz"
chown -R agent:agent "$AGENT_HOME/node"

# 2. Everything else runs as the agent user, with its own HOME and PATH.
runuser -u agent -- env HOME="$AGENT_HOME" NODE_VERSION="$NODE_VERSION" PI_VERSION="$PI_VERSION" \
  PI_TELEMETRY=0 bash "$SRC/user-install.sh"

# 3. Check what is really installed, then record it. The manifest is written last.
installed=$(runuser -u agent -- env HOME="$AGENT_HOME" \
  PATH="$AGENT_HOME/.local/bin:$AGENT_HOME/node/bin:/usr/bin:/bin" pi --version 2>&1 | tr -d '[:space:]')
if [ "$installed" != "$PI_VERSION" ]; then
  echo "pi version mismatch: got '$installed', want '$PI_VERSION'" >&2
  exit 1
fi
node_seen=$(runuser -u agent -- env HOME="$AGENT_HOME" PATH="$AGENT_HOME/node/bin:/usr/bin:/bin" \
  node -v | tr -d '[:space:]')
mkdir -p "$STATE"
python3 -c '
import json, sys
print(json.dumps({"node": sys.argv[1], "pi": sys.argv[2], "lock_sha256": sys.argv[3]}, sort_keys=True))
' "$node_seen" "$installed" "$expected_lock_sha" > "$MANIFEST"
chmod 644 "$MANIFEST"
touch /var/lib/agent-fleet-ready
