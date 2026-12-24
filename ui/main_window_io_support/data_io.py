# pyright: reportAttributeAccessIssue=false, reportArgumentType=false, reportGeneralTypeIssues=false
from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import TYPE_CHECKING, Any, Dict

from PySide6.QtCore import QTimer

from core.validation import ValidationUtils
from core.workers import DBQueryScope, IterativeJobWorker, delete_qthread_when_finished

if TYPE_CHECKING:
    from ui.main_window import MainApp

from ui.main_window_io_support.exports import (
    _dialogs_for,
    default_export_dir,
    export_items_to_csv,
    export_items_to_json,
    export_items_to_markdown,
    export_scope_to_csv,
    export_scope_to_json,
    export_scope_to_markdown,
    import_bookmarks_notes_from_csv,
    resolve_export_target,
)

logger = logging.getLogger(__name__)
EXPORT_CHUNK_SIZE = 500


class _MainWindowDataIOMixin:
    def on_database_maintenance_completed(
        self: MainApp,
        operation: str,
        affected_count: int = 0,
    ):
        """Refresh open tabs and badges after direct DB maintenance."""
        if self.is_maintenance_mode_active():
            logger.info(
                "Skipping UI sync while maintenance mode is still active: op=%s, count=%s",
                operation,
                affected_count,
            )
            return
        try:
            for _index, widget in self._iter_news_tabs():
                refresh_tags = getattr(widget, "_refresh_tag_filter_options", None)
                if callable(refresh_tags):
                    refresh_tags()
                if widget.needs_initial_hydration():
                    self._enqueue_tab_hydration(widget.keyword, prioritize=False)
                    continue
                widget.load_data_from_db()
            self._schedule_badge_refresh(delay_ms=0)
            self.update_tray_tooltip()
            QTimer.singleShot(300, self.update_tray_tooltip)
            self._schedule_tab_hydration(25)
            logger.info(
                "UI sync completed after DB maintenance: op=%s, count=%s",
                operation,
                affected_count,
            )
        except Exception as e:
            logger.warning("UI sync after DB maintenance failed: %s", e)

    def export_data(self: MainApp):
        """현재 탭의 필터 전체 결과를 CSV·Markdown·JSON 중 선택한 형식으로 저장한다."""
        dialogs = _dialogs_for(self)
        export_worker = getattr(self, "_export_worker", None)
        if export_worker is not None and export_worker.isRunning():
            self._cancel_export_job()
            return

        should_block_db_action = getattr(self, "should_block_db_action", None)
        if callable(should_block_db_action) and should_block_db_action("CSV 내보내기"):
            return

        cur_widget = self._current_news_tab()
        if cur_widget is None:
            dialogs.information(self, "알림", "내보낼 뉴스가 없습니다.")
            return

        known_total = int(getattr(cur_widget, "_total_filtered_count", 0) or 0)
        loaded_count = len(getattr(cur_widget, "filtered_data_cache", []))
        if max(known_total, loaded_count) <= 0:
            dialogs.information(self, "알림", "내보낼 뉴스가 없습니다.")
            return

        keyword = cur_widget.keyword
        safe_keyword = ValidationUtils.safe_filename_component(keyword, fallback="news")
        default_name = os.path.join(
            default_export_dir(),
            f"{safe_keyword}_뉴스_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
        )
        fname, selected_filter = dialogs.get_save_file_name(
            self,
            "데이터 내보내기",
            default_name,
            "CSV Files (*.csv);;Markdown Digest (*.md);;JSON Files (*.json);;All Files (*)",
        )
        if not fname:
            return
        export_format, fname, needs_confirm = resolve_export_target(
            fname, selected_filter
        )
        if needs_confirm and not dialogs.ask_yes_no(
            self,
            "데이터 내보내기",
            f"다음 파일로 {export_format.upper()} 형식으로 저장합니다.\n\n{fname}\n\n계속할까요?",
        ):
            return

        scope_builder = getattr(cur_widget, "_build_query_scope", None)
        if callable(scope_builder):
            try:
                self._start_export_job(
                    scope_builder(), keyword, fname, export_format=export_format
                )
            except TypeError as exc:
                if "export_format" not in str(exc):
                    raise
                self._start_export_job(scope_builder(), keyword, fname)
            return

        visible_items = list(getattr(cur_widget, "filtered_data_cache", []))
        if not visible_items:
            dialogs.information(self, "알림", "내보낼 뉴스가 없습니다.")
            return

        try:
            if export_format == "json":
                result = export_items_to_json(visible_items, fname, keyword)
            elif export_format == "markdown":
                result = export_items_to_markdown(
                    visible_items,
                    fname,
                    keyword,
                    publisher_aliases=getattr(self, "publisher_aliases", {}),
                )
            else:
                result = export_items_to_csv(visible_items, fname, keyword)
        except Exception as e:
            dialogs.warning(self, "오류", f"내보내기 중 오류가 발생했습니다:\n{e}")
            return

        self.show_success_toast(
            f"총 {int(result.get('count', 0) or 0)}개 항목을 저장했습니다."
        )
        dialogs.information(self, "완료", f"파일이 저장되었습니다:\n{result['path']}")

    def _start_export_job(
        self: MainApp,
        scope: DBQueryScope,
        keyword: str,
        output_path: str,
        *,
        export_format: str = "csv",
    ) -> None:
        self._export_target_path = str(output_path or "")
        self._export_cancel_requested = False
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self.action_export.setText("내보내기 취소\tCtrl+S")
        self.action_export.setEnabled(True)
        fmt_lower = str(export_format).lower()
        if fmt_lower == "json":
            export_format = "json"
            label = "JSON"
            job_fn = export_scope_to_json
        elif fmt_lower == "markdown":
            export_format = "markdown"
            label = "Markdown"
            job_fn = export_scope_to_markdown
        else:
            export_format = "csv"
            label = "CSV"
            job_fn = export_scope_to_csv
        self._status_bar().showMessage(f"{label} 내보내기를 시작합니다...")

        job_args = (
            self._require_db(),
            scope,
            output_path,
            keyword,
            EXPORT_CHUNK_SIZE,
        )
        worker = IterativeJobWorker(
            job_fn,
            *job_args,
            **(
                {"publisher_aliases": getattr(self, "publisher_aliases", {})}
                if export_format == "markdown"
                else {}
            ),
        )
        self._export_worker = worker
        worker.progress.connect(self._on_export_progress)
        worker.finished.connect(self._on_export_finished)
        worker.error.connect(self._on_export_error)
        worker.cancelled.connect(self._on_export_cancelled)
        delete_qthread_when_finished(worker)
        worker.start()

    def _cancel_export_job(self: MainApp) -> None:
        worker = getattr(self, "_export_worker", None)
        if worker is None or not worker.isRunning():
            return
        self._export_cancel_requested = True
        self.action_export.setEnabled(False)
        self.action_export.setText("내보내기 취소 중…")
        self._status_bar().showMessage("내보내기 취소 요청 중...")
        worker.requestInterruption()

    def _reset_export_ui(self: MainApp) -> None:
        self.progress.setVisible(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.action_export.setText(self._export_action_text)
        self.action_export.setEnabled(not self.is_maintenance_mode_active())
        self._export_worker = None
        self._export_target_path = ""
        self._export_cancel_requested = False

    def _on_export_progress(self: MainApp, payload: Dict[str, Any]) -> None:
        current = int(payload.get("current", 0) or 0)
        total = int(payload.get("total", 0) or 0)
        message = str(payload.get("message", "") or "")
        if total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(min(current, total))
        else:
            self.progress.setRange(0, 0)
        if message:
            self._status_bar().showMessage(message)

    def _on_export_finished(self: MainApp, result: Dict[str, Any]) -> None:
        exported_count = int(result.get("count", 0) or 0)
        target_path = str(result.get("path", "") or self._export_target_path)
        self._reset_export_ui()
        self.show_success_toast(f"총 {exported_count}개 항목을 저장했습니다.")
        fmt = str(result.get("format", "csv") or "csv").lower()
        if fmt == "json":
            label = "JSON"
        elif fmt == "markdown":
            label = "Markdown"
        else:
            label = "CSV"
        self._status_bar().showMessage(
            f"{label} 내보내기 완료 ({exported_count}개)", 4000
        )
        _dialogs_for(self).information(
            self, "완료", f"파일이 저장되었습니다:\n{target_path}"
        )

    def _on_export_error(self: MainApp, error_msg: str) -> None:
        self._reset_export_ui()
        _dialogs_for(self).warning(
            self, "오류", f"내보내기 중 오류가 발생했습니다:\n{error_msg}"
        )

    def _on_export_cancelled(self: MainApp) -> None:
        self._reset_export_ui()
        self._status_bar().showMessage("내보내기를 취소했습니다.", 3000)
        self.show_warning_toast("내보내기를 취소했습니다.")

    def import_csv_bookmarks_notes(self: MainApp) -> None:
        """Import bookmark/note state for existing article links only."""
        dialogs = _dialogs_for(self)
        csv_worker = getattr(self, "_csv_import_worker", None)
        if csv_worker is not None and csv_worker.isRunning():
            dialogs.information(
                self, "CSV 가져오기", "이미 CSV 가져오기가 진행 중입니다."
            )
            return
        export_worker = getattr(self, "_export_worker", None)
        if export_worker is not None and export_worker.isRunning():
            dialogs.warning(
                self, "CSV 가져오기", "CSV 내보내기가 끝난 뒤 다시 시도하세요."
            )
            return

        fname, _ = dialogs.get_open_file_name(
            self,
            "CSV 메모/북마크 가져오기",
            "",
            "CSV Files (*.csv);;All Files (*)",
        )
        if not fname:
            return

        started = True
        reason = ""
        begin_maintenance = getattr(self, "begin_database_maintenance", None)
        if callable(begin_maintenance):
            try:
                started, reason = begin_maintenance("csv_import")
            except Exception as exc:
                started = False
                reason = str(exc)
        if not started:
            dialogs.warning(
                self,
                "CSV 가져오기",
                reason
                or "현재 DB 작업이 진행 중이라 CSV 가져오기를 시작할 수 없습니다.",
            )
            return

        self._csv_import_maintenance_active = callable(begin_maintenance)
        self._csv_import_last_result = {
            "processed": 0,
            "updated": 0,
            "unchanged": 0,
            "missing": 0,
            "failed": 0,
            "truncated_notes": 0,
            "last_row": 1,
        }
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.progress.setValue(0)
        self._status_bar().showMessage("CSV 가져오기를 시작합니다...")

        worker = IterativeJobWorker(
            import_bookmarks_notes_from_csv,
            self._require_db(),
            fname,
            EXPORT_CHUNK_SIZE,
        )
        self._csv_import_worker = worker
        worker.progress.connect(self._on_csv_import_progress)
        worker.finished.connect(self._on_csv_import_finished)
        worker.error.connect(self._on_csv_import_error)
        worker.cancelled.connect(self._on_csv_import_cancelled)
        delete_qthread_when_finished(worker)
        worker.start()

    def _finish_csv_import_ui(self: MainApp) -> None:
        self.progress.setVisible(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self._csv_import_worker = None
        if bool(getattr(self, "_csv_import_maintenance_active", False)):
            try:
                self.end_database_maintenance()
            except Exception:
                pass
        self._csv_import_maintenance_active = False

    def _on_csv_import_progress(self: MainApp, payload: Dict[str, Any]) -> None:
        self._csv_import_last_result = dict(payload)
        current = int(payload.get("current", 0) or 0)
        total = int(payload.get("total", 0) or 0)
        message = str(payload.get("message", "") or "")
        if total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(min(current, total))
        else:
            self.progress.setRange(0, 0)
        if message:
            self._status_bar().showMessage(message)

    def _on_csv_import_finished(self: MainApp, result: Dict[str, Any]) -> None:
        processed = int(result.get("processed", 0) or 0)
        updated = int(result.get("updated", 0) or 0)
        missing = int(result.get("missing", 0) or 0)
        unchanged = int(result.get("unchanged", 0) or 0)
        failed = int(result.get("failed", 0) or 0)
        last_row = int(result.get("last_row", 0) or 0)
        truncated_notes = int(result.get("truncated_notes", 0) or 0)
        self._finish_csv_import_ui()
        suffix = f" / 긴 메모 잘림 {truncated_notes}개" if truncated_notes else ""
        self._status_bar().showMessage(
            f"CSV 가져오기 완료: 갱신 {updated} / 동일 {unchanged} / 없음 {missing} / 실패 {failed}{suffix}",
            5000,
        )
        self.show_success_toast(f"CSV 가져오기 완료: {updated}개 기사 갱신")
        self.on_database_maintenance_completed("csv_import", updated)
        _dialogs_for(self).information(
            self,
            "CSV 가져오기 완료",
            f"처리 행: {processed:,}개 (마지막 CSV 행 {last_row:,})\n"
            f"기존 기사 갱신: {updated:,}개\n변경 없음: {unchanged:,}개\n"
            f"기사가 없음: {missing:,}개\n실패: {failed:,}개"
            + (
                f"\n10,000자를 넘겨 잘린 메모: {truncated_notes:,}개"
                if truncated_notes
                else ""
            ),
        )

    def _on_csv_import_error(self: MainApp, error_msg: str) -> None:
        worker = getattr(self, "_csv_import_worker", None)
        partial = dict(
            getattr(worker, "last_progress_payload", {})
            or getattr(self, "_csv_import_last_result", {})
            or {}
        )
        self._finish_csv_import_ui()
        self._status_bar().showMessage("CSV 가져오기에 실패했습니다.", 4000)
        _dialogs_for(self).warning(
            self,
            "CSV 가져오기 오류",
            f"CSV 가져오기 중 오류가 발생했습니다:\n{error_msg}\n\n"
            f"오류 전 반영: {int(partial.get('updated', 0) or 0):,}개 / "
            f"처리: {int(partial.get('processed', 0) or 0):,}행 / "
            f"마지막 CSV 행: {int(partial.get('last_row', 0) or 0):,}",
        )

    def _on_csv_import_cancelled(self: MainApp) -> None:
        worker = getattr(self, "_csv_import_worker", None)
        partial = dict(
            getattr(worker, "last_progress_payload", {})
            or getattr(self, "_csv_import_last_result", {})
            or {}
        )
        self._finish_csv_import_ui()
        message = (
            f"CSV 가져오기를 취소했습니다. 부분 반영 {int(partial.get('updated', 0) or 0):,}개 / "
            f"처리 {int(partial.get('processed', 0) or 0):,}행"
        )
        self._status_bar().showMessage(message, 5000)
        self.show_warning_toast(message)
        _dialogs_for(self).information(
            self,
            "CSV 가져오기 취소",
            message + f"\n마지막 CSV 행: {int(partial.get('last_row', 0) or 0):,}",
        )
