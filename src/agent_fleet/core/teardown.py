"""Destroy an instance and confirm it is gone. Provider-agnostic."""

from __future__ import annotations

import time

from ..providers.base import InstanceNotFound, Provider


class TeardownError(RuntimeError):
    """The instance could not be confirmed destroyed."""


def destroy_and_confirm(
    provider: Provider,
    instance_id: str,
    *,
    timeout_seconds: float = 180.0,
    poll_seconds: float = 5.0,
) -> None:
    """Ask the provider to destroy an instance, then wait until a lookup says it is gone.

    Deletion can be asynchronous, so a lookup right after the delete call may still see the
    instance. We poll rather than trust the delete response. An instance that is already gone
    counts as success. A lookup that errors for any other reason is NOT treated as gone.
    """
    try:
        provider.destroy_instance(instance_id)
    except InstanceNotFound:
        return
    except Exception as exc:
        raise TeardownError(f"destroy request failed: {exc}") from None

    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            provider.get_instance(instance_id)
        except InstanceNotFound:
            return
        except Exception as exc:
            raise TeardownError(f"could not confirm removal: {exc}") from None
        if time.monotonic() >= deadline:
            raise TeardownError(f"instance still present after {int(timeout_seconds)}s")
        time.sleep(poll_seconds)
