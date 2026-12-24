from __future__ import annotations

import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

from health_pipeline_core import _merge_curated, convert
import health_pipeline
from health_pipeline_workflowy import importer_command
from health_storage import backup, data_root, outside_git, private_dir, verify
from rebuild_salute_db import build


class StorageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = self.root / "example.db"

    def test_public_cli_does_not_read_an_implicit_archive_or_upload(self):
        args = ["convert", "--source", str(self.root / "example.sqlite"), "--out", str(self.root / "derived")]
        with patch.object(health_pipeline, "convert") as convert_mock, \
                patch.object(health_pipeline, "generate_vault"), \
                patch.object(health_pipeline, "import_workflowy") as upload_mock, patch("builtins.print"):
            self.assertEqual(health_pipeline.main(args), 0)
            self.assertIsNone(convert_mock.call_args.args[2])
            upload_mock.assert_not_called()
            with self.assertRaises(FileNotFoundError):
                health_pipeline.main(args + ["--curated-db", str(self.db)])
            self.assertEqual(convert_mock.call_count, 1)
            build(self.db, demo=False)
            self.assertEqual(health_pipeline.main(args + ["--curated-db", str(self.db)]), 0)
            self.assertEqual(convert_mock.call_args.args[2], self.db)

    def test_optional_import_is_a_dry_run_by_default(self):
        args = health_pipeline.build_parser().parse_args(["workflowy"])
        self.assertFalse(args.apply)
        with patch("shutil.which", return_value=None):
            with self.assertRaises(FileNotFoundError):
                importer_command(self.root, "inbox", "Demo", args.apply)
        with patch("shutil.which", return_value="workflowy-import-md"):
            cmd, _ = importer_command(self.root, "inbox", "Demo", args.apply)
            self.assertEqual(cmd[-1], "--dry-run")
            self.assertNotIn("--replace", cmd)

    def test_schema_and_synthetic_fixtures(self):
        for demo in (True, False):
            file = self.root / str(demo) / "new.db"
            build(file, demo=demo)
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(file.parent.stat().st_mode), 0o700)
            with closing(sqlite3.connect(file)) as db:
                verify(db)
                objects = dict(db.execute("SELECT type,count(*) FROM sqlite_schema GROUP BY type"))
                self.assertEqual((objects["table"], objects["view"]), (15, 10))
                self.assertEqual(db.execute("SELECT count(*) FROM measurements").fetchone(), (int(demo),))
                self.assertEqual(db.execute("SELECT count(*) FROM v_medical_journal").fetchone(), (int(demo),))
            before = file.read_bytes()
            events, typed = {}, {"notes": []}
            _merge_curated(events, typed, file)
            self.assertEqual(len(events), 2 * int(demo))
            self.assertEqual(file.read_bytes(), before)

    def test_existing_database_sidecars_and_live_name_are_never_replaced(self):
        self.db.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            build(self.db, demo=True)
        self.assertEqual(self.db.read_bytes(), b"keep")
        (self.root / "other.db-wal").touch()
        with self.assertRaises(FileExistsError):
            build(self.root / "other.db", demo=False)
        with self.assertRaises(ValueError):
            build(self.root / "salute.db", demo=True)

    def test_broken_auxiliary_links_are_occupied(self):
        for extension in ("-journal", "-wal", "-shm"):
            target = self.root / ("example" + extension + ".db")
            sidecar = Path(str(target) + extension)
            sidecar.symlink_to(self.root / "missing")
            with self.assertRaises(FileExistsError):
                build(target, demo=True)
            self.assertTrue(sidecar.is_symlink())
            self.assertFalse(target.exists())

    def test_wal_consistent_backup_and_prior_snapshot_survive(self):
        build(self.db, demo=True)
        folder = self.root / "backups"
        first = backup(self.db, folder)
        before = first.read_bytes()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("INSERT INTO metadata VALUES('synthetic','in-wal')")
            db.commit()
            self.assertTrue(Path(str(self.db) + "-wal").exists())
            second = backup(self.db, folder)
            db.execute("INSERT INTO measurements(id,test_event_id,analysis_id,numeric_value) VALUES(2,999,1,1)")
            db.commit()
            with self.assertRaises(ValueError):
                backup(self.db, folder)
        self.assertEqual(first.read_bytes(), before)
        self.assertEqual(set(folder.iterdir()), {first, second})
        self.assertEqual(stat.S_IMODE(second.stat().st_mode), 0o600)
        with closing(sqlite3.connect(second)) as copy:
            verify(copy)
            self.assertEqual(copy.execute("SELECT value FROM metadata WHERE key='synthetic'").fetchone(),
                             ("in-wal",))

    def test_reject_git_worktrees_links_and_shared_parents(self):
        repo = self.root / "repo"
        repo.mkdir()
        (repo / ".git").touch()
        linked = self.root / "alias"
        linked.symlink_to(repo, target_is_directory=True)
        for directory in (repo, linked):
            with self.assertRaises(ValueError):
                build(directory / "subdir" / "new.db", demo=True)
            with self.assertRaises(ValueError):
                outside_git(directory / "input.db")
        self.assertFalse((repo / "subdir").exists())
        shared = self.root / "shared"
        shared.mkdir()
        shared.chmod(0o755)
        with self.assertRaises(PermissionError):
            private_dir(shared)
        self.assertEqual(stat.S_IMODE(shared.stat().st_mode), 0o755)
        (self.root / "annotations.jsonl").symlink_to(repo / "ignored")
        with self.assertRaises(ValueError):
            convert(self.root / "missing", self.root, None)
        self.assertFalse((repo / "ignored").exists())

    def test_cli_separates_demo_from_curated_archive_and_redacts_errors(self):
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root / "data")}):
            self.assertEqual(data_root(), self.root / "data" / "salute")
            command = [sys.executable, "-B", str(TOOLS / "rebuild_salute_db.py")]
            subprocess.run(command, cwd=self.root, capture_output=True, check=True)
            self.assertFalse((data_root() / "salute.db").exists())
            self.assertTrue((data_root() / "exports" / "demo.db").exists())
            self.assertFalse((self.root / "salute.db").exists())
            secret = self.root / "synthetic-personal-name.db"
            secret.write_bytes(b"preserve")
            failure = subprocess.run(command + ["--output", str(secret)], capture_output=True)
            self.assertNotEqual(failure.returncode, 0)
            self.assertNotIn(b"synthetic-personal-name", failure.stderr + failure.stdout)
            self.assertEqual(secret.read_bytes(), b"preserve")
