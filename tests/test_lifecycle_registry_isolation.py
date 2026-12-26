import unittest

from core.workers_support import lifecycle
from core.workers_support.lifecycle import (
    MAX_DETACHED_WORKERS,
    _detached_payload_is_settled,
    _enforce_detached_cap,
    request_background_shutdown,
    retain_qthread_until_finished,
    retain_worker_until_finished,
)


class _FakeWorker:
    def __init__(self, *, running=True):
        self._running = running
        self.wait_calls = 0

    def isRunning(self):
        return self._running

    def requestInterruption(self):
        return None

    def quit(self):
        return None

    def wait(self, timeout):
        self.wait_calls += 1
        return not self._running

    def deleteLater(self):
        return None


class TestLifecycleRegistryIsolation(unittest.TestCase):
    def setUp(self):
        self._before = dict(lifecycle._DETACHED_WORKERS)

    def tearDown(self):
        lifecycle._DETACHED_WORKERS.clear()
        lifecycle._DETACHED_WORKERS.update(self._before)

    def test_retained_running_worker_blocks_background_shutdown(self):
        worker = _FakeWorker(running=True)
        retain_worker_until_finished(worker)
        try:
            # Any pending worker forces False; ours alone suffices here.
            self.assertFalse(request_background_shutdown([], wait_ms=10))
            # The cap/shutdown path must never drop a running worker.
            self.assertIn(id(worker), lifecycle._DETACHED_WORKERS)
        finally:
            worker._running = False
        # Other test files may leave their own retained entries behind, so the
        # global verdict is not ours to assert. Assert the unit semantic
        # instead: a stopped worker counts as settled and no longer blocks.
        self.assertTrue(_detached_payload_is_settled(worker))

    def test_retain_records_monotonic_timestamp(self):
        worker = _FakeWorker(running=True)
        retain_worker_until_finished(worker)
        try:
            entry = lifecycle._DETACHED_WORKERS[id(worker)]
            self.assertIsInstance(entry[0], float)
            self.assertIs(entry[1], worker)
        finally:
            worker._running = False

    def test_cap_never_drops_running_workers_but_logs(self):
        workers = [_FakeWorker(running=True) for _ in range(MAX_DETACHED_WORKERS + 3)]
        try:
            for worker in workers:
                retain_qthread_until_finished(worker, worker)
            self.assertGreater(len(lifecycle._DETACHED_WORKERS), MAX_DETACHED_WORKERS)
            with self.assertLogs(lifecycle.__name__, level="ERROR"):
                _enforce_detached_cap()
            # Still over cap: every entry is running, so nothing was evicted.
            self.assertGreater(len(lifecycle._DETACHED_WORKERS), MAX_DETACHED_WORKERS)
        finally:
            for worker in workers:
                worker._running = False
        with self.assertLogs(lifecycle.__name__, level="WARNING"):
            _enforce_detached_cap()
        self.assertLessEqual(len(lifecycle._DETACHED_WORKERS), MAX_DETACHED_WORKERS)


if __name__ == "__main__":
    unittest.main()
