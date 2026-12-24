#!/usr/bin/env python3
"""Build a new demonstration archive or back up an existing private one."""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from health_storage import backup, data_root, outside_git, private_dir, verify

ROOT = Path(__file__).resolve().parents[1]


def build(output: Path, *, demo: bool) -> None:
    if output.is_symlink() or output.name.lower() == "salute.db":
        raise ValueError("Use a new demonstration file name")
    dest = outside_git(output)
    if os.path.lexists(dest) or any(os.path.lexists(str(dest) + ext) for ext in ("-wal", "-shm", "-journal")):
        raise FileExistsError("Destination or sidecar exists")
    parent = private_dir(dest.parent)
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        staged = Path(tmp) / "new.db"
        staged.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(staged)) as db:
            db.execute("PRAGMA foreign_keys = ON")
            db.executescript((ROOT / "migrations/011_schema.sql").read_text(encoding="utf-8"))
            if demo:
                db.executescript((ROOT / "tests/demo.sql").read_text(encoding="utf-8"))
            db.commit()
        with closing(sqlite3.connect(staged.as_uri() + "?mode=ro", uri=True)) as db:
            verify(db)
            count = db.execute("SELECT COUNT(*) FROM v_all_health_data").fetchone()[0]
            if count != (1 if demo else 0):
                raise ValueError("Unexpected demonstration content")
        with staged.open("rb") as stream:
            os.fsync(stream.fileno())
        # No replacement, even if another writer creates the target after validation.
        if any(os.path.lexists(str(dest) + ext) for ext in ("-wal", "-shm", "-journal")):
            raise FileExistsError("Destination sidecar exists")
        os.link(staged, dest)
        fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--empty", action="store_true", help="Only schema and contract metadata")
    mode.add_argument("--backup", action="store_true", help="Back up the private archive locally")
    parser.add_argument("--output", type=Path, help="New demonstration file outside Git")
    args = parser.parse_args()
    if args.backup and args.output:
        parser.error("--output is only available for demo or empty builds")
    try:
        if args.backup:
            backup(data_root() / "salute.db", data_root() / "backups")
            print("Private SQLite backup verified")
        else:
            dest = args.output or data_root() / "exports" / ("empty.db" if args.empty else "demo.db")
            build(dest, demo=not args.empty)
            print("Synthetic SQLite build verified")
    except (OSError, sqlite3.Error, ValueError):
        print("Operation refused or validation failed. Preserve the existing files.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
