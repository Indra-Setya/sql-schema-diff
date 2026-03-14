"""Command-line entry point for sql-schema-diff."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .diff import diff_schemas, render_markdown, render_sql
from .parser import parse_sql


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sql-schema-diff",
        description="Compare two SQL DDL schema files and generate migration SQL or diff reports.",
    )
    p.add_argument("old_schema", help="Path to the baseline (current) SQL DDL file")
    p.add_argument("new_schema", help="Path to the target (new) SQL DDL file")
    p.add_argument(
        "--dialect",
        choices=("postgres", "mysql"),
        default="postgres",
        help="Target SQL dialect for ALTER TABLE output (default: postgres)",
    )
    p.add_argument(
        "--format",
        choices=("sql", "markdown", "json"),
        default="sql",
        help="Output format (default: sql)",
    )
    p.add_argument("-o", "--out", help="Optional output file path (defaults to stdout)")
    p.add_argument(
        "--fail-on-breaking",
        action="store_true",
        help="Exit with status code 2 when destructive/breaking changes are detected (useful for CI)",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    old_path = Path(args.old_schema)
    new_path = Path(args.new_schema)
    for path in (old_path, new_path):
        if not path.is_file():
            print(f"error: schema file not found: {path}", file=sys.stderr)
            return 1

    old_schema = parse_sql(old_path.read_text(encoding="utf-8"))
    new_schema = parse_sql(new_path.read_text(encoding="utf-8"))
    diff = diff_schemas(old_schema, new_schema)

    if args.format == "sql":
        output = render_sql(diff, dialect=args.dialect)
    elif args.format == "markdown":
        output = render_markdown(diff)
    else:
        output = json.dumps(diff.to_dict(), indent=2) + "\n"

    if args.out:
        Path(args.out).write_text(output, encoding="utf-8")
    else:
        sys.stdout.write(output)

    if args.fail_on_breaking and diff.breaking_changes:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
