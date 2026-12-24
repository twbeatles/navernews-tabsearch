"""제한 변경 후 새로고침 1회에 여러 페이지를 받는 설정."""

import inspect
from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest

import core.naver_api as naver_api
from core.api_quota import DailyApiQuotaTracker
from core.config_store_support.normalization import (
    default_config,
    normalize_import_settings,
)
from core.workers_support.api_worker import ApiWorker


@pytest.fixture
def after_change(monkeypatch):
    monkeypatch.setattr(naver_api, "now_kst", lambda: naver_api.SEARCH_LIMIT_CHANGE_AT)


def _page(start, *, count=20, total=200):
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {
        "total": total,
        "items": [
            {
                "title": f"t{start + i}",
                "description": "d",
                "link": f"https://example.com/{start + i}",
                "originallink": f"https://example.com/{start + i}",
                "pubDate": "",
            }
            for i in range(count)
        ],
    }
    return response


def _run(page_count, respond, quota=None):
    session = MagicMock()
    session.get.side_effect = lambda url, **kwargs: respond(kwargs["params"]["start"])
    db = MagicMock()
    db.upsert_news_detailed.return_value = MagicMock(
        added_count=0, duplicate_count=0, new_links=()
    )
    worker = ApiWorker(
        "id",
        "secret",
        "AI",
        "AI",
        [],
        db,
        session=session,
        page_count=page_count,
        quota_tracker=quota,
    )
    results: list[dict[str, Any]] = []
    errors: list[str] = []
    worker.finished.connect(results.append)
    worker.error.connect(errors.append)
    worker.run()
    starts = [call.kwargs["params"]["start"] for call in session.get.call_args_list]
    return starts, results, errors


def test_page_count_is_ignored_before_change():
    before = naver_api.SEARCH_LIMIT_CHANGE_AT - timedelta(seconds=1)
    assert naver_api.effective_refresh_pages(5, before) == 1


@pytest.mark.parametrize(
    "value, expected", [(5, 5), (0, 1), (99, 10), ("3", 3), (None, 1), ("x", 1)]
)
def test_page_count_is_clamped(value, expected):
    assert (
        naver_api.effective_refresh_pages(value, naver_api.SEARCH_LIMIT_CHANGE_AT)
        == expected
    )


def test_fetches_requested_pages_and_reports_last_start(after_change, tmp_path):
    quota = DailyApiQuotaTracker(str(tmp_path / "q.json"))
    starts, results, errors = _run(3, _page, quota)
    assert starts == [1, 21, 41]
    assert errors == []
    assert len(results[0]["items"]) == 60
    assert results[0]["last_start"] == 41
    assert results[0]["partial_error"] is None
    assert quota.count == 3


def test_stops_when_results_run_out(after_change):
    starts, results, _ = _run(5, lambda start: _page(start, total=40))
    assert starts == [1, 21]
    assert results[0]["last_start"] == 21


def test_stops_after_a_short_page(after_change):
    starts, _results, _ = _run(5, lambda start: _page(start, count=7))
    assert starts == [1]


def test_never_requests_beyond_start_181(after_change):
    starts, _results, _ = _run(10, lambda start: _page(start, total=1000))
    assert starts[-1] == 181 and len(starts) == 10


def test_stops_when_daily_quota_runs_out(after_change, tmp_path):
    quota = DailyApiQuotaTracker(str(tmp_path / "q.json"))
    quota.record_call(4999)
    starts, results, _ = _run(3, _page, quota)
    assert starts == [1]
    assert results[0]["partial_error"]["kind"] == "quota"


def test_keeps_earlier_pages_when_a_later_page_is_rate_limited(after_change):
    limited = MagicMock()
    limited.status_code = 429
    limited.headers = {"Retry-After": "12"}
    starts, results, errors = _run(
        3, lambda start: _page(start) if start == 1 else limited
    )
    assert starts == [1, 21]
    assert errors == []
    assert len(results[0]["items"]) == 20
    assert results[0]["last_start"] == 1
    assert results[0]["partial_error"]["kind"] == "rate_limit"
    assert results[0]["partial_error"]["cooldown_seconds"] == 12


def test_duplicate_articles_across_pages_are_kept_once(after_change):
    _starts, results, _ = _run(2, lambda _start: _page(1))
    assert len(results[0]["items"]) == 20


def test_import_settings_normalizes_page_count():
    fallback: Any = default_config()["app_settings"]
    normalized, _ = normalize_import_settings({"refresh_page_count": 50}, fallback)
    assert normalized["refresh_page_count"] == 10
    kept, _ = normalize_import_settings({}, {**fallback, "refresh_page_count": 4})
    assert kept["refresh_page_count"] == 4


def test_settings_dialog_round_trips_page_count():
    from PySide6.QtWidgets import QApplication

    from ui.settings_dialog import SettingsDialog

    _app = QApplication.instance() or QApplication([])
    dialog = SettingsDialog({"refresh_page_count": 4})
    assert dialog.get_data()["refresh_page_count"] == 4
    dialog.close()


def test_only_refresh_uses_the_page_count_and_cursor_follows_last_page():
    from ui.main_window import MainApp

    start_src = inspect.getsource(MainApp.fetch_news)
    assert "page_count=1 if is_more else" in start_src
    done_src = inspect.getsource(MainApp.on_fetch_done)
    assert 'result.get("last_start")' in done_src
