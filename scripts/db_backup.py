"""SQLite online backup/restore for Unveil (M9 §6/§7).

Usage:
    python scripts/db_backup.py backup [--db path] [--out path]
    python scripts/db_backup.py restore --in path [--db path] [--force]

Uses sqlite3's online backup API — a consistent snapshot even while the
app is running (unlike a raw file copy of a live database). Refuses to
overwrite without an explicit --out/--force; restore keeps a
``.pre-restore`` safety copy and runs PRAGMA integrity_check on the
result.

PostgreSQL installs do NOT use this script: use ``pg_dump``/
``pg_restore`` (documented in docs/production-readiness.md). This
script covers the default SQLite deployment.
"""

import argparse
import shutil
import sqlite3
import sys
from pathlib import Path

DEFAULT_DB = Path("db.sqlite3")
DEFAULT_OUT = Path("db-backup.sqlite3")


def backup(db: Path, out: Path) -> None:
    """Consistent online backup of ``db`` into ``out``."""
    if not db.exists():
        sys.exit(f"backup: database not found: {db}")
    if out.exists():
        sys.exit(
            f"backup: refusing to overwrite {out} (remove it or choose --out)"
        )
    src = sqlite3.connect(str(db))
    dst = sqlite3.connect(str(out))
    try:
        with dst:
            src.backup(dst)
    finally:
        src.close()
        dst.close()
    print(f"backup: {db} -> {out} ({out.stat().st_size} bytes)")


def restore(src: Path, db: Path, force: bool = False) -> None:
    """Restore ``src`` over ``db`` (safety copy + integrity check)."""
    if not src.exists():
        sys.exit(f"restore: backup not found: {src}")
    if db.exists():
        if not force:
            sys.exit(f"restore: {db} exists (pass --force to overwrite)")
        shutil.copy2(db, str(db) + ".pre-restore")
        print(f"restore: saved previous {db} as {db}.pre-restore")
    shutil.copyfile(src, db)
    con = sqlite3.connect(str(db))
    try:
        result = con.execute("PRAGMA integrity_check").fetchone()
    finally:
        con.close()
    if result is None or result[0] != "ok":
        sys.exit(f"restore: integrity check failed: {result}")
    print(f"restore: {src} -> {db} (integrity ok)")


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(
        description="SQLite online backup/restore for Unveil."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p_backup = sub.add_parser("backup", help="consistent online backup")
    p_backup.add_argument("--db", type=Path, default=DEFAULT_DB)
    p_backup.add_argument("--out", type=Path, default=DEFAULT_OUT)
    p_restore = sub.add_parser("restore", help="restore a backup over the DB")
    p_restore.add_argument("--in", dest="src", type=Path, required=True)
    p_restore.add_argument("--db", type=Path, default=DEFAULT_DB)
    p_restore.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "backup":
        backup(args.db, args.out)
    else:
        restore(args.src, args.db, args.force)


if __name__ == "__main__":
    main()