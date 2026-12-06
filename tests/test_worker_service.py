import sys
import types
import unittest
from unittest.mock import patch

from src.jobs.worker_service import load_supervisor, run_worker


class FakeSupervisor:
    def __init__(self):
        self.stop_called = False

    def run(self):
        return {"state": "stopped", "jobs_completed": 3}

    def stop(self):
        self.stop_called = True


class WorkerServiceTests(unittest.TestCase):
    def test_loads_only_a_valid_trusted_factory(self):
        module = types.ModuleType("test_worker_factory")
        module.build = FakeSupervisor
        with patch.dict(sys.modules, {"test_worker_factory": module}):
            supervisor = load_supervisor("test_worker_factory:build")
        self.assertIsInstance(supervisor, FakeSupervisor)

    def test_rejects_malformed_factory_paths(self):
        for value in ("", "no-colon", ":factory", "module:", "module:factory:extra", "module;bad:factory"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    load_supervisor(value)

    def test_rejects_factory_without_supervisor_contract(self):
        module = types.ModuleType("bad_worker_factory")
        module.build = lambda: object()
        with patch.dict(sys.modules, {"bad_worker_factory": module}):
            with self.assertRaisesRegex(TypeError, "run"):
                load_supervisor("bad_worker_factory:build")

    def test_run_worker_restores_signal_handlers(self):
        module = types.ModuleType("test_worker_runtime")
        supervisor = FakeSupervisor()
        module.build = lambda: supervisor
        previous = object()
        with patch.dict(sys.modules, {"test_worker_runtime": module}), \
             patch("src.jobs.worker_service.signal.getsignal", return_value=previous), \
             patch("src.jobs.worker_service.signal.signal") as set_signal:
            result = run_worker("test_worker_runtime:build")
        self.assertEqual(result["jobs_completed"], 3)
        self.assertEqual(set_signal.call_count, 4)


if __name__ == "__main__":
    unittest.main()
