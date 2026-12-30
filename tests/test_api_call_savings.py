# pyright: reportAttributeAccessIssue=false
"""API 호출 절감(중복 탭 합치기·잔여 기반 분량·추가 페이지 조기 중단)."""

from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest

import core.naver_api as naver_api
from core.api_quota import DailyApiQuotaTracker
from core.naver_api import effective_sequential_pages
from core.query_parser import dedupe_keywords_by_fetch_key
from core.workers_support.api_worker import ApiWorker
from ui.main_window_fetch_support.refresh_flow import _MainWindowRefreshFlowMixin


@pytest.fixture
def after_change(monkeypatch):
    monkeypatch.setattr(naver_api, "now_kst", lambda: naver_api.SEARCH_LIMIT_CHANGE_AT)


def test_dedupe_merges_same_fetch_key_and_keeps_order():
    primaries, coalesced = dedupe_keywords_by_fetch_key(["AI", "ai", "뉴스", "AI"])
    assert primaries == ["AI", "뉴스"]
    assert coalesced == {"AI": ["ai"]}


def test_dedupe_skips_empty_and_excludes_only():
    primaries, coalesced = dedupe_keywords_by_fetch_key(["", "-광고", "AI -채용"])
    assert primaries == ["AI -채용"]
    assert coalesced == {}


def test_dedupe_treats_different_excludes_as_different():
    primaries, _ = dedupe_keywords_by_fetch_key(["AI -채용", "AI -광고"])
    assert primaries == ["AI -채용", "AI -광고"]


def test_effective_sequential_pages_without_tracker_uses_setting():
    at = naver_api.SEARCH_LIMIT_CHANGE_AT
    assert effective_sequential_pages(4, 5, None, at) == 5


def test_effective_sequential_pages_zero_remaining_means_stop():
    at = naver_api.SEARCH_LIMIT_CHANGE_AT
    assert effective_sequential_pages(4, 5, 0, at) == 0


def test_effective_sequential_pages_shrinks_to_fit_remaining():
    at = naver_api.SEARCH_LIMIT_CHANGE_AT
    # 탭 10개·분량 10·잔여 15 → 탭당 1페이지로 낮춘다.
    assert effective_sequential_pages(10, 10, 15, at) == 1
    # 잔여가 넉넉하면 설정값을 유지한다.
    assert effective_sequential_pages(3, 4, 100, at) == 4


def test_effective_sequential_pages_ignored_before_change():
    before = naver_api.SEARCH_LIMIT_CHANGE_AT - timedelta(seconds=1)
    assert effective_sequential_pages(3, 5, 100, before) == 1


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


def _run_worker(page_count, respond, db):
    session = MagicMock()
    session.get.side_effect = lambda url, **kwargs: respond(kwargs["params"]["start"])
    worker = ApiWorker(
        "id",
        "secret",
        "AI",
        "AI",
        [],
        db,
        session=session,
        page_count=page_count,
    )
    results: list[dict[str, Any]] = []
    errors: list[str] = []
    worker.finished.connect(results.append)
    worker.error.connect(errors.append)
    worker.run()
    starts = [call.kwargs["params"]["start"] for call in session.get.call_args_list]
    return starts, results, errors


def _upsert_db():
    db = MagicMock()
    db.upsert_news_detailed.return_value = MagicMock(
        added_count=0, duplicate_count=0, new_links=()
    )
    return db


def test_extra_pages_skipped_when_first_page_all_known(after_change, tmp_path):
    db = _upsert_db()
    db.get_existing_links_for_query.side_effect = lambda links, **kwargs: set(links)
    starts, results, errors = _run_worker(5, _page, db)
    assert starts == [1]
    assert errors == []
    assert results[0]["skipped_extra_pages"] is True
    assert len(results[0]["items"]) == 20


def test_extra_pages_fetched_when_first_page_is_new(after_change):
    db = _upsert_db()
    db.get_existing_links_for_query.return_value = set()
    starts, results, errors = _run_worker(3, _page, db)
    assert starts == [1, 21, 41]
    assert errors == []
    assert results[0]["skipped_extra_pages"] is False


def test_extra_pages_stop_after_page_with_no_new_links(after_change):
    db = _upsert_db()
    db.get_existing_links_for_query.return_value = set()
    starts, results, _ = _run_worker(5, lambda _start: _page(1), db)
    assert starts == [1, 21]
    assert len(results[0]["items"]) == 20


class _RefreshStub(_MainWindowRefreshFlowMixin):
    def __init__(self, quota, refresh_page_count=5):
        self._api_quota = quota
        self.refresh_page_count = refresh_page_count
        self._last_auto_refresh_by_keyword = {}
        self._sequential_tab_results = {}
        self._sequential_finalized = set()
        self.progress = MagicMock()
        self.btn_refresh = MagicMock()
        self.next_calls = 0

    def _status_bar(self):
        bar = MagicMock()
        return bar

    def show_warning_toast(self, message):
        pass

    def _process_next_refresh(self):
        self.next_calls += 1


def test_begin_coalesces_and_caps_pages_by_remaining(after_change, tmp_path):
    quota = DailyApiQuotaTracker(str(tmp_path / "q.json"))
    stub = _RefreshStub(quota)
    assert stub._begin_sequential_refresh(["AI", "ai", "뉴스"]) is True
    assert stub._pending_refresh_keywords == ["AI", "뉴스"]
    assert stub._sequential_coalesced_map == {"AI": ["ai"]}
    assert stub._sequential_effective_pages == 5
    assert stub._sequential_quota_skipped == []
    assert stub.next_calls == 1


def test_begin_defers_tabs_when_remaining_is_short(after_change, tmp_path):
    quota = DailyApiQuotaTracker(str(tmp_path / "q.json"))
    quota.record_call(4999)
    assert quota.remaining == 1
    stub = _RefreshStub(quota)
    assert stub._begin_sequential_refresh(["A", "B", "C"]) is True
    assert stub._pending_refresh_keywords == ["A"]
    assert stub._sequential_quota_skipped == ["B", "C"]
    assert stub._sequential_tab_results["B"]["status"] == "skipped"


def test_begin_refuses_when_quota_exhausted(after_change, tmp_path):
    quota = DailyApiQuotaTracker(str(tmp_path / "q.json"))
    quota.record_call(5000)
    stub = _RefreshStub(quota)
    assert stub._begin_sequential_refresh(["A", "B"]) is False
    assert getattr(stub, "_sequential_refresh_active", False) is False
