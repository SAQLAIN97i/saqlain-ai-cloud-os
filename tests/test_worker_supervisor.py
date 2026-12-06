import threading
import unittest

from src.jobs.supervisor import WorkerSupervisor


class FakeWorker:
    def __init__(self, outcomes, stop_event=None):
        self.outcomes = list(outcomes)
        self.calls = 0
        self.stop_event = stop_event

    def run_once(self):
        self.calls += 1
        if self.stop_event is not None and self.calls >= 2:
            self.stop_event.set()
        if self.outcomes:
            item = self.outcomes.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        return None


class WorkerSupervisorTests(unittest.TestCase):
    def test_processes_jobs_until_limit_and_reports_health(self):
        worker = FakeWorker([
            {"job": {"status": "completed"}},
            {"job": {"status": "queued"}},
        ])
        supervisor = WorkerSupervisor(worker, idle_poll_seconds=0.05)
        health = supervisor.run(max_jobs=2)
        self.assertEqual(worker.calls, 2)
        self.assertEqual(health["state"], "stopped")
        self.assertEqual(health["jobs_seen"], 2)
        self.assertEqual(health["jobs_completed"], 1)
        self.assertEqual(health["jobs_requeued_or_failed"], 1)

    def test_graceful_stop_during_idle_poll(self):
        event = threading.Event()
        worker = FakeWorker([], stop_event=event)
        supervisor = WorkerSupervisor(worker, idle_poll_seconds=0.05, stop_event=event)
        health = supervisor.run()
        self.assertEqual(worker.calls, 2)
        self.assertEqual(health["state"], "stopped")
        self.assertTrue(health["stop_requested"])

    def test_worker_errors_are_counted_and_loop_continues(self):
        event = threading.Event()
        worker = FakeWorker([RuntimeError("secret"), {"job": {"status": "completed"}}], event)
        supervisor = WorkerSupervisor(worker, idle_poll_seconds=0.05, stop_event=event)
        health = supervisor.run(max_jobs=1)
        self.assertEqual(health["worker_errors"], 1)
        self.assertEqual(health["jobs_completed"], 1)

    def test_invalid_poll_interval_rejected(self):
        with self.assertRaises(ValueError):
            WorkerSupervisor(FakeWorker([]), idle_poll_seconds=0)

    def test_invalid_job_limit_rejected(self):
        supervisor = WorkerSupervisor(FakeWorker([]))
        with self.assertRaises(ValueError):
            supervisor.run(max_jobs=0)


if __name__ == "__main__":
    unittest.main()
