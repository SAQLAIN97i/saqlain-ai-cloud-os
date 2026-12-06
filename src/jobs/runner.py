"""Standalone process entrypoint for a trusted workspace worker factory.

The factory is deployment-owned Python code. It is never selected from job
payloads, task metadata, Telegram messages, or other user-controlled input.
"""
from __future__ import annotations

import importlib
import logging
import os
import signal
import sys
from typing import Any

from src.jobs.supervisor import WorkerSupervisor

LOGGER = logging.getLogger("saqlain.worker")


def load_supervisor(spec: str) -> WorkerSupervisor:
    """Load a trusted module.path:factory factory and validate its result."""
    if not isinstance(spec, str) or spec.count(":") != 1:
        raise ValueError("SAQLAIN_WORKER_FACTORY must use module.path:factory format.")
    module_name, attribute = (part.strip() for part in spec.split(":", 1))
    if not module_name or not attribute or not all(
        part.isidentifier() for part in module_name.split(".")
    ) or not attribute.isidentifier():
        raise ValueError("SAQLAIN_WORKER_FACTORY must use module.path:factory format.")
    module = importlib.import_module(module_name)
    factory = getattr(module, attribute, None)
    if not callable(factory):
        raise ValueError("Configured worker factory is not callable.")
    supervisor = factory()
    if not isinstance(supervisor, WorkerSupervisor):
        raise TypeError("Worker factory must return a WorkerSupervisor instance.")
    return supervisor


def run_supervisor(supervisor: WorkerSupervisor) -> dict[str, Any]:
    """Run until stopped and translate SIGINT/SIGTERM into graceful stop."""
    if not isinstance(supervisor, WorkerSupervisor):
        raise TypeError("supervisor must be a WorkerSupervisor instance.")
    previous_handlers = {}

    def request_stop(signum, _frame):
        LOGGER.info("Shutdown signal received (%s); requesting graceful stop.", signum)
        supervisor.stop()

    try:
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[signum] = signal.signal(signum, request_stop)
        return supervisor.run()
    finally:
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)


def main() -> int:
    """CLI entrypoint: python -m src.jobs.runner."""
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stderr,
    )
    spec = os.environ.get("SAQLAIN_WORKER_FACTORY", "").strip()
    if not spec:
        LOGGER.error("SAQLAIN_WORKER_FACTORY is required; no worker adapters are bundled.")
        return 2
    try:
        supervisor = load_supervisor(spec)
        LOGGER.info("Starting workspace worker process.")
        stats = run_supervisor(supervisor)
        LOGGER.info("Worker process stopped: state=%s jobs_seen=%s",
                    stats.get("state"), stats.get("jobs_seen"))
        return 0
    except Exception as exc:
        LOGGER.error("Worker process could not start or stopped unexpectedly: %s",
                     type(exc).__name__)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
