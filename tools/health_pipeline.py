#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sqlite3
import sys
import os
from pathlib import Path

from health_pipeline_core import convert, discover_latest
from health_storage import outside_git
from health_pipeline_workflowy import generate_vault, import_workflowy

DEFAULT_OUTPUT = Path.home() / "Documents" / "Salute" / "derived"


def add_source_args(parser: argparse.ArgumentParser) -> None:
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--source", type=Path, help="MinSP SQLite database, legacy ZIP or export directory")
    source.add_argument("--latest-under", type=Path, help="Pick the newest unified MinSP database, falling back to legacy exports")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--curated-db", type=Path, help="Include this external archive only if explicitly selected")


def source_from_args(args) -> Path:
    return args.source if args.source else discover_latest(args.latest_under)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Convert MinSP exports to SQLite/JSONL/CSV/Markdown and optionally sync a linked Workflowy view."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_convert = sub.add_parser("convert", help="Generate AI-friendly local formats")
    add_source_args(p_convert)

    p_workflowy = sub.add_parser("workflowy", help="Generate/import the Workflowy projection")
    p_workflowy.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    p_workflowy.add_argument("--parent", default=os.environ.get("SALUTE_WORKFLOWY_PARENT", "inbox"))
    p_workflowy.add_argument("--root-name", default="Salute")
    p_workflowy.add_argument("--apply", action="store_true", help="Actually replace the tracked Workflowy root; default is dry-run")

    p_all = sub.add_parser("all", help="Convert, generate Workflowy vault and optionally import it")
    add_source_args(p_all)
    p_all.add_argument("--workflowy-parent", default=os.environ.get("SALUTE_WORKFLOWY_PARENT", "inbox"))
    p_all.add_argument("--workflowy-root-name", default="Salute")
    p_all.add_argument("--apply-workflowy", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    args.out = outside_git(args.out)
    if args.command == "workflowy":
        generate_vault(args.out)
        return import_workflowy(args.out, args.parent, args.root_name, args.apply)

    source = source_from_args(args)
    curated = outside_git(args.curated_db) if args.curated_db else None
    if curated is not None and not curated.is_file():
        raise FileNotFoundError("Requested archive unavailable")
    convert(source, args.out, curated)
    generate_vault(args.out)
    print('{"status": "PASS"}')

    if args.command == "all":
        return import_workflowy(
            args.out,
            args.workflowy_parent,
            args.workflowy_root_name,
            args.apply_workflowy,
        )
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    try:
        raise SystemExit(main())
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        print("Private conversion failed. Check source, permissions and destination.", file=sys.stderr)
        raise SystemExit(1) from None
