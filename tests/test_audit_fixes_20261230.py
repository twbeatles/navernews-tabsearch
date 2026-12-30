# pyright: reportAttributeAccessIssue=false
"""PROJECT_AUDIT.md 2026-12-30 지적(ISSUE-001~004) 회귀 테스트."""

import re
import sqlite3
import unittest
from pathlib import Path
from unittest import mock

import pytest

pytest.importorskip("PySide6")

from core.bootstrap import _single_instance_lock_guidance
from core.constants import INSTANCE_LOCK_FILENAME
from core.database import DatabaseManager


class TestLockGuidanceMessage(unittest.TestCase):
    def test_guidance_names_real_lock_file(self):
        message = _single_instance_lock_guidance()
        self.assertIn(INSTANCE_LOCK_FILENAME, message)
        self.assertNotIn(".app_instance.lock", message)


class TestInitDbCloseGuarantee(unittest.TestCase):
    def test_connection_closed_and_timeout_on_migration_failure(self):
        import core.db_schema_support.init as init_mod

        real_connect = sqlite3.connect
        closed = []
        seen_timeouts = []

        class TrackingConn(sqlite3.Connection):
            def close(self):  # type: ignore[override]
                closed.append(True)
                return super().close()

        def fake_connect(*args, **kwargs):
            if "timeout" in kwargs:
                seen_timeouts.append(kwargs["timeout"])
            kwargs = dict(kwargs)
            kwargs["factory"] = TrackingConn
            return real_connect(*args, **kwargs)

        import tempfile

        with tempfile.TemporaryDirectory(prefix="audit_init_db_") as tmp:
            with mock.patch.object(
                init_mod.sqlite3, "connect", side_effect=fake_connect
            ):
                with mock.patch.object(
                    DatabaseManager,
                    "_ensure_news_column",
                    side_effect=RuntimeError("boom"),
                ):
                    with self.assertRaises(RuntimeError):
                        DatabaseManager(str(Path(tmp) / "t.db"))
        self.assertTrue(closed, "init_db 연결이 실패 시에도 닫혀야 한다")
        self.assertIn(30.0, seen_timeouts)


class TestQualityGates(unittest.TestCase):
    @staticmethod
    def _repo_root():
        return Path(__file__).resolve().parent.parent

    def test_ci_runs_ruff(self):
        workflow = (self._repo_root() / ".github" / "workflows" / "quality.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("ruff", workflow)

    def test_core_without_ui_pins_match_build_pins(self):
        root = self._repo_root()
        workflow = (root / ".github" / "workflows" / "quality.yml").read_text(
            encoding="utf-8"
        )
        build_pins = (root / "requirements-build.txt").read_text(encoding="utf-8")
        app_pins = (root / "requirements.txt").read_text(encoding="utf-8")

        def pin(text, name):
            match = re.search(rf"{re.escape(name)}==([0-9.]+)", text)
            self.assertIsNotNone(match, f"{name} 핀을 찾지 못했다")
            assert match is not None
            return match.group(1)

        self.assertEqual(pin(workflow, "pytest"), pin(build_pins, "pytest"))
        self.assertEqual(
            pin(workflow, "charset-normalizer"), pin(app_pins, "charset-normalizer")
        )


if __name__ == "__main__":
    unittest.main()
