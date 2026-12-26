import os
import unittest
from typing import Any, cast
from unittest import mock

from PySide6.QtWidgets import QApplication

from ui._main_window_tray import _MainWindowTrayMixin
from ui.news_tab import NewsTab

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class _FakeSignal:
    def __init__(self):
        self.disconnect_calls = 0

    def disconnect(self):
        self.disconnect_calls += 1

    def connect(self, _callback):
        return None


class _FakeWorker:
    def __init__(self, *, running=True, wait_result=True):
        self.running = running
        self.wait_result = wait_result
        self.stop_calls = 0
        self.wait_calls = []
        self.parent_values = []
        self.delete_later_calls = 0
        self.finished = _FakeSignal()
        self.error = _FakeSignal()
        self.cancelled = _FakeSignal()
        self.progress = _FakeSignal()

    def isRunning(self):
        return self.running

    def stop(self):
        self.stop_calls += 1
        self.running = False

    def wait(self, timeout):
        self.wait_calls.append(timeout)
        return self.wait_result

    def requestInterruption(self):
        return None

    def quit(self):
        return None

    def setParent(self, value):
        self.parent_values.append(value)

    def deleteLater(self):
        self.delete_later_calls += 1


class _FakeTab:
    def __init__(self, keyword: str, call_log: list[str]):
        self.keyword = keyword
        self._call_log = call_log
        self.cleanup_calls = 0

    def cleanup(self):
        self.cleanup_calls += 1
        self._call_log.append(f"tab.cleanup:{self.keyword}")


class _FakeHandle:
    def __init__(self, tab_keyword: str, request_id: int):
        self.tab_keyword = tab_keyword
        self.request_id = request_id


class _FakeRegistry:
    def __init__(self, handles):
        self._handles = list(handles)

    def all_handles(self):
        return list(self._handles)


class _FakeTimer:
    def __init__(self, call_log: list[str], label: str):
        self._call_log = call_log
        self._label = label

    def stop(self):
        self._call_log.append(f"timer.stop:{self._label}")


class _FakeExportWorker:
    def __init__(self, call_log: list[str]):
        self._call_log = call_log

    def isRunning(self):
        return True

    def requestInterruption(self):
        self._call_log.append("export.requestInterruption")

    def wait(self, timeout):
        self._call_log.append(f"export.wait:{timeout}")
        return True


class _FakeCloser:
    def __init__(self, call_log: list[str], label: str):
        self._call_log = call_log
        self._label = label

    def close(self):
        self._call_log.append(f"{self._label}.close")


class _FakeApp:
    def __init__(self, call_log: list[str]):
        self._call_log = call_log

    def quit(self):
        self._call_log.append("app.quit")


class _FakeEvent:
    def __init__(self):
        self.accept_calls = 0
        self.ignore_calls = 0

    def accept(self):
        self.accept_calls += 1

    def ignore(self):
        self.ignore_calls += 1


class _DummyCloseMain:
    def _cleanup_open_tabs_for_shutdown(self):
        return cast(Any, _MainWindowTrayMixin)._cleanup_open_tabs_for_shutdown(
            cast(Any, self)
        )

    def _perform_real_close(self, event):
        return cast(Any, _MainWindowTrayMixin)._perform_real_close(
            cast(Any, self), event
        )

    def __init__(self):
        self.call_log: list[str] = []
        self.timer = _FakeTimer(self.call_log, "main")
        self._countdown_timer = _FakeTimer(self.call_log, "countdown")
        self._tab_badge_timer = _FakeTimer(self.call_log, "badge")
        self._tabs = [_FakeTab("AI", self.call_log), _FakeTab("경제", self.call_log)]
        self._worker_registry = _FakeRegistry([_FakeHandle("AI", 7)])
        self._export_worker = _FakeExportWorker(self.call_log)
        self.db = _FakeCloser(self.call_log, "db")
        self.session = _FakeCloser(self.call_log, "session")
        self._shutdown_in_progress = False
        self._app = _FakeApp(self.call_log)

    def _iter_news_tabs(self, start_index=0):
        for index, tab in enumerate(self._tabs[start_index:], start_index):
            yield index, tab

    def cleanup_worker(self, keyword=None, request_id=None, only_if_active=False):
        self.call_log.append(
            f"cleanup_worker:{keyword}:{request_id}:{int(bool(only_if_active))}"
        )
        return True

    def save_config(self):
        self.call_log.append("save_config")

    def _app_instance(self):
        return self._app


class _FakeDb:
    def fetch_news(self, **kwargs):
        return []


class _FakeButton:
    def __init__(self):
        self.enabled_values: list[bool] = []

    def setEnabled(self, value):
        self.enabled_values.append(bool(value))


class _FakeStatusLabel:
    def __init__(self):
        self.text = ""

    def setText(self, value):
        self.text = str(value)


