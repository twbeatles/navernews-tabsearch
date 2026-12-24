# pyright: reportAttributeAccessIssue=false, reportArgumentType=false
from __future__ import annotations

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QDateEdit,
)


class _NewsTabDateFilterControlsMixin:
    def _toggle_date_filter(self, checked: bool):
        """날짜 필터 표시/숨김 토글"""
        self.date_container.setVisible(checked)
        if checked:
            self.date_container.adjustSize()
            self.date_container.updateGeometry()
            self.date_container.repaint()
            self._refresh_date_filter_controls()
            return

        was_active = self._date_filter_active
        self._date_filter_active = False
        self._refresh_date_filter_controls()
        if was_active:
            if self._should_block_db_action("date filter clear"):
                return
            self.load_data_from_db()
        else:
            self.update_status_label()

    def _update_date_toggle_style(self, checked: bool):
        """기간 필터 적용 여부를 앱 스타일시트의 ``active`` 속성으로 알린다.

        색은 앱 QSS가 정하므로 테마를 바꾸면 이 위젯들도 함께 바뀐다.
        """
        widgets = [self.btn_date_toggle]
        if (
            hasattr(self, "date_start")
            and hasattr(self, "date_end")
            and hasattr(self, "lbl_tilde")
        ):
            widgets += [self.date_start, self.date_end]
        for widget in widgets:
            widget.setProperty("active", bool(checked))
            style = widget.style()
            style.unpolish(widget)
            style.polish(widget)

    def _refresh_date_filter_controls(self):
        active = bool(self._date_filter_active)
        self.btn_date_toggle.setText("기간 적용 중" if active else "기간")
        interactive = (
            self.btn_date_toggle.isChecked() and not self._maintenance_mode_active
        )
        self.btn_apply_date.setEnabled(interactive)
        self.btn_clear_date.setEnabled(active and not self._maintenance_mode_active)
        self.date_start.setEnabled(interactive)
        self.date_end.setEnabled(interactive)
        self._update_date_toggle_style(active)

    def _set_date_edit_value(self, widget: QDateEdit, date_value: QDate):
        widget.blockSignals(True)
        try:
            widget.setDate(date_value)
        finally:
            widget.blockSignals(False)

    def _normalize_date_inputs(self):
        start_date = self.date_start.date()
        end_date = self.date_end.date()
        if start_date > end_date:
            self._set_date_edit_value(self.date_end, start_date)
        return self.date_start.date(), self.date_end.date()

    def _on_date_start_changed(self, selected_date: QDate):
        if selected_date > self.date_end.date():
            self._set_date_edit_value(self.date_end, selected_date)
        if self._date_filter_active:
            self._request_db_reload("날짜 필터 변경")

    def _on_date_end_changed(self, selected_date: QDate):
        if selected_date < self.date_start.date():
            self._set_date_edit_value(self.date_start, selected_date)
        if self._date_filter_active:
            self._request_db_reload("날짜 필터 변경")

    def _apply_date_filter(self):
        self._normalize_date_inputs()
        self._date_filter_active = True
        self._refresh_date_filter_controls()
        self._request_db_reload("날짜 필터 적용")

    def _clear_date_filter(self):
        if not self._date_filter_active:
            self.update_status_label()
            return
        self._date_filter_active = False
        self._refresh_date_filter_controls()
        self._request_db_reload("날짜 필터 해제")
