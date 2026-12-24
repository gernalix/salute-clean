"""Local Salute storage. Do not copy the clinical archive into a Git tree."""
from __future__ import annotations

import os
import sqlite3
import stat
import tempfile
from contextlib import closing
from pathlib import Path


def data_root() -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME") or ".")
    if not base.is_absolute():
        base = Path.home() / ".local" / "share"
    return base / "salute"


def outside_git(path: Path) -> Path:
    """Check both the supplied and effective path, including linked worktrees."""
    raw = path.expanduser().absolute()
    resolved = raw.resolve()
    for candidate in {raw, resolved}:
        for folder in (candidate, *candidate.parents):
            if folder.name == ".git" or os.path.lexists(folder / ".git"):
                raise ValueError("Select private storage outside Git")
    return resolved


def private_dir(path: Path) -> Path:
    if path.is_symlink():
        raise ValueError("Refusing a linked output directory")
    folder = outside_git(path)
    if folder == Path.home() or folder == Path(folder.anchor):
        raise ValueError("Select a dedicated directory")
    missing = []
    current = folder
    while not current.exists():
        missing.append(current)
        current = current.parent
    for new in reversed(missing):
        new.mkdir(mode=0o700)
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise PermissionError("Expected an owned directory")
    if stat.S_IMODE(info.st_mode) != 0o700:
        # Never chmod an arbitrary existing parent such as /tmp or Documents.
        raise PermissionError("Use a dedicated directory with mode 0700")
    return folder


def verify(db: sqlite3.Connection) -> None:
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("Integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Foreign key check failed")
    contract = db.execute("SELECT value FROM metadata WHERE key='consumer_contract_version'").fetchone()
    if contract != ("2",):
        raise ValueError("Unexpected consumer contract")
    for view in ("v_all_health_data", "v_health_timeline", "v_medical_journal",
                 "v_health_summary", "v_health_cancelled_tests"):
        db.execute(f"SELECT * FROM {view} LIMIT 0")


def backup(source: Path, folder: Path) -> Path:
    """Keep earlier snapshots intact. SQLite backup includes committed WAL data."""
    if source.is_symlink():
        raise ValueError("Refusing a linked database")
    db = outside_git(source)
    if not db.is_file():
        raise FileNotFoundError("Missing curated database")
    folder = private_dir(folder)
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as src:
        src.execute("PRAGMA trusted_schema = OFF")
        src.execute("BEGIN")
        verify(src)
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            path = Path(temp) / "snapshot.db"
            path.touch(mode=0o600, exist_ok=False)
            with closing(sqlite3.connect(path)) as dest:
                src.backup(dest)
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as copy:
                verify(copy)
                for table in ("measurements", "test_events", "medical_journal_entries",
                              "medical_journal_snapshots"):
                    query = f"SELECT count(*) FROM {table}"
                    if src.execute(query).fetchone() != copy.execute(query).fetchone():
                        raise ValueError("Snapshot readback failed")
            with path.open("rb") as file:
                os.fsync(file.fileno())
            output = folder / f"salute-{Path(temp).name}.db"
            os.link(path, output)
            return output
