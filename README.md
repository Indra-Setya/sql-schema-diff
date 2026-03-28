# sql-schema-diff

Zero-dependency **SQL DDL schema diff & migration generator** for PostgreSQL and MySQL. Compare two `.sql` schema snapshots to produce executable `ALTER TABLE` migrations, Markdown PR summaries, or CI-ready JSON reports with breaking-change detection.

## Features

- **Zero External Dependencies** — Pure Python 3.10+ standard library.
- **PostgreSQL & MySQL Dialects** — Generates dialect-accurate `ALTER COLUMN` / `MODIFY COLUMN`, `ADD/DROP COLUMN`, `CREATE/DROP TABLE`, and `CREATE/DROP INDEX` statements.
- **Smart Type Alias Normalization** — Treats `INT`/`INTEGER`/`INT4`, `BOOL`/`BOOLEAN`, `CHARACTER VARYING`/`VARCHAR` as equivalent to avoid noisy false-positive migrations.
- **Breaking-Change CI Gate** — `--fail-on-breaking` returns exit code `2` whenever a diff contains `DROP TABLE`, `DROP COLUMN`, column type changes, or adding `NOT NULL` without a default.
- **Multiple Output Formats** — `sql`, `markdown` (ready to paste in Pull Requests), and `json`.

## Quick Start

```bash
# Run directly without installing
python3 -m sql_schema_diff.cli examples/v1.sql examples/v2.sql --dialect postgres

# Or install as a CLI command
pip install -e .
sql-schema-diff examples/v1.sql examples/v2.sql --format markdown
```

### Generate MySQL Migration

```bash
sql-schema-diff schema_old.sql schema_new.sql --dialect mysql -o migration.sql
```

### CI Breaking-Change Guard

```bash
sql-schema-diff db/main.sql db/pr.sql --format json --fail-on-breaking
```

## Python Library Usage

```python
from sql_schema_diff import parse_sql, diff_schemas, render_sql

old_schema = parse_sql(open("examples/v1.sql").read())
new_schema = parse_sql(open("examples/v2.sql").read())
diff = diff_schemas(old_schema, new_schema)

print("Breaking changes:", diff.breaking_changes)
print(render_sql(diff, dialect="postgres"))
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT © 2026 Indra Setya Ari Irawan
