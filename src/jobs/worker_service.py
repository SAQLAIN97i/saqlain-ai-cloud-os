"""Standalone process entrypoint for the persistent MausBot worker supervisor.

Run as: python -m src.jobs.worker_service
The factory path is trusted operator configuration, never task/user input.
"""
from __future__ import annotations

import importlib
import os
import signal
from typing import Any


DEFAULT_FACTORY = "src.deployment.mausbot_multi_worker:build_supervisor"


def load_supervisor(factory_path: str | None = None) -> Any:
    """Load the configured trusted factory and validate its supervisor contract."""
    path = (factory_path or os.environ.get("SAQLAIN_WORKER_FACTORY") or DEFAULT_FACTORY).strip()
    module_name, separator, attribute = path.partition(":")
    if not separator or not module_name or not attribute or ":" in attribute:
        raise ValueError("SAQLAIN_WORKER_FACTORY must be module:function.")
    if not all(part.isidentifier() for part in module_name.split(".")) or not attribute.isidentifier():
        raise ValueError("SAQLAIN_WORKER_FACTORY must use a valid Python module and function name.")
    module = importlib.import_module(module_name)
    factory = getattr(module, attribute, None)
    if not callable(factory):
        raise ValueError("Configured worker factory is not callable.")
    supervisor = factory()
    if not callable(getattr(supervisor, "run", None)) or not callable(getattr(supervisor, "stop", None)):
        raise TypeError("Worker factory must return a supervisor with run() and stop().")
    return supervisor


def run_worker(factory_path: str | None = None) -> dict[str, Any]:
    """Run until SIGINT/SIGTERM or supervisor shutdown, then return health stats."""
    supervisor = load_supervisor(factory_path)

    def request_stop(_signum, _frame):
        supervisor.stop()

    previous = {}
    for signum in (signal.SIGINT, signal.SIGTERM):
        previous[signum] = signal.getsignal(signum)
        signal.signal(signum, request_stop)
    try:
        return supervisor.run()
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def main() -> None:
    result = run_worker()
    print("MausBot worker stopped:", result)


if __name__ == "__main__":
    main()
