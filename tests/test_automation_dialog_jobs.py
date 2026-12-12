# pyright: reportGeneralTypeIssues=false, reportAttributeAccessIssue=false, reportArgumentType=false
"""ISSUE-001·ISSUE-002 회귀: 자동화 미리보기·적용 겹침 금지와 종료 중 워커 보호."""

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

import news_scraper_pro as app
from ui.dialogs import AutomationRulesDialog


def _wait_until(predicate, timeout: float = 10.0) -> bool:
    app_instance = QApplication.instance()
    assert app_instance is not None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app_instance.processEvents()
        if predicate():
            app_instance.processEvents()
            return True
        time.sleep(0.01)
    return bool(predicate())


def _rules():
    return [{"name": "r", "keywords": ["AI"], "mark_read": True, "enabled": True}]


class TestAutomationJobOverlap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.db = app.DatabaseManager(
            str(Path(self._td.name) / "db.sqlite"), max_connections=2
        )
        self.db.upsert_news(
            [
                {
                    "title": "AI launch",
                    "description": "d",
                    "link": "https://example.com/1",
                    "pubDate": "Mon, 01 Jan 2024 00:00:00 +0000",
                    "publisher": "example.com",
                }
            ],
            "AI",
            query_key="ai|",
        )
        self._release = threading.Event()

        def provider(context=None):
            self._release.wait(10)
            return self.db.fetch_news("AI", query_key="ai|")

        self.dialog = AutomationRulesDialog(
            _rules(), provider, self._apply_callback, lambda rules: None
        )

    def tearDown(self):
        try:
            self._release.set()
            self.dialog.close()
        finally:
            self.db.close()
            self._td.cleanup()

    def _apply_callback(self, rows, rules, dry_run=True, refresh=True, context=None):
        return {
            "matched": 0,
            "tagged": 0,
            "read": 0,
            "bookmarked": 0,
            "suppressed": 0,
            "suppressed_links": [],
            "mutations": [],
        }

    def test_apply_is_blocked_while_preview_runs(self):
        self.dialog.preview()
        self.assertTrue(
            _wait_until(lambda: self.dialog._preview_worker is not None)
        )
        with mock.patch(
            "ui.dialogs_support.automation_rules.QMessageBox"
        ):
            self.dialog.apply_now()
        self.assertIsNone(self.dialog._apply_worker)
        with mock.patch(
            "ui.dialogs_support.automation_rules.QMessageBox"
        ):
            self._release.set()
            self.assertTrue(
                _wait_until(lambda: self.dialog._preview_worker is None)
            )

    def test_preview_is_blocked_while_apply_runs(self):
        with mock.patch(
            "ui.dialogs_support.automation_rules.QMessageBox"
        ):
            self.dialog.apply_now()
        self.assertTrue(
            _wait_until(lambda: self.dialog._apply_worker is not None)
        )
        with mock.patch(
            "ui.dialogs_support.automation_rules.QMessageBox"
        ):
            self.dialog.preview()
        self.assertIsNone(self.dialog._preview_worker)
        with mock.patch(
            "ui.dialogs_support.automation_rules.QMessageBox"
        ):
            self._release.set()
            self.assertTrue(
                _wait_until(lambda: self.dialog._apply_worker is None)
            )

    def test_cancel_stops_running_worker_and_hides_button(self):
        self.dialog.preview()
        self.assertTrue(
            _wait_until(lambda: self.dialog._preview_worker is not None)
        )
        worker = self.dialog._preview_worker
        assert worker is not None
        with mock.patch(
            "ui.dialogs_support.automation_rules.QMessageBox"
        ):
            self.dialog.cancel_running_job()
            self._release.set()
            self.assertTrue(
                _wait_until(lambda: self.dialog._preview_worker is None)
            )
        self.assertFalse(worker.isRunning())
        self.assertTrue(self.dialog.btn_cancel.isHidden())

    def test_cancel_visibility_follows_remaining_workers(self):
        running = SimpleNamespace(isRunning=lambda: True)
        stopped = SimpleNamespace(isRunning=lambda: False)
        self.dialog._preview_worker = running  # type: ignore[assignment]
        self.dialog._apply_worker = stopped  # type: ignore[assignment]
        self.dialog._update_cancel_visibility()
        self.assertFalse(self.dialog.btn_cancel.isHidden())
        self.dialog._preview_worker = None
        self.dialog._apply_worker = None
        self.dialog._update_cancel_visibility()
        self.assertTrue(self.dialog.btn_cancel.isHidden())


@mock.patch("ui.dialogs_support.automation_rules.QMessageBox")
class TestAutomationDialogClose(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.db = app.DatabaseManager(
            str(Path(self._td.name) / "db.sqlite"), max_connections=2
        )
        self._release = threading.Event()
        self._entered = threading.Event()

        def provider(context=None):
            self._entered.set()
            self._release.wait(30)
            return []

        self.dialog = AutomationRulesDialog(
            _rules(), provider, self._apply_callback, lambda rules: None
        )

    def tearDown(self):
        try:
            self._release.set()
        finally:
            self.db.close()
            self._td.cleanup()

    def _apply_callback(self, rows, rules, dry_run=True, refresh=True, context=None):
        return {
            "matched": 0,
            "tagged": 0,
            "read": 0,
            "bookmarked": 0,
            "suppressed": 0,
            "suppressed_links": [],
            "mutations": [],
        }

    def test_close_with_running_worker_detaches_and_settles(self, _msgbox):
        try:
            self.dialog.preview()
            self.assertTrue(
                _wait_until(lambda: self.dialog._preview_worker is not None)
            )
            worker = self.dialog._preview_worker
            assert worker is not None
            # 워커가 실제로 작업에 진입해 멈춘 뒤에 닫아야 detach 경로를 탄다.
            # 시작 직후 닫으면 진입 검사가 먼저 취소되어 스레드가 즉시 끝난다.
            self.assertTrue(
                _wait_until(lambda: self._entered.is_set(), timeout=15.0)
            )
            self.dialog.close()
            # 대화상자는 닫히고 워커 참조는 비워진다. 멈추지 않은 스레드는
            # 부모가 분리되어 대화상자 파괴와 함께 삭제되지 않는다.
            self.assertIsNone(self.dialog._preview_worker)
            self.assertIsNone(worker.parent())
            # 닫힌 뒤 늦게 도착하는 결과·취소 슬롯은 실제 종료 시 자동 연결
            # 해제되므로, 테스트에서도 연결을 끊어 모달 경합을 제거한다.
            for signal in (worker.finished, worker.error, worker.cancelled):
                try:
                    signal.disconnect()
                except (TypeError, RuntimeError):
                    pass
            self._release.set()
            self.assertTrue(
                _wait_until(lambda: not worker.isRunning(), timeout=15.0)
            )
            # 스레드가 끝난 뒤에도 전달 대기 중인 슬롯이 있을 수 있으므로
            # posted 이벤트를 모두 비운다.
            QCoreApplication.sendPostedEvents(self.dialog)
        finally:
            self._release.set()


if __name__ == "__main__":
    unittest.main()
