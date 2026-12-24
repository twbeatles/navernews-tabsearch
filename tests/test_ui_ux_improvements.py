"""docs/ui-ux-audit-plan.md 개선 항목의 회귀 테스트."""

import os
import re
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, cast
from unittest import mock

from PySide6.QtCore import QEventLoop, QPoint, Qt, QTimer, QUrl
from PySide6.QtWidgets import QApplication, QWidget

from core.bootstrap import _install_korean_translator
from core.query_parser import build_fetch_key, parse_search_query
from core.runtime_support.paths import get_runtime_paths
from ui.main_window import MainApp
from ui.main_window_support.ui_shell_support.badges import TAB_TITLE_MAX_CHARS
from ui.news_tab import NewsTab
from ui.styles import Colors, ToastType
from ui.toast import ToastMessage, ToastQueue

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _contrast(first: str, second: str) -> float:
    def luminance(color: str) -> float:
        channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
            for c in channels
        ]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _pump(milliseconds: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def _pump_until(condition, timeout_ms: int = 5000) -> bool:
    waited = 0
    while not condition() and waited < timeout_ms:
        _pump(20)
        waited += 20
    return bool(condition())


def _fetch_key(keyword: str) -> str:
    return build_fetch_key(*parse_search_query(keyword))


class _MainWindowCase(unittest.TestCase):
    """임시 데이터 폴더로 실제 MainApp을 띄운다. 네트워크 작업은 시작하지 않는다."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp_dir.cleanup)
        self.data_dir = temp_dir.name
        self.window = MainApp(
            runtime_paths=get_runtime_paths(data_dir=self.data_dir), smoke_mode=True
        )
        self.addCleanup(self._dispose_window)
        self.window.client_id = "id"
        self.window.apply_refresh_interval = mock.Mock()
        self.window.fetch_news = mock.Mock()

    def _dispose_window(self):
        for _index, tab in list(self.window._iter_news_tabs()):
            tab.cleanup()
        if self.window.db is not None:
            self.window.db.close()
        self.window.deleteLater()

    def _add_articles(self, keyword: str, count: int) -> None:
        assert self.window.db is not None
        items: list[Dict[str, Any]] = [
            {
                "title": f"{keyword} 기사 {i}",
                "description": "요약",
                "link": f"https://example.com/{keyword}/{i}",
                "pubDate": "Thu, 24 Dec 2026 09:00:00 +0900",
                "publisher": "example.com",
            }
            for i in range(count)
        ]
        self.window.db.upsert_news(items, keyword, query_key=_fetch_key(keyword))

    def _keywords(self) -> list[str]:
        return [tab.keyword for _i, tab in self.window._iter_news_tabs(start_index=1)]


class TestExport(_MainWindowCase):
    def test_export_runs_on_the_real_window_and_restores_the_menu(self):
        self._add_articles("반도체", 3)
        self.window.add_news_tab("반도체")
        tab = self.window._news_tab_at(1)
        assert tab is not None
        original = self.window.action_export.text()
        target = os.path.join(self.data_dir, "out.csv")

        with mock.patch("ui.dialog_adapters.QMessageBox.information"):
            self.window._start_export_job(tab._build_query_scope(), "반도체", target)
            self.assertIn("취소", self.window.action_export.text())
            self.assertTrue(
                _pump_until(lambda: self.window.action_export.text() == original)
            )

        self.assertEqual(
            len(Path(target).read_text(encoding="utf-8-sig").splitlines()), 4
        )
        self.assertTrue(self.window.action_export.isEnabled())

    def test_removed_toolbar_button_is_not_referenced(self):
        source = Path("ui/main_window_io_support/data_io.py").read_text(encoding="utf-8")
        self.assertNotIn("self.btn_save", source)


class TestTabNavigation(_MainWindowCase):
    def test_title_shortens_the_keyword_but_never_the_unread_count(self):
        keyword = "삼성전자 반도체 투자 전망 분석 -광고 -채용"
        title = self.window._format_tab_title(keyword, unread_count=120)

        self.assertTrue(title.endswith("… (99+)"), title)
        self.assertLessEqual(len(title), TAB_TITLE_MAX_CHARS + len(" (99+)"))
        self.assertEqual(self.window._format_tab_title("R&D"), "R&&D")

    def test_tabs_keep_full_titles_and_scroll_when_crowded(self):
        for index in range(12):
            self.window.add_news_tab(f"긴검색어 {index:02d}")
        self.window.resize(640, 480)
        bar = self.window._tab_bar()
        for index in range(1, self.window.tabs.count()):
            needed = bar.fontMetrics().horizontalAdvance(bar.tabText(index))
            self.assertGreater(bar.tabRect(index).width(), needed)

    def test_tab_list_shows_every_tab_with_unread_counts(self):
        for keyword in ("반도체", "R&D"):
            self.window.add_news_tab(keyword)
        self.window._badge_unread_cache["반도체"] = 1234
        self.window.tabs.setCurrentIndex(2)

        self.window._rebuild_tab_list_menu()
        actions = self.window.tab_list_menu.actions()

        self.assertEqual(
            [action.text() for action in actions], ["북마크", "반도체\t1,234", "R&&D"]
        )
        self.assertEqual([a.isChecked() for a in actions], [False, False, True])
        actions[1].trigger()
        self.assertEqual(self.window.tabs.currentIndex(), 1)

    def test_closed_tab_returns_to_its_place_with_its_state(self):
        for keyword in ("반도체", "환율", "금리"):
            self.window.add_news_tab(keyword)
        key = _fetch_key("환율")
        self.window.tab_refresh_policies[key] = "30"
        self.window._fetch_cursor_by_key[key] = 101
        self.window._fetch_total_by_key[key] = 500

        self.window.close_tab(2)
        self.assertEqual(self._keywords(), ["반도체", "금리"])
        self.assertNotIn(key, self.window._fetch_cursor_by_key)

        self.window.reopen_closed_tab()

        self.assertEqual(self._keywords(), ["반도체", "환율", "금리"])
        self.assertEqual(self.window.tabs.currentIndex(), 2)
        self.assertEqual(self.window.tab_refresh_policies[key], "30")
        self.assertEqual(self.window._fetch_cursor_by_key[key], 101)
        self.assertEqual(self.window._fetch_total_by_key[key], 500)
        self.assertEqual(self.window._closed_tabs, [])

    def test_reopen_is_blocked_during_maintenance_and_keeps_the_entry(self):
        self.window.add_news_tab("환율")
        self.window.close_tab(1)
        self.window._maintenance_mode = True

        self.window.reopen_closed_tab()
        self.window._update_tab_menu_actions()

        self.assertEqual(self._keywords(), [])
        self.assertEqual(len(self.window._closed_tabs), 1)
        self.assertFalse(self.window.action_reopen_tab.isEnabled())

    def test_refresh_current_tab_fetches_only_that_tab(self):
        self.window.add_news_tab("반도체")
        self.window.add_news_tab("환율")
        self.window.tabs.setCurrentIndex(2)
        self.window.refresh_current_tab()
        cast(mock.Mock, self.window.fetch_news).assert_called_once_with("환율")

        self.window.tabs.setCurrentIndex(0)
        self.window.refresh_current_tab()
        self.assertEqual(cast(mock.Mock, self.window.fetch_news).call_count, 1)

    def test_native_parts_follow_the_app_theme(self):
        hints = QApplication.styleHints()
        self.addCleanup(hints.unsetColorScheme)
        for theme_idx, scheme in (
            (1, Qt.ColorScheme.Dark),
            (0, Qt.ColorScheme.Light),
        ):
            self.window.theme_idx = theme_idx
            with mock.patch.object(
                self.window, "_iter_news_tabs", return_value=iter(())
            ):
                self.window.setStyleSheet(self.window._active_app_stylesheet())
            if hints.colorScheme() == Qt.ColorScheme.Unknown:
                self.skipTest("색 구성표를 지원하지 않는 플랫폼")
            self.assertEqual(hints.colorScheme(), scheme)

    def test_theme_change_reaches_the_date_filter(self):
        self.window.add_news_tab("반도체")
        tab = self.window._news_tab_at(1)
        assert tab is not None
        tab._update_date_toggle_style(True)
        for widget in (tab.btn_date_toggle, tab.date_start, tab.date_end):
            self.assertEqual(widget.styleSheet(), "")
            self.assertTrue(widget.property("active"))


class TestReading(_MainWindowCase):
    def _tab(self) -> NewsTab:
        self.window.add_news_tab("반도체")
        tab = self.window._news_tab_at(1)
        assert tab is not None
        return tab

    def test_empty_state_names_the_cause_and_offers_the_next_step(self):
        tab = self._tab()
        self.assertIn("app://refresh_tab", tab._empty_state_html())

        self.window.client_id = ""
        self.assertIn("app://open_settings", tab._empty_state_html())

        with mock.patch.object(NewsTab, "load_data_from_db", autospec=True):
            tab.chk_hide_dup.setChecked(True)
        html = tab._empty_state_html()
        self.assertIn("조건에 맞는 기사가 없습니다", html)
        self.assertIn("app://reset_filters", html)

    def test_empty_state_links_run_their_action(self):
        tab = self._tab()
        self.window.open_settings = mock.Mock()
        tab.on_link_clicked(QUrl("app://refresh_tab"))
        tab.on_link_clicked(QUrl("app://open_settings"))
        with mock.patch.object(NewsTab, "load_data_from_db", autospec=True):
            tab.chk_unread.setChecked(True)
            tab.on_link_clicked(QUrl("app://reset_filters"))

        cast(mock.Mock, self.window.fetch_news).assert_called_once_with("반도체")
        self.window.open_settings.assert_called_once_with()
        self.assertFalse(tab.chk_unread.isChecked())

    def test_article_menu_target_covers_the_whole_card(self):
        tab = self._tab()
        rows = [
            tab._prepare_item(
                {
                    "link": f"https://example.com/{i}",
                    "title": f"제목 {i}",
                    "description": "요약 문장",
                    "publisher": "example.com",
                    "pubDate": "",
                }
            )
            for i in range(2)
        ]
        browser = tab.browser
        browser.setParent(None)
        self.addCleanup(browser.deleteLater)
        browser.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        browser.resize(600, 900)
        browser.show()
        browser.setHtml(
            tab._build_document_html(
                "".join(tab._render_single_item(row, "") for row in rows),
                tab._get_load_more_html(5),
            )
        )
        document = browser.document()

        def hash_at(text: str, start: int = 0) -> str:
            cursor = document.find(text, start)
            self.assertFalse(cursor.isNull(), text)
            return browser._article_hash_at(browser.cursorRect(cursor).center())

        second_start = document.find("제목 1").position()
        self.assertEqual(hash_at("요약 문장"), rows[0]["_link_hash"])
        self.assertEqual(hash_at("example.com"), rows[0]["_link_hash"])
        self.assertEqual(hash_at("요약 문장", second_start), rows[1]["_link_hash"])
        self.assertEqual(hash_at("더 보기"), "")
        self.assertEqual(browser._article_hash_at(QPoint(50, 890)), "")


class TestReadability(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_article_and_toast_text_meet_wcag_aa(self):
        for is_dark, surface in (
            (False, Colors.LIGHT_CARD_BG),
            (True, Colors.DARK_CARD_BG),
        ):
            colors = Colors.get_html_colors(is_dark)
            for slot in (
                "title_color",
                "desc_color",
                "read_color",
                "meta_color",
                "link_color",
                "warn_color",
            ):
                self.assertGreaterEqual(_contrast(colors[slot], surface), 4.5, slot)
        for toast_type, background in ToastMessage.BACKGROUNDS.items():
            self.assertGreaterEqual(
                _contrast(Colors.TOAST_TEXT, background), 4.5, toast_type
            )

    def test_long_toast_wraps_inside_the_window_and_stays_longer(self):
        parent = QWidget()
        parent.resize(400, 300)
        self.addCleanup(parent.deleteLater)
        message = "이전 새로고침이 아직 종료 중이라 잠시 후 다시 시도해 주세요. " * 2
        toast = ToastMessage(parent, message, ToastQueue(parent), ToastType.WARNING)
        toast.timer.stop()

        self.assertLessEqual(toast.width(), parent.width())
        self.assertTrue(toast.wordWrap())
        self.assertGreater(
            ToastMessage.duration_for(message), ToastMessage.duration_for("짧은 알림")
        )

    def test_standard_buttons_are_korean(self):
        app = cast(QApplication, self.app)
        self.assertTrue(_install_korean_translator(app))
        self.assertEqual(app.translate("QPlatformTheme", "Cancel"), "취소")

    def test_widgets_do_not_hardcode_theme_colors(self):
        # 로그 뷰어는 테마와 무관한 고정 터미널 색을 쓴다.
        allowed = {"tokens.py", "app_style.py", "basic.py"}
        for path in Path("ui").rglob("*.py"):
            if path.name not in allowed:
                found = re.findall(r"#[0-9A-Fa-f]{6}\b", path.read_text(encoding="utf-8"))
                self.assertEqual(found, [], str(path))


if __name__ == "__main__":
    unittest.main()
