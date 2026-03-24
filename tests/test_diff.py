"""Unit tests for sql-schema-diff parser, diff engine, and CLI."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from sql_schema_diff.cli import main
from sql_schema_diff.diff import diff_schemas, render_markdown, render_sql
from sql_schema_diff.parser import parse_sql


V1_SQL = """
-- Initial production schema
CREATE TABLE users (
    id BIGSERIAL PRIMARY KEY,
    email VARCHAR(180) NOT NULL UNIQUE,
    nickname VARCHAR(64),
    status INT NOT NULL DEFAULT 1
);

CREATE TABLE temp_tokens (
    token VARCHAR(128) PRIMARY KEY
);

CREATE INDEX idx_users_status ON users (status);
"""

V2_SQL = """
/* Upgraded schema */
CREATE TABLE users (
    id BIGSERIAL PRIMARY KEY,
    email VARCHAR(255) NOT NULL UNIQUE,
    role VARCHAR(32) NOT NULL DEFAULT 'user',
    status INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE organizations (
    id BIGSERIAL PRIMARY KEY,
    name VARCHAR(120) NOT NULL
);

CREATE UNIQUE INDEX idx_orgs_name ON organizations (name);
"""


class TestSqlSchemaDiff(unittest.TestCase):
    def test_parse_tables_and_indexes(self) -> None:
        schema = parse_sql(V1_SQL)
        self.assertIn("users", schema.tables)
        self.assertIn("temp_tokens", schema.tables)
        self.assertIn("idx_users_status", schema.indexes)
        email_col = schema.tables["users"].columns["email"]
        self.assertFalse(email_col.nullable)
        self.assertTrue(email_col.unique)
        self.assertEqual(email_col.data_type, "VARCHAR(180)")

    def test_diff_detects_all_operations_and_normalizes_aliases(self) -> None:
        old = parse_sql(V1_SQL)
        new = parse_sql(V2_SQL)
        diff = diff_schemas(old, new)

        self.assertTrue(diff.has_changes)
        self.assertEqual([t.name for t in diff.added_tables], ["organizations"])
        self.assertEqual([t.name for t in diff.dropped_tables], ["temp_tokens"])
        self.assertEqual([(t, c.name) for t, c in diff.added_columns], [("users", "role")])
        self.assertEqual([(t, c.name) for t, c in diff.dropped_columns], [("users", "nickname")])

        # INT vs INTEGER should be normalized as equivalent (no false positive on status)
        altered_names = [(c.table, c.column) for c in diff.altered_columns]
        self.assertEqual(altered_names, [("users", "email")])
        self.assertTrue(diff.altered_columns[0].breaking)

        self.assertEqual([i.name for i in diff.added_indexes], ["idx_orgs_name"])
        self.assertEqual([i.name for i in diff.dropped_indexes], ["idx_users_status"])
        self.assertEqual(len(diff.breaking_changes), 3)

    def test_render_postgres_and_mysql(self) -> None:
        diff = diff_schemas(parse_sql(V1_SQL), parse_sql(V2_SQL))
        pg_sql = render_sql(diff, dialect="postgres")
        self.assertIn("BEGIN;", pg_sql)
        self.assertIn('ALTER TABLE "users" ADD COLUMN "role" VARCHAR(32) NOT NULL DEFAULT \'user\';', pg_sql)
        self.assertIn('ALTER TABLE "users" ALTER COLUMN "email" TYPE VARCHAR(255);', pg_sql)
        self.assertIn('DROP TABLE IF EXISTS "temp_tokens";', pg_sql)
        self.assertIn('CREATE UNIQUE INDEX "idx_orgs_name" ON "organizations" ("name");', pg_sql)
        self.assertIn("COMMIT;", pg_sql)

        my_sql = render_sql(diff, dialect="mysql")
        self.assertIn("ALTER TABLE `users` MODIFY COLUMN `email` VARCHAR(255) NOT NULL UNIQUE;", my_sql)
        self.assertIn("DROP INDEX `idx_users_status` ON `users`;", my_sql)

    def test_markdown_and_cli_exit_codes(self) -> None:
        diff = diff_schemas(parse_sql(V1_SQL), parse_sql(V2_SQL))
        md = render_markdown(diff)
        self.assertIn("## SQL Schema Diff Summary", md)
        self.assertIn("breaking change(s) detected", md)

        with tempfile.TemporaryDirectory() as tmp:
            p1 = Path(tmp) / "v1.sql"
            p2 = Path(tmp) / "v2.sql"
            out = Path(tmp) / "diff.json"
            p1.write_text(V1_SQL, encoding="utf-8")
            p2.write_text(V2_SQL, encoding="utf-8")

            rc = main([str(p1), str(p2), "--format", "json", "--out", str(out), "--fail-on-breaking"])
            self.assertEqual(rc, 2)
            payload = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(payload["breaking_count"], 3)

            rc_same = main([str(p1), str(p1), "--fail-on-breaking"])
            self.assertEqual(rc_same, 0)


if __name__ == "__main__":
    unittest.main()
