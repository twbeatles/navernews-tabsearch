"""NAVER API HUB 뉴스 검색 연동 상수/헬퍼.

Developers Center(openapi.naver.com) 대신 NAVER API HUB를 사용한다.
인증 헤더·엔드포인트·오류 파싱을 한곳에 모아 ApiWorker와 설정 검증이
동일 계약을 쓰도록 한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, MutableMapping, Tuple

# 뉴스 검색 API (GET)
NAVER_NEWS_SEARCH_URL = "https://naverapihub.apigw.ntruss.com/search/v1/news"

# 응답 형식. 공식 문서 기본값은 json이지만 서버 기본값에 의존하지 않고 명시한다.
# (공식 문서: format=json (default) | xml)
NAVER_NEWS_SEARCH_FORMAT = "json"

# API Gateway 인증 헤더 (Client ID / Client Secret)
NAVER_API_KEY_ID_HEADER = "X-NCP-APIGW-API-KEY-ID"
NAVER_API_KEY_HEADER = "X-NCP-APIGW-API-KEY"

# 사용자 안내 (설정 UI / 첫 실행)
NAVER_API_HUB_PRODUCT_URL = (
    "https://www.ncloud.com/product/applicationService/naverApiHub"
)
NAVER_API_HUB_GUIDE_URL = "https://guide.ncloud-docs.com/docs/apihub-use"
NAVER_API_HUB_MIGRATION_URL = "https://guide.ncloud-docs.com/docs/apihub-migration"


def naver_auth_headers(client_id: str, client_secret: str) -> dict[str, str]:
    """API HUB 호출용 인증 헤더를 만든다."""
    return {
        NAVER_API_KEY_ID_HEADER: str(client_id or "").strip(),
        NAVER_API_KEY_HEADER: str(client_secret or "").strip(),
    }


# 뉴스 검색 정렬. 문서: sim(정확도순, 기본값) | date(최신순).
# 앱 기본값은 최신 기사 수집에 맞는 date이며, 설정에서 sim을 고를 수 있다.
ALLOWED_API_SORTS = ("date", "sim")
DEFAULT_API_SORT = "date"


def normalize_api_sort(value: Any, fallback: str = DEFAULT_API_SORT) -> str:
    """검색 정렬 값을 date/sim으로 정규화한다."""
    text = str(value or "").strip().lower()
    if text in ALLOWED_API_SORTS:
        return text
    if str(fallback or "").strip().lower() in ALLOWED_API_SORTS:
        return str(fallback).strip().lower()
    return DEFAULT_API_SORT


# --- 호출 한도·조회 범위 ------------------------------------------------------
# NAVER Cloud Platform 공지: 아래 시각부터 검색 API 전체에 새 제한이 적용된다.
# 상한을 넘긴 display/start 요청은 오류가 되므로, 시각에 맞춰 자동 전환한다.
KST = timezone(timedelta(hours=9))
SEARCH_LIMIT_CHANGE_AT = datetime(2027, 1, 25, 16, 0, tzinfo=KST)


@dataclass(frozen=True)
class SearchApiLimits:
    daily_calls: int  # Application 당 일 호출 한도
    max_display: int
    max_start: int
    max_total: int  # 한 검색어로 조회할 수 있는 결과 상한
    sorts: Tuple[str, ...]
    max_refresh_pages: int  # 새로고침 1회에 이어 받을 수 있는 페이지 수


DEFAULT_REFRESH_PAGE_COUNT = 1
MAX_REFRESH_PAGE_COUNT = 10  # display 20 × 10 = 조회 상한 200건


_LIMITS_BEFORE_CHANGE = SearchApiLimits(25000, 100, 1000, 1000, ALLOWED_API_SORTS, 1)
# 초당 20건 제한도 함께 생기지만, 앱은 탭을 순차 요청하므로 별도 조절기를 두지 않는다.
_LIMITS_AFTER_CHANGE = SearchApiLimits(
    5000, 20, 181, 200, ("sim",), MAX_REFRESH_PAGE_COUNT
)


def now_kst() -> datetime:
    return datetime.now(KST)


def current_search_limits(now: datetime | None = None) -> SearchApiLimits:
    """지금(또는 now 시점) 적용되는 제한. now는 timezone-aware 값이어야 한다."""
    if (now or now_kst()) >= SEARCH_LIMIT_CHANGE_AT:
        return _LIMITS_AFTER_CHANGE
    return _LIMITS_BEFORE_CHANGE


def effective_api_sort(value: Any, now: datetime | None = None) -> str:
    """저장된 정렬 설정을 실제 요청에 쓸 수 있는 값으로 바꾼다."""
    sort = normalize_api_sort(value)
    allowed = current_search_limits(now).sorts
    return sort if sort in allowed else allowed[0]


def next_api_start(last_start_index: int) -> int:
    """'이전 기사 가져오기'가 요청할 다음 start 값."""
    return max(1, int(last_start_index or 0)) + current_search_limits().max_display


def normalize_refresh_page_count(
    value: Any, fallback: int = DEFAULT_REFRESH_PAGE_COUNT
) -> int:
    """새로고침 페이지 수 설정을 1~MAX_REFRESH_PAGE_COUNT로 정규화한다."""
    try:
        pages = int(value)
    except (TypeError, ValueError):
        pages = int(fallback)
    return max(1, min(MAX_REFRESH_PAGE_COUNT, pages))


def effective_refresh_pages(value: Any, now: datetime | None = None) -> int:
    """실제로 요청할 페이지 수. 변경 전에는 한 번에 100건을 받으므로 1이다."""
    return min(
        normalize_refresh_page_count(value),
        current_search_limits(now).max_refresh_pages,
    )


def effective_sequential_pages(
    num_tabs: int,
    requested_pages: Any,
    remaining: Any,
    now: datetime | None = None,
) -> int:
    """순차 새로고침 1개 탭이 쓸 페이지 수. 잔여 한도에 맞춰 낮춘다.

    remaining이 None이면 잔여를 모르는 상태이므로 설정값 그대로 둔다.
    remaining이 0 이하면 0을 돌려 호출 측이 전체를 멈추게 한다.
    """
    per_tab = effective_refresh_pages(requested_pages, now)
    tabs = max(1, int(num_tabs or 0))
    if remaining is None:
        return per_tab
    try:
        left = int(remaining)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return per_tab
    if left <= 0:
        return 0
    return max(1, min(per_tab, left // tabs))


def parse_naver_api_error(payload: Any) -> Tuple[str, str]:
    """Search API 평면 오류와 API Gateway 중첩 오류를 모두 파싱한다.

    Returns:
        (error_code, error_message)
    """
    if not isinstance(payload, Mapping):
        return "", "알 수 없는 오류"

    # Search API: { "errorCode": "...", "errorMessage": "..." }
    flat_code = str(payload.get("errorCode", "") or "").strip()
    flat_msg = str(payload.get("errorMessage", "") or "").strip()
    if flat_code or flat_msg:
        return flat_code, flat_msg or "알 수 없는 오류"

    # API Gateway: { "error": { "errorCode", "message", "details" } }
    nested = payload.get("error")
    if isinstance(nested, Mapping):
        nested_code = str(nested.get("errorCode", "") or "").strip()
        nested_msg = str(nested.get("message", "") or "").strip()
        details = str(nested.get("details", "") or "").strip()
        if details and nested_msg and details not in nested_msg:
            message = f"{nested_msg} ({details})"
        else:
            message = nested_msg or details or "알 수 없는 오류"
        if nested_code or message != "알 수 없는 오류":
            return nested_code, message

    # Search Trend / Shopping Insight style (not used for news, but harmless)
    err_msg = str(payload.get("errMsg", "") or "").strip()
    err_id = str(payload.get("errId", "") or "").strip()
    if err_msg or err_id:
        return err_id, err_msg or "알 수 없는 오류"

    return "", "알 수 없는 오류"


# 공식 문서(2026-10-08 개정) 기준 Search API 오류 코드별 안내.
# https://api.ncloud-docs.com/docs/en/naver-api-hub-search-news
NAVER_SEARCH_ERROR_HINTS = {
    "SE01": "검색어(query)를 확인하세요. URL·파라미터 오타나 빈 검색어가 원인일 수 있습니다.",
    "SE05": "요청 URL을 확인하세요. (잘못된 검색 API 경로)",
    "SE06": "검색어를 UTF-8로 인코딩해야 합니다.",
    "SE99": "네이버 서버 내부 오류입니다. 잠시 후 다시 시도해주세요.",
}
_SORT_LABELS = {"sim": "sim(정확도순)", "date": "date(최신순)"}


def naver_error_hint(error_code: str) -> str:
    """Search API 오류 코드(SE01~SE99)에 대한 한글 안내를 반환한다."""
    code = str(error_code or "").strip().upper()
    limits = current_search_limits()
    if code == "SE02":
        return f"display 값은 1~{limits.max_display} 범위여야 합니다."
    if code == "SE03":
        return f"start 값은 1~{limits.max_start:,} 범위여야 합니다."
    if code == "SE04":
        labels = " 또는 ".join(_SORT_LABELS[sort] for sort in limits.sorts)
        return f"sort 값은 {labels}여야 합니다."
    return NAVER_SEARCH_ERROR_HINTS.get(code, "")




def format_naver_http_error(
    status_code: int, error_code: str, error_message: str
) -> str:
    """사용자에게 보여줄 HTTP 오류 문구를 만든다."""
    code = str(error_code or "").strip()
    msg = str(error_message or "").strip() or "알 수 없는 오류"
    status = int(status_code or 0)

    if status in (401, 403):
        base = "인증 실패 — NAVER API HUB Client ID/Secret을 확인하세요."
        if code:
            return f"API 오류 {status} ({code}): {base} {msg}"
        return f"API 오류 {status}: {base} {msg}"

    if status == 429:
        base = (
            "API 요청 제한 초과 — 잠시 후 다시 시도해주세요. "
            f"(일일 호출 한도 {current_search_limits().daily_calls:,}건을 넘겼을 수 있으니 "
            "자동 새로고침 간격을 확인하세요.)"
        )
        if code:
            return f"API 오류 {status} ({code}): {base} {msg}"
        return f"API 오류 {status}: {base} {msg}"

    hint = naver_error_hint(code)
    if status in (400, 404) and hint:
        return f"API 오류 {status} ({code}): {hint} {msg}"

    if code:
        if hint:
            return f"API 오류 {status} ({code}): {hint} {msg}"
        return f"API 오류 {status} ({code}): {msg}"
    return f"API 오류 {status}: {msg}"


def apply_naver_error_fields(
    target: MutableMapping[str, Any],
    payload: Any,
) -> Tuple[str, str]:
    """파싱 결과를 target dict에 error_code/error_message로 채운다."""
    code, message = parse_naver_api_error(payload)
    target["error_code"] = code
    target["error_message"] = message
    return code, message


__all__ = [
    "NAVER_NEWS_SEARCH_URL",
    "NAVER_NEWS_SEARCH_FORMAT",
    "NAVER_API_KEY_ID_HEADER",
    "NAVER_API_KEY_HEADER",
    "NAVER_API_HUB_PRODUCT_URL",
    "NAVER_API_HUB_GUIDE_URL",
    "NAVER_API_HUB_MIGRATION_URL",
    "NAVER_SEARCH_ERROR_HINTS",
    "ALLOWED_API_SORTS",
    "DEFAULT_API_SORT",
    "KST",
    "SEARCH_LIMIT_CHANGE_AT",
    "SearchApiLimits",
    "now_kst",
    "current_search_limits",
    "effective_api_sort",
    "next_api_start",
    "DEFAULT_REFRESH_PAGE_COUNT",
    "MAX_REFRESH_PAGE_COUNT",
    "normalize_refresh_page_count",
    "effective_refresh_pages",
    "effective_sequential_pages",
    "naver_auth_headers",
    "normalize_api_sort",
    "naver_error_hint",
    "parse_naver_api_error",
    "format_naver_http_error",
    "apply_naver_error_fields",
]
