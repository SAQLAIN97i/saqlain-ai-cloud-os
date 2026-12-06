"""Bridge an OpenCode HTTP adapter into the existing lease-based job worker."""
from __future__ import annotations

import threading
from typing import Any, Callable

from .opencode import OpenCodeHTTPAdapter


class OpenCodeQueueAdapter:
    """Keep a queue lease alive while OpenCode works on a bounded local project."""

    def __init__(
        self, adapter: OpenCodeHTTPAdapter, lease_seconds: int = 3600,
        heartbeat_interval_seconds: float | None = None,
    ):
        if not isinstance(adapter, OpenCodeHTTPAdapter):
            raise TypeError("adapter must be an OpenCodeHTTPAdapter.")
        if not isinstance(lease_seconds, int) or isinstance(lease_seconds, bool) or not 30 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds must be between 30 and 3600.")
        interval = heartbeat_interval_seconds if heartbeat_interval_seconds is not None else min(30.0, lease_seconds / 3)
        if not isinstance(interval, (int, float)) or isinstance(interval, bool) or not 0.1 <= interval < lease_seconds:
            raise ValueError("heartbeat interval must be positive and shorter than the lease.")
        self.adapter = adapter
        self.lease_seconds = lease_seconds
        self.heartbeat_interval_seconds = float(interval)

    def execute(
        self, payload: dict[str, Any], heartbeat: Callable[[], bool]
    ) -> dict[str, Any]:
        if not isinstance(payload, dict) or not callable(heartbeat):
            raise ValueError("payload and heartbeat callback are required.")
        stop = threading.Event()
        lease_lost = threading.Event()

        def maintain_lease():
            while not stop.wait(self.heartbeat_interval_seconds):
                try:
                    if not heartbeat():
                        lease_lost.set()
                        return
                except Exception:
                    lease_lost.set()
                    return

        thread = threading.Thread(target=maintain_lease, name="opencode-lease-heartbeat", daemon=True)
        thread.start()
        try:
            result = self.adapter.execute(payload, {"lease_seconds": self.lease_seconds})
        finally:
            stop.set()
            thread.join(timeout=max(1.0, self.heartbeat_interval_seconds * 2))
        if lease_lost.is_set():
            raise RuntimeError("OpenCode job lease was lost during execution.")
        if not isinstance(result, dict):
            raise TypeError("OpenCode adapter must return a dictionary.")
        return result
