"""Actual UI/database startup smoke for the isolated updater subprocess."""

import logging
import os
import sys
from typing import cast

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from core.constants import DATA_DIR
from core.database import DatabaseManager
from core.query_parser import build_fetch_key
from core.runtime_support.paths import get_runtime_paths
from core.workers_support.db_worker import DBWorker
from core.workers_support.http_policy import _article_link_fields
from core.workers_support.query_scope import DBQueryScope
from ui.main_window import MainApp
from ui.news_tab import NewsTab


def _verify_article_flow(db: DatabaseManager) -> None:
    keyword = "성능 확인"
    query_key = build_fetch_key(keyword, [])
    first, original, publisher = _article_link_fields(
        "https://n.news.naver.com/article/001/123",
        "https://www.example.com/article/123",
    )
    if (first, original, publisher) != (
        "https://n.news.naver.com/article/001/123",
        "https://www.example.com/article/123",
        "example.com",
    ):
        raise RuntimeError("smoke article links did not resolve")
    items = [
        {
            "link": first,
            "originallink": original,
            "publisher": publisher,
            "title": f"{keyword} 첫 기사",
            "pubDate": "Wed, 02 Dec 2026 09:00:00 +0900",
        },
        {
            "link": "https://example.com/article/124",
            "title": f"{keyword} 다음 기사",
            "pubDate": "Wed, 02 Dec 2026 08:00:00 +0900",
        },
    ]
    if db.upsert_news_detailed(items, keyword, query_key).added_count != 2:
        raise RuntimeError("smoke article insert failed")
    if db.upsert_news_detailed(items, keyword, query_key).added_count != 0:
        raise RuntimeError("smoke article reinsert created extra articles")

    scope = DBQueryScope(
        keyword, query_key=query_key, filter_txt=keyword, sort_mode="최신순"
    )
    worker = DBWorker(db, scope, limit=1)
    first_page = []
    worker.finished.connect(lambda rows, total: first_page.append((rows, total)))
    worker.run()
    if not first_page:
        raise RuntimeError("smoke filtered list worker did not finish")
    rows, total = first_page[0]
    next_rows = db.fetch_news(**scope.fetch_kwargs(), offset=1, limit=1)
    if total != 2 or worker.last_unread_count != 2 or [row["link"] for row in rows] != [first]:
        raise RuntimeError("smoke article pagination or count failed")
    if [row["link"] for row in next_rows] != [items[1]["link"]]:
        raise RuntimeError("smoke second article page is incorrect")

    tab = NewsTab(keyword, db, defer_initial_load=True)
    try:
        tab.on_data_loaded(rows, total_count=total)
        tab._render_timer.stop()
        tab._flush_render()
        if "app://load_more" not in tab.browser.toHtml():
            raise RuntimeError("smoke article list footer is missing")
        tab._load_request_id = 1
        tab._pending_append_request_ids.add(1)
        tab.on_data_loaded(next_rows, total_count=total, request_id=1)
        tab._render_timer.stop()
        tab._flush_render()
        html = tab.browser.toHtml()
        if html.count("app://open/") != 2 or "app://load_more" in html:
            raise RuntimeError("smoke append did not render both articles")
    finally:
        tab.cleanup()
        tab.deleteLater()


def run_smoke(data_dir: str) -> int:
    if os.path.realpath(DATA_DIR) != os.path.realpath(data_dir):
        raise RuntimeError("smoke runtime was imported before isolation")
    app = cast(QApplication, QApplication.instance() or QApplication(["news-smoke"]))
    app.setQuitOnLastWindowClosed(False)
    failed = False
    previous_hook = sys.excepthook

    def record_failure(*exc_info):
        nonlocal failed
        failed = True
        logging.error("Smoke Qt callback failed", exc_info=exc_info)

    sys.excepthook = record_failure
    window = None
    try:
        window = MainApp(
            runtime_paths=get_runtime_paths(data_dir=data_dir), smoke_mode=True
        )
        window.show()

        def verify_and_close():
            nonlocal failed
            try:
                if window is None or window.db is None or window.tabs.count() < 1:
                    raise RuntimeError("main UI or database did not initialize")
                with window.db.connection() as conn:
                    if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                        raise RuntimeError("smoke database check failed")
                _verify_article_flow(window.db)
            except Exception:
                failed = True
                logging.exception("Smoke startup check failed")
            finally:
                if window is not None:
                    window.real_quit()

        QTimer.singleShot(100, verify_and_close)
        exit_code = app.exec()
        return 1 if failed or exit_code else 0
    finally:
        sys.excepthook = previous_hook
        if window is not None:
            if window.db is not None:
                window.db.close()
            window.deleteLater()
        app.processEvents()
