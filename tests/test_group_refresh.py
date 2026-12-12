# pyright: reportGeneralTypeIssues=false, reportAttributeAccessIssue=false, reportArgumentType=false
"""제안 7 회귀: 키워드 그룹 단위 수동 새로고침 대상 계산."""

import unittest
from types import SimpleNamespace
from typing import Any, cast

from core.query_parser import build_fetch_key, parse_search_query
from ui.main_window_fetch_support.refresh_flow import _MainWindowRefreshFlowMixin


class _GroupRefreshDummy(_MainWindowRefreshFlowMixin):
    def __init__(self, groups, open_keywords):
        self.keyword_group_manager = SimpleNamespace(groups=dict(groups))
        self._open_keywords = list(open_keywords)
        self.refreshed: Any = None
        self.status_messages = []
        self.warning_toasts = []

    def _iter_news_tabs(self, start_index=0):
        # 실제 탭 위젯과 동일하게 인덱스 0은 북마크 탭이다.
        tabs = ["북마크"] + self._open_keywords
        return [
            (index, SimpleNamespace(keyword=keyword))
            for index, keyword in enumerate(tabs)
            if index >= start_index
        ]

    def _status_bar(self):
        dummy = self

        class _Bar:
            def showMessage(self, message, _timeout=0):
                dummy.status_messages.append(str(message))

        return _Bar()

    def show_warning_toast(self, message):
        self.warning_toasts.append(str(message))

    def _canonical_fetch_key_for_keyword(self, keyword):
        search_keyword, exclude_words = parse_search_query(keyword)
        return build_fetch_key(search_keyword or keyword, exclude_words)

    def refresh_selected_tabs(self, keywords):
        self.refreshed = list(keywords)
        return True


class TestGroupRefresh(unittest.TestCase):
    def test_group_refresh_targets_only_open_tabs(self):
        dummy = _GroupRefreshDummy(
            {"프로젝트": ["AI", "증시", "닫힌탭"]}, ["AI", "증시"]
        )
        self.assertTrue(dummy.refresh_keyword_group("프로젝트"))
        self.assertEqual(dummy.refreshed, ["AI", "증시"])
        self.assertTrue(any("닫힌탭" in msg for msg in dummy.status_messages))

    def test_group_refresh_skips_when_nothing_is_open(self):
        dummy = _GroupRefreshDummy({"프로젝트": ["닫힌탭"]}, ["AI"])
        self.assertFalse(dummy.refresh_keyword_group("프로젝트"))
        self.assertIsNone(dummy.refreshed)
        self.assertTrue(dummy.warning_toasts)

    def test_empty_and_unknown_groups_do_nothing(self):
        dummy = _GroupRefreshDummy({"빈그룹": []}, ["AI"])
        self.assertFalse(dummy.refresh_keyword_group("빈그룹"))
        self.assertFalse(dummy.refresh_keyword_group("없는그룹"))
        self.assertIsNone(dummy.refreshed)

    def test_same_fetch_key_is_requested_once(self):
        dummy = _GroupRefreshDummy(
            {"프로젝트": ["AI", "AI "]}, ["AI", "AI "]
        )
        self.assertTrue(
            cast(Any, _MainWindowRefreshFlowMixin).refresh_keyword_group(
                cast(Any, dummy), "프로젝트"
            )
        )
        self.assertEqual(dummy.refreshed, ["AI"])

    def test_tabs_with_different_excludes_stay_separate(self):
        dummy = _GroupRefreshDummy(
            {"프로젝트": ["AI -광고", "AI -채용"]}, ["AI -광고", "AI -채용"]
        )
        self.assertTrue(dummy.refresh_keyword_group("프로젝트"))
        self.assertEqual(dummy.refreshed, ["AI -광고", "AI -채용"])

    def test_bookmark_tab_is_never_a_refresh_target(self):
        dummy = _GroupRefreshDummy({"프로젝트": ["북마크"]}, ["AI"])
        # start_index=1 이므로 북마크 탭(인덱스 0)은 열린 탭 목록에서 제외된다.
        self.assertFalse(dummy.refresh_keyword_group("프로젝트"))
        self.assertIsNone(dummy.refreshed)


if __name__ == "__main__":
    unittest.main()
