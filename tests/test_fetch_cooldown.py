import time
import unittest
from typing import Any, cast
from unittest import mock

from PySide6.QtCore import QMutex

from core.query_parser import build_fetch_key, parse_search_query
from core.worker_registry import WorkerHandle, WorkerRegistry
from ui._main_window_fetch import _MainWindowFetchMixin
from ui.main_window_fetch_support.worker_flow_support.completion import (
    _FetchWorkerCompletionMixin,
)


class _DummyStatusBar:
    def __init__(self):
        self.messages = []

    def showMessage(self, message, _timeout=0):
        self.messages.append(message)


class _DummyFetchMain:
    def fetch_news(
        self, keyword: str, is_more: bool = False, is_sequential: bool = False
    ):
        return cast(Any, _MainWindowFetchMixin).fetch_news(
            cast(Any, self),
            keyword,
            is_more=is_more,
            is_sequential=is_sequential,
        )

    def _fetch_cooldown_message(self, action_label: str) -> str:
        return cast(Any, _MainWindowFetchMixin)._fetch_cooldown_message(
            cast(Any, self), action_label
        )

    def _current_fetch_cooldown_seconds(self) -> int:
        return cast(Any, _MainWindowFetchMixin)._current_fetch_cooldown_seconds(
            cast(Any, self)
        )

    def _set_fetch_cooldown(self, seconds: int, *, reason: str) -> None:
        cast(Any, _MainWindowFetchMixin)._set_fetch_cooldown(
            cast(Any, self), seconds, reason=reason
        )

    def _auto_refresh_keywords_due(self, keywords):
        return cast(Any, _MainWindowFetchMixin)._auto_refresh_keywords_due(
            cast(Any, self), keywords
        )

    def _prepare_refresh_keywords(self, keywords):
        return cast(Any, _MainWindowFetchMixin)._prepare_refresh_keywords(
            cast(Any, self), keywords
        )

    def _global_refresh_interval_minutes(self):
        return cast(Any, _MainWindowFetchMixin)._global_refresh_interval_minutes(
            cast(Any, self)
        )

    def _tab_refresh_interval_minutes(self, keyword):
        return cast(Any, _MainWindowFetchMixin)._tab_refresh_interval_minutes(
            cast(Any, self), keyword
        )

    def _detach_worker_handle(self, *args, **kwargs):
        return cast(Any, _FetchWorkerCompletionMixin)._detach_worker_handle(
            self, *args, **kwargs
        )

    def _record_sequential_result(self, keyword, *, status, new_count=0, reason=""):
        from ui.main_window_fetch_support.refresh_flow import (
            _MainWindowRefreshFlowMixin,
        )

        return cast(Any, _MainWindowRefreshFlowMixin)._record_sequential_result(
            cast(Any, self),
            keyword,
            status=status,
            new_count=new_count,
            reason=reason,
        )

    @staticmethod
    def _sequential_failure_reason(error_kind, error_msg):
        from ui.main_window_fetch_support.refresh_flow import (
            _MainWindowRefreshFlowMixin,
        )

        return _MainWindowRefreshFlowMixin._sequential_failure_reason(
            error_kind, error_msg
        )

    def _process_next_refresh(self):
        from ui.main_window_fetch_support.refresh_flow import (
            _MainWindowRefreshFlowMixin,
        )

        return cast(Any, _MainWindowRefreshFlowMixin)._process_next_refresh(
            cast(Any, self)
        )

    def _sequential_finish_counts(self):
        from ui.main_window_fetch_support.refresh_flow import (
            _MainWindowRefreshFlowMixin,
        )

        return cast(Any, _MainWindowRefreshFlowMixin)._sequential_finish_counts(
            cast(Any, self)
        )

    def _maybe_warn_worker_cleanup_diag(self, timeout_count, *, threshold=5):
        return cast(Any, _FetchWorkerCompletionMixin)._maybe_warn_worker_cleanup_diag(
            self, timeout_count, threshold=threshold
        )

    def cleanup_worker(
        self,
        keyword=None,
        request_id=None,
        only_if_active=False,
        wait_ms=1000,
        force=False,
    ):
        return cast(Any, _FetchWorkerCompletionMixin).cleanup_worker(
            self,
            keyword=keyword,
            request_id=request_id,
            only_if_active=only_if_active,
            wait_ms=wait_ms,
            force=force,
        )

    def on_fetch_error(
        self,
        error_msg: str,
        keyword: str,
        is_sequential: bool = False,
        request_id=None,
        error_meta=None,
    ):
        return cast(Any, _MainWindowFetchMixin).on_fetch_error(
            cast(Any, self),
            error_msg,
            keyword,
            is_sequential=is_sequential,
            request_id=request_id,
            error_meta=error_meta,
        )

    def __init__(self):
        self._fetch_cooldown_until = 0.0
        self._fetch_cooldown_reason = ""
        self.warning_messages = []
        self.status_bar = _DummyStatusBar()
        self._last_fetch_request_ts = {}
        self._fetch_dedupe_notified_keys = set()
        self._fetch_dedupe_window_sec = 10.0
        self._request_start_index = {}
        self._network_error_count = 0
        self._max_network_errors = 3
        self.progress = _DummyProgress()
        self.btn_refresh = _DummyButton()
        self.toasts = []
        self.desktop_notifications = []
        self.interval_idx = 0
        self.tab_refresh_policies = {}
        self._last_auto_refresh_by_keyword = {}
        self._worker_registry = WorkerRegistry()
        self._worker_cleanup_timeout_count = 0
        self._worker_cleanup_diag_shown = False
        self.client_id = "valid-client-id"
        self.client_secret = "valid-client-secret"
        self._sequential_tab_results = {}
        self._sequential_finalized = set()
        self._last_sequential_report = []
        self._sequential_refresh_active = False
        self._pending_refresh_keywords = []
        self._current_refresh_idx = 0
        self._total_refresh_count = 0

    def is_maintenance_mode_active(self):
        return False

    def _maintenance_block_message(self, action):
        return action

    def _status_bar(self):
        return self.status_bar

    def show_warning_toast(self, message):
        self.warning_messages.append(message)

    def show_toast(self, message):
        self.toasts.append(message)

    def show_desktop_notification(self, title, message):
        self.desktop_notifications.append((title, message))

    def sync_tab_load_more_state(self, keyword):
        return None

    def _is_active_worker_request(self, keyword, request_id):
        return True

    def _find_news_tab(self, keyword):
        return None

    def _schedule_tab_hydration(self, _delay_ms=0):
        return None

    def _canonical_fetch_key_for_keyword(self, raw_keyword):
        search_query, exclude_words = parse_search_query(raw_keyword)
        if not search_query:
            return ""
        return build_fetch_key(search_query, exclude_words)


