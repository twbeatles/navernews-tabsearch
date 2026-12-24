import csv
import logging
import os
import tempfile
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, QUrl, Slot
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from core.content_filters import normalize_tags, tags_to_csv, truncate_note
from core.logging_setup import configure_logging
from core.publisher_aliases import canonical_publisher, normalize_publisher_aliases
from core.text_utils import parse_date_string
from core.workers import (
    InterruptibleReadWorker,
    IterativeJobWorker,
    _normalized_http_url,
    delete_qthread_when_finished,
    retain_worker_until_finished,
)
from ui.main_window_io_support.exports import _export_row, default_export_dir

configure_logging()
logger = logging.getLogger(__name__)


class ArchiveSearchDialog(QDialog):
    def __init__(self, db, publisher_aliases=None, refresh_callback=None, parent=None):
        super().__init__(parent)
        self.db = db
        self.publisher_aliases = normalize_publisher_aliases(publisher_aliases or {})
        self.refresh_callback = refresh_callback
        self.offset = 0
        self.limit = 50
        self.total = 0
        # 마지막으로 실행한 검색의 확정 조건. 페이지 이동과 상태 변경 후
        # 다시 보기에는 입력 위젯 값이 아니라 이 조건을 재사용한다.
        self._applied_criteria: Optional[Dict[str, Any]] = None
        # 비동기 페이지 조회 상태. 요청 ID로 늦은 응답을 걸러낸다.
        self._archive_request_id = 0
        self._archive_worker: Optional[InterruptibleReadWorker] = None
        self._archive_loading = False
        self._export_worker: Optional[IterativeJobWorker] = None
        self.setWindowTitle("저장된 기사 검색")
        self.resize(760, 560)
        layout = QVBoxLayout(self)
        self.txt_search = QLineEdit()
        self.txt_search.setPlaceholderText("저장된 모든 기사의 제목·요약에서 찾기")
        self.txt_search.setAccessibleName("제목/요약 검색")
        self.txt_notes = QLineEdit()
        self.txt_notes.setPlaceholderText("메모")
        self.txt_notes.setAccessibleName("메모 검색")
        self.txt_publisher = QLineEdit()
        self.txt_publisher.setPlaceholderText("출처 또는 별칭")
        self.txt_publisher.setAccessibleName("출처 또는 별칭 검색")
        self.txt_tag = QLineEdit()
        self.txt_tag.setPlaceholderText("태그")
        self.txt_tag.setAccessibleName("태그 검색")
        self.txt_start = QLineEdit()
        self.txt_start.setPlaceholderText("YYYY-MM-DD")
        self.txt_start.setAccessibleName("시작일 YYYY-MM-DD")
        self.txt_end = QLineEdit()
        self.txt_end.setPlaceholderText("YYYY-MM-DD")
        self.txt_end.setAccessibleName("종료일 YYYY-MM-DD")
        self.btn_search = QPushButton("검색")
        self.btn_search.setDefault(True)
        search_row = QHBoxLayout()
        search_row.addWidget(self.txt_search, 1)
        search_row.addWidget(self.btn_search)
        layout.addLayout(search_row)
        # 보조 조건은 두 줄로 모아 결과 목록이 창의 대부분을 쓰게 한다.
        self.sort_combo = QComboBox()
        self.sort_combo.addItems(["최신순", "오래된순"])
        self.sort_combo.setAccessibleName("정렬 순서")
        criteria_grid = QGridLayout()
        criteria_grid.setHorizontalSpacing(8)
        for index, (label, field) in enumerate(
            (
                ("출처", self.txt_publisher),
                ("태그", self.txt_tag),
                ("메모", self.txt_notes),
                ("시작일", self.txt_start),
                ("종료일", self.txt_end),
                ("정렬", self.sort_combo),
            )
        ):
            row_index, column = divmod(index, 3)
            criteria_grid.addWidget(QLabel(label), row_index, column * 2)
            criteria_grid.addWidget(field, row_index, column * 2 + 1)
            criteria_grid.setColumnStretch(column * 2 + 1, 1)
        layout.addLayout(criteria_grid)
        self.date_error_label = QLabel("")
        self.date_error_label.setObjectName("Hint")
        self.date_error_label.setWordWrap(True)
        self.date_error_label.hide()
        layout.addWidget(self.date_error_label)
        row = QHBoxLayout()
        self.chk_bookmark = QCheckBox("북마크만")
        self.chk_unread = QCheckBox("안 읽은 것만")
        self.chk_include_deleted = QCheckBox("삭제 기사 포함")
        row.addWidget(self.chk_bookmark)
        row.addWidget(self.chk_unread)
        row.addWidget(self.chk_include_deleted)
        row.addStretch()
        self.result_label = QLabel("")
        row.addWidget(self.result_label)
        layout.addLayout(row)
        self.result_list = QListWidget()
        self.result_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.result_list.setAccessibleName("검색 결과")
        layout.addWidget(self.result_list, 1)
        hint = QLabel(
            "더블클릭하면 기사가 열리고, 우클릭하면 북마크·메모·태그를 쓸 수 있습니다."
        )
        hint.setObjectName("Hint")
        layout.addWidget(hint)
        nav = QHBoxLayout()
        self.btn_prev = QPushButton("이전")
        self.btn_next = QPushButton("다음")
        self.btn_export_csv = QPushButton("검색 결과 내보내기 (CSV)")
        self.btn_export_csv.setToolTip("현재 검색 조건의 전체 결과를 CSV로 저장합니다")
        btn_close = QPushButton("닫기")
        nav.addWidget(self.btn_prev)
        nav.addWidget(self.btn_next)
        nav.addWidget(self.btn_export_csv)
        nav.addStretch()
        nav.addWidget(btn_close)
        layout.addLayout(nav)
        self.btn_search.clicked.connect(self.search_first)
        self.btn_prev.clicked.connect(self.prev_page)
        self.btn_next.clicked.connect(self.next_page)
        self.btn_export_csv.clicked.connect(self.export_results_to_csv)
        self.result_list.itemDoubleClicked.connect(lambda _item: self.open_selected())
        self.result_list.customContextMenuRequested.connect(self.show_context_menu)
        btn_close.clicked.connect(self.accept)
        self.search_first()

    def _criteria(self) -> Dict[str, Any]:
        return {
            "filter_txt": self.txt_search.text().strip(),
            "notes_txt": self.txt_notes.text().strip(),
            "publisher_filter": self.txt_publisher.text().strip(),
            "publisher_aliases": self.publisher_aliases,
            "tag_filter": self.txt_tag.text().strip(),
            "only_bookmark": self.chk_bookmark.isChecked(),
            "only_unread": self.chk_unread.isChecked(),
            "include_deleted": self.chk_include_deleted.isChecked(),
            "start_date": self.txt_start.text().strip() or None,
            "end_date": self.txt_end.text().strip() or None,
            "sort_mode": self.sort_combo.currentText(),
        }

    def _validated_dates(self) -> Tuple[Optional[str], Optional[str], str]:
        """입력된 날짜 범위를 검증한다. (start, end, error)를 반환한다."""
        start_raw = self.txt_start.text().strip()
        end_raw = self.txt_end.text().strip()
        start: Optional[str] = None
        end: Optional[str] = None
        if start_raw:
            try:
                datetime.strptime(start_raw, "%Y-%m-%d")
            except ValueError:
                return None, None, (
                    f"⚠ 시작일 형식이 올바르지 않습니다: '{start_raw}' "
                    "(YYYY-MM-DD, 예: 2026-01-15)"
                )
            start = start_raw
        if end_raw:
            try:
                datetime.strptime(end_raw, "%Y-%m-%d")
            except ValueError:
                return None, None, (
                    f"⚠ 종료일 형식이 올바르지 않습니다: '{end_raw}' "
                    "(YYYY-MM-DD, 예: 2026-12-01)"
                )
            end = end_raw
        if start is not None and end is not None and start > end:
            return None, None, "⚠ 시작일이 종료일보다 늦습니다. 날짜 범위를 확인해주세요."
        return start, end, ""

    def search_first(self) -> None:
        start, end, error = self._validated_dates()
        if error:
            self.date_error_label.setText(error)
            self.date_error_label.show()
            return
        self.date_error_label.hide()
        criteria = self._criteria()
        criteria["start_date"] = start
        criteria["end_date"] = end
        self.offset = 0
        self._applied_criteria = criteria
        self.load_page()

    def prev_page(self) -> None:
        self.offset = max(0, self.offset - self.limit)
        self.load_page()

    def next_page(self) -> None:
        if self.offset + self.limit < self.total:
            self.offset += self.limit
        self.load_page()

    @staticmethod
    def _run_archive_query(
        conn,
        db,
        criteria: Dict[str, Any],
        offset: int,
        limit: int,
        request_id: int,
    ) -> Dict[str, Any]:
        """읽기 스냅샷에서 집계와 목록을 같은 트랜잭션으로 조회한다."""
        count_kwargs = {k: v for k, v in criteria.items() if k != "sort_mode"}
        if conn is not None:
            total = int(db.count_archive(conn=conn, **count_kwargs))
            rows = db.search_archive(conn=conn, **criteria, limit=limit, offset=offset)
        else:
            total = int(db.count_archive(**count_kwargs))
            rows = db.search_archive(**criteria, limit=limit, offset=offset)
        return {
            "rows": [dict(row) for row in rows],
            "total": total,
            "offset": offset,
            "request_id": request_id,
        }

    def load_page(self) -> None:
        # 새 검색이 확정 지은 조건을 재사용한다. 입력 위젯을 수정한 뒤
        # 페이지를 넘기거나 상태를 바꿔도 마지막 적용 조건이 유지된다.
        if self._applied_criteria is None:
            self._applied_criteria = self._criteria()
        criteria = dict(self._applied_criteria)
        self._archive_request_id += 1
        request_id = self._archive_request_id
        old_worker = self._archive_worker
        if old_worker is not None:
            for signal in (
                old_worker.finished,
                old_worker.error,
                old_worker.cancelled,
            ):
                try:
                    signal.disconnect()
                except (TypeError, RuntimeError):
                    pass
            try:
                old_worker.stop()
            except Exception:
                pass
            self._archive_worker = None
        worker = InterruptibleReadWorker(
            self.db,
            self._run_archive_query,
            self.db,
            criteria,
            max(0, int(self.offset)),
            max(1, int(self.limit or 50)),
            request_id,
            parent=self,
        )
        self._archive_worker = worker
        self._set_archive_loading(True)
        worker.finished.connect(self._on_archive_loaded)
        worker.error.connect(self._on_archive_failed)
        worker.cancelled.connect(self._on_archive_cancelled)
        delete_qthread_when_finished(worker)
        worker.start()

    def _set_archive_loading(self, loading: bool) -> None:
        self._archive_loading = loading
        self.btn_search.setEnabled(not loading)
        self.btn_prev.setEnabled(not loading and self.offset > 0)
        self.btn_next.setEnabled(
            not loading and self.offset + self.limit < self.total
        )
        if loading:
            self.result_label.setText("⏳ 검색 중...")

    @Slot(object)
    def _on_archive_loaded(self, result: object) -> None:
        payload = dict(result) if isinstance(result, dict) else {}
        if int(payload.get("request_id", -1) or -1) != self._archive_request_id:
            return
        total = max(0, int(payload.get("total", 0) or 0))
        offset = max(0, int(payload.get("offset", 0) or 0))
        rows = list(payload.get("rows", []) or [])
        # 마지막 행을 수정해 검색 조건에서 빠지면 빈 페이지가 될 수
        # 있으므로, 범위를 벗어난 offset을 마지막 페이지로 보정한다.
        if total > 0 and offset >= total:
            page = max(1, int(self.limit or 50))
            self.offset = max(0, ((total - 1) // page) * page)
            if self.offset != offset:
                self.load_page()
                return
        self.total = total
        self.offset = offset
        self._render_archive_rows(rows, total)
        self._set_archive_loading(False)

    def _is_current_archive_worker_signal(self) -> bool:
        # 성공 응답과 달리 오류·취소는 요청 ID를 싣지 않는다. 교체된 이전
        # 워커에서 뒤늦게 도착한 신호가 진행 중 검색 화면을 덮지 않도록
        # 발신자가 현재 워커일 때만 처리한다. 직접 호출(sender 없음)은
        # 테스트 경로이므로 그대로 처리한다.
        sender = self.sender()
        return sender is None or sender is self._archive_worker

    @Slot(str)
    def _on_archive_failed(self, message: str) -> None:
        if not self._is_current_archive_worker_signal():
            return
        self._set_archive_loading(False)
        self.result_label.setText("검색에 실패했습니다. 다시 시도해주세요.")
        QMessageBox.warning(
            self, "아카이브 검색", f"검색에 실패했습니다.\n\n{message}"
        )

    @Slot()
    def _on_archive_cancelled(self) -> None:
        if not self._is_current_archive_worker_signal():
            return
        self._set_archive_loading(False)

    def _render_archive_rows(
        self, rows: List[Dict[str, Any]], total: int
    ) -> None:
        self.result_list.clear()
        for row in rows:
            publisher = canonical_publisher(
                row.get("publisher", ""), self.publisher_aliases
            )
            meta = [
                str(publisher or "출처없음"),
                parse_date_string(str(row.get("pubDate", "") or "")),
                "읽음" if row.get("is_read") else "안 읽음",
            ]
            if row.get("is_bookmarked"):
                meta.append("북마크")
            if int(row.get("is_deleted", 0) or 0):
                meta.append("삭제됨")
            item = QListWidgetItem(
                f"{row.get('title', '') or '(제목 없음)'}\n"
                + " · ".join(part for part in meta if part)
            )
            item.setData(Qt.ItemDataRole.UserRole, dict(row))
            self.result_list.addItem(item)
        if total == 0:
            self.result_label.setText("검색 결과가 없습니다.")
        else:
            start = self.offset + 1
            end = min(self.offset + len(rows), total)
            self.result_label.setText(f"{start}-{end} / {total}개")
        self.btn_prev.setEnabled(self.offset > 0)
        self.btn_next.setEnabled(self.offset + self.limit < total)

    @staticmethod
    def _run_archive_export(
        context,
        db,
        criteria: Dict[str, Any],
        output_path: str,
    ) -> Dict[str, Any]:
        """확정 검색 조건의 전체 결과를 읽기 스냅샷에서 CSV로 기록한다."""
        conn = db.open_read_connection()
        try:
            conn.execute("BEGIN")
            count_kwargs = {
                k: v for k, v in criteria.items() if k != "sort_mode"
            }
            total = int(db.count_archive(conn=conn, **count_kwargs))
            if total <= 0:
                raise ValueError("내보낼 검색 결과가 없습니다.")
            directory = os.path.dirname(os.path.abspath(output_path)) or "."
            os.makedirs(directory, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(
                prefix=".archive_export_", suffix=".tmp", dir=directory
            )
            written = 0
            try:
                with os.fdopen(fd, "w", newline="", encoding="utf-8-sig") as f:
                    writer = csv.writer(f)
                    writer.writerow(
                        [
                            "제목",
                            "링크",
                            "날짜",
                            "출처",
                            "요약",
                            "읽음",
                            "북마크",
                            "메모",
                            "중복",
                            "태그",
                            "원문링크",
                            "삭제",
                        ]
                    )
                    chunk = 500
                    offset = 0
                    while written < total:
                        context.check_cancelled()
                        rows = db.search_archive(
                            conn=conn, **criteria, limit=chunk, offset=offset
                        )
                        if not rows:
                            break
                        offset += len(rows)
                        for item in rows:
                            context.check_cancelled()
                            row = dict(item)
                            deleted = (
                                "삭제됨"
                                if int(row.get("is_deleted", 0) or 0)
                                else ""
                            )
                            writer.writerow(_export_row(row) + [deleted])
                            written += 1
                        f.flush()
                        os.fsync(f.fileno())
                        context.report(
                            current=written,
                            total=total,
                            message=f"아카이브 내보내는 중... ({written}/{total})",
                        )
                os.replace(tmp_path, output_path)
            except Exception:
                if os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass
                raise
            return {"count": written, "path": output_path}
        finally:
            db.close_read_connection(conn)

    def export_results_to_csv(self) -> None:
        worker = self._export_worker
        if worker is not None and worker.isRunning():
            worker.stop()
            return
        criteria = dict(
            self._applied_criteria
            if self._applied_criteria is not None
            else self._criteria()
        )
        if self.total <= 0:
            QMessageBox.information(
                self, "아카이브 검색", "내보낼 검색 결과가 없습니다."
            )
            return
        if criteria.get("include_deleted"):
            answer = QMessageBox.question(
                self,
                "아카이브 검색",
                f"삭제된 기사를 포함한 검색 결과 전체({self.total}개)를 CSV로 저장합니다.\n"
                "저장된 파일의 '삭제' 열에서 삭제된 기사를 구분할 수 있습니다.\n\n계속할까요?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        default_name = os.path.join(
            default_export_dir(),
            f"archive_search_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
        )
        fname, _selected = QFileDialog.getSaveFileName(
            self,
            "아카이브 검색 결과 내보내기",
            default_name,
            "CSV Files (*.csv);;All Files (*)",
        )
        if not fname:
            return
        if not str(fname).lower().endswith(".csv"):
            fname = f"{fname}.csv"
        job_worker = IterativeJobWorker(
            self._run_archive_export, self.db, criteria, fname, parent=self
        )
        self._export_worker = job_worker
        self.btn_export_csv.setText("내보내기 취소")
        job_worker.progress.connect(self._on_archive_export_progress)
        job_worker.finished.connect(self._on_archive_export_finished)
        job_worker.error.connect(self._on_archive_export_error)
        job_worker.cancelled.connect(self._on_archive_export_cancelled)
        delete_qthread_when_finished(job_worker)
        job_worker.start()

    @Slot(object)
    def _on_archive_export_progress(self, payload: object) -> None:
        message = ""
        if isinstance(payload, dict):
            message = str(payload.get("message", "") or "")
        if message:
            self.result_label.setText(message)

    @Slot(object)
    def _on_archive_export_finished(self, result: object) -> None:
        self._export_worker = None
        self.btn_export_csv.setText("검색 결과 내보내기 (CSV)")
        payload = dict(result) if isinstance(result, dict) else {}
        count = int(payload.get("count", 0) or 0)
        path = str(payload.get("path", "") or "")
        self.result_label.setText(f"{count}개를 저장했습니다.")
        QMessageBox.information(
            self, "아카이브 검색", f"총 {count}개 항목을 저장했습니다.\n\n{path}"
        )

    @Slot(str)
    def _on_archive_export_error(self, message: str) -> None:
        self._export_worker = None
        self.btn_export_csv.setText("검색 결과 내보내기 (CSV)")
        QMessageBox.warning(
            self, "아카이브 검색", f"내보내기에 실패했습니다.\n\n{message}"
        )

    @Slot()
    def _on_archive_export_cancelled(self) -> None:
        self._export_worker = None
        self.btn_export_csv.setText("검색 결과 내보내기 (CSV)")
        self.result_label.setText("내보내기를 취소했습니다.")

    def _stop_dialog_workers(self) -> None:
        # 실행 중인 워커와 함께 대화상자가 삭제되면 QThread가 실행 중
        # 삭제되어 비정상 종료할 수 있다. 중단 요청 후 남은 스레드는
        # 부모를 떼어 유지했다가 종료 시점에 정리한다.
        workers = [
            worker
            for worker in (self._archive_worker, self._export_worker)
            if worker is not None
        ]
        for worker in workers:
            try:
                if worker.isRunning():
                    worker.stop()
            except Exception:
                pass
        for worker in workers:
            try:
                if worker.isRunning() and not worker.wait(1000):
                    worker.setParent(None)
                    retain_worker_until_finished(worker)
            except Exception:
                pass
        self._archive_worker = None
        self._export_worker = None

    def closeEvent(self, event: QCloseEvent) -> None:
        self._stop_dialog_workers()
        super().closeEvent(event)

    def _selected_row(self) -> Optional[Dict[str, Any]]:
        item = self.result_list.currentItem()
        if item is None:
            return None
        row = item.data(Qt.ItemDataRole.UserRole)
        return dict(row) if isinstance(row, dict) else None

    def _selected_link(self) -> str:
        row = self._selected_row()
        return str((row or {}).get("link", "") or "").strip()

    def _notify_changed(self) -> None:
        if callable(self.refresh_callback):
            self.refresh_callback()

    def _reload_after_action(self) -> None:
        self.load_page()
        self._notify_changed()

    def open_selected(self) -> None:
        row = self._selected_row()
        if not row:
            return
        link = _normalized_http_url(str(row.get("link", "") or ""))
        if not link:
            QMessageBox.warning(
                self, "아카이브 검색", "열 수 있는 http/https 링크가 없습니다."
            )
            return
        if not QDesktopServices.openUrl(QUrl(link)):
            QMessageBox.warning(
                self, "아카이브 검색", "브라우저에서 링크를 열지 못했습니다."
            )
            return
        try:
            self.db.update_status(link, "is_read", 1)
        except Exception as exc:
            QMessageBox.warning(
                self, "아카이브 검색", f"읽음 처리에 실패했습니다.\n\n{exc}"
            )
            return
        self._reload_after_action()

    def open_origin_selected(self) -> None:
        row = self._selected_row() or {}
        link = str(row.get("link", "") or "").strip()
        origin = _normalized_http_url(str(row.get("originallink", "") or ""))
        if not origin or origin == link:
            QMessageBox.information(
                self, "아카이브 검색", "원문 링크가 없는 기사입니다."
            )
            return
        if not QDesktopServices.openUrl(QUrl(origin)):
            QMessageBox.warning(
                self, "아카이브 검색", "브라우저에서 원문 링크를 열지 못했습니다."
            )
            return
        try:
            self.db.update_status(link, "is_read", 1)
        except Exception as exc:
            QMessageBox.warning(
                self, "아카이브 검색", f"읽음 처리에 실패했습니다.\n\n{exc}"
            )
            return
        self._reload_after_action()

    def toggle_bookmark(self) -> None:
        row = self._selected_row()
        link = self._selected_link()
        if not row or not link:
            return
        next_value = 0 if int(row.get("is_bookmarked", 0) or 0) else 1
        try:
            self.db.update_status(link, "is_bookmarked", next_value)
            self._reload_after_action()
        except Exception as exc:
            QMessageBox.warning(
                self, "아카이브 검색", f"북마크 변경에 실패했습니다.\n\n{exc}"
            )

    def toggle_read(self) -> None:
        row = self._selected_row()
        link = self._selected_link()
        if not row or not link:
            return
        next_value = 0 if int(row.get("is_read", 0) or 0) else 1
        try:
            self.db.update_status(link, "is_read", next_value)
            self._reload_after_action()
        except Exception as exc:
            QMessageBox.warning(
                self, "아카이브 검색", f"읽음 상태 변경에 실패했습니다.\n\n{exc}"
            )

    def edit_note(self) -> None:
        row = self._selected_row()
        link = self._selected_link()
        if not row or not link:
            return
        current = str(row.get("notes", "") or "")
        text, ok = QInputDialog.getMultiLineText(self, "메모 편집", "메모:", current)
        if not ok:
            return
        note_value, note_truncated = truncate_note(text)
        try:
            save_note = getattr(self.db, "save_note", None)
            if callable(save_note):
                save_note(link, note_value)
            else:
                self.db.update_status(link, "notes", note_value)
            self._reload_after_action()
            if note_truncated:
                QMessageBox.information(
                    self, "메모 편집", "메모가 10,000자로 잘려 저장되었습니다."
                )
        except Exception as exc:
            QMessageBox.warning(
                self, "아카이브 검색", f"메모 저장에 실패했습니다.\n\n{exc}"
            )

    def edit_tags(self) -> None:
        row = self._selected_row()
        link = self._selected_link()
        if not row or not link:
            return
        current_tags = row.get("tags", "")
        if not current_tags:
            try:
                current_tags = tags_to_csv(self.db.get_tags(link))
            except Exception:
                current_tags = ""
        text, ok = QInputDialog.getText(
            self, "태그 편집", "태그(쉼표 구분):", text=str(current_tags or "")
        )
        if not ok:
            return
        try:
            self.db.set_tags(link, normalize_tags(text))
            self._reload_after_action()
        except Exception as exc:
            QMessageBox.warning(
                self, "아카이브 검색", f"태그 저장에 실패했습니다.\n\n{exc}"
            )

    def restore_deleted(self) -> None:
        row = self._selected_row()
        link = self._selected_link()
        if not row or not link:
            return
        if not int(row.get("is_deleted", 0) or 0):
            return
        try:
            restore = getattr(self.db, "restore_deleted_link", None)
            if not callable(restore) or not restore(link):
                QMessageBox.warning(
                    self, "아카이브 검색", "복구할 삭제 기사를 찾지 못했습니다."
                )
                return
            self._reload_after_action()
        except Exception as exc:
            QMessageBox.warning(
                self, "아카이브 검색", f"기사 복구에 실패했습니다.\n\n{exc}"
            )

    def _context_item_for_pos(self, pos):
        # 우클릭한 항목을 동작 대상으로 확정한다. 키보드 메뉴(위치 없음)일
        # 때만 기존 선택 행을 사용한다.
        clicked = self.result_list.itemAt(pos) if pos is not None else None
        if clicked is not None:
            self.result_list.setCurrentItem(clicked)
            return clicked
        return self.result_list.currentItem()

    def show_context_menu(self, pos) -> None:
        if self._context_item_for_pos(pos) is None:
            return
        row = self._selected_row() or {}
        is_deleted = bool(int(row.get("is_deleted", 0) or 0))
        menu = QMenu(self)
        action_open = menu.addAction("열기")
        action_origin = menu.addAction("원문 열기")
        action_bookmark = menu.addAction("북마크 / 해제")
        action_read = menu.addAction("읽음 / 안 읽음 전환")
        action_note = menu.addAction("메모 편집")
        action_tags = menu.addAction("태그 편집")
        action_restore = menu.addAction("삭제 기사 복구") if is_deleted else None
        selected = menu.exec(self.result_list.mapToGlobal(pos))
        if selected == action_open:
            self.open_selected()
        elif selected == action_origin:
            self.open_origin_selected()
        elif selected == action_bookmark:
            self.toggle_bookmark()
        elif selected == action_read:
            self.toggle_read()
        elif selected == action_note:
            self.edit_note()
        elif selected == action_tags:
            self.edit_tags()
        elif action_restore is not None and selected == action_restore:
            self.restore_deleted()


__all__ = ["ArchiveSearchDialog"]
