# pyright: reportGeneralTypeIssues=false, reportAttributeAccessIssue=false, reportArgumentType=false
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, List, Optional

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from core.query_parser import build_fetch_key, has_positive_keyword, parse_search_query
from core.validation import ValidationUtils
from ui.main_window_support.ui_shell_support.badges import escape_mnemonic
from ui.news_tab import NewsTab

if TYPE_CHECKING:
    from ui.main_window import MainApp


logger = logging.getLogger(__name__)

MAX_CLOSED_TABS = 10


class _MainWindowTabsMixin:
    def close_current_tab(self: MainApp):
        """현재 탭 닫기"""
        idx = self.tabs.currentIndex()
        if idx > 0:
            self.close_tab(idx)

    def refresh_current_tab(self: MainApp) -> None:
        """현재 탭 하나만 새로고침한다."""
        tab = self._current_news_tab()
        if tab is None:
            return
        if tab.is_bookmark_tab:
            self.show_toast("북마크는 저장한 기사라 새로고침하지 않아도 됩니다.")
            return
        self.fetch_news(tab.keyword)

    def _rebuild_tab_list_menu(self: MainApp) -> None:
        """전체 검색어와 안 읽음 수가 보이는 탭 목록을 만든다."""
        menu = self.tab_list_menu
        menu.clear()
        current = self.tabs.currentIndex()
        for index, tab in self._iter_news_tabs():
            label = escape_mnemonic(tab.keyword)
            unread = int(self._badge_unread_cache.get(tab.keyword, 0) or 0)
            if unread > 0 and not tab.is_bookmark_tab:
                label = f"{label}\t{unread:,}"
            action = self._add_menu_action(menu, label)
            action.setCheckable(True)
            action.setChecked(index == current)
            action.triggered.connect(
                lambda _checked=False, idx=index: self.switch_to_tab(idx)
            )
            if index == current:
                menu.setActiveAction(action)

    def show_tab_list(self: MainApp) -> None:
        """탭 바 아래에 탭 목록을 띄운다. 방향키와 Enter로 고를 수 있다."""
        tab_bar = self._tab_bar()
        self.tab_list_menu.popup(tab_bar.mapToGlobal(tab_bar.rect().bottomLeft()))

    def _update_tab_menu_actions(self: MainApp) -> None:
        available = not self.is_maintenance_mode_active()
        tab = self._current_news_tab()
        self.action_refresh_tab.setEnabled(
            available and tab is not None and not tab.is_bookmark_tab
        )
        self.action_reopen_tab.setEnabled(
            available and bool(getattr(self, "_closed_tabs", []))
        )

    def _remember_closed_tab(self: MainApp, keyword: str, index: int) -> None:
        """닫은 탭의 위치·새로고침 주기·수집 위치를 세션 동안 기억한다."""
        fetch_key = self._canonical_fetch_key_for_keyword(keyword)
        policies = getattr(self, "tab_refresh_policies", {})
        closed_tabs = list(getattr(self, "_closed_tabs", []))
        closed_tabs.append(
            {
                "keyword": keyword,
                "index": index,
                "policy": policies.get(fetch_key, policies.get(keyword)),
                "cursor": self._fetch_cursor_by_key.get(fetch_key),
                "total": self._fetch_total_by_key.get(fetch_key),
            }
        )
        self._closed_tabs = closed_tabs[-MAX_CLOSED_TABS:]

    def reopen_closed_tab(self: MainApp) -> None:
        """가장 최근에 닫은 탭을 원래 위치에 되살린다. 저장된 기사도 다시 보인다."""
        if self.is_maintenance_mode_active():
            self.show_warning_toast(self._maintenance_block_message("탭 다시 열기"))
            return
        closed_tabs = getattr(self, "_closed_tabs", [])
        if not closed_tabs:
            self.show_toast("다시 열 탭이 없습니다.")
            return
        entry = closed_tabs.pop()
        keyword = str(entry["keyword"])
        fetch_key = self._canonical_fetch_key_for_keyword(keyword)
        already_open = self._find_news_tab_by_fetch_key(fetch_key)
        if already_open is not None:
            self.tabs.setCurrentIndex(already_open[0])
            return

        if entry["cursor"] is not None:
            self._fetch_cursor_by_key.setdefault(fetch_key, entry["cursor"])
        if entry["total"] is not None:
            self._fetch_total_by_key.setdefault(fetch_key, entry["total"])
        self.add_news_tab(keyword)
        located_tab = self._find_news_tab_by_fetch_key(fetch_key)
        if located_tab is None:
            return
        target_index = max(1, min(int(entry["index"]), self.tabs.count() - 1))
        if located_tab[0] != target_index:
            self._tab_bar().moveTab(located_tab[0], target_index)
        self.tabs.setCurrentIndex(target_index)
        if entry["policy"]:
            self.tab_refresh_policies[fetch_key] = entry["policy"]
            self.apply_refresh_interval()
        self._schedule_badge_refresh()
        self.save_config()

    def _normalize_tab_keyword(self: MainApp, raw_keyword: str) -> Optional[str]:
        if not isinstance(raw_keyword, str):
            return None
        keyword = ValidationUtils.sanitize_keyword(raw_keyword).strip()
        if not keyword:
            return None
        if not has_positive_keyword(keyword):
            return None
        return keyword

    def _canonical_fetch_key_for_keyword(self: MainApp, raw_keyword: str) -> str:
        if not isinstance(raw_keyword, str):
            return ""
        search_query, exclude_words = parse_search_query(raw_keyword)
        if not search_query:
            return ""
        return build_fetch_key(search_query, exclude_words)

    def _history_identity_for_keyword(self: MainApp, raw_keyword: str) -> str:
        canonical_fetch_key = self._canonical_fetch_key_for_keyword(raw_keyword)
        if canonical_fetch_key:
            return f"fetch:{canonical_fetch_key}"
        collapsed = " ".join(str(raw_keyword or "").split()).lower()
        return f"raw:{collapsed}"

    def _find_news_tab_by_fetch_key(
        self: MainApp,
        fetch_key: str,
        skip_index: Optional[int] = None,
    ):
        if not fetch_key:
            return None
        for index, widget in self._iter_news_tabs(start_index=1):
            if skip_index is not None and index == skip_index:
                continue
            if self._canonical_fetch_key_for_keyword(widget.keyword) == fetch_key:
                return index, widget
        return None

    def _remember_search_history(self: MainApp, keyword: str) -> None:
        normalized_keyword = str(keyword or "").strip()
        if not normalized_keyword:
            return

        target_identity = self._history_identity_for_keyword(normalized_keyword)
        updated_history = [normalized_keyword]
        for existing_keyword in self.search_history:
            if not isinstance(existing_keyword, str):
                continue
            candidate = existing_keyword.strip()
            if not candidate:
                continue
            if self._history_identity_for_keyword(candidate) == target_identity:
                continue
            updated_history.append(candidate)
        self.search_history = updated_history[:10]

    def _is_fetch_key_referenced(
        self: MainApp,
        fetch_key: str,
        skip_keyword: Optional[str] = None,
    ) -> bool:
        if not fetch_key:
            return False
        for _index, widget in self._iter_news_tabs(start_index=1):
            tab_keyword = widget.keyword
            if skip_keyword is not None and tab_keyword == skip_keyword:
                continue
            search_query, exclude_words = parse_search_query(tab_keyword)
            if not search_query:
                continue
            if build_fetch_key(search_query, exclude_words) == fetch_key:
                return True
        return False

    def _prune_fetch_key_state(
        self: MainApp,
        fetch_key: str,
        skip_keyword: Optional[str] = None,
    ) -> None:
        if not fetch_key:
            return
        if self._is_fetch_key_referenced(fetch_key, skip_keyword=skip_keyword):
            return
        self._fetch_cursor_by_key.pop(fetch_key, None)
        self._fetch_total_by_key.pop(fetch_key, None)
        self._last_fetch_request_ts.pop(fetch_key, None)

    def _notify_tab_worker_cleanup_blocked(
        self: MainApp,
        keyword: str,
        action_label: str,
    ) -> None:
        message = f"'{keyword}' 이전 새로고침이 아직 종료 중이라 {action_label}을(를) 잠시 후 다시 시도해 주세요."
        logger.warning(
            "Tab action blocked while worker is stopping: action=%s, keyword=%s",
            action_label,
            keyword,
        )
        try:
            self._status_bar().showMessage(message, 4000)
        except Exception as exc:
            logger.debug(
                "Status bar message failed during worker cleanup block: %s", exc
            )
        show_warning_toast = getattr(self, "show_warning_toast", None)
        if callable(show_warning_toast):
            show_warning_toast(message)

    def add_news_tab(self: MainApp, keyword: str, *, defer_initial_load: bool = True):
        """뉴스 탭 추가"""
        normalized_keyword = self._normalize_tab_keyword(keyword)
        if not normalized_keyword:
            logger.warning(
                "유효하지 않은 탭 키워드로 add_news_tab 요청이 무시되었습니다."
            )
            return

        keyword = normalized_keyword
        fetch_key = self._canonical_fetch_key_for_keyword(keyword)
        existing_tab = self._find_news_tab_by_fetch_key(fetch_key)
        if existing_tab is not None:
            self.tabs.setCurrentIndex(existing_tab[0])
            return

        tab = NewsTab(
            keyword,
            self._require_db(),
            self._effective_theme_idx()
            if hasattr(self, "_effective_theme_idx")
            else self.theme_idx,
            self,
            defer_initial_load=defer_initial_load,
        )
        self._connect_news_tab_hydration(tab)
        tab.btn_load.clicked.connect(
            lambda _checked=False, tab_ref=tab: self.fetch_news(
                tab_ref.keyword, is_more=True
            )
        )
        fetch_state = self._tab_fetch_state.setdefault(
            keyword, self._make_tab_fetch_state()
        )
        persisted_cursor = int(self._fetch_cursor_by_key.get(fetch_key, 0) or 0)
        if persisted_cursor > fetch_state.last_api_start_index:
            fetch_state.last_api_start_index = persisted_cursor
        tab.total_api_count = int(self._fetch_total_by_key.get(fetch_key, 0) or 0)
        tab_index = self.tabs.addTab(
            tab, self._format_tab_title(keyword, unread_count=0)
        )
        self._set_tab_tooltip(tab_index, keyword)
        self.sync_tab_load_more_state(keyword)
        if defer_initial_load:
            self._enqueue_tab_hydration(keyword, prioritize=False)

    def add_tab_dialog(self: MainApp):
        """새 탭 추가 다이얼로그 - 검색 히스토리 지원"""
        dialog = QDialog(self)
        dialog.setWindowTitle("새 탭 추가")
        dialog.setMinimumWidth(420)

        layout = QVBoxLayout(dialog)
        layout.setSpacing(8)

        layout.addWidget(QLabel("어떤 뉴스를 볼까요?"))

        input_field = QLineEdit()
        input_field.setPlaceholderText("검색어 (예: 인공지능 -광고)")
        input_field.setClearButtonEnabled(True)
        layout.addWidget(input_field)

        info_label = QLabel(
            "단어 앞에 '-'를 붙이면 그 단어가 들어간 기사를 제외합니다."
        )
        info_label.setObjectName("Hint")
        info_label.setWordWrap(True)
        layout.addWidget(info_label)

        if self.search_history:
            history_layout = QHBoxLayout()
            history_layout.setSpacing(6)
            history_label = QLabel("최근")
            history_label.setObjectName("Hint")
            history_layout.addWidget(history_label)
            for kw in self.search_history[:5]:
                btn = QPushButton(escape_mnemonic(kw))
                btn.setObjectName("Chip")
                btn.setAutoDefault(False)
                btn.clicked.connect(lambda checked, text=kw: input_field.setText(text))
                history_layout.addWidget(btn)
            history_layout.addStretch()
            layout.addLayout(history_layout)

        layout.addStretch()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        if dialog.exec():
            raw_keyword = input_field.text().strip()

            if not raw_keyword:
                QMessageBox.warning(self, "입력 오류", "키워드를 입력해 주세요.")
                return

            if len(raw_keyword) > 100:
                QMessageBox.warning(
                    self,
                    "입력 오류",
                    f"키워드가 너무 깁니다. ({len(raw_keyword)}자)\n"
                    "최대 100자까지 입력 가능합니다.",
                )
                return

            keyword = self._normalize_tab_keyword(raw_keyword)
            if not keyword:
                QMessageBox.warning(
                    self,
                    "입력 오류",
                    "최소 1개 이상의 일반 키워드를 포함해야 합니다.\n예: AI -광고",
                )
                return

            existing_tab = self._find_news_tab_by_fetch_key(
                self._canonical_fetch_key_for_keyword(keyword)
            )
            if existing_tab is not None:
                QMessageBox.information(
                    self,
                    "중복 탭",
                    f"'{existing_tab[1].keyword}' 탭이 이미 존재합니다.\n해당 탭으로 이동합니다.",
                )
                self.tabs.setCurrentIndex(existing_tab[0])
                return

            self.add_news_tab(keyword)
            self.fetch_news(keyword)
            self._remember_search_history(keyword)

            self.save_config()

    def close_tab(self: MainApp, idx: int):
        """탭 닫기"""
        if idx == 0:
            return

        widget = self._news_tab_at(idx)
        removed_keyword = None
        if widget is not None:
            removed_keyword = widget.keyword
            active_request_id = self._worker_registry.get_active_request_id(
                removed_keyword
            )
            if not self._ensure_tab_worker_stopped(
                removed_keyword,
                active_request_id,
                "탭 닫기",
            ):
                return
            is_awaited = getattr(self, "_is_awaited_sequential_keyword", None)
            advance_if_awaiting = getattr(self, "_advance_sequential_if_awaiting", None)
            if (
                self._worker_registry.get_active_request_id(removed_keyword) is None
                and callable(is_awaited)
                and callable(advance_if_awaiting)
                and is_awaited(removed_keyword)
            ):
                # The detached worker will never signal completion; advance the
                # parked sequential chain instead of stalling it.
                advance_if_awaiting(removed_keyword)
            try:
                widget.cleanup()
            except Exception as e:
                logger.warning(f"탭 정리 중 오류: {e}")
            widget.deleteLater()
        self.tabs.removeTab(idx)
        if removed_keyword:
            self._remember_closed_tab(removed_keyword, idx)
            self._remove_tab_hydration(removed_keyword)
            self._tab_fetch_state.pop(removed_keyword, None)
            self._last_auto_refresh_by_keyword.pop(removed_keyword, None)
            self.tab_refresh_policies.pop(removed_keyword, None)
            removed_search_query, removed_exclude_words = parse_search_query(
                removed_keyword
            )
            removed_fetch_key = build_fetch_key(
                removed_search_query, removed_exclude_words
            )
            self.tab_refresh_policies.pop(removed_fetch_key, None)
            self._prune_fetch_key_state(removed_fetch_key)
        self.save_config()
        show_toast = getattr(self, "show_toast", None)
        if removed_keyword and callable(show_toast):
            show_toast(
                f"'{removed_keyword}' 탭을 닫았습니다. "
                "더보기 → 닫은 탭 다시 열기로 되돌릴 수 있습니다."
            )

    def rename_tab(self: MainApp, idx: int):
        """탭 이름 변경"""
        if idx == 0:
            return

        w = self._news_tab_at(idx)
        if w is None:
            return

        text, ok = QInputDialog.getText(
            self,
            "검색어 변경",
            "이 탭의 새 검색어:",
            QLineEdit.EchoMode.Normal,
            w.keyword,
        )

        if ok and text.strip():
            old_keyword = w.keyword
            new_keyword = self._normalize_tab_keyword(text)
            if not new_keyword:
                QMessageBox.warning(
                    self,
                    "입력 오류",
                    "탭 이름에는 최소 1개 이상의 일반 키워드가 필요합니다.",
                )
                return

            duplicate_tab = self._find_news_tab_by_fetch_key(
                self._canonical_fetch_key_for_keyword(new_keyword),
                skip_index=idx,
            )
            if duplicate_tab is not None:
                QMessageBox.information(
                    self,
                    "중복 탭",
                    f"'{duplicate_tab[1].keyword}' 탭이 이미 존재합니다.\n해당 탭으로 이동합니다.",
                )
                self.tabs.setCurrentIndex(duplicate_tab[0])
                return

            active_request_id = self._worker_registry.get_active_request_id(old_keyword)
            if not self._ensure_tab_worker_stopped(
                old_keyword,
                active_request_id,
                "탭 이름 변경",
            ):
                return
            is_awaited = getattr(self, "_is_awaited_sequential_keyword", None)
            advance_if_awaiting = getattr(self, "_advance_sequential_if_awaiting", None)
            if (
                self._worker_registry.get_active_request_id(old_keyword) is None
                and callable(is_awaited)
                and callable(advance_if_awaiting)
                and is_awaited(old_keyword)
            ):
                # Same stall guard as tab close: the detached worker will never
                # signal completion for the old keyword.
                advance_if_awaiting(old_keyword)

            w.keyword = new_keyword
            self._remove_tab_hydration(old_keyword)
            self.tabs.setTabText(
                idx, self._format_tab_title(new_keyword, unread_count=0)
            )
            self._set_tab_tooltip(idx, new_keyword)

            old_search_keyword, old_exclude_words = parse_search_query(old_keyword)
            new_search_keyword, new_exclude_words = parse_search_query(new_keyword)

            old_fetch_key = build_fetch_key(old_search_keyword, old_exclude_words)
            new_fetch_key = build_fetch_key(new_search_keyword, new_exclude_words)

            fetch_state = self._tab_fetch_state.pop(old_keyword, None)
            if old_fetch_key != new_fetch_key:
                self._last_fetch_request_ts.pop(new_fetch_key, None)
                self._prune_fetch_key_state(old_fetch_key, skip_keyword=new_keyword)
                self._tab_fetch_state[new_keyword] = self._make_tab_fetch_state()
                persisted_cursor = int(
                    self._fetch_cursor_by_key.get(new_fetch_key, 0) or 0
                )
                if persisted_cursor > 0:
                    self._tab_fetch_state[
                        new_keyword
                    ].last_api_start_index = persisted_cursor
                w.total_api_count = int(
                    self._fetch_total_by_key.get(new_fetch_key, 0) or 0
                )
                w.last_update = None
            elif fetch_state is not None:
                self._tab_fetch_state[new_keyword] = fetch_state
                w.total_api_count = int(
                    self._fetch_total_by_key.get(new_fetch_key, w.total_api_count) or 0
                )
            else:
                self._tab_fetch_state.setdefault(
                    new_keyword, self._make_tab_fetch_state()
                )
                persisted_cursor = int(
                    self._fetch_cursor_by_key.get(new_fetch_key, 0) or 0
                )
                if (
                    persisted_cursor
                    > self._tab_fetch_state[new_keyword].last_api_start_index
                ):
                    self._tab_fetch_state[
                        new_keyword
                    ].last_api_start_index = persisted_cursor
                w.total_api_count = int(
                    self._fetch_total_by_key.get(new_fetch_key, 0) or 0
                )

            groups_changed = False
            updated_groups = self.keyword_group_manager._normalize_groups(
                dict(self.keyword_group_manager.groups)
            )
            for _group_name, keywords in updated_groups.items():
                if old_keyword in keywords:
                    keywords[:] = [
                        new_keyword if keyword == old_keyword else keyword
                        for keyword in keywords
                    ]
                    deduped: List[str] = []
                    for keyword in keywords:
                        if keyword not in deduped:
                            deduped.append(keyword)
                    keywords[:] = deduped
                    groups_changed = True
            if groups_changed:
                if not self.keyword_group_manager.replace_groups(updated_groups):
                    self.show_warning_toast(
                        "키워드 그룹 저장에 실패해 탭 이름 변경 내용을 그룹 설정에 반영하지 못했습니다."
                    )

            old_policy_key = self._canonical_fetch_key_for_keyword(old_keyword)
            new_policy_key = self._canonical_fetch_key_for_keyword(new_keyword)
            if old_policy_key in getattr(self, "tab_refresh_policies", {}):
                self.tab_refresh_policies[new_policy_key] = (
                    self.tab_refresh_policies.pop(old_policy_key)
                )
            elif old_keyword in getattr(self, "tab_refresh_policies", {}):
                self.tab_refresh_policies[new_policy_key] = (
                    self.tab_refresh_policies.pop(old_keyword)
                )
            if old_keyword in getattr(self, "_last_auto_refresh_by_keyword", {}):
                self._last_auto_refresh_by_keyword[new_keyword] = (
                    self._last_auto_refresh_by_keyword.pop(old_keyword)
                )

            try:
                w.load_data_from_db()
            except Exception as e:
                logger.warning(f"리네임 직후 탭 재조회 실패: {e}")

            if w.needs_initial_hydration():
                self._enqueue_tab_hydration(
                    new_keyword,
                    prioritize=(idx == self.tabs.currentIndex()),
                )

            self.fetch_news(new_keyword)
            self.save_config()

    def on_tab_context_menu(self: MainApp, pos):
        """탭 바 컨텍스트 메뉴"""
        tab_bar = self._tab_bar()
        idx = tab_bar.tabAt(pos)
        if idx <= 0:
            return

        widget = self._news_tab_at(idx)
        if widget is None:
            return

        keyword = widget.keyword

        menu = QMenu(self)

        act_refresh = self._add_menu_action(menu, "새로고침")
        act_reset_cursor = self._add_menu_action(menu, "처음부터 다시 불러오기")
        act_reset_cursor.setToolTip("이전 기사 가져오기 위치를 처음으로 되돌립니다")
        act_rename = self._add_menu_action(menu, "검색어 변경")
        menu.addSeparator()

        refresh_policy_menu = menu.addMenu("자동 새로고침")
        if refresh_policy_menu is None:
            raise RuntimeError("Failed to create refresh policy menu")
        policy_options = [
            ("inherit", "기본 설정 따름"),
            ("off", "끔"),
            ("10", "10분"),
            ("30", "30분"),
            ("60", "1시간"),
            ("120", "2시간"),
            ("360", "6시간"),
        ]
        policy_key = self._canonical_fetch_key_for_keyword(keyword)
        current_policy = str(
            getattr(self, "tab_refresh_policies", {}).get(
                policy_key,
                getattr(self, "tab_refresh_policies", {}).get(keyword, "inherit"),
            )
            or "inherit"
        )
        for policy_value, label in policy_options:
            act = self._add_menu_action(refresh_policy_menu, label)
            act.setCheckable(True)
            act.setChecked(policy_value == current_policy)
            act.triggered.connect(
                lambda checked=False, value=policy_value, k=keyword: (
                    self.set_tab_refresh_policy(k, value)
                )
            )

        group_menu = menu.addMenu("그룹에 추가")
        if group_menu is None:
            raise RuntimeError("Failed to create group menu")
        groups = self.keyword_group_manager.get_all_groups()
        if groups:
            for group in groups:
                act = self._add_menu_action(group_menu, group)
                act.triggered.connect(
                    lambda checked, g=group, k=keyword: self._add_to_group_callback(
                        g, k
                    )
                )
        else:
            group_menu.setDisabled(True)

        menu.addSeparator()
        act_close = self._add_menu_action(menu, "탭 닫기")

        action = menu.exec(tab_bar.mapToGlobal(pos))

        if action == act_refresh:
            self.fetch_news(keyword)
        elif action == act_rename:
            self.rename_tab(idx)
        elif action == act_reset_cursor:
            self.reset_tab_fetch_cursor(keyword)
        elif action == act_close:
            self.close_tab(idx)

    def reset_tab_fetch_cursor(
        self: MainApp, keyword: str, *, notify: bool = True
    ) -> None:
        """탭의 API 페이징 커서를 1로 초기화한다."""
        normalized_keyword = str(keyword or "").strip()
        if not normalized_keyword:
            return
        fetch_key = self._canonical_fetch_key_for_keyword(normalized_keyword)
        fetch_state = self._tab_fetch_state.get(normalized_keyword)
        if fetch_state is not None:
            fetch_state.last_api_start_index = 0
        if fetch_key:
            self._fetch_cursor_by_key.pop(fetch_key, None)
        located_tab = self._find_news_tab(normalized_keyword)
        if located_tab is not None:
            _tab_index, tab_widget = located_tab
            self.sync_tab_load_more_state(normalized_keyword)
        if notify:
            self.show_success_toast(
                f"'{normalized_keyword}' 다음 가져오기는 처음부터 다시 시작합니다."
            )

    def set_tab_refresh_policy(self: MainApp, keyword: str, policy: str) -> None:
        allowed = {"inherit", "off", "10", "30", "60", "120", "360"}
        normalized_keyword = str(keyword or "").strip()
        normalized_policy = str(policy or "inherit").strip().lower()
        if not normalized_keyword:
            return
        policy_key = self._canonical_fetch_key_for_keyword(normalized_keyword)
        if not policy_key:
            return
        if normalized_policy not in allowed:
            normalized_policy = "inherit"
        policies = dict(getattr(self, "tab_refresh_policies", {}))
        policies.pop(normalized_keyword, None)
        if normalized_policy == "inherit":
            policies.pop(policy_key, None)
        else:
            policies[policy_key] = normalized_policy
        self.tab_refresh_policies = policies
        self.apply_refresh_interval()
        self.save_config()
        self.show_success_toast("탭 자동 새로고침 설정을 저장했습니다.")

    def _add_to_group_callback(self: MainApp, group: str, keyword: str):
        """컨텍스트 메뉴에서 그룹 추가 콜백"""
        if self.keyword_group_manager.add_keyword_to_group(group, keyword):
            self.show_success_toast(f"'{keyword}'을(를) '{group}' 그룹에 추가했습니다.")
        else:
            if self.keyword_group_manager.last_error == "duplicate_keyword":
                self.show_warning_toast(f"이미 '{group}' 그룹에 존재하는 키워드입니다.")
            else:
                detail = self.keyword_group_manager.last_error or "알 수 없는 오류"
                self.show_warning_toast(f"그룹 저장에 실패했습니다: {detail}")
