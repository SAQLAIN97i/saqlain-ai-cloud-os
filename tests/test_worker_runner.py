"""Tests for the standalone worker process entrypoint."""
import sys
import types
import unittest
from unittest.mock import patch

from src.jobs.runner import load_supervisor, run_supervisor
from src.jobs.supervisor import WorkerSupervisor


class DummySupervisor(WorkerSupervisor):
    def __init__(self):
        self.stopped = False

    def stop(self):
        self.stopped = True

    def run(self):
        return {"state": "stopped", "jobs_seen": 0}


class WorkerRunnerTests(unittest.TestCase):
    def test_factory_spec_must_be_module_and_callable(self):
        for spec in ("", "factory", ":factory", "module:", "module:bad-name"):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                load_supervisor(spec)

    def test_loads_factory_and_checks_return_type(self):
        module = types.ModuleType("test_worker_factory")
        module.build = DummySupervisor
        with patch.dict(sys.modules, {"test_worker_factory": module}):
            self.assertIsInstance(load_supervisor("test_worker_factory:build"), DummySupervisor)

    def test_rejects_factory_returning_wrong_type(self):
        module = types.ModuleType("test_bad_worker_factory")
        module.build = lambda: object()
        with patch.dict(sys.modules, {"test_bad_worker_factory": module}):
            with self.assertRaises(TypeError):
                load_supervisor("test_bad_worker_factory:build")

    def test_signal_handlers_are_restored_after_run(self):
        supervisor = DummySupervisor()
        previous = object()
        with patch("src.jobs.runner.signal.signal", return_value=previous) as signal_mock:
            result = run_supervisor(supervisor)
        self.assertEqual(result["state"], "stopped")
        self.assertEqual(signal_mock.call_count, 4)
        self.assertEqual(signal_mock.call_args_list[-1].args[1], previous)


if __name__ == "__main__":
    unittest.main()
