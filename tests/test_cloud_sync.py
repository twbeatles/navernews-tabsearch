import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from core.cloud_sync import (
    CloudSyncError,
    cloud_sync_path_conflicts_with_runtime,
    create_cloud_snapshot,
    import_cloud_snapshot,
    list_quarantined_snapshots,
    preview_cloud_snapshots_for_import,
    quarantine_invalid_snapshot,
    read_snapshot_manifest,
    restore_quarantined_snapshot,
    revalidate_quarantined_snapshot,
    run_cloud_sync_cycle,
    select_cloud_snapshots_for_import,
)
from core.constants import get_runtime_paths
from core.database import DatabaseManager, DatabaseWriteError


def _item(idx: int, title: str = ""):
    return {
        "title": title or f"Title {idx}",
        "description": f"Description {idx}",
        "link": f"https://example.com/{idx}",
        "pubDate": "Mon, 01 Jan 2024 00:00:00 +0000",
        "publisher": "example.com",
    }


class TestCloudSync(unittest.TestCase):
    def _db(self, path: Path) -> DatabaseManager:
        return DatabaseManager(str(path), max_connections=2)

    def _snapshot_links(self, snapshot_path: str, root: Path) -> set[str]:
        extract_dir = root / "snapshot_extract"
        extract_dir.mkdir(exist_ok=True)
        with zipfile.ZipFile(snapshot_path, "r") as zf:
            zf.extract("news_database.db", extract_dir)
        conn = sqlite3.connect(extract_dir / "news_database.db")
        try:
            return {str(row[0]) for row in conn.execute("SELECT link FROM news")}
        finally:
            conn.close()

    def test_snapshot_excludes_api_secrets_and_sqlite_sidecars(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sync_dir = root / "sync"
            sync_dir.mkdir()
            db_path = root / "news.db"
            db = self._db(db_path)
            try:
                db.upsert_news([_item(1)], "AI", query_key="ai|")

                snapshot = create_cloud_snapshot(
                    sync_dir=str(sync_dir),
                    config={
                        "app_settings": {
                            "client_id": "client-id",
                            "client_secret": "client-secret",
                            "client_secret_enc": "enc",
                            "client_secret_storage": "dpapi",
                            "cloud_sync_dir": str(sync_dir),
                            "theme_index": 1,
                        },
                        "tabs": ["AI"],
                    },
                    db_file=str(db_path),
                    machine_id="machine-a",
                    app_version="test",
                )

                with zipfile.ZipFile(snapshot.path, "r") as zf:
                    names = set(zf.namelist())
                    self.assertIn("manifest.json", names)
                    self.assertIn("settings.json", names)
                    self.assertIn("news_database.db", names)
                    self.assertNotIn("news_database.db-wal", names)
                    self.assertNotIn("news_database.db-shm", names)
                    settings = json.loads(zf.read("settings.json").decode("utf-8"))

                app_settings = settings["app_settings"]
                self.assertNotIn("client_id", app_settings)
                self.assertNotIn("client_secret", app_settings)
                self.assertNotIn("client_secret_enc", app_settings)
                self.assertNotIn("client_secret_storage", app_settings)
                self.assertNotIn("cloud_sync_dir", app_settings)
                self.assertEqual(app_settings["theme_index"], 1)
            finally:
                db.close()

    def test_corrupt_snapshot_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            bad_zip = Path(td) / "news_scraper_sync_bad.zip"
            bad_zip.write_text("not a zip", encoding="utf-8")
            with self.assertRaises(CloudSyncError):
                read_snapshot_manifest(str(bad_zip))

    def test_invalid_snapshot_selection_quarantines_repeated_import_failures(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sync_dir = root / "sync"
            sync_dir.mkdir()
            bad_zip = sync_dir / "news_scraper_sync_bad.zip"
            bad_zip.write_text("not a zip", encoding="utf-8")
            db = self._db(root / "target.db")
            try:
                selection = select_cloud_snapshots_for_import(
                    db_manager=db,
                    sync_dir=str(sync_dir),
                )
                self.assertEqual(selection["paths"], [])
                self.assertEqual(len(selection["errors"]), 1)
                self.assertFalse(bad_zip.exists())
                invalid_files = list(
                    (sync_dir / ".invalid").glob("news_scraper_sync_bad.zip.*.invalid")
                )
                self.assertEqual(len(invalid_files), 1)

                second = select_cloud_snapshots_for_import(
                    db_manager=db,
                    sync_dir=str(sync_dir),
                )
                self.assertEqual(second["paths"], [])
                self.assertEqual(second["errors"], [])
            finally:
                db.close()

    def test_oversized_manifest_snapshot_is_rejected_and_can_be_quarantined(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad_zip = root / "news_scraper_sync_huge_manifest.zip"
            with zipfile.ZipFile(bad_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(
                    "manifest.json", "{" + '"x":"' + ("a" * (1024 * 1024 + 1)) + '"}'
                )
            with self.assertRaises(CloudSyncError):
                read_snapshot_manifest(str(bad_zip))
            quarantined = quarantine_invalid_snapshot(str(bad_zip), "oversized")
            self.assertTrue(quarantined)
            self.assertFalse(bad_zip.exists())

    def test_same_machine_and_seen_snapshots_are_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sync_dir = root / "sync"
            sync_dir.mkdir()
            source_db = self._db(root / "source.db")
            target_db = self._db(root / "target.db")
            try:
                source_db.upsert_news([_item(1)], "AI", query_key="ai|")
                snapshot = create_cloud_snapshot(
                    sync_dir=str(sync_dir),
                    config={"app_settings": {}, "tabs": ["AI"]},
                    db_file=source_db.db_file,
                    machine_id="machine-a",
                    app_version="test",
                )

                same_machine = import_cloud_snapshot(
                    db_manager=target_db,
                    zip_path=snapshot.path,
                    local_machine_id="machine-a",
                )
                self.assertTrue(same_machine["skipped"])
                self.assertEqual(same_machine["reason"], "same_machine")

                already_seen = import_cloud_snapshot(
                    db_manager=target_db,
                    zip_path=snapshot.path,
                    local_machine_id="machine-b",
                )
                self.assertTrue(already_seen["skipped"])
                self.assertEqual(already_seen["reason"], "already_seen")
            finally:
                source_db.close()
                target_db.close()

    def test_merge_unions_articles_scopes_tags_and_uses_latest_field_timestamps(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = self._db(root / "source.db")
            target = self._db(root / "target.db")
            try:
                source.upsert_news(
                    [_item(1), _item(2, "Shared")], "AI", query_key="ai|"
                )
                target.upsert_news(
                    [_item(2, "Shared"), _item(3)], "ECON", query_key="econ|"
                )

                source.update_status("https://example.com/2", "is_read", 1)
                source.update_status("https://example.com/2", "is_bookmarked", 0)
                source.save_note("https://example.com/2", "source note")
                source.set_tags("https://example.com/2", ["source"])

                target.update_status("https://example.com/2", "is_read", 0)
                target.update_status("https://example.com/2", "is_bookmarked", 1)
                target.save_note("https://example.com/2", "target note")
                target.set_tags("https://example.com/2", ["target"])

                with source.connection() as conn:
                    conn.execute(
                        """
                        UPDATE news
                        SET read_updated_at=300, bookmark_updated_at=200, notes_updated_at=100
                        WHERE link='https://example.com/2'
                        """
                    )
                    conn.execute(
                        "UPDATE news_tag_state SET tags_updated_at=400 WHERE link='https://example.com/2'"
                    )
                    conn.commit()
                with target.connection() as conn:
                    conn.execute(
                        """
                        UPDATE news
                        SET read_updated_at=100, bookmark_updated_at=500, notes_updated_at=200
                        WHERE link='https://example.com/2'
                        """
                    )
                    conn.execute(
                        "UPDATE news_tag_state SET tags_updated_at=100 WHERE link='https://example.com/2'"
                    )
                    conn.commit()

                result = target.merge_cloud_snapshot_db(
                    source.db_file,
                    snapshot_id="snapshot-1",
                    source_machine_id="machine-a",
                    local_machine_id="machine-b",
                )

                self.assertTrue(result["merged"])
                self.assertEqual(result["news_added"], 1)
                ai_rows = target.fetch_news("AI", query_key="ai|")
                self.assertEqual(
                    {row["link"] for row in ai_rows},
                    {"https://example.com/1", "https://example.com/2"},
                )
                econ_rows = target.fetch_news("ECON", query_key="econ|")
                self.assertEqual(
                    {row["link"] for row in econ_rows},
                    {"https://example.com/2", "https://example.com/3"},
                )

                shared = next(
                    row
                    for row in target.fetch_news("AI", query_key="ai|")
                    if row["link"].endswith("/2")
                )
                self.assertEqual(int(shared["is_read"]), 1)
                self.assertEqual(int(shared["is_bookmarked"]), 1)
                self.assertEqual(shared["notes"], "target note")
                self.assertEqual(target.get_tags("https://example.com/2"), ["source"])
            finally:
                source.close()
                target.close()

    def test_merge_propagates_originallink(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = self._db(root / "source.db")
            target = self._db(root / "target.db")
            try:
                link = "https://n.news.naver.com/article/9"
                target.upsert_news(
                    [{**_item(9, "Shared"), "link": link}], "AI", query_key="ai|"
                )
                source.upsert_news(
                    [
                        {
                            **_item(9, "Shared"),
                            "link": link,
                            "originallink": "https://example.com/original/9",
                        }
                    ],
                    "AI",
                    query_key="ai|",
                )

                result = target.merge_cloud_snapshot_db(
                    source.db_file,
                    snapshot_id="origin-1",
                    source_machine_id="machine-a",
                    local_machine_id="machine-b",
                )

                self.assertTrue(result["merged"])
                rows = target.fetch_news("AI", query_key="ai|")
                shared = next(row for row in rows if row["link"] == link)
                self.assertEqual(
                    shared["originallink"], "https://example.com/original/9"
                )
            finally:
                source.close()
                target.close()

    def test_cloud_delete_tombstone_and_restore_are_latest_wins(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = self._db(root / "source.db")
            older_active = self._db(root / "older_active.db")
            target = self._db(root / "target.db")
            try:
                item = _item(7, "Delete me")
                source.upsert_news([item], "AI", query_key="ai|")
                older_active.upsert_news([item], "AI", query_key="ai|")
                target.upsert_news([item], "AI", query_key="ai|")

                self.assertTrue(source.delete_link("https://example.com/7"))
                with source.connection() as conn:
                    conn.execute(
                        """
                        UPDATE news
                        SET is_deleted=1, delete_updated_at=300, delete_machine_id='machine-a', delete_reason='manual'
                        WHERE link='https://example.com/7'
                        """
                    )
                    conn.commit()
                result = target.merge_cloud_snapshot_db(
                    source.db_file,
                    snapshot_id="delete-1",
                    source_machine_id="machine-a",
                    local_machine_id="machine-b",
                )
                self.assertTrue(result["merged"])
                self.assertEqual(result["deleted"], 1)
                self.assertEqual(target.fetch_news("AI", query_key="ai|"), [])
                deleted = target.search_archive(include_deleted=True)
                self.assertEqual(int(deleted[0]["is_deleted"]), 1)

                stale = target.merge_cloud_snapshot_db(
                    older_active.db_file,
                    snapshot_id="stale-active",
                    source_machine_id="machine-c",
                    local_machine_id="machine-b",
                )
                self.assertTrue(stale["merged"])
                self.assertEqual(target.fetch_news("AI", query_key="ai|"), [])

                self.assertTrue(source.restore_deleted_link("https://example.com/7"))
                with source.connection() as conn:
                    conn.execute(
                        """
                        UPDATE news
                        SET is_deleted=0, delete_updated_at=400, delete_machine_id='machine-a', delete_reason='restore'
                        WHERE link='https://example.com/7'
                        """
                    )
                    conn.commit()
                restored = target.merge_cloud_snapshot_db(
                    source.db_file,
                    snapshot_id="restore-1",
                    source_machine_id="machine-a",
                    local_machine_id="machine-b",
                )
                self.assertEqual(restored["restored"], 1)
                self.assertEqual(
                    [row["link"] for row in target.fetch_news("AI", query_key="ai|")],
                    ["https://example.com/7"],
                )
            finally:
                source.close()
                older_active.close()
                target.close()

    def test_manual_import_preview_reports_merge_counts_before_apply(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sync_dir = root / "sync"
            sync_dir.mkdir()
            source = self._db(root / "source.db")
            target = self._db(root / "target.db")
            try:
                source.upsert_news([_item(8)], "AI", query_key="ai|")
                source.update_status("https://example.com/8", "is_read", 1)
                snapshot = create_cloud_snapshot(
                    sync_dir=str(sync_dir),
                    config={"app_settings": {}, "tabs": ["AI"]},
                    db_file=source.db_file,
                    machine_id="machine-a",
                    app_version="test",
                )
                preview = preview_cloud_snapshots_for_import(
                    db_manager=target,
                    sync_dir=str(sync_dir),
                    local_machine_id="machine-b",
                )
                self.assertEqual(preview["paths"], [snapshot.path])
                self.assertEqual(preview["totals"]["merge_candidates"], 1)
                self.assertEqual(preview["totals"]["news_added"], 1)
                self.assertEqual(preview["totals"]["memberships_added"], 1)
                self.assertEqual(target.count_news("AI", query_key="ai|"), 0)
            finally:
                source.close()
                target.close()

    def test_transient_preview_failure_preserves_valid_snapshot_for_retry(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sync_dir = root / "sync"
            sync_dir.mkdir()
            source = self._db(root / "source.db")
            target = self._db(root / "target.db")
            try:
                source.upsert_news([_item(9)], "AI", query_key="ai|")
                snapshot = create_cloud_snapshot(
                    sync_dir=str(sync_dir),
                    config={"app_settings": {}},
                    db_file=source.db_file,
                    machine_id="machine-a",
                    app_version="test",
                )
                with mock.patch(
                    "core.cloud_sync_support.import_flow.preview_cloud_snapshot_import",
                    side_effect=DatabaseWriteError(
                        "preview_cloud_snapshot", "database is locked"
                    ),
                ):
                    result = preview_cloud_snapshots_for_import(
                        db_manager=target,
                        sync_dir=str(sync_dir),
                        local_machine_id="machine-b",
                    )
                self.assertTrue(Path(snapshot.path).exists())
                self.assertEqual(result["retryable_count"], 1)
                self.assertEqual(result["quarantined_count"], 0)
            finally:
                source.close()
                target.close()

    def test_quarantined_snapshot_can_be_listed_revalidated_and_restored(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sync_dir = root / "sync"
            sync_dir.mkdir()
            db = self._db(root / "source.db")
            try:
                snapshot = create_cloud_snapshot(
                    sync_dir=str(sync_dir),
                    config={"app_settings": {}},
                    db_file=db.db_file,
                    machine_id="machine-a",
                    app_version="test",
                )
                quarantined = quarantine_invalid_snapshot(snapshot.path, "manual test")
                entries = list_quarantined_snapshots(str(sync_dir))
                self.assertEqual(len(entries), 1)
                self.assertEqual(entries[0]["reason"], "manual test")
                validation = revalidate_quarantined_snapshot(
                    str(sync_dir), Path(quarantined).name
                )
                self.assertTrue(validation["valid"])
                restored = restore_quarantined_snapshot(
                    str(sync_dir), Path(quarantined).name
                )
                self.assertEqual(Path(restored).name, Path(snapshot.path).name)
                self.assertTrue(Path(restored).exists())
                self.assertEqual(list_quarantined_snapshots(str(sync_dir)), [])
            finally:
                db.close()

    def test_merge_failure_rolls_back_local_db(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = self._db(root / "target.db")
            bad_source = root / "bad.db"
            try:
                target.upsert_news([_item(1)], "AI", query_key="ai|")
                sqlite3.connect(str(bad_source)).close()

                with self.assertRaises(DatabaseWriteError):
                    target.merge_cloud_snapshot_db(str(bad_source), snapshot_id="bad")

                self.assertEqual(target.get_counts("AI", query_key="ai|"), 1)
            finally:
                target.close()

    def test_cloud_sync_folder_cannot_overlap_runtime_data(self):
        runtime_paths = get_runtime_paths(
            data_dir=r"C:\Users\tester\AppData\Local\NaverNewsScraperPro"
        )
        self.assertTrue(
            cloud_sync_path_conflicts_with_runtime(
                r"C:\Users\tester\AppData\Local",
                runtime_paths,
            )
        )
        self.assertFalse(
            cloud_sync_path_conflicts_with_runtime(
                r"D:\OneDrive\NewsSnapshots",
                runtime_paths,
            )
        )

    def test_cloud_sync_conflict_detects_reparse_point_overlap(self):
        # ISSUE-003: a junction/symlink must not hide an overlap that the
        # abspath comparison misses.
        import os
        import subprocess
        import sys

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data_dir = root / "data"
            store = data_dir / "store"
            store.mkdir(parents=True)
            outside = root / "outside"
            outside.mkdir()
            link = outside / "cloud"

            if sys.platform == "win32":
                created = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link), str(store)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                if created.returncode != 0:
                    self.skipTest("could not create a junction for the test")
            else:
                try:
                    os.symlink(str(store), str(link))
                except OSError as exc:
                    self.skipTest(f"could not create a symlink for the test: {exc}")

            runtime_paths = get_runtime_paths(data_dir=str(data_dir))
            self.assertTrue(
                cloud_sync_path_conflicts_with_runtime(str(link), runtime_paths),
                "a reparse point resolving inside the runtime data dir must conflict",
            )

    def test_create_cloud_snapshot_rejects_empty_sync_dir(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "news.db"
            db = self._db(db_path)
            try:
                with self.assertRaises(CloudSyncError):
                    create_cloud_snapshot(
                        sync_dir="",
                        config={"app_settings": {}},
                        db_file=db.db_file,
                        machine_id="machine-a",
                        app_version="test",
                    )
            finally:
                db.close()

    def test_run_cloud_sync_cycle_rejects_empty_sync_dir_before_export(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = self._db(root / "target.db")
            try:
                with self.assertRaises(CloudSyncError):
                    run_cloud_sync_cycle(
                        db_manager=db,
                        sync_dir="   ",
                        config={"app_settings": {}},
                        db_file=db.db_file,
                        machine_id="machine-a",
                        app_version="test",
                    )
            finally:
                db.close()

    def test_full_sync_exports_snapshot_after_imported_changes_are_merged(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sync_dir = root / "sync"
            sync_dir.mkdir()
            source = self._db(root / "source.db")
            target = self._db(root / "target.db")
            try:
                source.upsert_news([_item(1)], "AI", query_key="ai|")
                target.upsert_news([_item(2)], "ECON", query_key="econ|")
                run_cloud_sync_cycle(
                    db_manager=source,
                    sync_dir=str(sync_dir),
                    config={"app_settings": {}, "tabs": ["AI"]},
                    db_file=source.db_file,
                    machine_id="machine-a",
                    app_version="test",
                )

                result = run_cloud_sync_cycle(
                    db_manager=target,
                    sync_dir=str(sync_dir),
                    config={"app_settings": {}, "tabs": ["ECON"]},
                    db_file=target.db_file,
                    machine_id="machine-b",
                    app_version="test",
                )

                self.assertEqual(result["merged_count"], 1)
                self.assertEqual(target.count_news("AI", query_key="ai|"), 1)
                self.assertEqual(
                    self._snapshot_links(result["exported"].path, root),
                    {"https://example.com/1", "https://example.com/2"},
                )
            finally:
                source.close()
                target.close()


if __name__ == "__main__":
    unittest.main()
