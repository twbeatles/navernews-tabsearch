# pyright: reportMissingModuleSource=false
import unittest
from typing import Any, cast

import requests

from core.naver_api import (
    NAVER_API_KEY_HEADER,
    NAVER_API_KEY_ID_HEADER,
    NAVER_NEWS_SEARCH_URL,
)
from ui._settings_dialog_tasks import _SettingsDialogTasksMixin


class _DummySpinBox:
    def __init__(self, value: int):
        self._value = value

    def value(self) -> int:
        return self._value


class _DummyResponse:
    def __init__(
        self, status_code: int, payload: dict[str, Any] | None = None, text: str = ""
    ):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text

    def json(self):
        return dict(self._payload)


class _DummySession:
    def __init__(
        self,
        response: _DummyResponse | None = None,
        *,
        raises: BaseException | None = None,
    ):
        self.response = response or _DummyResponse(200)
        self.raises = raises
        self.calls: list[dict[str, Any]] = []
        self.close_called = False

    def get(self, url: str, **kwargs):
        self.calls.append({"url": url, **kwargs})
        if self.raises is not None:
            raise self.raises
        return self.response

    def close(self):
        self.close_called = True


class _DummyParent:
    _api_quota: Any = None

    def __init__(self, session: _DummySession):
        self.session = session
        self.create_http_session_calls = 0

    def create_http_session(self):
        self.create_http_session_calls += 1
        return self.session


class _CountingQuotaTracker:
    def __init__(self):
        self.calls = 0

    def record_call(self, count: int = 1):
        self.calls += max(0, int(count or 0))
        return self.calls, 0


class _ValidationDialog:
    def __init__(self, parent=None, timeout: int = 15):
        self._parent = parent
        self.spn_api_timeout = _DummySpinBox(timeout)

    def _typed_parent(self):
        return self._parent

    def _current_api_timeout(self):
        return cast(Any, _SettingsDialogTasksMixin)._current_api_timeout(
            cast(Any, self)
        )

    def _create_validation_session(self):
        return cast(Any, _SettingsDialogTasksMixin)._create_validation_session(
            cast(Any, self)
        )

    def _run_api_validation_request(
        self, client_id: str, client_secret: str, *, timeout: int
    ):
        return cast(Any, _SettingsDialogTasksMixin)._run_api_validation_request(
            cast(Any, self),
            client_id,
            client_secret,
            timeout=timeout,
        )

    def _record_parent_quota_call(self):
        return cast(Any, _SettingsDialogTasksMixin)._record_parent_quota_call(
            cast(Any, self)
        )


class TestSettingsValidationHttpPolicy(unittest.TestCase):
    def test_validation_uses_parent_session_and_current_timeout(self):
        session = _DummySession(response=_DummyResponse(200))
        parent = _DummyParent(session)
        dialog = _ValidationDialog(parent=parent, timeout=27)

        result = dialog._run_api_validation_request(
            "id",
            "secret",
            timeout=dialog._current_api_timeout(),
        )

        self.assertEqual(parent.create_http_session_calls, 1)
        self.assertEqual(len(session.calls), 1)
        call = session.calls[0]
        self.assertEqual(call["url"], NAVER_NEWS_SEARCH_URL)
        self.assertEqual(call["timeout"], 27)
        self.assertFalse(call["allow_redirects"])
        self.assertEqual(
            call["headers"],
            {
                NAVER_API_KEY_ID_HEADER: "id",
                NAVER_API_KEY_HEADER: "secret",
            },
        )
        self.assertTrue(session.close_called)
        self.assertEqual(result["status_code"], 200)
        self.assertEqual(result["error_kind"], "")

    def test_validation_rejects_redirect_response(self):
        session = _DummySession(response=_DummyResponse(302))
        parent = _DummyParent(session)
        dialog = _ValidationDialog(parent=parent)

        result = dialog._run_api_validation_request("id", "secret", timeout=15)

        self.assertEqual(result["status_code"], 302)
        self.assertEqual(result["error_kind"], "redirect_error")
        self.assertTrue(session.close_called)

    def test_validation_parses_gateway_nested_error(self):
        session = _DummySession(
            response=_DummyResponse(
                401,
                {
                    "error": {
                        "errorCode": "200",
                        "message": "Authentication Failed",
                        "details": "Authentication information are missing.",
                    }
                },
            )
        )
        parent = _DummyParent(session)
        dialog = _ValidationDialog(parent=parent)

        result = dialog._run_api_validation_request("id", "secret", timeout=15)

        self.assertEqual(result["status_code"], 401)
        self.assertEqual(result["error_kind"], "auth_error")
        self.assertEqual(result["error_code"], "200")
        self.assertIn("Authentication Failed", result["error_message"])

    def test_validation_call_counts_against_daily_quota(self):
        # ISSUE-002: documented behavior — one key check consumes one call
        # of the daily 25,000 budget, success or failure alike.
        session = _DummySession(response=_DummyResponse(200))
        parent = _DummyParent(session)
        parent._api_quota = _CountingQuotaTracker()
        dialog = _ValidationDialog(parent=parent)

        result = dialog._run_api_validation_request("id", "secret", timeout=15)

        self.assertEqual(result["status_code"], 200)
        self.assertEqual(parent._api_quota.calls, 1)

    def test_validation_timeout_returns_timeout_kind_and_closes_session(self):
        session = _DummySession(raises=requests.Timeout("slow"))
        parent = _DummyParent(session)
        dialog = _ValidationDialog(parent=parent, timeout=33)

        result = dialog._run_api_validation_request(
            "id",
            "secret",
            timeout=dialog._current_api_timeout(),
        )

        self.assertEqual(result["status_code"], 0)
        self.assertEqual(result["error_kind"], "timeout")
        self.assertIn("33초", result["error_message"])
        self.assertTrue(session.close_called)


if __name__ == "__main__":
    unittest.main()