class _CallbackFailureTab:
    keyword = "AI"

    def __init__(self):
        self._load_request_id = 5
        self._request_scope_signatures = {5: ("scope",)}
        self._pending_append_request_ids = {5}
        self._pending_scroll_restore = 10
        self._is_loading_more = True
        self._initial_request_id = 5
        self._initial_load_inflight = True
        self.btn_load = _FakeButton()
        self.lbl_status = _FakeStatusLabel()

    def on_data_loaded(self, *_args, **_kwargs):
        raise RuntimeError("render failed")

    def _handle_db_worker_callback_failure(self, phase, exc, request_id):
        return NewsTab._handle_db_worker_callback_failure(
            cast(Any, self), phase, exc, request_id
        )


class TestShutdownCleanup(unittest.TestCase):
    def test_cloud_worker_blocks_db_close_until_native_thread_stops(self):
        dummy = cast(Any, _DummyCloseMain())
        worker = _FakeWorker(running=True, wait_result=False)
        dummy._cloud_sync_worker = worker
        event = mock.Mock()
        with mock.patch("ui._main_window_tray.QTimer.singleShot") as retry:
            dummy.close = mock.Mock()
            dummy._perform_real_close(event)
            self.assertNotIn("db.close", dummy.call_log)
            self.assertNotIn("app.quit", dummy.call_log)
            event.ignore.assert_called_once()
            retry.assert_called_once()
        worker.running = False
        dummy._perform_real_close(_FakeEvent())
        self.assertIn("db.close", dummy.call_log)
        self.assertIn("app.quit", dummy.call_log)

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_perform_real_close_cleans_tabs_before_db_close(self):
        dummy = _DummyCloseMain()
        event = _FakeEvent()

        dummy._perform_real_close(event)

        self.assertEqual(event.accept_calls, 1)
        self.assertIn("tab.cleanup:AI", dummy.call_log)
        self.assertIn("tab.cleanup:경제", dummy.call_log)
        self.assertIn("cleanup_worker:AI:7:0", dummy.call_log)
        self.assertIn("save_config", dummy.call_log)
        self.assertIn("db.close", dummy.call_log)
        self.assertIn("app.quit", dummy.call_log)
        self.assertLess(
            dummy.call_log.index("tab.cleanup:AI"), dummy.call_log.index("db.close")
        )

    def test_news_tab_cleanup_is_idempotent_and_detaches_workers(self):
        with mock.patch.object(NewsTab, "load_data_from_db", autospec=True):
            tab = NewsTab("AI", cast(Any, _FakeDb()), theme_mode=0)
        self.addCleanup(tab.deleteLater)

        worker = _FakeWorker(running=True, wait_result=True)
        job_worker = _FakeWorker(running=True, wait_result=False)
        tab.worker = cast(Any, worker)
        tab.job_worker = cast(Any, job_worker)

        tab.cleanup()
        tab.cleanup()

        self.assertTrue(tab._is_closing)
        self.assertEqual(worker.stop_calls, 1)
        self.assertGreaterEqual(worker.finished.disconnect_calls, 1)
        self.assertGreaterEqual(worker.error.disconnect_calls, 1)
        self.assertEqual(job_worker.stop_calls, 1)
        self.assertGreaterEqual(job_worker.finished.disconnect_calls, 1)
        self.assertGreaterEqual(job_worker.error.disconnect_calls, 1)
        self.assertEqual(job_worker.parent_values, [None])
        self.assertIsNone(tab.worker)
        self.assertIsNone(tab.job_worker)

    def test_cancel_initial_hydration_ignores_late_success_callback(self):
        with mock.patch.object(NewsTab, "load_data_from_db", autospec=True):
            tab = NewsTab("AI", cast(Any, _FakeDb()), theme_mode=0)
        self.addCleanup(tab.deleteLater)

        worker = _FakeWorker(running=True, wait_result=False)
        tab.worker = cast(Any, worker)
        tab._load_request_id = 7
        tab._initial_request_id = 7
        tab._initial_load_inflight = True
        tab._initial_load_completed = False

        finished = tab.cancel_initial_hydration(wait_ms=200)

        self.assertFalse(finished)
        self.assertFalse(tab._initial_load_inflight)
        self.assertIsNone(tab._initial_request_id)
        self.assertIn(7, tab._cancelled_initial_request_ids)

        tab.on_data_loaded([{"title": "ignored"}], 1, request_id=7)

        self.assertNotIn(7, tab._cancelled_initial_request_ids)
        self.assertEqual(tab.news_data_cache, [])
        self.assertFalse(tab._initial_load_completed)

    def test_db_worker_loaded_callback_failure_does_not_escape_qt_slot(self):
        tab = _CallbackFailureTab()

        NewsTab._handle_db_worker_loaded(cast(Any, tab), [], 0, request_id=5)

        self.assertNotIn(5, tab._request_scope_signatures)
        self.assertNotIn(5, tab._pending_append_request_ids)
        self.assertFalse(tab._is_loading_more)
        self.assertFalse(tab._initial_load_inflight)
        self.assertIsNone(tab._initial_request_id)
        self.assertEqual(tab.btn_load.enabled_values, [True])
        self.assertIn("데이터 표시 중 오류", tab.lbl_status.text)


if __name__ == "__main__":
    unittest.main()
