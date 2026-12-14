"""The worker's installed extensions and forum scripts must match the checkout, even on snapshots."""

import subprocess
from pathlib import Path

WORKER = Path(__file__).parents[1] / "worker"
INSTALLED = (
    "extensions/web-search/index.js",
    "extensions/web-search/package.json",
    "extensions/web-fetch/index.js",
    "extensions/web-fetch/policy.js",
    "extensions/web-fetch/package.json",
    "forum/forum_read.py",
    "forum/forum_summarize.py",
)


def test_files_only_replaces_stale_files_without_node(tmp_path):
    dest = tmp_path / ".local/share/agent-fleet"
    stale = dest / "extensions/web-fetch/policy.js"
    stale.parent.mkdir(parents=True)
    stale.write_text("old policy")

    subprocess.run(
        ["bash", str(WORKER / "user-install.sh"), "--files-only"],
        env={"HOME": str(tmp_path), "SRC": str(WORKER), "PATH": "/usr/bin:/bin"},
        check=True,
        capture_output=True,
    )
    for name in INSTALLED:
        assert (dest / name).read_bytes() == (WORKER / name).read_bytes(), name
    assert not (tmp_path / "worker").exists()  # no npm install happened


def test_snapshot_fast_path_refreshes_files_before_reporting_ready():
    text = (WORKER / "root-setup.sh").read_text()
    fast_path = text[text.index("# Fast path"):text.index("# 1. Fetch Node")]
    refresh = fast_path.index('user-install.sh" --files-only')
    assert refresh < fast_path.index("touch /var/lib/agent-fleet-ready") < fast_path.index("exit 0")
