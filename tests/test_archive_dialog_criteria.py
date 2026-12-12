"""제안 1·5 회귀: 아카이브 검색 조건 확정·날짜 검증·행 동작·비동기 일치."""

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import news_scraper_pro as app
from ui.dialogs_support.archive_search import ArchiveSearchDialog


def _wait_loaded(dialog, timeout: float = 10.0) -> bool:
    app_instance = QApplication.instance()
    assert app_instance is not None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app_instance.processEvents()
        if not dialog._archive_loading:
            app_instance.processEvents()
            return True
        time.sleep(0.01)
    return not dialog._archive_loading


def _make_item(idx: int, ts: str, publisher: str = "example.com") -> dict:
    return {
        "title": f"archive-title-{idx}",
        "description": f"archive-desc-{idx}",
        "link": f"https://example.com/archive/{idx}",
        "pubDate": ts,
        "publisher": publisher,
    }


class TestArchiveDialogCriteria(unittest.TestCase):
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
                _make_item(1, "2026-01-10T09:00:00"),
                _make_item(2, "2026-02-10T09:00:00"),
                _make_item(3, "2026-03-10T09:00:00"),
            ],
            "AI",
        )
        self.db.set_tags("https://example.com/archive/1", ["solo"])
        self.dialog = ArchiveSearchDialog(self.db)
        self.dialog.limit = 2
        self.assertTrue(_wait_loaded(self.dialog))

    def tearDown(self):
        try:
            self.dialog.close()
        finally:
            self.db.close()
            self._td.cleanup()

    def test_invalid_start_date_blocks_query(self):
        before_total = self.dialog.total
        before_criteria = dict(self.dialog._applied_criteria or {})
        self.dialog.txt_start.setText("2026-02-30")
        self.dialog.search_first()
        # 쿼리를 보내지 않으므로 로딩이 시작되지 않는다.
        self.assertFalse(self.dialog._archive_loading)
        self.assertFalse(self.dialog.date_error_label.isHidden())
        self.assertIn("시작일", self.dialog.date_error_label.text())
        # 쿼리를 보내지 않으므로 확정 조건·합계가 그대로다.
        self.assertEqual(self.dialog._applied_criteria, before_criteria)
        self.assertEqual(self.dialog.total, before_total)

    def test_reversed_range_blocks_query(self):
        before_criteria = dict(self.dialog._applied_criteria or {})
        self.dialog.txt_start.setText("2026-03-01")
        self.dialog.txt_end.setText("2026-01-01")
        self.dialog.search_first()
        self.assertFalse(self.dialog._archive_loading)
        self.assertFalse(self.dialog.date_error_label.isHidden())
        self.assertEqual(self.dialog._applied_criteria, before_criteria)

    def test_single_sided_and_same_day_dates_are_valid(self):
        self.dialog.txt_start.setText("2026-02-01")
        self.dialog.search_first()
        self.assertTrue(_wait_loaded(self.dialog))
        self.assertTrue(self.dialog.date_error_label.isHidden())
        self.assertEqual(self.dialog.total, 2)

        self.dialog.txt_start.setText("2026-02-10")
        self.dialog.txt_end.setText("2026-02-10")
        self.dialog.search_first()
        self.assertTrue(_wait_loaded(self.dialog))
        self.assertTrue(self.dialog.date_error_label.isHidden())
        self.assertEqual(self.dialog.total, 1)

    def test_page_navigation_reuses_applied_criteria(self):
        self.dialog.search_first()
        self.assertTrue(_wait_loaded(self.dialog))
        self.assertEqual(self.dialog.total, 3)
        # 입력값을 바꿔도 새 검색 전에는 마지막 적용 조건이 유지된다.
        # (태그 'solo'는 1건에만 붙어 있어 조건이 바뀌면 total이 1이 된다.)
        self.dialog.txt_tag.setText("solo")
        self.dialog.next_page()
        self.assertTrue(_wait_loaded(self.dialog))
        self.assertEqual(self.dialog.total, 3)
        self.assertEqual(self.dialog.offset, 2)
        self.assertEqual(self.dialog.result_list.count(), 1)

    def test_offset_clamped_when_last_row_leaves_scope(self):
        self.dialog.search_first()
        self.assertTrue(_wait_loaded(self.dialog))
        self.dialog.offset = 10
        self.dialog.load_page()
        self.assertTrue(_wait_loaded(self.dialog))
        self.assertLess(self.dialog.offset, 3)
        self.assertGreater(self.dialog.result_list.count(), 0)

    def test_stale_responses_do_not_overwrite_newer_search(self):
        first_id = self.dialog._archive_request_id
        self.dialog.txt_tag.setText("solo")
        self.dialog.search_first()
        second_id = self.dialog._archive_request_id
        self.assertGreater(second_id, first_id)
        # 늦은 응답(이전 요청 ID)은 무시된다.
        self.dialog._on_archive_loaded(
            {"rows": [], "total": 99, "offset": 0, "request_id": first_id}
        )
        self.assertNotEqual(self.dialog.total, 99)
        self.assertTrue(_wait_loaded(self.dialog))
        self.assertEqual(self.dialog.total, 1)

    def test_context_menu_targets_clicked_row(self):
        self.dialog.search_first()
        self.assertTrue(_wait_loaded(self.dialog))
        self.assertGreaterEqual(self.dialog.result_list.count(), 2)
        self.dialog.result_list.setCurrentRow(0)
        first_link = self.dialog._selected_link()
        second_rect = self.dialog.result_list.visualItemRect(
            self.dialog.result_list.item(1)
        )
        self.dialog._context_item_for_pos(second_rect.center())
        second_link = self.dialog._selected_link()
        self.assertNotEqual(first_link, second_link)
        self.assertIn("/archive/", second_link)

    def test_keyboard_context_menu_keeps_selected_row(self):
        self.dialog.search_first()
        self.assertTrue(_wait_loaded(self.dialog))
        self.dialog.result_list.setCurrentRow(0)
        expected = self.dialog._selected_link()
        self.dialog._context_item_for_pos(None)
        self.assertEqual(self.dialog._selected_link(), expected)

    def test_stale_error_and_cancel_do_not_cover_newer_search(self):
        self.dialog.search_first()
        self.assertTrue(_wait_loaded(self.dialog))
        self.assertEqual(self.dialog.total, 3)
        self.dialog.txt_tag.setText("solo")
        self.dialog.search_first()
        # 새 검색이 진행 중일 때 이전 워커의 오류·취소는 무시된다.
        with mock.patch.object(
            type(self.dialog), "sender", return_value=object()
        ):
            self.dialog._on_archive_failed("이전 오류")
            self.assertTrue(self.dialog._archive_loading)
            self.dialog._on_archive_cancelled()
            self.assertTrue(self.dialog._archive_loading)
        self.assertTrue(_wait_loaded(self.dialog))
        self.assertEqual(self.dialog.total, 1)

    def test_direct_error_call_still_reports_failure(self):
        with mock.patch(
            "ui.dialogs_support.archive_search.QMessageBox"
        ) as message_box:
            self.dialog._archive_loading = True
            self.dialog._on_archive_failed("직접 호출")
        self.assertFalse(self.dialog._archive_loading)
        self.assertEqual(
            self.dialog.result_label.text(), "검색에 실패했습니다. 다시 시도해주세요."
        )
        self.assertTrue(message_box.warning.called)

    def test_close_with_running_export_detaches_worker(self):
        from core.workers import IterativeJobWorker

        release = threading.Event()
        entered = threading.Event()

        def job(context):
            entered.set()
            release.wait(30)
            return {"count": 0, "path": ""}

        worker = IterativeJobWorker(job, parent=self.dialog)
        self.dialog._export_worker = worker
        worker.start()
        app_instance = QApplication.instance()
        assert app_instance is not None
        deadline = time.monotonic() + 15
        while not entered.is_set() and time.monotonic() < deadline:
            app_instance.processEvents()
            time.sleep(0.01)
        self.assertTrue(entered.is_set())
        self.assertTrue(worker.isRunning())
        self.dialog.close()
        self.assertIsNone(self.dialog._export_worker)
        self.assertIsNone(worker.parent())
        # 닫힌 뒤 늦게 도착하는 결과 슬롯은 실제 종료 시 자동 연결
        # 해제되므로, 테스트에서도 연결을 끊어 모달 경합을 제거한다.
        for signal in (worker.finished, worker.error, worker.cancelled):
            try:
                signal.disconnect()
            except (TypeError, RuntimeError):
                pass
        release.set()
        deadline = time.monotonic() + 15
        while worker.isRunning() and time.monotonic() < deadline:
            app_instance.processEvents()
            time.sleep(0.01)
        self.assertFalse(worker.isRunning())