class _DummyButton:
    def __init__(self):
        self.enabled = True

    def setEnabled(self, value):
        self.enabled = bool(value)


class _DummyProgress:
    def __init__(self):
        self.visible = False
        self.range = (0, 0)
        self.value = 0

    def setVisible(self, value):
        self.visible = bool(value)

    def setRange(self, start, end):
        self.range = (int(start), int(end))

    def setValue(self, value):
        self.value = int(value)


class _FakeSignal:
    def __init__(self):
        self.disconnect_calls = 0

    def disconnect(self):
        self.disconnect_calls += 1


class _FakeWorker:
    def __init__(self):
        self.finished = _FakeSignal()
        self.error = _FakeSignal()
        self.progress = _FakeSignal()
        self.stop_calls = 0
        self.delete_later_calls = 0

    def stop(self):
        self.stop_calls += 1

    def deleteLater(self):
        self.delete_later_calls += 1


class _FakeThread:
    def __init__(self, wait_result=True):
        self.wait_result = wait_result
        self.quit_calls = 0
        self.wait_calls = []
        self.delete_later_calls = 0

    def isRunning(self):
        return True

    def quit(self):
        self.quit_calls += 1

    def wait(self, timeout):
        self.wait_calls.append(timeout)
        return self.wait_result

    def deleteLater(self):
        self.delete_later_calls += 1


