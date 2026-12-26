import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from core.database import DatabaseManager


class TestShutdownMarkerOrder(unittest.TestCase):
    def _make_db(self):
        tmp = tempfile.NamedTemporaryFile(
            prefix="news_shutdown_marker_", suffix=".db", delete=False
        )
        tmp.close()
        self.addCleanup(lambda: os.path.exists(tmp.name) and os.remove(tmp.name))
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = tmp.name + suffix
            self.addCleanup(
                lambda path=sidecar: os.path.exists(path) and os.remove(path)
            )
        db = DatabaseManager(tmp.name)
        self.addCleanup(self._force_close, db)
        return db, tmp.name

    @staticmethod
    def _force_close(db):
        try:
            while not db.connection_pool.empty():
                try:
                    db.connection_pool.get_nowait().close()
                except Exception:
                    break
        except Exception:
            pass

    def _read_marker(self, db_file):
        conn = sqlite3.connect(db_file)
        try:
            row = conn.execute(
                "SELECT value FROM app_meta WHERE key = 'db.shutdown_state'"
            ).fetchone()
            return str(row[0]) if row else ""
        finally:
            conn.close()

    def test_close_marks_clean_only_after_pool_drained(self):
        db, db_file = self._make_db()
        events = []
        real_get_nowait = db.connection_pool.get_nowait

        def tracking_get_nowait():
            events.append("drain")
            return real_get_nowait()

        with (
            mock.patch.object(
                db.connection_pool, "get_nowait", side_effect=tracking_get_nowait
            ),
            mock.patch.object(
                db,
                "_mark_shutdown_state",
                side_effect=lambda state: events.append(f"mark:{state}"),
            ),
        ):
            db.close()
        self.assertIn("drain", events)
        self.assertEqual(events[-1], "mark:clean")

    def test_close_marks_open_when_pool_drain_fails(self):
        db, db_file = self._make_db()
        with mock.patch.object(
            db.connection_pool, "empty", side_effect=RuntimeError("drain boom")
        ):
            db.close()
        self.assertEqual(self._read_marker(db_file), "open")


if __name__ == "__main__":
    unittest.main()
