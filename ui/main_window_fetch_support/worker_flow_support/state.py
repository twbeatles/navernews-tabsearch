# pyright: reportGeneralTypeIssues=false, reportAttributeAccessIssue=false, reportArgumentType=false
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

from core.naver_api import current_search_limits, next_api_start

if TYPE_CHECKING:
    from ui.main_window import MainApp

logger = logging.getLogger(__name__)


class _FetchWorkerStateMixin:
    def _next_worker_request_id(self: MainApp) -> int:
        self._worker_request_seq += 1
        return self._worker_request_seq

    def _is_active_worker_request(
        self: MainApp,
        keyword: str,
        request_id: Optional[int],
    ) -> bool:
        if request_id is None:
            logger.warning(
                "Worker callback missing request_id; treating as stale: kw=%s",
                keyword,
            )
            return False
        return self._worker_registry.is_active(keyword, request_id)

    def _compute_load_more_state(
        self: MainApp,
        total: Optional[int],
        last_api_start_index: int,
    ) -> bool:
        max_start = current_search_limits().max_start
        next_start = next_api_start(last_api_start_index)
        if next_start > max_start:
            return False
        if total is None:
            return True
        return next_start <= min(max_start, max(0, int(total or 0)))

    def _apply_load_more_button_state(
        self: MainApp,
        tab_widget,
        total: Optional[int],
        last_api_start_index: int,
    ) -> bool:
        is_maintenance_active = getattr(
            self, "is_maintenance_mode_active", lambda: False
        )
        if is_maintenance_active():
            tab_widget.btn_load.setEnabled(False)
            tab_widget.btn_load.setText("유지보수 중")
            return False

        has_more = self._compute_load_more_state(total, last_api_start_index)
        if has_more:
            tab_widget.btn_load.setEnabled(True)
            tab_widget.btn_load.setText("이전 기사 가져오기")
        else:
            tab_widget.btn_load.setEnabled(False)
            tab_widget.btn_load.setText("모두 가져옴")
        return has_more
