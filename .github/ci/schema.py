"""Read the documented builds back without exposing rows in CI."""
from contextlib import closing
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile

root = Path(sys.argv[1]).resolve()
if Path.cwd() == root or Path.cwd() in root.parents:
    raise ValueError("Tests require a temporary directory outside Git")
for name, count in (("empty.db", 0), ("demo.db", 1)):
    file = root / name
    if stat.S_IMODE(file.stat().st_mode) != 0o600:
        raise ValueError("Unsafe mode")
    with closing(sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)) as db:
        with tempfile.TemporaryDirectory(dir=root) as work:
            snapshot = Path(work) / "snapshot.sqlite"
            with closing(sqlite3.connect(snapshot)) as copy:
                db.backup(copy)
            with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as restored:
                if list(db.iterdump()) != list(restored.iterdump()):
                    raise ValueError("Backup mismatch")
                if restored.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("Integrity check failed")
                if restored.execute("PRAGMA foreign_key_check").fetchall():
                    raise ValueError("Invalid references")
                if dict(restored.execute("SELECT key,value FROM metadata")) != {
                    "schema_version": "11", "canonical_format": "normalized SQLite",
                    "consumer_contract_version": "2",
                }:
                    raise ValueError("Unexpected contract")
                if restored.execute("SELECT count(*) FROM v_all_health_data").fetchone() != (count,):
                    raise ValueError("Unexpected synthetic measurements")
                for (view,) in restored.execute("SELECT name FROM sqlite_schema WHERE type='view'"):
                    if not view.replace("_", "").isalnum():
                        raise ValueError("Unexpected view name")
                    restored.execute(f'SELECT * FROM "{view}" LIMIT 0')
print("Demo, empty archive, contracts, views and restored backups verified")
