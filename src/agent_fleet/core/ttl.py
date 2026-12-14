"""Deadline tags and the reaper. Provider-agnostic: works on anything that implements Provider."""

from __future__ import annotations

import re
import time

from ..providers.base import Provider
from .teardown import TeardownError, destroy_and_confirm

MANAGED_KEY = "managed-by"
MANAGED_VALUE = "agent-fleet"
MANAGED_TAG = f"{MANAGED_KEY}:{MANAGED_VALUE}"
EXPIRES_KEY = "expires-at"

_JOB_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")


class ReapError(RuntimeError):
    """Some expired instances could not be confirmed destroyed."""

    def __init__(self, handled: list[str], failed: dict[str, str]) -> None:
        detail = "; ".join(f"{id_}: {reason}" for id_, reason in failed.items())
        super().__init__(f"could not confirm removal of {len(failed)} instance(s): {detail}")
        self.handled = handled
        self.failed = failed


def make_job_id(name: str) -> str:
    """Tag-safe job id: lowercase letters, digits, and dashes."""
    if not _JOB_ID_RE.match(name):
        raise ValueError("job name must be 1-41 chars of lowercase letters, digits, or dashes")
    return name


def build_tags(job_id: str, ttl_minutes: int, now: float | None = None) -> dict[str, str]:
    if ttl_minutes <= 0:
        raise ValueError("ttl_minutes must be positive")
    now = time.time() if now is None else now
    return {
        MANAGED_KEY: MANAGED_VALUE,
        "job": make_job_id(job_id),
        EXPIRES_KEY: str(int(now + ttl_minutes * 60)),
    }


def reap(
    provider: Provider,
    now: float | None = None,
    dry_run: bool = False,
    protect_ids: frozenset[str] = frozenset(),
) -> list[str]:
    """Destroy managed instances whose expires-at is in the past. Returns the ids it handled.

    Safety rules, in order:
      1. Only instances carrying the managed-by tag are considered.
      2. Any id in protect_ids (for example, the controller's own host) is never touched.
      3. A missing or unreadable deadline counts as expired (fail closed).

    Each removal is confirmed. One failure does not stop the rest; ReapError is raised at the
    end and lists every instance that could not be confirmed gone.
    """
    now = time.time() if now is None else now
    handled: list[str] = []
    failed: dict[str, str] = {}
    for inst in provider.list_instances(MANAGED_TAG):
        if inst.id in protect_ids:
            continue
        if inst.tags.get(MANAGED_KEY) != MANAGED_VALUE:
            continue
        raw = inst.tags.get(EXPIRES_KEY)
        # A managed instance with a missing or unreadable deadline is treated as expired.
        try:
            expired = raw is None or now >= int(raw)
        except ValueError:
            expired = True
        if expired:
            if not dry_run:
                try:
                    destroy_and_confirm(provider, inst.id)
                except TeardownError as exc:
                    failed[inst.id] = str(exc)
                    continue
            handled.append(inst.id)
    if failed:
        raise ReapError(handled, failed)
    return handled
