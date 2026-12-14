#!/bin/bash
# Agent-user side of worker setup. root-setup.sh runs this as the agent user with
# NODE_VERSION and PI_VERSION set in the environment.
#
# With --files-only it copies just the extensions and forum scripts. root-setup.sh uses that on
# snapshot boots, where Node and pi are already installed but these files may be out of date.
set -euo pipefail

SRC="${SRC:-/usr/local/share/agent-fleet}"
export PATH="$HOME/node/bin:/usr/bin:/bin"

install_files() {
  local dest="$HOME/.local/share/agent-fleet"

  # Research jobs load the extensions from these fixed paths (see core/runner.py).
  mkdir -p "$dest/extensions/web-search" "$dest/extensions/web-fetch" "$dest/forum"
  cp "$SRC/extensions/web-search/index.js" "$SRC/extensions/web-search/package.json" \
    "$dest/extensions/web-search/"
  cp "$SRC/extensions/web-fetch/index.js" "$SRC/extensions/web-fetch/policy.js" \
    "$SRC/extensions/web-fetch/package.json" "$dest/extensions/web-fetch/"
  cp "$SRC/forum/forum_read.py" "$SRC/forum/forum_summarize.py" "$dest/forum/"
}

if [ "${1:-}" = "--files-only" ]; then
  install_files
  exit 0
fi

# Gate 1: the Node we installed must be exactly the pinned version.
got=$(node -v)
if [ "$got" != "v${NODE_VERSION}" ]; then
  echo "node version mismatch: got $got, want v${NODE_VERSION}" >&2
  exit 1
fi

# Gate 2: install exactly what the committed lock says. The copied .npmrc sets
# engine-strict, so npm refuses to install if this Node is outside the engines range.
mkdir -p "$HOME/worker"
cp "$SRC/package.json" "$SRC/package-lock.json" "$SRC/.npmrc" "$HOME/worker/"
cd "$HOME/worker"
npm ci --omit=dev --ignore-scripts --no-audit --no-fund --silent

mkdir -p "$HOME/.local/bin"
ln -sf "$HOME/worker/node_modules/.bin/pi" "$HOME/.local/bin/pi"

install_files
