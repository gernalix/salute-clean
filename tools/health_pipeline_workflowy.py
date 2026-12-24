from __future__ import annotations

import os
import re
import shutil
import sqlite3
import subprocess
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any

from health_pipeline_core import date_label, secure_dir, secure_file
from health_storage import outside_git


def slugify(value: str, fallback: str = "item") -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^A-Za-z0-9]+", "-", value).strip("-").lower()
    return value[:80] or fallback


def _rows(con: sqlite3.Connection, sql: str) -> list[dict[str, Any]]:
    cur = con.execute(sql)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    secure_file(path)


def generate_vault(out: Path) -> Path:
    out = secure_dir(out.expanduser())
    db = out / "health_ai.sqlite"
    if not db.exists():
        raise FileNotFoundError(f"Missing {db}; run convert first")

    root = out / "workflowy"
    if root.exists():
        shutil.rmtree(root)
    secure_dir(root)
    for name in ("Labs", "Medications", "Diagnoses", "Notes"):
        secure_dir(root / name)

    con = sqlite3.connect(outside_git(db).as_uri() + "?mode=ro", uri=True)
    events = _rows(con, "SELECT * FROM events ORDER BY COALESCE(occurred_epoch_ms,0) DESC,event_id")
    labs = _rows(con, "SELECT e.*,l.* FROM labs l JOIN events e USING(event_id) ORDER BY COALESCE(e.occurred_epoch_ms,0) DESC")
    meds = _rows(con, "SELECT e.*,m.* FROM medications m JOIN events e USING(event_id) ORDER BY COALESCE(e.occurred_epoch_ms,0) DESC")
    diagnoses = _rows(con, "SELECT e.*,d.* FROM diagnoses d JOIN events e USING(event_id) ORDER BY COALESCE(e.occurred_epoch_ms,0) DESC")
    notes = _rows(con, "SELECT e.*,n.note_type,n.author,n.note_text FROM notes n JOIN events e USING(event_id) ORDER BY COALESCE(e.occurred_epoch_ms,0) DESC")
    con.close()

    typed_ids = {r["event_id"] for r in labs + meds + diagnoses + notes}
    timeline = [e for e in events if e["event_id"] in typed_ids or e["source_tier"] == "salute_curated" or e["event_type"] in {"measurement", "referral"}]

    home = [
        "# Salute", "",
        "#salute #health-data #minsp", "",
        "- [Timeline](01%20Timeline.md)",
        "- [Laboratorio](Labs/index.md)",
        "- [Farmaci](Medications/index.md)",
        "- [Diagnosi](Diagnoses/index.md)",
        "- [Note](Notes/index.md)",
        "- [Ultime modifiche](02%20Diff.md)", "",
        "> RAW e database locali restano la fonte autorevole; Workflowy è una vista di consultazione.",
    ]
    _write(root / "00 Home.md", "\n".join(home) + "\n")

    lab_by_id = {r["event_id"]: r for r in labs}
    med_by_id = {r["event_id"]: r for r in meds}
    diag_by_id = {r["event_id"]: r for r in diagnoses}
    note_by_id = {r["event_id"]: r for r in notes}
    headings: dict[str, str] = {}
    lines = ["# Timeline", "", "#salute #timeline #minsp", ""]
    for event in timeline:
        date = date_label(event.get("occurred_epoch_ms"), event.get("occurred_at"))
        heading = f"{date} · {event['title']} · {event['event_id'][-8:]}"
        headings[event["event_id"]] = heading
        tags = ["#salute", "#" + slugify(event["event_type"])]
        if date[:4].isdigit():
            tags.append("#y" + date[:4])
        links = []
        if event["event_id"] in lab_by_id:
            links.append(f"[Lab](Labs/{slugify(lab_by_id[event['event_id']]['test_name'])}.md)")
        if event["event_id"] in med_by_id:
            links.append(f"[Farmaco](Medications/{slugify(med_by_id[event['event_id']]['medication_name'])}.md)")
        if event["event_id"] in diag_by_id:
            links.append(f"[Diagnosi](Diagnoses/{slugify(diag_by_id[event['event_id']]['diagnosis_name'])}.md)")
        if event["event_id"] in note_by_id:
            links.append(f"[Nota](Notes/{slugify(date + '-' + event['event_id'][-8:])}.md)")
        lines += [f"## {heading}", "", " ".join(tags) + ((" · " + " · ".join(links)) if links else "")]
        body = (event.get("body") or "").strip()
        if body:
            lines += ["", body[:3000]]
        if event.get("source_sha256"):
            lines += ["", "source_sha256: " + str(event["source_sha256"])]
        lines.append("")
    _write(root / "01 Timeline.md", "\n".join(lines) + "\n")

    diff = out / "diff" / "latest.md"
    _write(root / "02 Diff.md", diff.read_text(encoding="utf-8") if diff.exists() else "# Diff\n")

    def entity_pages(rows: list[dict[str, Any]], key: str, dirname: str, tag: str, renderer) -> None:
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            groups[str(row.get(key) or "Senza nome")].append(row)
        index = [f"# {dirname}", "", f"#salute #{tag}", "", "[← Home](../00%20Home.md)", ""]
        for name in sorted(groups, key=str.casefold):
            index.append(f"- [{name}]({slugify(name)}.md) #{tag}-{slugify(name)}")
        _write(root / dirname / "index.md", "\n".join(index) + "\n")
        for name, items in groups.items():
            page = [
                f"# {name}", "",
                f"#salute #{tag} #{tag}-{slugify(name)}", "",
                f"[← {dirname}](index.md) · [Timeline](../01%20Timeline.md)", "",
            ]
            for row in items:
                date = date_label(row.get("occurred_epoch_ms"), row.get("occurred_at"))
                heading = headings.get(row["event_id"], "")
                anchor = heading.replace(" ", "%20")
                back = f"[↩ evento](../01%20Timeline.md#{anchor})" if heading else "[↩ Timeline](../01%20Timeline.md)"
                page += [f"## {date}", "", renderer(row), "", back, ""]
            _write(root / dirname / f"{slugify(name)}.md", "\n".join(page) + "\n")

    entity_pages(
        labs, "test_name", "Labs", "lab",
        lambda r: " · ".join(str(x) for x in (
            r.get("value_text") if r.get("value_text") not in (None, "") else r.get("value_numeric"),
            r.get("unit"), r.get("reference_range"), r.get("abnormal_flag")
        ) if x not in (None, "")),
    )
    entity_pages(
        meds, "medication_name", "Medications", "farmaco",
        lambda r: " · ".join(str(x) for x in (r.get("dose"), r.get("status"), r.get("body")) if x not in (None, "")),
    )
    entity_pages(
        diagnoses, "diagnosis_name", "Diagnoses", "diagnosi",
        lambda r: " · ".join(str(x) for x in (r.get("code"), r.get("status"), r.get("body")) if x not in (None, "")),
    )

    note_index = ["# Notes", "", "#salute #nota", "", "[← Home](../00%20Home.md)", ""]
    for row in notes:
        date = date_label(row.get("occurred_epoch_ms"), row.get("occurred_at"))
        filename = slugify(date + "-" + row["event_id"][-8:]) + ".md"
        heading = headings.get(row["event_id"], "")
        anchor = heading.replace(" ", "%20")
        back = f"[↩ evento timeline](../01%20Timeline.md#{anchor})" if heading else "[↩ Timeline](../01%20Timeline.md)"
        text = (
            f"# {row.get('title') or 'Nota'}\n\n"
            f"#salute #nota #y{date[:4]}\n\n"
            "[← Note](index.md) · [Timeline](../01%20Timeline.md)\n\n"
            f"{row.get('note_text') or row.get('body') or ''}\n\n{back}\n"
        )
        _write(root / "Notes" / filename, text)
        note_index.append(f"- [{date} · {row.get('title') or 'Nota'}]({filename}) #y{date[:4]}")
    _write(root / "Notes" / "index.md", "\n".join(note_index) + "\n")
    return root


def importer_command(vault: Path, parent: str, root_name: str, apply: bool) -> tuple[list[str], dict[str, str]]:
    env = os.environ.copy()
    exe = shutil.which("workflowy-import-md")
    if not exe:
        raise FileNotFoundError("Install workflowy-import-md to enable the optional integration")
    cmd = [exe, str(vault), "--parent", parent, "--root-name", root_name]

    cmd.append("--replace" if apply else "--dry-run")
    return cmd, env


def import_workflowy(out: Path, parent: str, root_name: str, apply: bool) -> int:
    vault = out.expanduser().resolve() / "workflowy"
    if not vault.exists():
        raise FileNotFoundError(f"Missing {vault}; generate the Workflowy vault first")
    cmd, env = importer_command(vault, parent, root_name, apply)
    return subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
