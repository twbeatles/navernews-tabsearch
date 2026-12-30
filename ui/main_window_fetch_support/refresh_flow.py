# pyright: reportGeneralTypeIssues=false, reportAttributeAccessIssue=false, reportArgumentType=false
from __future__ import annotations

import html
import logging
import time
import traceback
from datetime import datetime
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from PySide6.QtCore import QMutexLocker, QTimer
from PySide6.QtWidgets import QMessageBox

from core.keyword_groups import select_group_refresh_targets
from core.naver_api import effective_sequential_pages
from core.query_parser import dedupe_keywords_by_fetch_key, has_positive_keyword
from core.text_utils import RE_HTML_TAGS

if TYPE_CHECKING:
    from ui.main_window import MainApp

logger = logging.getLogger(__name__)


class _MainWindowRefreshFlowMixin:
    def _current_fetch_cooldown_seconds(self: MainApp) -> int:
        remaining = int(
            max(
                0.0,
                float(getattr(self, "_fetch_cooldown_until", 0.0) or 0.0) - time.time(),
            )
        )
        if remaining <= 0:
            self._fetch_cooldown_until = 0.0
            self._fetch_cooldown_reason = ""
        return remaining

    def _set_fetch_cooldown(
        self: MainApp,
        seconds: int,
        *,
        reason: str,
    ) -> None:
        safe_seconds = max(0, int(seconds))
        if safe_seconds <= 0:
            return
        until = time.time() + safe_seconds
        current_until = float(getattr(self, "_fetch_cooldown_until", 0.0) or 0.0)
        if until > current_until:
            self._fetch_cooldown_until = until
            self._fetch_cooldown_reason = str(reason or "").strip()

    def _fetch_cooldown_message(self: MainApp, action_label: str) -> str:
        remaining = self._current_fetch_cooldown_seconds()
        if remaining <= 0:
            return ""
        reason = str(getattr(self, "_fetch_cooldown_reason", "") or "").strip()
        suffix = f" ({reason})" if reason else ""
        return f"{action_label}은(는) 잠시 후 다시 시도해주세요. API 대기 시간 {remaining}초 남음{suffix}"

    def _prepare_refresh_keywords(
        self: MainApp,
        keywords: List[str],
    ) -> List[str]:
        prepared: List[str] = []
        for keyword in keywords:
            try:
                normalized_keyword = str(keyword or "").strip()
                if not normalized_keyword or not has_positive_keyword(
                    normalized_keyword
                ):
                    continue
                if normalized_keyword not in prepared:
                    prepared.append(normalized_keyword)
            except Exception as e:
                logger.error("Failed to normalize refresh keyword '%s': %s", keyword, e)
        return prepared

    def _global_refresh_interval_minutes(self: MainApp) -> Optional[int]:
        minutes = [10, 30, 60, 120, 360]
        idx = int(getattr(self, "interval_idx", 5) or 0)
        if 0 <= idx < len(minutes):
            return minutes[idx]
        return None

    def _tab_refresh_interval_minutes(self: MainApp, keyword: str) -> Optional[int]:
        policies = getattr(self, "tab_refresh_policies", {})
        canonical_key = ""
        canonical_for_keyword = getattr(self, "_canonical_fetch_key_for_keyword", None)
        if callable(canonical_for_keyword):
            canonical_key = str(canonical_for_keyword(keyword) or "")
        policy = str(
            policies.get(canonical_key, policies.get(keyword, "inherit"))
            if isinstance(policies, dict)
            else "inherit"
        ).lower()
        if policy == "off":
            return None
        if policy == "inherit":
            return self._global_refresh_interval_minutes()
        try:
            minutes = int(policy)
        except ValueError:
            return self._global_refresh_interval_minutes()
        if minutes in {10, 30, 60, 120, 360}:
            return minutes
        return self._global_refresh_interval_minutes()

    def _auto_refresh_keywords_due(self: MainApp, keywords: List[str]) -> List[str]:
        now_ts = time.time()
        due_keywords: List[str] = []
        last_by_keyword = getattr(self, "_last_auto_refresh_by_keyword", {})
        for keyword in self._prepare_refresh_keywords(keywords):
            interval_minutes = self._tab_refresh_interval_minutes(keyword)
            if interval_minutes is None:
                continue
            last_ts = float(last_by_keyword.get(keyword, 0.0) or 0.0)
            if last_ts <= 0 or now_ts - last_ts >= interval_minutes * 60:
                due_keywords.append(keyword)
        self._last_auto_refresh_by_keyword = last_by_keyword
        return due_keywords

    def _refresh_block_reason(
        self: MainApp,
        action_label: str = "새로고침",
    ) -> str:
        if self.is_maintenance_mode_active():
            return self._maintenance_block_message(action_label)
        if self._sequential_refresh_active:
            return "다른 새로고침이 이미 진행 중입니다. 완료 후 다시 시도해 주세요."
        cooldown_msg = self._fetch_cooldown_message(action_label)
        if cooldown_msg:
            return cooldown_msg
        valid, msg = self._validate_api_credentials()
        if not valid:
            return f"API 인증 정보가 준비되지 않아 {action_label}을(를) 실행할 수 없습니다. {msg}"
        return ""

    def _notify_refresh_blocked(
        self: MainApp,
        message: str,
    ) -> None:
        if not message:
            return
        self._status_bar().showMessage(message, 4000)
        self.show_warning_toast(message)

    def _is_awaited_sequential_keyword(
        self: MainApp,
        keyword: str,
    ) -> bool:
        """Whether the sequential chain is currently parked waiting on keyword."""
        if not bool(getattr(self, "_sequential_refresh_active", False)):
            return False
        try:
            pending = list(getattr(self, "_pending_refresh_keywords", []) or [])
            idx = int(getattr(self, "_current_refresh_idx", 0) or 0)
        except (TypeError, ValueError):
            return False
        return 0 <= idx < len(pending) and pending[idx] == keyword

    def _advance_sequential_if_awaiting(
        self: MainApp,
        keyword: str,
    ) -> bool:
        """Advance the sequential chain when it is parked on keyword.

        A stale worker callback or a forcibly detached worker would otherwise
        leave ``_sequential_refresh_active`` set forever, blocking every later
        refresh with "already in progress".
        """
        if self._is_awaited_sequential_keyword(keyword):
            self._on_sequential_fetch_done(keyword)
            return True
        return False

    def _abort_sequential_refresh(self: MainApp) -> None:
        """Silently drop sequential state (used when shutdown preempts refresh)."""
        self._sequential_refresh_active = False
        self._pending_refresh_keywords = []
        self._current_refresh_idx = 0
        self._total_refresh_count = 0
        self._sequential_refresh_is_auto = False
        self._sequential_effective_pages = None
        self._sequential_coalesced_map = {}
        self._sequential_quota_skipped = []
        with QMutexLocker(self._refresh_mutex):
            self._refresh_in_progress = False
        try:
            self.progress.setVisible(False)
        except Exception:
            pass
        try:
            self.btn_refresh.setEnabled(True)
        except Exception:
            pass

    def _begin_sequential_refresh(
        self: MainApp,
        keywords: List[str],
        *,
        auto_refresh: bool = False,
    ) -> bool:
        prepared_keywords = self._prepare_refresh_keywords(keywords)
        if not prepared_keywords:
            self._status_bar().showMessage("새로고침할 탭이 없습니다.")
            return False

        # 같은 검색어·제외어 탭은 API 요청이 동일하므로 하나로 합친다.
        primaries, coalesced_map = dedupe_keywords_by_fetch_key(prepared_keywords)
        if not primaries:
            self._status_bar().showMessage("새로고침할 탭이 없습니다.")
            return False

        # 일일 잔여 한도에 맞춰 실행 계획을 세운다. 각 탭은 최소 1콜이므로
        # 잔여보다 탭이 많으면 오래된 탭부터 남기고 나머지는 다음으로 미룬다.
        remaining = None
        quota_tracker = getattr(self, "_api_quota", None)
        if quota_tracker is not None:
            try:
                remaining = int(quota_tracker.remaining)
            except Exception:
                remaining = None
        planned = list(primaries)
        quota_skipped: List[str] = []
        if remaining is not None and remaining <= 0:
            self._status_bar().showMessage(
                "오늘 API 호출 잔여가 없어 새로고침을 시작하지 않았습니다. "
                "자정 이후에 다시 시도해주세요.",
                5000,
            )
            try:
                self.show_warning_toast(
                    "오늘 API 호출 잔여가 없어 새로고침을 시작하지 않았습니다."
                )
            except Exception:
                pass
            return False
        if remaining is not None and remaining < len(planned):
            last_map = dict(
                getattr(self, "_last_auto_refresh_by_keyword", {}) or {}
            )
            if auto_refresh:
                planned = sorted(
                    planned, key=lambda k: float(last_map.get(k, 0.0) or 0.0)
                )
            kept = set(planned[: max(0, int(remaining))])
            quota_skipped = [k for k in planned if k not in kept]
            planned = [k for k in planned if k in kept]
            if not planned:
                self._status_bar().showMessage(
                    "오늘 API 호출 잔여가 부족해 새로고침을 미뤘습니다.", 5000
                )
                return False
        effective_pages = effective_sequential_pages(
            len(planned), getattr(self, "refresh_page_count", 1), remaining
        )
        if effective_pages <= 0:
            self._status_bar().showMessage(
                "오늘 API 호출 잔여가 없어 새로고침을 시작하지 않았습니다.", 5000
            )
            return False

        self._pending_refresh_keywords = planned
        self._sequential_refresh_active = True
        self._current_refresh_idx = 0
        self._total_refresh_count = len(planned)
        self._sequential_new_count = 0
        self._sequential_added_count = 0
        self._sequential_dup_count = 0
        self._sequential_tab_results = {}
        self._sequential_finalized = set()
        self._sequential_refresh_is_auto = bool(auto_refresh)
        self._sequential_effective_pages = int(effective_pages)
        self._sequential_coalesced_map = dict(coalesced_map)
        self._sequential_quota_skipped = list(quota_skipped)
        for skipped_keyword in quota_skipped:
            self._record_sequential_result(
                skipped_keyword,
                status="skipped",
                reason="오늘 API 호출 잔여가 부족해 다음 새로고침으로 미뤘습니다.",
            )
        coalesced_total = sum(len(v) for v in coalesced_map.values())
        if coalesced_total > 0 or quota_skipped:
            logger.info(
                "Sequential refresh planned: tabs=%s coalesced=%s "
                "quota_skipped=%s pages=%s",
                len(planned),
                coalesced_total,
                len(quota_skipped),
                effective_pages,
            )
        pause_fts_backfill = getattr(self, "_pause_fts_backfill", None)
        if callable(pause_fts_backfill):
            pause_fts_backfill(retry_delay_ms=1000)

        self.progress.setVisible(True)
        self.progress.setRange(0, self._total_refresh_count)
        self.progress.setValue(0)
        self._status_bar().showMessage(
            f"새로고침 중... (0/{self._total_refresh_count})"
        )
        self.btn_refresh.setEnabled(False)
        self._process_next_refresh()
        return True

    def _safe_refresh_all(self: MainApp):
        """Timer-safe refresh wrapper."""
        if self.is_maintenance_mode_active():
            logger.info("Automatic refresh skipped during maintenance mode")
            self._status_bar().showMessage(
                self._maintenance_block_message("자동 새로고침"),
                3000,
            )
            return

        if self._network_error_count >= self._max_network_errors:
            if self._network_available:
                logger.warning(
                    "Automatic refresh paused after %s consecutive network errors",
                    self._network_error_count,
                )
                self._network_available = False
                self._set_countdown_status_text("네트워크 오류로 일시 중지")
                self._status_bar().showMessage(
                    "네트워크 오류로 자동 새로고침을 잠시 중지했습니다. 수동 새로고침으로 다시 확인해주세요."
                )
            return

        with QMutexLocker(self._refresh_mutex):
            if self._refresh_in_progress or self._sequential_refresh_active:
                logger.warning(
                    "Refresh skipped because another refresh is already running"
                )
                return
            self._refresh_in_progress = True

        started = False
        try:
            self._auto_refresh_tick = True
            started = self.refresh_all()
        except Exception as e:
            logger.error("Automatic refresh failed: %s", e)
        finally:
            self._auto_refresh_tick = False
            if not started:
                with QMutexLocker(self._refresh_mutex):
                    self._refresh_in_progress = False

    def refresh_all(self: MainApp) -> bool:
        """Refresh all tabs sequentially."""
        logger.info("Starting refresh_all")
        block_reason = self._refresh_block_reason("새로고침")
        if block_reason:
            self._notify_refresh_blocked(block_reason)
            return False

        if self.is_maintenance_mode_active():
            msg = self._maintenance_block_message("새로고침")
            self._status_bar().showMessage(msg, 3000)
            self.show_warning_toast(msg)
            return False

        if self._sequential_refresh_active:
            logger.warning("Sequential refresh is already running")
            return False

        try:
            valid, msg = self._validate_api_credentials()
            if not valid:
                self._status_bar().showMessage(f"⚠ {msg}")
                logger.warning("API credentials invalid: %s", msg)
                return False

            self._network_error_count = 0
            self._network_available = True

            try:
                self.bm_tab.load_data_from_db()
            except Exception as e:
                logger.error("Bookmark tab reload failed: %s", e)

            refresh_keywords: List[str] = []
            for _index, widget in self._iter_news_tabs(start_index=1):
                try:
                    if has_positive_keyword(widget.keyword):
                        refresh_keywords.append(widget.keyword)
                except Exception as e:
                    logger.error("Failed to inspect tab keyword: %s", e)

            if bool(getattr(self, "_auto_refresh_tick", False)):
                refresh_keywords = self._auto_refresh_keywords_due(refresh_keywords)
                if not refresh_keywords:
                    logger.info("Automatic refresh skipped because no tab is due")
                    return False

            if self._begin_sequential_refresh(
                refresh_keywords,
                auto_refresh=bool(getattr(self, "_auto_refresh_tick", False)),
            ):
                return True
            return False
        except Exception as e:
            logger.error("refresh_all failed: %s", e)
            traceback.print_exc()
            self._status_bar().showMessage(f"❌ 새로고침 오류: {e}")
            self._finish_sequential_refresh()
            return False

    def refresh_keyword_group(self: MainApp, group_name: str) -> bool:
        """키워드 그룹에 속한 열린 탭만 순차 새로고침한다."""
        normalized = str(group_name or "").strip()
        groups = dict(getattr(self.keyword_group_manager, "groups", {}) or {})
        members = list(groups.get(normalized, []) or [])
        if not normalized or normalized not in groups:
            self._status_bar().showMessage(
                f"'{normalized or group_name}' 그룹을 찾지 못했습니다."
            )
            return False
        if not members:
            self.show_warning_toast(f"'{normalized}' 그룹에 새로고침할 키워드가 없습니다.")
            self._status_bar().showMessage(
                f"'{normalized}' 그룹이 비어 있어 새로고침하지 않았습니다."
            )
            return False
        open_keywords = []
        for _index, widget in self._iter_news_tabs(start_index=1):
            keyword = str(getattr(widget, "keyword", "") or "").strip()
            if keyword:
                open_keywords.append(keyword)
        canonical = getattr(self, "_canonical_fetch_key_for_keyword", None)
        targets, missing = select_group_refresh_targets(members, open_keywords, canonical)
        if missing:
            self._status_bar().showMessage(
                f"'{normalized}' 그룹 새로고침: 닫힌 탭 {len(missing)}개 제외 "
                f"({', '.join(missing[:3])}{'…' if len(missing) > 3 else ''})"
            )
        if not targets:
            self.show_warning_toast(
                f"'{normalized}' 그룹의 탭이 열려 있지 않아 새로고침하지 않았습니다. "
                "닫힌 탭은 자동으로 만들지 않습니다."
            )
            return False
        return self.refresh_selected_tabs(targets)

    def _rebuild_group_refresh_menu(self: MainApp) -> None:
        menu = getattr(self, "group_refresh_menu", None)
        if menu is None:
            return
        menu.clear()
        groups = []
        manager = getattr(self, "keyword_group_manager", None)
        if manager is not None:
            try:
                groups = list(manager.get_all_groups() or [])
            except Exception:
                groups = []
        if not groups:
            empty_action = menu.addAction("그룹 없음")
            empty_action.setEnabled(False)
            return
        for group_name in groups:
            action = menu.addAction(group_name)
            action.triggered.connect(
                lambda _checked=False, name=group_name: self.refresh_keyword_group(name)
            )

    def refresh_selected_tabs(self: MainApp, keywords: List[str]) -> bool:
        """Refresh a selected subset of tabs sequentially."""
        logger.info("Starting refresh_selected_tabs: %s", keywords)
        block_reason = self._refresh_block_reason("새로고침")
        if block_reason:
            self._notify_refresh_blocked(block_reason)
            return False

        if self.is_maintenance_mode_active():
            msg = self._maintenance_block_message("새로고침")
            self._status_bar().showMessage(msg, 3000)
            self.show_warning_toast(msg)
            return False

        if self._sequential_refresh_active:
            logger.warning("Sequential refresh is already running")
            return False

        valid, msg = self._validate_api_credentials()
        if not valid:
            self._status_bar().showMessage(f"⚠ {msg}")
            logger.warning("API credentials invalid: %s", msg)
            return False

        self._network_error_count = 0
        self._network_available = True

        if self._begin_sequential_refresh(keywords, auto_refresh=False):
            return True
        return False

    def _record_sequential_result(
        self: MainApp,
        keyword: str,
        *,
        status: str,
        new_count: int = 0,
        reason: str = "",
    ) -> None:
        """이번 순차 실행의 탭별 결과를 한 번만 확정한다."""
        finalized = getattr(self, "_sequential_finalized", None)
        if finalized is None:
            finalized = set()
            self._sequential_finalized = finalized
        if keyword in finalized:
            return
        finalized.add(keyword)
        results = getattr(self, "_sequential_tab_results", None)
        if results is None:
            results = {}
            self._sequential_tab_results = results
        results[keyword] = {
            "status": status,
            "new_count": max(0, int(new_count or 0)),
            "reason": str(reason or ""),
        }

    def _process_next_refresh(self: MainApp):
        """Run the next queued tab refresh."""
        if not self._sequential_refresh_active:
            return

        if self._current_refresh_idx >= len(self._pending_refresh_keywords):
            self._finish_sequential_refresh()
            return

        cooldown_seconds = self._current_fetch_cooldown_seconds()
        if cooldown_seconds > 0:
            self._status_bar().showMessage(
                f"API 대기 시간으로 순차 새로고침을 {cooldown_seconds}초 후 재개합니다."
            )
            QTimer.singleShot(cooldown_seconds * 1000, self._process_next_refresh)
            return

        keyword = self._pending_refresh_keywords[self._current_refresh_idx]
        if self._find_news_tab(keyword) is None:
            logger.info("Sequential refresh skipped closed tab: %s", keyword)
            self._record_sequential_result(
                keyword, status="skipped", reason="실행 전에 탭이 닫혔거나 이름이 바뀌었습니다."
            )
            self._current_refresh_idx += 1
            QTimer.singleShot(300, self._process_next_refresh)
            return
        logger.info(
            "Sequential refresh: [%s/%s] %s",
            self._current_refresh_idx + 1,
            self._total_refresh_count,
            keyword,
        )

        self.progress.setValue(self._current_refresh_idx)
        self._status_bar().showMessage(
            f"'{keyword}' 새로고침 중... ({self._current_refresh_idx + 1}/{self._total_refresh_count})"
        )

        try:
            self.fetch_news(keyword, is_sequential=True)
        except Exception as e:
            logger.error("Refresh failed for '%s': %s", keyword, e)
            self._record_sequential_result(
                keyword, status="failed", reason=str(e)[:80]
            )
            self._current_refresh_idx += 1
            QTimer.singleShot(500, self._process_next_refresh)

    def _build_fetch_summary_message(
        self: MainApp,
        keyword: str,
        *,
        new_count: int,
        dup_count: int,
        filtered_count: int = 0,
    ) -> str:
        msg = f"✅ '{keyword}' 업데이트 완료 ({new_count}건 새 링크"
        if dup_count > 0:
            msg += f", {dup_count}건 중복"
        if filtered_count > 0:
            msg += f", {filtered_count}건 제외"
        msg += ")"
        return msg

    def _notify_fetch_new_items(
        self: MainApp,
        keyword: str,
        *,
        new_count: int,
        new_items: List[Dict[str, Any]],
    ) -> None:
        if new_count <= 0:
            return

        self.show_desktop_notification(
            f"📰 {keyword}",
            f"{new_count}건의 새 뉴스가 있습니다.",
        )
        if not self.isVisible():
            self.show_tray_notification(
                f"📰 {keyword}",
                f"{new_count}건의 새 뉴스가 도착했습니다.",
            )
        self.update_tray_tooltip()

        matched = self.check_alert_keywords(new_items)
        if matched:
            for item, alert_keyword in matched[:3]:
                title = html.unescape(RE_HTML_TAGS.sub("", item.get("title", "")))
                self.show_desktop_notification(
                    f"🔔 알림 키워드: {alert_keyword}",
                    title[:50],
                )

    def _on_sequential_fetch_done(self: MainApp, keyword: str):
        """Advance the sequential refresh chain."""
        if not self._sequential_refresh_active:
            return

        self._current_refresh_idx += 1
        QTimer.singleShot(300, self._process_next_refresh)

    def _sequential_finish_counts(self: MainApp) -> Dict[str, int]:
        """이번 순차 실행의 상태별 탭 수를 집계한다."""
        counts = {"success": 0, "failed": 0, "skipped": 0}
        results = getattr(self, "_sequential_tab_results", None) or {}
        for entry in results.values():
            status = str((entry or {}).get("status", ""))
            if status in counts:
                counts[status] += 1
        return counts

    def _finish_sequential_refresh(self: MainApp):
        """Reset sequential refresh state and surface the result."""
        self._sequential_refresh_active = False
        pending = list(getattr(self, "_pending_refresh_keywords", []) or [])
        quota_skipped = list(getattr(self, "_sequential_quota_skipped", []) or [])
        coalesced_map = dict(getattr(self, "_sequential_coalesced_map", {}) or {})
        self._pending_refresh_keywords = []
        self._sequential_refresh_is_auto = False
        self._sequential_effective_pages = None
        self._sequential_coalesced_map = {}
        self._sequential_quota_skipped = []
        self._last_refresh_time = datetime.now()

        with QMutexLocker(self._refresh_mutex):
            self._refresh_in_progress = False

        self.progress.setValue(self._total_refresh_count)
        self.progress.setVisible(False)
        self.btn_refresh.setEnabled(True)

        new_count = self._sequential_new_count
        dup = self._sequential_dup_count
        counts = self._sequential_finish_counts()

        toast_msg = (
            f"총 {self._total_refresh_count}개 탭 새로고침 완료 "
            f"(성공 {counts['success']}·실패 {counts['failed']}·건너뜀 {counts['skipped']}, "
            f"{new_count}건 새 링크"
        )
        if dup > 0:
            toast_msg += f", {dup}건 중복"
        toast_msg += ")"
        coalesced_total = sum(len(v) for v in coalesced_map.values())
        if coalesced_total > 0:
            toast_msg += f" (중복 검색어 {coalesced_total}개 합침)"

        report = []
        report_keywords = list(pending) + [
            k for k in quota_skipped if k not in pending
        ]
        for keyword in report_keywords:
            entry = (getattr(self, "_sequential_tab_results", None) or {}).get(
                keyword, {}
            )
            status = str(entry.get("status", "skipped") or "skipped")
            if status == "success":
                detail = (
                    f"{int(entry.get('new_count', 0) or 0)}건 새 링크"
                    if int(entry.get("new_count", 0) or 0) > 0
                    else "새 링크 없음"
                )
            else:
                detail = str(entry.get("reason", "") or "시도하지 못했습니다.")
                status = "failed" if status == "failed" else "skipped"
            status_label = {"success": "성공", "failed": "실패", "skipped": "건너뜀"}.get(
                status, status
            )
            report.append(
                {"keyword": keyword, "status": status_label, "detail": detail}
            )
        self._last_sequential_report = report

        logger.info("Sequential refresh finished: %s", toast_msg)
        self._status_bar().showMessage(toast_msg, 5000)
        self.show_toast(toast_msg)

        if self.notify_on_refresh and new_count > 0:
            self.show_desktop_notification(
                "뉴스 자동 새로고침 완료",
                f"{new_count}건의 새 기사가 업데이트되었습니다.",
            )

        self.apply_refresh_interval()
        request_fts_backfill_resume = getattr(
            self, "_request_fts_backfill_resume", None
        )
        if callable(request_fts_backfill_resume):
            request_fts_backfill_resume(delay_ms=250)
        self._schedule_tab_hydration(50)

    @staticmethod
    def _sequential_failure_reason(
        error_kind: str, error_msg: str
    ) -> str:
        """워커 오류 정보를 탭별 사유 한 줄로 요약한다."""
        kind = str(error_kind or "").strip()
        message = str(error_msg or "").strip()
        if kind == "auth_error":
            return "API 인증 오류"
        if kind == "rate_limit":
            return "API 호출 제한"
        if kind in {"network_error", "timeout"}:
            return "네트워크 오류"
        if kind.startswith("db_") or kind == "db_error":
            return "DB 오류"
        if kind in {"unknown", "", "internal_error"}:
            return message[:60] if message else "알 수 없는 오류"
        return message[:60] if message else kind

    def show_last_sequential_results(self: MainApp) -> None:
        """마지막 순차 새로고침의 탭별 결과를 다시 보여준다."""
        report = list(getattr(self, "_last_sequential_report", None) or [])
        if not report:
            QMessageBox.information(
                self, "최근 새로고침 결과", "아직 실행된 순차 새로고침이 없습니다."
            )
            return
        lines = [
            f"[{entry.get('status', '')}] {entry.get('keyword', '')} — {entry.get('detail', '')}"
            for entry in report
        ]
        QMessageBox.information(
            self, "최근 새로고침 결과", "\n".join(lines)
        )