class _DummyLabel:
    def __init__(self):
        self.text = ""

    def setText(self, value):
        self.text = str(value)


class _DummyTab:
    def __init__(self, keyword: str):
        self.keyword = keyword
        self.total_api_count = 0
        self.lbl_status = _DummyLabel()
        self.load_calls = 0
        self.update_timestamp_calls = 0

    def update_timestamp(self):
        self.update_timestamp_calls += 1

    def load_data_from_db(self):
        self.load_calls += 1


class _DummyFetchState:
    def __init__(self):
        self.last_api_start_index = 0


class _DummyFetchDoneMain(_DummyFetchMain):
    def on_fetch_done(
        self, result, keyword, is_more, is_sequential=False, request_id=None
    ):
        return cast(Any, _MainWindowFetchMixin).on_fetch_done(
            cast(Any, self),
            result,
            keyword,
            is_more,
            is_sequential=is_sequential,
            request_id=request_id,
        )

    def _finish_sequential_refresh(self):
        return cast(Any, _MainWindowFetchMixin)._finish_sequential_refresh(
            cast(Any, self)
        )

    def _build_fetch_summary_message(
        self, keyword, *, new_count, dup_count, filtered_count=0
    ):
        return cast(Any, _MainWindowFetchMixin)._build_fetch_summary_message(
            cast(Any, self),
            keyword,
            new_count=new_count,
            dup_count=dup_count,
            filtered_count=filtered_count,
        )

    def _notify_fetch_new_items(self, keyword, *, new_count, new_items):
        return cast(Any, _MainWindowFetchMixin)._notify_fetch_new_items(
            cast(Any, self),
            keyword,
            new_count=new_count,
            new_items=new_items,
        )

    def __init__(self):
        super().__init__()
        self.visible = False
        self._sequential_tab_results = {}
        self._sequential_finalized = set()
        self._last_sequential_report = []
        self._tab = _DummyTab("AI launch")
        self.tray_notifications = []
        self.tooltip_updates = 0
        self.alert_inputs = []
        self._sequential_refresh_done_keywords = []
        self.badge_updates = []
        self._fetch_total_by_key = {}
        self._fetch_cursor_by_key = {}
        self._tab_fetch_state = {}
        self._sequential_new_count = 0
        self._sequential_added_count = 0
        self._sequential_dup_count = 0
        self._sequential_refresh_active = True
        self._sequential_refresh_is_auto = False
        self._pending_refresh_keywords = ["AI launch"]
        self._total_refresh_count = 1
        self._refresh_in_progress = True
        self._refresh_mutex = QMutex()
        self.notify_on_refresh = True
        self.apply_refresh_calls = 0
        self._fts_resume_delays = []
        self.hydration_delays = []

    def isVisible(self):
        return self.visible

    def _find_news_tab(self, keyword):
        if keyword == self._tab.keyword:
            return 1, self._tab
        return None

    def _make_tab_fetch_state(self):
        return _DummyFetchState()

    def _apply_load_more_button_state(self, *_args, **_kwargs):
        return True

    def show_tray_notification(self, title, message):
        self.tray_notifications.append((title, message))

    def update_tray_tooltip(self):
        self.tooltip_updates += 1

    def check_alert_keywords(self, items):
        items_list = list(items)
        self.alert_inputs.append(items_list)
        return [
            (item, "alert")
            for item in items_list
            if "alert" in item.get("title", "").lower()
        ]

    def _on_sequential_fetch_done(self, keyword):
        self._sequential_refresh_done_keywords.append(keyword)

    def update_tab_badge(self, keyword):
        self.badge_updates.append(keyword)

    def apply_refresh_interval(self):
        self.apply_refresh_calls += 1

    def _request_fts_backfill_resume(self, delay_ms=250):
        self._fts_resume_delays.append(delay_ms)

    def _schedule_tab_hydration(self, delay_ms=0):
        self.hydration_delays.append(delay_ms)


