"""제안 3 회귀: 저장 형식 필터·확장자 해석 규칙."""

import os
import unittest

from ui.main_window_io_support.exports import (
    default_export_dir,
    resolve_export_target,
)


class TestResolveExportTarget(unittest.TestCase):
    def test_known_filter_wins_and_fixes_extension(self):
        fmt, path, confirm = resolve_export_target(
            "report.csv", "JSON Files (*.json)"
        )
        self.assertEqual((fmt, path, confirm), ("json", "report.json", True))

    def test_missing_extension_uses_filter(self):
        fmt, path, confirm = resolve_export_target(
            "report", "Markdown Digest (*.md)"
        )
        self.assertEqual((fmt, path, confirm), ("markdown", "report.md", True))

    def test_matching_extension_needs_no_confirm(self):
        self.assertEqual(
            resolve_export_target("report.csv", "CSV Files (*.csv)"),
            ("csv", "report.csv", False),
        )

    def test_all_files_falls_back_to_extension(self):
        self.assertEqual(
            resolve_export_target("report.JSON", "All Files (*)"),
            ("json", "report.JSON", False),
        )

    def test_all_files_without_extension_defaults_to_csv(self):
        self.assertEqual(
            resolve_export_target("report", "All Files (*)"),
            ("csv", "report.csv", True),
        )

    def test_cancel_path_is_distinguishable(self):
        # 호출자는 needs_confirm=True일 때만 저장 전 확인을 띄운다.
        _fmt, _path, confirm = resolve_export_target("a.md", "CSV Files (*.csv)")
        self.assertTrue(confirm)

    def test_default_export_dir_is_absolute_existing(self):
        # ISSUE-005: 저장 대화상자의 초기 경로는 존재하는 절대 경로다.
        directory = default_export_dir()
        self.assertTrue(os.path.isabs(directory))
        self.assertTrue(os.path.isdir(directory))


if __name__ == "__main__":
    unittest.main()
