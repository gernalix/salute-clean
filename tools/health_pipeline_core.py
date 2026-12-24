from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import unicodedata
import zipfile
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from health_storage import outside_git, private_dir

PIPELINE_VERSION = 2


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def secure_dir(path: Path) -> Path:
    return private_dir(path)


def secure_file(path: Path) -> None:
    if path.is_symlink() or path.stat().st_nlink != 1:
        raise ValueError("Expected a private file")
    path.chmod(0o600)


def stable_id(*parts: Any) -> str:
    raw = "\x1f".join("" if p is None else str(p) for p in parts)
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:24]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_epoch_ms(value: str | None) -> int | None:
    if not value:
        return None
    text = str(value).strip()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except ValueError:
        pass
    m = re.search(r"\b(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})\b", text)
    if not m:
        return None
    dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def date_label(epoch_ms: int | None, occurred_at: str | None) -> str:
    if epoch_ms is not None:
        return datetime.fromtimestamp(epoch_ms / 1000, tz=timezone.utc).date().isoformat()
    if occurred_at:
        m = re.search(r"\b20\d{2}-\d{2}-\d{2}\b", occurred_at)
        return m.group(0) if m else occurred_at[:32]
    return "undated"


def table_exists(con: sqlite3.Connection, name: str) -> bool:
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone())


def rows(con: sqlite3.Connection, sql: str) -> list[dict[str, Any]]:
    cur = con.execute(sql)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def write_jsonl(path: Path, data: Iterable[dict[str, Any]]) -> int:
    secure_dir(path.parent)
    n = 0
    with path.open("w", encoding="utf-8") as fh:
        for item in data:
            fh.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")
            n += 1
    secure_file(path)
    return n


def _csv_cell(value: Any) -> Any:
    """Keep spreadsheet text literal without changing the source records."""
    if isinstance(value, str):
        index = 0
        while index < len(value) and (value[index].isspace() or unicodedata.category(value[index]) in {"Cc", "Cf"}):
            index += 1
        if value[index:].startswith(("=", "+", "-", "@")):
            return "'" + value
    return value


def write_csv(path: Path, data: list[dict[str, Any]]) -> int:
    secure_dir(path.parent)
    fields = sorted({k for item in data for k in item}) if data else []
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        # Escape prequoted headers too: formula protection must not merge names.
        writer.writerow("'" + field if field.startswith("'") else _csv_cell(field) for field in fields)
        writer.writerows([_csv_cell(item.get(field, "")) for field in fields] for item in data)
    secure_file(path)
    return len(data)