class TestFetchCooldown(unittest.TestCase):
    def test_fetch_news_blocks_when_global_cooldown_is_active(self):
        dummy = _DummyFetchMain()
        dummy._set_fetch_cooldown(12, reason="rate_limit")

        with mock.patch(
            "ui.main_window_fetch_support.worker_flow.ApiWorker",
            side_effect=AssertionError("worker should not start"),
        ):
            dummy.fetch_news("AI launch", is_more=False, is_sequential=False)

        self.assertTrue(dummy.warning_messages)
        self.assertIn("API 대기 시간", dummy.warning_messages[0])
        self.assertTrue(dummy.status_bar.messages)

    def test_fetch_news_blocks_single_tab_when_api_credentials_are_invalid(self):
        dummy = _DummyFetchDoneMain()
        dummy.client_id = ""
        dummy.client_secret = ""

        with mock.patch(
            "ui.main_window_fetch_support.worker_flow.ApiWorker",
            side_effect=AssertionError("worker should not start"),
        ):
            dummy.fetch_news("AI launch", is_more=False, is_sequential=False)

        self.assertTrue(dummy.warning_messages)
        self.assertIn("API 인증 정보", dummy.warning_messages[0])
        self.assertEqual(dummy._last_fetch_request_ts, {})

    def test_sequential_fetch_advances_when_api_credentials_are_invalid(self):
        dummy = _DummyFetchDoneMain()
        dummy.client_id = ""
        dummy.client_secret = ""

        dummy.fetch_news("AI launch", is_sequential=True)

        self.assertEqual(dummy._sequential_refresh_done_keywords, ["AI launch"])

    def test_cooldown_message_clears_after_expiry(self):
        dummy = _DummyFetchMain()
        dummy._fetch_cooldown_until = time.time() - 1
        dummy._fetch_cooldown_reason = "rate_limit"

        self.assertEqual(dummy._fetch_cooldown_message("새로고침"), "")
        self.assertEqual(dummy._fetch_cooldown_reason, "")

    def test_db_fetch_error_does_not_emit_success_notifications(self):
        dummy = _DummyFetchMain()

        with mock.patch(
            "ui.main_window_fetch_support.worker_flow.QMessageBox.critical"
        ) as critical_mock:
            dummy.on_fetch_error(
                "데이터베이스 저장 실패: upsert_news failed: disk full",
                "AI launch",
                request_id=1,
                error_meta={"kind": "db_write_error"},
            )

        critical_mock.assert_called_once()
        self.assertEqual(dummy.toasts, [])
        self.assertEqual(dummy.desktop_notifications, [])

    def test_tab_refresh_policy_uses_canonical_key_before_raw_fallback(self):
        dummy = _DummyFetchMain()
        dummy.interval_idx = 1
        dummy.tab_refresh_policies = {
            "AI launch": "10",
            "ai launch|": "30",
            "경제|": "off",
        }

        self.assertEqual(dummy._tab_refresh_interval_minutes(" AI   launch "), 30)
        self.assertIsNone(dummy._tab_refresh_interval_minutes("경제"))

    def test_cleanup_worker_clears_registry_and_schedules_qobject_deletion(self):
        dummy = _DummyFetchMain()
        worker = _FakeWorker()
        thread = _FakeThread()
        handle = WorkerHandle(
            request_id=7,
            tab_keyword="AI",
            search_keyword="AI",
            db_keyword="AI",
            exclude_words=[],
            worker=cast(Any, worker),
            thread=cast(Any, thread),
        )
        dummy._worker_registry.register(handle)
        dummy._request_start_index[7] = 1

        self.assertTrue(dummy.cleanup_worker(keyword="AI", request_id=7))

        self.assertIsNone(dummy._worker_registry.get_by_request_id(7))
        self.assertNotIn(7, dummy._request_start_index)
        self.assertEqual(worker.stop_calls, 1)
        self.assertEqual(worker.delete_later_calls, 1)
        self.assertEqual(thread.quit_calls, 1)
        self.assertEqual(thread.delete_later_calls, 1)

    def test_cleanup_worker_timeout_keeps_running_thread_registered(self):
        dummy = _DummyFetchMain()
        worker = _FakeWorker()
        thread = _FakeThread(wait_result=False)
        handle = WorkerHandle(
            request_id=8,
            tab_keyword="AI",
            search_keyword="AI",
            db_keyword="AI",
            exclude_words=[],
            worker=cast(Any, worker),
            thread=cast(Any, thread),
        )
        dummy._worker_registry.register(handle)
        dummy._request_start_index[8] = 1

        self.assertFalse(dummy.cleanup_worker(keyword="AI", request_id=8, wait_ms=10))

        self.assertIsNotNone(dummy._worker_registry.get_by_request_id(8))
        self.assertEqual(dummy._worker_cleanup_timeout_count, 1)

    def test_cleanup_worker_diag_warns_after_threshold_timeouts(self):
        """cleanup timeout 누적이 임계치 도달 시 진단 알림 1회 표시."""
        dummy = _DummyFetchMain()
        for rid in range(1, 6):
            worker = _FakeWorker()
            thread = _FakeThread(wait_result=False)
            handle = WorkerHandle(
                request_id=rid,
                tab_keyword="AI",
                search_keyword="AI",
                db_keyword="AI",
                exclude_words=[],
                worker=cast(Any, worker),
                thread=cast(Any, thread),
            )
            dummy._worker_registry.register(handle)
            dummy._request_start_index[rid] = 1
            dummy.cleanup_worker(keyword="AI", request_id=rid, wait_ms=0)

        self.assertEqual(dummy._worker_cleanup_timeout_count, 5)
        self.assertTrue(dummy._worker_cleanup_diag_shown)
        self.assertTrue(any("재시작" in msg for msg in dummy.warning_messages))

    def test_cleanup_worker_diag_shown_only_once_across_more_timeouts(self):
        """진단 알림은 임계치 이후 추가 timeout에 중복 표시하지 않음."""
        dummy = _DummyFetchMain()
        for rid in range(1, 8):
            worker = _FakeWorker()
            thread = _FakeThread(wait_result=False)
            handle = WorkerHandle(
                request_id=rid,
                tab_keyword="AI",
                search_keyword="AI",
                db_keyword="AI",
                exclude_words=[],
                worker=cast(Any, worker),
                thread=cast(Any, thread),
            )
            dummy._worker_registry.register(handle)
            dummy._request_start_index[rid] = 1
            dummy.cleanup_worker(keyword="AI", request_id=rid, wait_ms=0)

        self.assertEqual(dummy._worker_cleanup_timeout_count, 7)
        diag_count = sum(1 for msg in dummy.warning_messages if "재시작" in msg)
        self.assertEqual(diag_count, 1)

    def test_cleanup_worker_diag_does_not_warn_below_threshold(self):
        """임계치 미만에서는 진단 알림 없음."""
        dummy = _DummyFetchMain()
        for rid in range(1, 4):
            worker = _FakeWorker()
            thread = _FakeThread(wait_result=False)
            handle = WorkerHandle(
                request_id=rid,
                tab_keyword="AI",
                search_keyword="AI",
                db_keyword="AI",
                exclude_words=[],
                worker=cast(Any, worker),
                thread=cast(Any, thread),
            )
            dummy._worker_registry.register(handle)
            dummy._request_start_index[rid] = 1
            dummy.cleanup_worker(keyword="AI", request_id=rid, wait_ms=0)

        self.assertEqual(dummy._worker_cleanup_timeout_count, 3)
        self.assertFalse(dummy._worker_cleanup_diag_shown)
        self.assertFalse(any("재시작" in msg for msg in dummy.warning_messages))

    def test_cleanup_worker_force_detach_clears_registry_after_timeout(self):
        dummy = _DummyFetchMain()
        worker = _FakeWorker()
        thread = _FakeThread(wait_result=False)
        handle = WorkerHandle(
            request_id=9,
            tab_keyword="AI",
            search_keyword="AI",
            db_keyword="AI",
            exclude_words=[],
            worker=cast(Any, worker),
            thread=cast(Any, thread),
        )
        dummy._worker_registry.register(handle)
        dummy._request_start_index[9] = 1

        self.assertTrue(
            dummy.cleanup_worker(keyword="AI", request_id=9, wait_ms=10, force=True)
        )

        self.assertIsNone(dummy._worker_registry.get_by_request_id(9))
        self.assertNotIn(9, dummy._request_start_index)
        self.assertEqual(dummy._worker_cleanup_timeout_count, 1)
        self.assertEqual(worker.delete_later_calls, 0)
        self.assertEqual(thread.delete_later_calls, 0)

    def test_fetch_news_skips_new_worker_when_previous_worker_is_still_stopping(self):
        dummy = _DummyFetchDoneMain()
        worker = _FakeWorker()
        thread = _FakeThread(wait_result=False)
        handle = WorkerHandle(
            request_id=9,
            tab_keyword="AI launch",
            search_keyword="AI launch",
            db_keyword="AI launch",
            exclude_words=[],
            worker=cast(Any, worker),
            thread=cast(Any, thread),
        )
        dummy._worker_registry.register(handle)

        with mock.patch(
            "ui.main_window_fetch_support.worker_flow.ApiWorker",
            side_effect=AssertionError("new worker should not start"),
        ):
            dummy.fetch_news("AI launch")

        self.assertIsNotNone(dummy._worker_registry.get_active_handle("AI launch"))
        self.assertIn("아직 종료 중", dummy.status_bar.messages[-1])
        self.assertTrue(dummy.btn_refresh.enabled)

    def test_on_fetch_done_uses_new_count_for_notifications_and_alerts(self):
        dummy = _DummyFetchDoneMain()
        result = {
            "new_items": [
                {
                    "title": "alert duplicate item",
                    "description": "desc",
                    "link": "https://example.com/new-1",
                }
            ],
            "new_count": 1,
            "added_count": 0,
            "dup_count": 1,
            "total": 5,
            "filtered": 0,
        }

        dummy.on_fetch_done(result, "AI launch", is_more=False, is_sequential=False)

        self.assertEqual(
            dummy._tab.lbl_status.text,
            "✅ 'AI launch' 업데이트 완료 (1건 새 링크, 1건 중복)",
        )
        self.assertEqual(
            dummy.toasts, ["✅ 'AI launch' 업데이트 완료 (1건 새 링크, 1건 중복)"]
        )
        self.assertEqual(
            dummy.desktop_notifications[0],
            ("📰 AI launch", "1건의 새 뉴스가 있습니다."),
        )
        self.assertEqual(
            dummy.tray_notifications[0],
            ("📰 AI launch", "1건의 새 뉴스가 도착했습니다."),
        )
        self.assertEqual(dummy.alert_inputs, [[result["new_items"][0]]])
        self.assertEqual(
            dummy.desktop_notifications[1],
            ("🔔 알림 키워드: alert", "alert duplicate item"),
        )

    def test_sequential_fetch_emits_immediate_notifications_and_accumulates_new_count(
        self,
    ):
        dummy = _DummyFetchDoneMain()
        result = {
            "new_items": [
                {
                    "title": "alert sequential item",
                    "description": "desc",
                    "link": "https://example.com/new-2",
                }
            ],
            "new_count": 1,
            "added_count": 0,
            "dup_count": 1,
            "total": 5,
            "filtered": 0,
        }

        dummy.on_fetch_done(result, "AI launch", is_more=False, is_sequential=True)

        self.assertEqual(dummy.toasts, [])
        self.assertEqual(dummy._sequential_refresh_done_keywords, ["AI launch"])
        self.assertEqual(dummy._sequential_new_count, 1)
        self.assertEqual(dummy._sequential_added_count, 0)
        self.assertEqual(dummy._sequential_dup_count, 1)
        self.assertEqual(
            dummy.desktop_notifications[0],
            ("📰 AI launch", "1건의 새 뉴스가 있습니다."),
        )
        self.assertEqual(
            dummy.tray_notifications[0],
            ("📰 AI launch", "1건의 새 뉴스가 도착했습니다."),
        )
        self.assertEqual(dummy.alert_inputs, [[result["new_items"][0]]])

    def test_auto_refresh_due_timestamp_updates_only_after_success(self):
        dummy = _DummyFetchDoneMain()
        old_ts = 1000.0
        dummy._last_auto_refresh_by_keyword = {"AI launch": old_ts}

        with mock.patch(
            "ui.main_window_fetch_support.worker_flow.time.time",
            return_value=old_ts + 601,
        ):
            due = dummy._auto_refresh_keywords_due(["AI launch"])

        self.assertEqual(due, ["AI launch"])
        self.assertEqual(dummy._last_auto_refresh_by_keyword["AI launch"], old_ts)

        dummy._sequential_refresh_is_auto = True
        with mock.patch(
            "ui.main_window_fetch_support.worker_flow.time.time",
            return_value=old_ts + 602,
        ):
            dummy.on_fetch_done(
                {
                    "new_items": [],
                    "new_count": 0,
                    "added_count": 0,
                    "dup_count": 0,
                    "total": 1,
                    "filtered": 0,
                },
                "AI launch",
                is_more=False,
                is_sequential=True,
            )

        self.assertEqual(dummy._last_auto_refresh_by_keyword["AI launch"], old_ts + 602)

    def test_finish_sequential_refresh_summarizes_new_link_count(self):
        dummy = _DummyFetchDoneMain()
        dummy._sequential_new_count = 2
        dummy._sequential_added_count = 1
        dummy._sequential_dup_count = 1
        cast(Any, _MainWindowFetchMixin)._record_sequential_result(
            cast(Any, dummy), "AI launch", status="success", new_count=2
        )

        dummy._finish_sequential_refresh()

        self.assertFalse(dummy._sequential_refresh_active)
        self.assertEqual(
            dummy.toasts[-1],
            "총 1개 탭 새로고침 완료 (성공 1·실패 0·건너뜀 0, 2건 새 링크, 1건 중복)",
        )
        self.assertEqual(
            dummy.status_bar.messages[-1],
            "총 1개 탭 새로고침 완료 (성공 1·실패 0·건너뜀 0, 2건 새 링크, 1건 중복)",
        )
        self.assertEqual(
            dummy._last_sequential_report,
            [{"keyword": "AI launch", "status": "성공", "detail": "2건 새 링크"}],
        )
        self.assertEqual(
            dummy.desktop_notifications[-1],
            ("뉴스 자동 새로고침 완료", "2건의 새 기사가 업데이트되었습니다."),
        )
        self.assertEqual(dummy.apply_refresh_calls, 1)
        self.assertEqual(dummy._fts_resume_delays, [250])
        self.assertIn(50, dummy.hydration_delays)