class _FakeExportContext:
    def check_cancelled(self):
        return None

    def report(self, **kwargs):
        return None


class TestArchiveCsvExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.db = app.DatabaseManager(
            str(Path(self._td.name) / "db.sqlite"), max_connections=2
        )
        items = [
            _make_item(idx, f"2026-01-{(idx % 28) + 1:02d}T09:00:00")
            for idx in range(1, 56)
        ]
        self.db.upsert_news(items, "AI")
        self.db.delete_link("https://example.com/archive/3")

    def tearDown(self):
        self.db.close()
        self._td.cleanup()

    def _criteria(self, **overrides):
        criteria = {
            "filter_txt": "",
            "notes_txt": "",
            "publisher_filter": "",
            "publisher_aliases": {},
            "tag_filter": "",
            "only_bookmark": False,
            "only_unread": False,
            "include_deleted": False,
            "start_date": None,
            "end_date": None,
            "sort_mode": "최신순",
        }
        criteria.update(overrides)
        return criteria

    def _read_csv(self, path):
        import csv as csv_module

        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv_module.reader(f)
            header = next(reader)
            rows = list(reader)
        return header, rows

    def test_export_writes_full_result_beyond_page_limit(self):
        out = str(Path(self._td.name) / "archive.csv")
        result = ArchiveSearchDialog._run_archive_export(
            _FakeExportContext(), self.db, self._criteria(), out
        )
        expected = self.db.search_archive(**self._criteria(), limit=100, offset=0)
        self.assertEqual(result["count"], len(expected))
        self.assertGreater(len(expected), 50)
        _header, rows = self._read_csv(out)
        self.assertEqual(
            [row[1] for row in rows], [row["link"] for row in expected]
        )

    def test_export_with_deleted_marks_deletion_column(self):
        out = str(Path(self._td.name) / "archive_deleted.csv")
        criteria = self._criteria(include_deleted=True)
        result = ArchiveSearchDialog._run_archive_export(
            _FakeExportContext(), self.db, criteria, out
        )
        expected = self.db.search_archive(**criteria, limit=100, offset=0)
        self.assertEqual(result["count"], len(expected))
        _header, rows = self._read_csv(out)
        by_link = {row[1]: row for row in rows}
        self.assertEqual(
            by_link["https://example.com/archive/3"][11], "삭제됨"
        )
        self.assertEqual(by_link["https://example.com/archive/4"][11], "")

    def test_export_failure_preserves_existing_file(self):
        out = str(Path(self._td.name) / "keep.csv")
        Path(out).write_text("기존 내용", encoding="utf-8")
        blocker = str(Path(self._td.name) / "blocker")
        Path(blocker).write_text("x", encoding="utf-8")
        with self.assertRaises(OSError):
            ArchiveSearchDialog._run_archive_export(
                _FakeExportContext(),
                self.db,
                self._criteria(),
                str(Path(blocker) / "keep.csv"),
            )
        self.assertEqual(Path(out).read_text(encoding="utf-8"), "기존 내용")


if __name__ == "__main__":
    unittest.main()
