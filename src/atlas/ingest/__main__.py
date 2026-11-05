"""CLI for partner files (offline; no server needed).

    python -m atlas.ingest suggest partner.csv --tier 2 --write mapping.json
    python -m atlas.ingest check partner.csv --mapping mapping.json --tier 2 --out mapped.csv

`check` prints what the mapping did (assumptions, dropped rows), the data-quality report and
whether the file can be imported; with --out it writes a contract CSV that uploads as-is.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from atlas.contract import validate_observations
from atlas.estimators import to_panel
from atlas.ingest.mapping import MappingError, apply_mapping, sniff_delimiter, suggest_mapping


def _read_text_csv(path: Path, nrows: int | None = None) -> pd.DataFrame:
    """Read an export as text: delimiter sniffed from the header, byte-order mark tolerated."""
    with path.open(encoding="utf-8-sig", errors="replace") as handle:
        delimiter = sniff_delimiter(handle.readline())
    return pd.read_csv(
        path, dtype=str, keep_default_na=False, sep=delimiter, encoding="utf-8-sig", nrows=nrows
    )


def _cmd_suggest(args: argparse.Namespace) -> int:
    try:
        raw = _read_text_csv(args.csv, nrows=200_000)
    except MappingError as err:
        print(f"MAPPING PROBLEM: {err}")
        return 2
    result = suggest_mapping(list(raw.columns), args.tier, sample=raw)
    print(json.dumps(result, indent=2))
    if args.write is not None:
        skeleton = {
            "columns": result["suggested_mapping"],
            "date_format": result["date_format"],
            "number_format": result["number_format"],
            "fill_missing_days": "reject",
        }
        args.write.write_text(json.dumps(skeleton, indent=2) + "\n", encoding="utf-8")
        print(f"\nwrote {args.write}: check the columns before running 'check'")
        if result["date_format"] is None:
            print(f"DATE FORMAT: {result['date_format_note']}")
        if result["number_format"] is None and result["number_format_note"].startswith(
            ("ambiguous", "mixed")
        ):
            print(f"NUMBER FORMAT: {result['number_format_note']}")
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    spec = json.loads(args.mapping.read_text(encoding="utf-8"))
    try:
        obs, report = apply_mapping(_read_text_csv(args.csv), spec, args.tier)
    except MappingError as err:
        print(f"MAPPING PROBLEM: {err}")
        return 2
    quality = validate_observations(obs, args.tier)
    shape_error = None
    if quality.ok:
        try:
            to_panel(obs, ["units_sold"])
        except ValueError as err:
            shape_error = str(err)

    print(f"rows in: {report['rows_in']}   rows out: {report['rows_out']}")
    print(f"dropped: {report['rows_dropped'] or 'none'}   filled days: {report['filled_days']}")
    print(f"unmapped source columns: {report['unmapped_source_columns'] or 'none'}")
    print("assumptions:" + ("" if report["assumptions"] else " none"))
    for item in report["assumptions"]:
        print(f"  - [{item['code']}] {item['message']}")
    for hint in report["hints"]:
        print(f"hint: {hint}")
    print("data quality: " + ("OK" if quality.ok else "NOT OK"))
    for issue in quality.errors:
        print(f"  ERROR   [{issue.code}] {issue.message} (count {issue.count})")
    for issue in quality.warnings:
        print(f"  warning [{issue.code}] {issue.message} (count {issue.count})")
    if shape_error:
        print(f"  UNSUPPORTED SHAPE: {shape_error}")
    can_import = quality.ok and shape_error is None
    print(f"can import: {'YES' if can_import else 'NO'}")
    if args.out is not None and can_import:
        obs.to_csv(args.out, index=False)
        print(f"wrote {args.out}  (upload it with the plain POST /v1/datasets command)")
    return 0 if can_import else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Map and check a partner export.")
    sub = parser.add_subparsers(dest="command", required=True)

    s = sub.add_parser("suggest", help="propose a column mapping from the file header")
    s.add_argument("csv", type=Path)
    s.add_argument("--tier", type=int, default=2, choices=(1, 2, 3))
    s.add_argument("--write", type=Path, default=None, help="write a mapping.json skeleton")
    s.set_defaults(func=_cmd_suggest)

    c = sub.add_parser("check", help="apply a mapping, report, and optionally write the result")
    c.add_argument("csv", type=Path)
    c.add_argument("--mapping", type=Path, required=True)
    c.add_argument("--tier", type=int, default=2, choices=(1, 2, 3))
    c.add_argument("--out", type=Path, default=None, help="write the mapped contract CSV")
    c.set_defaults(func=_cmd_check)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
