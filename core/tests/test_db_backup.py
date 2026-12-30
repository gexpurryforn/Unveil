"""Tests for scripts/db_backup.py (M9 §6/§7: backup & restore).

Pure file operations — no database access needed (SimpleTestCase).
The script uses sqlite3's online backup API (a consistent snapshot even
while the app runs); PostgreSQL installs use pg_dump/pg_restore
(documented in docs/production-readiness.md).
"""

import importlib.util
import sqlite3
import tempfile
import unittest
from pathlib import Path

from django.test import SimpleTestCase

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "db_backup.py"


def load_script():
    spec = importlib.util.spec_from_file_location("db_backup", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DbBackupTests(SimpleTestCase):
    def _make_db(self, path):
        con = sqlite3.connect(str(path))
        con.execute("CREATE TABLE t (x INTEGER)")
        con.execute("INSERT INTO t VALUES (42)")
        con.commit()
        con.close()

    def test_backup_and_restore_roundtrip(self):
        db_mod = load_script()
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "test.sqlite3"
            self._make_db(db)
            out = Path(tmp) / "backup.sqlite3"
            db_mod.backup(db, out)
            # The backup is a consistent snapshot containing the row.
            con = sqlite3.connect(str(out))
            self.assertEqual(con.execute("SELECT x FROM t").fetchone()[0], 42)
            con.close()
            # Restore into a fresh target round-trips the data.
            target = Path(tmp) / "restored.sqlite3"
            db_mod.restore(out, target)
            con = sqlite3.connect(str(target))
            self.assertEqual(con.execute("SELECT x FROM t").fetchone()[0], 42)
            con.close()

    def test_backup_refuses_to_overwrite(self):
        db_mod = load_script()
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "test.sqlite3"
            self._make_db(db)
            out = Path(tmp) / "backup.sqlite3"
            db_mod.backup(db, out)
            with self.assertRaises(SystemExit):
                db_mod.backup(db, out)

    def test_restore_refuses_overwrite_without_force(self):
        db_mod = load_script()
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "backup.sqlite3"
            self._make_db(src)
            target = Path(tmp) / "live.sqlite3"
            self._make_db(target)
            with self.assertRaises(SystemExit):
                db_mod.restore(src, target)
            # --force keeps a .pre-restore safety copy and proceeds.
            db_mod.restore(src, target, force=True)
            self.assertTrue(Path(str(target) + ".pre-restore").exists())

    def test_restore_missing_source_fails(self):
        db_mod = load_script()
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit):
                db_mod.restore(Path(tmp) / "nope.sqlite3", Path(tmp) / "x.sqlite3")