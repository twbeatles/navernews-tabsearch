"""NAVER API HUB 검색 API 제한 변경(2027-01-25 16:00 KST) 전환 계약."""

from datetime import datetime, timedelta, timezone
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

import core.naver_api as naver_api
from core.api_quota import DailyApiQuotaTracker
from core.workers_support.api_worker import ApiWorker
from ui.main_window_fetch_support.worker_flow_support.state import (
    _FetchWorkerStateMixin,
)

KST = timezone(timedelta(hours=9))
BEFORE = datetime(2027, 1, 25, 15, 59, 59, tzinfo=KST)
AT = datetime(2027, 1, 25, 16, 0, 0, tzinfo=KST)


@pytest.fixture
def after_change(monkeypatch):
    monkeypatch.setattr(naver_api, "now_kst", lambda: AT)


def test_limits_before_change():
    limits = naver_api.current_search_limits(BEFORE)
    assert (limits.daily_calls, limits.max_display, limits.max_start) == (
        25000,
        100,
        1000,
    )
    assert limits.max_total == 1000
    assert limits.sorts == ("date", "sim")


def test_limits_switch_exactly_at_change_time():
    limits = naver_api.current_search_limits(AT)
    assert (limits.daily_calls, limits.max_display, limits.max_start) == (
        5000,
        20,
        181,
    )
    assert limits.max_total == 200
    assert limits.sorts == ("sim",)


def test_change_time_is_compared_as_an_instant_not_wall_clock():
    utc_after = datetime(2027, 1, 25, 7, 0, tzinfo=timezone.utc)
    assert naver_api.current_search_limits(utc_after).max_display == 20


def test_date_sort_falls_back_to_sim_after_change():
    assert naver_api.effective_api_sort("date", BEFORE) == "date"
    assert naver_api.effective_api_sort("date", AT) == "sim"
    assert naver_api.effective_api_sort("sim", AT) == "sim"


def _request_params(sort="date"):
    session = MagicMock()
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {"items": [], "total": 0}
    session.get.return_value = response
    db = MagicMock()
    db.upsert_news_detailed.return_value = MagicMock(
        added_count=0, dup_count=0, new_links=()
    )
    worker = ApiWorker(
        "id", "secret", "AI", "AI", [], db, session=session, sort=sort
    )
    worker.run()
    return session.get.call_args.kwargs["params"]


def test_worker_request_before_change(monkeypatch):
    monkeypatch.setattr(naver_api, "now_kst", lambda: BEFORE)
    params = _request_params()
    assert (params["display"], params["sort"]) == (100, "date")


def test_worker_request_after_change(after_change):
    params = _request_params()
    assert (params["display"], params["sort"]) == (20, "sim")


class _State:
    compute = cast(Any, _FetchWorkerStateMixin)._compute_load_more_state


def test_load_more_stops_at_start_181(after_change):
    state = _State()
    assert state.compute(200, 1) is True
    assert state.compute(200, 161) is True
    assert state.compute(200, 181) is False
    assert state.compute(None, 181) is False
    assert state.compute(20, 1) is False


def test_next_api_start_uses_current_page_size(after_change):
    assert naver_api.next_api_start(0) == 21
    assert naver_api.next_api_start(1) == 21
    assert naver_api.next_api_start(21) == 41


def test_quota_uses_new_daily_limit(after_change, tmp_path):
    tracker = DailyApiQuotaTracker(str(tmp_path / "quota.json"))
    tracker.record_call(4999)
    assert not tracker.is_exhausted
    tracker.record_call(1)
    assert tracker.is_exhausted
    assert "5,000" in tracker.summary_text()


def test_error_texts_follow_new_limits(after_change):
    assert "1~20" in naver_api.naver_error_hint("SE02")
    assert "1~181" in naver_api.naver_error_hint("SE03")
    assert "date" not in naver_api.naver_error_hint("SE04")
    text = naver_api.format_naver_http_error(429, "", "limit")
    assert "5,000" in text and "25,000" not in text


def _settings_dialog(config):
    from PySide6.QtWidgets import QApplication

    from ui.settings_dialog import SettingsDialog

    app = QApplication.instance() or QApplication([])
    dialog = SettingsDialog(config)
    return app, dialog


def _sort_values(dialog):
    combo = dialog.cb_api_sort
    return [combo.itemData(i) for i in range(combo.count())]


def test_settings_offers_both_sorts_before_change():
    _app, dialog = _settings_dialog({"api_sort": "date"})
    assert _sort_values(dialog) == ["date", "sim"]
    assert dialog.get_data()["api_sort"] == "date"
    dialog.close()


def test_settings_offers_only_sim_after_change(after_change):
    _app, dialog = _settings_dialog({"api_sort": "date"})
    assert _sort_values(dialog) == ["sim"]
    assert dialog.get_data()["api_sort"] == "sim"
    assert "5,000" in dialog.lbl_quota_hint.text()
    assert "5,000" in dialog.get_help_html()
    dialog.close()
