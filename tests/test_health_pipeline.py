from __future__ import annotations

import csv
import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

from health_pipeline_core import convert, discover_latest, write_csv  # noqa: E402
from health_pipeline_workflowy import generate_vault  # noqa: E402


class HealthPipelineTests(unittest.TestCase):
    def make_export(self, root: Path) -> Path:
        export = root / "export"
        (export / "normalized").mkdir(parents=True)
        con = sqlite3.connect(export / "normalized" / "health.sqlite")
        con.executescript(
            """
            CREATE TABLE records(
                record_id TEXT PRIMARY KEY, category TEXT, occurred_at TEXT,
                title TEXT, body TEXT, source_sha256 TEXT, source_path TEXT, source_url TEXT
            );
            CREATE TABLE lab_results(
                record_id TEXT PRIMARY KEY, test_name TEXT, value_text TEXT,
                value_num REAL, unit TEXT, reference_range TEXT, abnormal_flag TEXT
            );
            CREATE TABLE medications(
                record_id TEXT PRIMARY KEY, medication_name TEXT, dose TEXT, status TEXT
            );
            CREATE TABLE diagnoses(record_id TEXT PRIMARY KEY, code TEXT, status TEXT);
            CREATE TABLE clinical_notes(record_id TEXT PRIMARY KEY, note_type TEXT, author TEXT);
            CREATE TABLE messages(
                record_id TEXT PRIMARY KEY, sender TEXT, recipient TEXT, subject TEXT, direction TEXT
            );
            CREATE TABLE appointments(
                record_id TEXT PRIMARY KEY, start_at TEXT, status TEXT, location TEXT, provider TEXT
            );
            """
        )
        con.execute(
            "INSERT INTO records VALUES(?,?,?,?,?,?,?,?)",
            ("lab1", "lab_result", "2000-01-01", "Ferritin", "Ferritin: 42 µg/L",
             "sha-lab", "raw/json/lab.json", "https://example.invalid/x"),
        )
        con.execute(
            "INSERT INTO lab_results VALUES(?,?,?,?,?,?,?)",
            ("lab1", "Ferritin", "42", 42.0, "µg/L", "15-150", None),
        )
        # Empty machine classifications must never become typed facts.
        con.execute(
            "INSERT INTO records VALUES(?,?,?,?,?,?,?,?)",
            ("bad-med", "medication", "2000-01-01", "medication", "metadata only",
             "sha-med", "raw/json/med.json", "https://example.invalid/m"),
        )
        con.execute("INSERT INTO medications VALUES(?,?,?,?)", ("bad-med", None, None, None))
        con.commit()
        con.close()
        return export

    def test_convert_builds_outputs_and_filters_empty_medication(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            export = self.make_export(root)
            out = root / "out"
            result = convert(export, out, None)
            self.assertEqual(result["status"], "PASS")
            self.assertTrue((out / "health_ai.sqlite").exists())
            self.assertTrue((out / "jsonl" / "timeline.jsonl").exists())
            con = sqlite3.connect(out / "health_ai.sqlite")
            self.assertEqual(con.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(con.execute("SELECT COUNT(*) FROM labs").fetchone()[0], 1)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM medications").fetchone()[0], 0)
            con.close()

    def test_unified_source_is_discovered_and_converted_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            export = self.make_export(root)
            unified = export / "state.sqlite"
            shutil.copyfile(export / "normalized" / "health.sqlite", unified)
            with closing(sqlite3.connect(unified)) as con, con:
                con.executescript(
                    """
                    CREATE TABLE artifacts(sha256 TEXT PRIMARY KEY, content BLOB);
                    CREATE TABLE measurements(record_id TEXT PRIMARY KEY,name TEXT,value_text TEXT,unit TEXT);
                    CREATE TABLE referrals(record_id TEXT PRIMARY KEY,destination TEXT,referred_by TEXT,end_at TEXT,status TEXT);
                    INSERT INTO records VALUES('m1','measurement','2000-01-01','Weight','59 kg',
                                               'sha-m1','raw/json/m1.json',NULL);
                    INSERT INTO records VALUES('r1','referral','2000-01-01','Example referral','Example clinic',
                                               'sha-r1','raw/json/r1.json',NULL);
                    INSERT INTO measurements VALUES('m1','Weight','59','kg');
                    INSERT INTO referrals VALUES('r1','Example clinic',NULL,NULL,'Open');
                    """
                )
            later_legacy = root / "later-legacy" / "normalized"
            later_legacy.mkdir(parents=True)
            shutil.copyfile(export / "normalized" / "health.sqlite", later_legacy / "health.sqlite")
            before = hashlib.sha256(unified.read_bytes()).digest()
            self.assertEqual(discover_latest(root), unified)
            for source, output in ((unified, root / "direct"), (export, root / "directory")):
                self.assertEqual(convert(source, output, None)["counts"]["labs"], 1)
                with closing(sqlite3.connect(output / "health_ai.sqlite")) as con:
                    self.assertEqual(con.execute("SELECT value_text,unit FROM measurements").fetchone(), ("59", "kg"))
                    self.assertEqual(con.execute("SELECT destination FROM referrals").fetchone(), ("Example clinic",))
                    self.assertEqual(con.execute(
                        "SELECT source_sha256 FROM events WHERE event_id='minsp:m1'"
                    ).fetchone(), ("sha-m1",))
                timeline = (output / "jsonl" / "timeline.jsonl").read_text()
                self.assertIn("minsp:m1", timeline)
                self.assertIn("minsp:r1", timeline)
            self.assertEqual(hashlib.sha256(unified.read_bytes()).digest(), before)

    def test_discovery_ignores_unnormalized_crawl_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            export = self.make_export(root)
            checkpoint = export / "state.sqlite"
            with closing(sqlite3.connect(checkpoint)) as con, con:
                con.execute("CREATE TABLE artifacts(content BLOB)")
            self.assertEqual(discover_latest(root), export)

    def test_annotations_survive_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            export = self.make_export(root)
            out = root / "out"
            out.mkdir(mode=0o700)
            annotation = {
                "annotation_id": "a1",
                "target_event_id": "minsp:lab1",
                "kind": "user_note",
                "text": "verified",
                "author": "user",
                "created_at": "2000-01-02T00:00:00Z",
            }
            (out / "annotations.jsonl").write_text(json.dumps(annotation) + "\n", encoding="utf-8")
            convert(export, out, None)
            convert(export, out, None)
            self.assertEqual(json.loads((out / "annotations.jsonl").read_text().strip()), annotation)
            con = sqlite3.connect(out / "health_ai.sqlite")
            self.assertEqual(con.execute("SELECT COUNT(*) FROM annotations WHERE annotation_id='a1'").fetchone()[0], 1)
            con.close()

    def test_csv_formula_text_and_headers_are_literal(self):
        values = ["=1+1", "+SUM(A1)", "-2+3", "@SUM(A1)", "\t=1", "\r\n+1",
                  " \x00\t-1", "\u2003\x00=1", "\ufeff@cmd", '=1,"quoted"\nline']
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.csv"
            for value in values:
                with self.subTest(value=value):
                    data = [{value: value}]
                    self.assertEqual(write_csv(path, data), 1)
                    with path.open(newline="", encoding="utf-8") as handle:
                        self.assertEqual(list(csv.reader(handle)), [["'" + value], ["'" + value]])
                    self.assertEqual(data, [{value: value}])

    def test_csv_preserves_columns_numbers_and_ordinary_text(self):
        data = [{"=x": "first", "'=x": "second", "''=x": "third", "number": -4.5, "string": "-4.5",
                 "none": None, "ordinary": "text", "quoted": "'=1"}, {"ordinary": "next"}]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.csv"
            write_csv(path, data)
            with path.open(newline="", encoding="utf-8") as handle:
                rows = list(csv.reader(handle))
            fields = sorted({key for item in data for key in item})
            self.assertEqual(len(rows[0]), len(fields))
            self.assertEqual(len(set(rows[0])), len(fields))
            self.assertEqual(rows[1][fields.index("=x")], "first")
            self.assertEqual(rows[1][fields.index("'=x")], "second")
            named = dict(zip(rows[0], rows[1]))
            self.assertEqual((named["'=x"], named["''=x"], named["'''=x"]),
                             ("first", "second", "third"))
            for key, expected in {"number": "-4.5", "string": "'-4.5", "none": "",
                                  "ordinary": "text", "quoted": "'=1"}.items():
                self.assertEqual(rows[1][fields.index(key)], expected)
            self.assertEqual(rows[2][fields.index("ordinary")], "next")
            self.assertEqual(rows[2][fields.index("number")], "")

    def test_convert_only_escapes_csv_preserving_original_records_and_annotations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            export = self.make_export(root)
            source_db = export / "normalized" / "health.sqlite"
            with closing(sqlite3.connect(source_db)) as con, con:
                con.execute("UPDATE records SET title=?,body=? WHERE record_id='lab1'", ("=1+1", "+2+3"))
                con.execute("UPDATE lab_results SET test_name=?,value_num=? WHERE record_id='lab1'", ("-2+3", -4.5))
            source_digest = hashlib.sha256(source_db.read_bytes()).digest()
            out = root / "out"
            out.mkdir(mode=0o700)
            annotation = {"annotation_id": "a1", "text": "=synthetic annotation"}
            annotation_bytes = (json.dumps(annotation) + "\n").encode()
            (out / "annotations.jsonl").write_bytes(annotation_bytes)
            for _ in range(2):
                convert(export, out, None)
                with (out / "csv" / "labs.csv").open(newline="", encoding="utf-8") as handle:
                    row = next(csv.DictReader(handle))
                self.assertEqual((row["title"], row["body"], row["test_name"], row["value_num"]),
                                 ("'=1+1", "'+2+3", "'-2+3", "-4.5"))
                raw = json.loads((out / "jsonl" / "labs.jsonl").read_text().strip())
                self.assertEqual((raw["title"], raw["body"], raw["test_name"], raw["value_num"]),
                                 ("=1+1", "+2+3", "-2+3", -4.5))
                with closing(sqlite3.connect(out / "health_ai.sqlite")) as con:
                    self.assertEqual(con.execute("SELECT title,body FROM events WHERE event_id='minsp:lab1'").fetchone(),
                                     ("=1+1", "+2+3"))
                self.assertEqual((out / "annotations.jsonl").read_bytes(), annotation_bytes)
                self.assertEqual(hashlib.sha256(source_db.read_bytes()).digest(), source_digest)

    def test_workflowy_projection_has_forward_and_back_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            export = self.make_export(root)
            out = root / "out"
            convert(export, out, None)
            vault = generate_vault(out)
            self.assertTrue((vault / "Labs" / "index.md").exists())
            page = (vault / "Labs" / "ferritin.md").read_text(encoding="utf-8")
            timeline = (vault / "01 Timeline.md").read_text(encoding="utf-8")
            self.assertIn("Timeline", page)
            self.assertIn("evento", page)
            self.assertIn("Labs/ferritin.md", timeline)


if __name__ == "__main__":
    unittest.main()