class TestSequentialRefreshResults(unittest.TestCase):
    def test_record_finalizes_each_keyword_once(self):
        dummy = _DummyFetchDoneMain()
        record = cast(Any, _MainWindowFetchMixin)._record_sequential_result
        record(cast(Any, dummy), "AI", status="failed", reason="네트워크 오류")
        record(cast(Any, dummy), "AI", status="success", new_count=5)
        self.assertEqual(
            dummy._sequential_tab_results["AI"],
            {"status": "failed", "new_count": 0, "reason": "네트워크 오류"},
        )

    def test_success_with_zero_new_links_is_still_success(self):
        dummy = _DummyFetchDoneMain()
        dummy._pending_refresh_keywords = ["AI launch"]
        dummy._total_refresh_count = 1
        dummy.on_fetch_done(
            {
                "new_items": [],
                "new_count": 0,
                "added_count": 0,
                "dup_count": 0,
                "total": 1,
                "filtered": 0,
            },
            "AI launch",
            is_more=False,
            is_sequential=True,
        )
        self.assertEqual(
            dummy._sequential_tab_results["AI launch"]["status"], "success"
        )
        dummy._finish_sequential_refresh()
        self.assertIn("성공 1·실패 0·건너뜀 0", dummy.toasts[-1])
        self.assertEqual(
            dummy._last_sequential_report,
            [{"keyword": "AI launch", "status": "성공", "detail": "새 링크 없음"}],
        )

    def test_error_records_failure_reason_and_advances(self):
        dummy = _DummyFetchDoneMain()
        dummy._pending_refresh_keywords = ["gone-tab"]
        dummy.on_fetch_error(
            "API 인증에 실패했습니다.",
            "gone-tab",
            is_sequential=True,
            error_meta={"kind": "auth_error"},
        )
        self.assertEqual(
            dummy._sequential_tab_results["gone-tab"]["status"], "failed"
        )
        self.assertEqual(
            dummy._sequential_refresh_done_keywords, ["gone-tab"]
        )

    def test_failure_reason_mapping(self):
        reason = _MainWindowFetchMixin._sequential_failure_reason
        self.assertEqual(reason("auth_error", "x"), "API 인증 오류")
        self.assertEqual(reason("rate_limit", "x"), "API 호출 제한")
        self.assertEqual(reason("timeout", "x"), "네트워크 오류")
        self.assertEqual(reason("db_write_error", "x"), "DB 오류")
        self.assertEqual(
            reason("unknown", "API 요청을 완료하지 못했습니다."),
            "API 요청을 완료하지 못했습니다.",
        )

    def test_process_next_refresh_skips_missing_tab(self):
        dummy = _DummyFetchMain()
        dummy._sequential_refresh_active = True
        dummy._pending_refresh_keywords = ["gone-tab", "AI launch"]
        dummy._current_refresh_idx = 0
        dummy._total_refresh_count = 2
        dummy._process_next_refresh()
        self.assertEqual(dummy._current_refresh_idx, 1)
        self.assertEqual(
            dummy._sequential_tab_results["gone-tab"]["status"], "skipped"
        )

    def test_unattempted_keywords_are_reported_as_skipped(self):
        dummy = _DummyFetchDoneMain()
        dummy._pending_refresh_keywords = ["AI launch", "gone-tab"]
        dummy._total_refresh_count = 2
        cast(Any, _MainWindowFetchMixin)._record_sequential_result(
            cast(Any, dummy), "AI launch", status="success", new_count=1
        )
        dummy._finish_sequential_refresh()
        self.assertIn("성공 1·실패 0·건너뜀 0", dummy.toasts[-1])
        self.assertEqual(
            dummy._last_sequential_report,
            [
                {"keyword": "AI launch", "status": "성공", "detail": "1건 새 링크"},
                {
                    "keyword": "gone-tab",
                    "status": "건너뜀",
                    "detail": "시도하지 못했습니다.",
                },
            ],
        )


if __name__ == "__main__":
    unittest.main()