def _minsp_connection(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def _unified_minsp(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        with closing(_minsp_connection(path)) as con:
            return table_exists(con, "records") and any(
                column[1] == "content" for column in con.execute("PRAGMA table_info(artifacts)")
            )
    except sqlite3.DatabaseError:
        return False


def discover_latest(root: Path) -> Path:
    root = root.expanduser().resolve()
    unified = [db for db in root.rglob("state.sqlite") if _unified_minsp(db)]
    if unified:
        return max(unified, key=lambda p: (p.stat().st_mtime_ns, str(p)))
    candidates = {
        db.parent.parent: db.stat().st_mtime_ns for db in root.glob("**/normalized/health.sqlite")
    }
    candidates.update({archive: archive.stat().st_mtime_ns
                       for archive in root.rglob("minsp-export-complete-*.zip")})
    if not candidates:
        raise FileNotFoundError(f"No MinSP export found under {root}")
    return max(candidates, key=lambda path: (candidates[path], str(path)))


def _safe_extract(zip_path: Path, dest: Path) -> Path:
    marker = dest / ".complete"
    if marker.exists():
        return dest
    if dest.exists():
        shutil.rmtree(dest)
    secure_dir(dest)
    root = dest.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            target = (dest / info.filename).resolve()
            if root not in target.parents and target != root:
                raise ValueError(f"Unsafe zip member: {info.filename}")
        zf.extractall(dest)
    for item in dest.rglob("*"):
        item.chmod(0o700 if item.is_dir() else 0o600)
    marker.write_text(now_utc(), encoding="utf-8")
    secure_file(marker)
    return dest


def resolve_source(source: Path, out: Path) -> tuple[Path, str]:
    source = source.expanduser().resolve()
    if source.is_file() and source.suffix.lower() == ".zip":
        digest = sha256_file(source)
        root = _safe_extract(source, out / ".source-cache" / digest[:20])
        return find_minsp_db(root), f"zip:{digest}"
    if source.is_file() and source.suffix.lower() == ".sqlite":
        if source.name == "state.sqlite" and not _unified_minsp(source):
            raise FileNotFoundError(f"Unified MinSP database is not normalized: {source}")
        db = source
    elif source.is_dir():
        db = find_minsp_db(source)
        if db.name != "state.sqlite":
            token = [str(source), str(source.stat().st_mtime_ns)]
            for path in sorted(source.glob("**/normalized/health.sqlite")):
                stat = path.stat()
                token.extend([str(path.relative_to(source)), str(stat.st_size), str(stat.st_mtime_ns)])
            return db, "dir:" + stable_id(*token)
    else:
        raise FileNotFoundError(source)

    parts = [str(db)]
    for path in (db, db.with_name(db.name + "-wal")):
        try:
            stat = path.stat()
        except FileNotFoundError:
            continue
        parts.extend((str(stat.st_size), str(stat.st_mtime_ns)))
    return db, "sqlite:" + stable_id(*parts)


def find_minsp_db(root: Path) -> Path:
    direct = root / "state.sqlite"
    if _unified_minsp(direct):
        return direct
    legacy = root / "normalized" / "health.sqlite"
    if legacy.is_file():
        return legacy
    matches = [
        *root.glob("**/normalized/health.sqlite"),
        *(db for db in root.rglob("state.sqlite") if _unified_minsp(db)),
    ]
    if not matches:
        raise FileNotFoundError(f"No normalized MinSP database under {root}")
    return min(matches, key=lambda p: (len(p.relative_to(root).parts), p.name != "state.sqlite", str(p)))


def load_annotations(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        path.touch()
        secure_file(path)
        return []
    result = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            obj = json.loads(line)
            if isinstance(obj, dict):
                result.append(obj)
    return result


SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE events(
 event_id TEXT PRIMARY KEY, occurred_at TEXT, occurred_epoch_ms INTEGER,
 event_type TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
 source_tier TEXT NOT NULL, verification_state TEXT NOT NULL,
 source_sha256 TEXT, source_path TEXT, source_url TEXT
);
CREATE INDEX idx_events_time ON events(occurred_epoch_ms);
CREATE INDEX idx_events_type ON events(event_type);
CREATE TABLE labs(
 event_id TEXT PRIMARY KEY REFERENCES events(event_id) ON DELETE CASCADE,
 test_name TEXT NOT NULL, value_numeric REAL, value_text TEXT, unit TEXT,
 reference_range TEXT, abnormal_flag TEXT
);
CREATE TABLE medications(
 event_id TEXT PRIMARY KEY REFERENCES events(event_id) ON DELETE CASCADE,
 medication_name TEXT NOT NULL, dose TEXT, status TEXT
);
CREATE TABLE diagnoses(
 event_id TEXT PRIMARY KEY REFERENCES events(event_id) ON DELETE CASCADE,
 diagnosis_name TEXT NOT NULL, code TEXT, status TEXT
);
CREATE TABLE notes(
 event_id TEXT PRIMARY KEY REFERENCES events(event_id) ON DELETE CASCADE,
 note_type TEXT, author TEXT, note_text TEXT NOT NULL
);
CREATE TABLE messages(
 event_id TEXT PRIMARY KEY REFERENCES events(event_id) ON DELETE CASCADE,
 sender TEXT, recipient TEXT, subject TEXT, direction TEXT
);
CREATE TABLE appointments(
 event_id TEXT PRIMARY KEY REFERENCES events(event_id) ON DELETE CASCADE,
 start_at TEXT, status TEXT, location TEXT, provider TEXT
);
CREATE TABLE measurements(event_id TEXT PRIMARY KEY REFERENCES events(event_id),name TEXT,value_text TEXT,unit TEXT);
CREATE TABLE referrals(event_id TEXT PRIMARY KEY REFERENCES events(event_id),destination TEXT,referred_by TEXT,end_at TEXT,status TEXT);
CREATE TABLE annotations(
 annotation_id TEXT PRIMARY KEY, target_event_id TEXT, kind TEXT NOT NULL,
 text TEXT NOT NULL, author TEXT, created_at TEXT
);
"""


def _event_from_record(row: dict[str, Any]) -> dict[str, Any]:
    category = str(row.get("category") or "event")
    occurred = row.get("occurred_at")
    return {
        "event_id": "minsp:" + str(row["record_id"]),
        "occurred_at": occurred,
        "occurred_epoch_ms": parse_epoch_ms(occurred),
        "event_type": category,
        "title": str(row.get("title") or category),
        "body": str(row.get("body") or ""),
        "source_tier": "minsp_machine_extract",
        "verification_state": "raw_index" if category in {"page", "json_payload"} else "machine_extracted",
        "source_sha256": row.get("source_sha256"),
        "source_path": row.get("source_path"),
        "source_url": row.get("source_url"),
    }


def _load_minsp(db: Path) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    with closing(_minsp_connection(db)) as con:
        con.execute("BEGIN")
        events = {"minsp:" + str(r["record_id"]): _event_from_record(r) for r in rows(con, "SELECT * FROM records")}
        typed: dict[str, list[dict[str, Any]]] = {k: [] for k in ("labs","medications","diagnoses","notes","messages","appointments","measurements","referrals")}

        def event(record_id: Any) -> dict[str, Any] | None:
            return events.get("minsp:" + str(record_id))

        if table_exists(con, "lab_results"):
            for row in rows(con, "SELECT * FROM lab_results"):
                e = event(row["record_id"])
                name = str(row.get("test_name") or "").strip()
                if e and name:
                    typed["labs"].append({**e, **row, "event_id": e["event_id"], "test_name": name})
        if table_exists(con, "medications"):
            for row in rows(con, "SELECT * FROM medications"):
                e = event(row["record_id"])
                name = str(row.get("medication_name") or "").strip()
                if e and name:
                    typed["medications"].append({**e, **row, "event_id": e["event_id"], "medication_name": name})
        if table_exists(con, "diagnoses"):
            for row in rows(con, "SELECT * FROM diagnoses"):
                e = event(row["record_id"])
                name = str((e or {}).get("title") or "").strip()
                if e and name and name.casefold() not in {"diagnosis", "diagnose"}:
                    typed["diagnoses"].append({**e, **row, "event_id": e["event_id"], "diagnosis_name": name})
        if table_exists(con, "clinical_notes"):
            for row in rows(con, "SELECT * FROM clinical_notes"):
                e = event(row["record_id"])
                if e and e["body"].strip():
                    typed["notes"].append({**e, **row, "event_id": e["event_id"], "note_text": e["body"]})
        if table_exists(con, "messages"):
            for row in rows(con, "SELECT * FROM messages"):
                e = event(row["record_id"])
                if e:
                    typed["messages"].append({**e, **row, "event_id": e["event_id"]})
        if table_exists(con, "appointments"):
            for row in rows(con, "SELECT * FROM appointments"):
                e = event(row["record_id"])
                if e:
                    typed["appointments"].append({**e, **row, "event_id": e["event_id"]})
        for name in ("measurements", "referrals"):
            if table_exists(con, name):
                for row in rows(con, f"SELECT * FROM {name}"):
                    e = event(row["record_id"])
                    if e:
                        typed[name].append({**e, **row, "event_id": e["event_id"]})
    return events, typed


def _merge_curated(events: dict[str, dict[str, Any]], typed: dict[str, list[dict[str, Any]]], curated_db: Path | None) -> None:
    if not curated_db or not curated_db.exists():
        return
    with closing(_minsp_connection(outside_git(curated_db))) as con:
        con.execute("BEGIN")
        if table_exists(con, "v_all_health_data"):
            for row in rows(con, "SELECT * FROM v_all_health_data"):
                eid = "curated:" + stable_id(row.get("data_ms"), row.get("categoria"), row.get("esame"), row.get("risultato"))
                body = " · ".join(str(x) for x in (row.get("risultato"), row.get("unita"), row.get("flag")) if x not in (None, ""))
                events[eid] = {
                    "event_id": eid, "occurred_at": row.get("data"), "occurred_epoch_ms": row.get("data_ms"),
                    "event_type": "curated_measurement", "title": str(row.get("esame") or row.get("categoria") or "Misurazione"),
                    "body": body, "source_tier": "salute_curated", "verification_state": "curated",
                    "source_sha256": None, "source_path": "salute.db:v_all_health_data", "source_url": None,
                }
        if table_exists(con, "v_medical_journal"):
            for row in rows(con, "SELECT * FROM v_medical_journal"):
                eid = "curated-note:" + stable_id(row.get("data_ms"), row.get("clinico"), row.get("titolo"), row.get("nota"))
                event = {
                    "event_id": eid, "occurred_at": row.get("data"), "occurred_epoch_ms": row.get("data_ms"),
                    "event_type": "clinical_note", "title": str(row.get("titolo") or row.get("tipo") or "Nota clinica"),
                    "body": str(row.get("nota") or ""), "source_tier": "salute_curated", "verification_state": "curated",
                    "source_sha256": None, "source_path": "salute.db:v_medical_journal", "source_url": None,
                }
                events[eid] = event
                typed["notes"].append({**event, "record_id": eid, "note_type": row.get("tipo"), "author": row.get("clinico"), "note_text": event["body"]})


def _build_ai_db(path: Path, events: dict[str, dict[str, Any]], typed: dict[str, list[dict[str, Any]]], annotations: list[dict[str, Any]], meta: dict[str, str]) -> None:
    if any(Path(str(path) + ext).exists() for ext in ("-wal", "-shm", "-journal")):
        raise RuntimeError("Projection in use or pending recovery")
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        tmp = Path(temp) / "projection.sqlite"
        tmp.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(tmp)) as con:
            _populate_projection(con, events, typed, annotations, meta)
        os.replace(tmp, path)


def _populate_projection(con, events, typed, annotations, meta) -> None:
    con.executescript(SCHEMA)
    try:
        con.execute("CREATE VIRTUAL TABLE event_search USING fts5(event_id UNINDEXED,event_type,title,body)")
    except sqlite3.OperationalError:
        con.execute("CREATE TABLE event_search(event_id TEXT,event_type TEXT,title TEXT,body TEXT)")
    con.executemany("INSERT INTO metadata VALUES(?,?)", meta.items())
    for e in events.values():
        con.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?,?)", tuple(e.get(k) for k in (
            "event_id","occurred_at","occurred_epoch_ms","event_type","title","body",
            "source_tier","verification_state","source_sha256","source_path","source_url"
        )))
        con.execute("INSERT INTO event_search VALUES(?,?,?,?)", (e["event_id"],e["event_type"],e["title"],e["body"]))
    for r in typed["labs"]:
        con.execute("INSERT OR IGNORE INTO labs VALUES(?,?,?,?,?,?,?)", (r["event_id"],r["test_name"],r.get("value_num"),r.get("value_text"),r.get("unit"),r.get("reference_range"),r.get("abnormal_flag")))
    for r in typed["medications"]:
        con.execute("INSERT OR IGNORE INTO medications VALUES(?,?,?,?)", (r["event_id"],r["medication_name"],r.get("dose"),r.get("status")))
    for r in typed["diagnoses"]:
        con.execute("INSERT OR IGNORE INTO diagnoses VALUES(?,?,?,?)", (r["event_id"],r["diagnosis_name"],r.get("code"),r.get("status")))
    for r in typed["notes"]:
        con.execute("INSERT OR IGNORE INTO notes VALUES(?,?,?,?)", (r["event_id"],r.get("note_type"),r.get("author"),r.get("note_text") or r.get("body") or ""))
    for r in typed["messages"]:
        con.execute("INSERT OR IGNORE INTO messages VALUES(?,?,?,?,?)", (r["event_id"],r.get("sender"),r.get("recipient"),r.get("subject"),r.get("direction")))
    for r in typed["appointments"]:
        con.execute("INSERT OR IGNORE INTO appointments VALUES(?,?,?,?,?)", (r["event_id"],r.get("start_at"),r.get("status"),r.get("location"),r.get("provider")))
    for r in typed["measurements"]:
        con.execute("INSERT OR IGNORE INTO measurements VALUES(?,?,?,?)", (r["event_id"],r.get("name"),r.get("value_text"),r.get("unit")))
    for r in typed["referrals"]:
        con.execute("INSERT OR IGNORE INTO referrals VALUES(?,?,?,?,?)", (r["event_id"],r.get("destination"),r.get("referred_by"),r.get("end_at"),r.get("status")))
    for r in annotations:
        aid = str(r.get("annotation_id") or stable_id(r.get("target_event_id"),r.get("kind"),r.get("text"),r.get("created_at")))
        con.execute("INSERT OR REPLACE INTO annotations VALUES(?,?,?,?,?,?)", (aid,r.get("target_event_id"),str(r.get("kind") or "note"),str(r.get("text") or ""),r.get("author"),r.get("created_at")))
    con.commit()
    if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or con.execute("PRAGMA foreign_key_check").fetchall():
        raise RuntimeError("health_ai.sqlite validation failed")


def _write_diff(out: Path, timeline: list[dict[str, Any]], fingerprint: str) -> None:
    state_dir = secure_dir(out / "state")
    diff_dir = secure_dir(out / "diff")
    snapshot = state_dir / "snapshot.json"
    previous = None
    if snapshot.exists():
        try:
            previous = json.loads(snapshot.read_text(encoding="utf-8"))
        except Exception:
            previous = None
    current_ids = {e["event_id"] for e in timeline}
    old_ids = set(previous.get("event_ids", [])) if isinstance(previous, dict) else set()
    baseline = previous is None
    added = [] if baseline else [e for e in timeline if e["event_id"] not in old_ids]
    removed = [] if baseline else sorted(old_ids - current_ids)
    write_jsonl(diff_dir / "latest.jsonl", [{"change":"added", **e} for e in added] + [{"change":"removed","event_id":eid} for eid in removed])
    counts = Counter(e["event_type"] for e in added)
    lines = ["# Diff ultimo sync","",f"- baseline: {str(baseline).lower()}",f"- nuovi eventi: {len(added)}",f"- eventi rimossi: {len(removed)}",""]
    if counts:
        lines += ["## Nuovi per tipo",""] + [f"- {k}: {v}" for k,v in sorted(counts.items())] + [""]
    for e in added[:200]:
        lines.append(f"- {date_label(e.get('occurred_epoch_ms'),e.get('occurred_at'))} · {e['title']}")
    (diff_dir / "latest.md").write_text("\n".join(lines), encoding="utf-8")
    secure_file(diff_dir / "latest.md")
    snapshot.write_text(json.dumps({"pipeline_version":PIPELINE_VERSION,"generated_at":now_utc(),"source_fingerprint":fingerprint,"event_ids":sorted(current_ids)}, indent=2, sort_keys=True), encoding="utf-8")
    secure_file(snapshot)


def convert(source: Path, out: Path, curated_db: Path | None) -> dict[str, Any]:
    out = secure_dir(out.expanduser())
    # Refuse pre-existing links before opening *any* derived output for writing.
    for entry in out.rglob("*"):
        if entry.is_symlink() or (entry.is_file() and entry.stat().st_nlink != 1):
            raise ValueError("Linked output in private directory")
    source = outside_git(source)
    minsp_db, fingerprint = resolve_source(source, out)
    annotations_path = out / "annotations.jsonl"
    if annotations_path.exists():
        secure_file(annotations_path)
    annotations = load_annotations(annotations_path)
    events, typed = _load_minsp(minsp_db)
    _merge_curated(events, typed, curated_db.expanduser().resolve() if curated_db else None)

    typed_ids = {r["event_id"] for group in typed.values() for r in group}
    timeline = [events[eid] for eid in typed_ids if eid in events]
    timeline.sort(key=lambda e: (e.get("occurred_epoch_ms") is None, e.get("occurred_epoch_ms") or 0, e["event_id"]))

    meta = {
        "pipeline_version": str(PIPELINE_VERSION), "generated_at": now_utc(),
        "source_fingerprint": fingerprint, "source": str(source),
        "minsp_db": str(minsp_db), "curated_db": str(curated_db or ""),
    }
    ai_db = out / "health_ai.sqlite"
    _build_ai_db(ai_db, events, typed, annotations, meta)

    jsonl_dir = secure_dir(out / "jsonl")
    csv_dir = secure_dir(out / "csv")
    md_dir = secure_dir(out / "markdown")
    counts = {
        "events": write_jsonl(jsonl_dir / "events.jsonl", sorted(events.values(), key=lambda e:e["event_id"])),
        "timeline": write_jsonl(jsonl_dir / "timeline.jsonl", timeline),
    }
    for name, group in typed.items():
        counts[name] = write_jsonl(jsonl_dir / f"{name}.jsonl", group)
        write_csv(csv_dir / f"{name}.csv", group)
    write_csv(csv_dir / "timeline.csv", timeline)

    lines = ["# Timeline sanitaria","","> Vista derivata. Per conclusioni importanti verificare source_sha256/source_path nei RAW.",""]
    for e in sorted(timeline, key=lambda x:x.get("occurred_epoch_ms") or 0, reverse=True):
        lines += [f"## {date_label(e.get('occurred_epoch_ms'),e.get('occurred_at'))} · {e['title']}",
                  f"{e['event_type']} · {e['verification_state']} · {e['source_tier']}",""]
        if e["body"]:
            lines += [e["body"][:4000],""]
        if e.get("source_sha256"):
            lines += [f"source_sha256: {e['source_sha256']}",""]
    (md_dir / "timeline.md").write_text("\n".join(lines), encoding="utf-8")
    secure_file(md_dir / "timeline.md")

    _write_diff(out, timeline, fingerprint)
    summary = {"status":"PASS","source_fingerprint":fingerprint,"health_ai_db":str(ai_db),"counts":counts}
    (out / "meta.json").write_text(json.dumps(summary | {"generated_at":now_utc()}, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    secure_file(out / "meta.json")
    return summary
