"""Schema diffing engine and SQL/Markdown/JSON migration renderers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .parser import Column, Index, Schema, Table


@dataclass
class ColumnChange:
    table: str
    column: str
    old: Column
    new: Column
    changes: list[str]
    breaking: bool


@dataclass
class SchemaDiff:
    added_tables: list[Table] = field(default_factory=list)
    dropped_tables: list[Table] = field(default_factory=list)
    added_columns: list[tuple[str, Column]] = field(default_factory=list)
    dropped_columns: list[tuple[str, Column]] = field(default_factory=list)
    altered_columns: list[ColumnChange] = field(default_factory=list)
    added_indexes: list[Index] = field(default_factory=list)
    dropped_indexes: list[Index] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return bool(
            self.added_tables
            or self.dropped_tables
            or self.added_columns
            or self.dropped_columns
            or self.altered_columns
            or self.added_indexes
            or self.dropped_indexes
        )

    @property
    def breaking_changes(self) -> list[str]:
        reasons: list[str] = []
        for tbl in self.dropped_tables:
            reasons.append(f"DROP TABLE {tbl.name}")
        for tbl_name, col in self.dropped_columns:
            reasons.append(f"DROP COLUMN {tbl_name}.{col.name}")
        for chg in self.altered_columns:
            if chg.breaking:
                reasons.append(f"ALTER COLUMN {chg.table}.{chg.column} ({', '.join(chg.changes)})")
        return reasons

    def to_dict(self) -> dict[str, Any]:
        return {
            "has_changes": self.has_changes,
            "breaking_count": len(self.breaking_changes),
            "breaking_changes": self.breaking_changes,
            "added_tables": [t.name for t in self.added_tables],
            "dropped_tables": [t.name for t in self.dropped_tables],
            "added_columns": [
                {"table": tbl, "column": col.name, "type": col.data_type, "nullable": col.nullable}
                for tbl, col in self.added_columns
            ],
            "dropped_columns": [
                {"table": tbl, "column": col.name, "type": col.data_type}
                for tbl, col in self.dropped_columns
            ],
            "altered_columns": [
                {
                    "table": c.table,
                    "column": c.column,
                    "changes": c.changes,
                    "breaking": c.breaking,
                    "old_type": c.old.data_type,
                    "new_type": c.new.data_type,
                }
                for c in self.altered_columns
            ],
            "added_indexes": [
                {"name": idx.name, "table": idx.table, "columns": list(idx.columns), "unique": idx.unique}
                for idx in self.added_indexes
            ],
            "dropped_indexes": [
                {"name": idx.name, "table": idx.table, "columns": list(idx.columns)}
                for idx in self.dropped_indexes
            ],
        }


def diff_schemas(old: Schema, new: Schema) -> SchemaDiff:
    """Compute structural differences from old Schema to new Schema."""
    diff = SchemaDiff()

    old_table_names = set(old.tables.keys())
    new_table_names = set(new.tables.keys())

    for name in sorted(new_table_names - old_table_names):
        diff.added_tables.append(new.tables[name])

    for name in sorted(old_table_names - new_table_names):
        diff.dropped_tables.append(old.tables[name])

    for name in sorted(old_table_names & new_table_names):
        old_tbl = old.tables[name]
        new_tbl = new.tables[name]

        old_cols = set(old_tbl.columns.keys())
        new_cols = set(new_tbl.columns.keys())

        for cname in sorted(new_cols - old_cols):
            diff.added_columns.append((name, new_tbl.columns[cname]))

        for cname in sorted(old_cols - new_cols):
            diff.dropped_columns.append((name, old_tbl.columns[cname]))

        for cname in sorted(old_cols & new_cols):
            c_old = old_tbl.columns[cname]
            c_new = new_tbl.columns[cname]
            changes: list[str] = []
            breaking = False

            if c_old.normalized_type() != c_new.normalized_type():
                changes.append(f"type: {c_old.data_type} -> {c_new.data_type}")
                breaking = True
            if c_old.nullable != c_new.nullable:
                changes.append(
                    f"nullable: {'NULL' if c_old.nullable else 'NOT NULL'} -> "
                    f"{'NULL' if c_new.nullable else 'NOT NULL'}"
                )
                if c_old.nullable and not c_new.nullable and c_new.default is None:
                    breaking = True
            if (c_old.default or "").upper() != (c_new.default or "").upper():
                changes.append(f"default: {c_old.default or 'NONE'} -> {c_new.default or 'NONE'}")

            if changes:
                diff.altered_columns.append(
                    ColumnChange(
                        table=name,
                        column=cname,
                        old=c_old,
                        new=c_new,
                        changes=changes,
                        breaking=breaking,
                    )
                )

    old_idx_names = set(old.indexes.keys())
    new_idx_names = set(new.indexes.keys())

    for iname in sorted(new_idx_names - old_idx_names):
        diff.added_indexes.append(new.indexes[iname])

    for iname in sorted(old_idx_names - new_idx_names):
        diff.dropped_indexes.append(old.indexes[iname])

    for iname in sorted(old_idx_names & new_idx_names):
        if old.indexes[iname] != new.indexes[iname]:
            diff.dropped_indexes.append(old.indexes[iname])
            diff.added_indexes.append(new.indexes[iname])

    return diff


def _quote(ident: str, dialect: str) -> str:
    return f"`{ident}`" if dialect == "mysql" else f'"{ident}"'


def _column_spec(col: Column, dialect: str) -> str:
    parts = [_quote(col.name, dialect), col.data_type]
    if not col.nullable:
        parts.append("NOT NULL")
    if col.default is not None:
        parts.append(f"DEFAULT {col.default}")
    if col.unique:
        parts.append("UNIQUE")
    return " ".join(parts)


def render_sql(diff: SchemaDiff, dialect: str = "postgres") -> str:
    """Generate executable SQL migration statements for postgres or mysql."""
    if not diff.has_changes:
        return "-- No schema changes detected.\n"

    dialect = dialect.lower()
    if dialect not in {"postgres", "mysql"}:
        raise ValueError(f"Unsupported dialect: {dialect}")

    lines: list[str] = [f"-- Generated by sql-schema-diff ({dialect} dialect)"]
    if diff.breaking_changes:
        lines.append(f"-- WARNING: {len(diff.breaking_changes)} potentially breaking change(s) detected!")
    if dialect == "postgres":
        lines.append("BEGIN;\n")
    else:
        lines.append("")

    for idx in diff.dropped_indexes:
        if dialect == "mysql":
            lines.append(f"DROP INDEX {_quote(idx.name, dialect)} ON {_quote(idx.table, dialect)};")
        else:
            lines.append(f"DROP INDEX IF EXISTS {_quote(idx.name, dialect)};")

    for tbl in diff.added_tables:
        stmt = tbl.raw_sql.rstrip(";") + ";"
        lines.append(stmt)

    for tbl_name, col in diff.added_columns:
        lines.append(
            f"ALTER TABLE {_quote(tbl_name, dialect)} ADD COLUMN {_column_spec(col, dialect)};"
        )

    for chg in diff.altered_columns:
        t_q = _quote(chg.table, dialect)
        c_q = _quote(chg.column, dialect)
        if dialect == "mysql":
            lines.append(f"ALTER TABLE {t_q} MODIFY COLUMN {_column_spec(chg.new, dialect)};")
        else:
            if chg.old.normalized_type() != chg.new.normalized_type():
                lines.append(f"ALTER TABLE {t_q} ALTER COLUMN {c_q} TYPE {chg.new.data_type};")
            if chg.old.nullable != chg.new.nullable:
                op = "DROP NOT NULL" if chg.new.nullable else "SET NOT NULL"
                lines.append(f"ALTER TABLE {t_q} ALTER COLUMN {c_q} {op};")
            if (chg.old.default or "").upper() != (chg.new.default or "").upper():
                if chg.new.default is None:
                    lines.append(f"ALTER TABLE {t_q} ALTER COLUMN {c_q} DROP DEFAULT;")
                else:
                    lines.append(f"ALTER TABLE {t_q} ALTER COLUMN {c_q} SET DEFAULT {chg.new.default};")

    for tbl_name, col in diff.dropped_columns:
        lines.append(
            f"ALTER TABLE {_quote(tbl_name, dialect)} DROP COLUMN {_quote(col.name, dialect)};"
        )

    for tbl in diff.dropped_tables:
        lines.append(f"DROP TABLE IF EXISTS {_quote(tbl.name, dialect)};")

    for idx in diff.added_indexes:
        uniq = "UNIQUE " if idx.unique else ""
        cols_sql = ", ".join(_quote(c, dialect) for c in idx.columns)
        lines.append(
            f"CREATE {uniq}INDEX {_quote(idx.name, dialect)} ON {_quote(idx.table, dialect)} ({cols_sql});"
        )

    if dialect == "postgres":
        lines.append("\nCOMMIT;")

    return "\n".join(lines) + "\n"


def render_markdown(diff: SchemaDiff) -> str:
    """Render a human-readable Markdown PR summary of schema changes."""
    if not diff.has_changes:
        return "## SQL Schema Diff\n\nNo schema changes detected.\n"

    lines = ["## SQL Schema Diff Summary", ""]
    if diff.breaking_changes:
        lines.append(f"> [!WARNING] **{len(diff.breaking_changes)} breaking change(s) detected**")
        for item in diff.breaking_changes:
            lines.append(f"> - `{item}`")
        lines.append("")

    if diff.added_tables:
        lines.append("### Added Tables")
        for tbl in diff.added_tables:
            lines.append(f"- `{tbl.name}` ({len(tbl.columns)} columns)")
        lines.append("")

    if diff.dropped_tables:
        lines.append("### Dropped Tables")
        for tbl in diff.dropped_tables:
            lines.append(f"- `{tbl.name}`")
        lines.append("")

    if diff.added_columns or diff.dropped_columns or diff.altered_columns:
        lines.append("### Column Changes")
        lines.append("| Table | Column | Action | Details |")
        lines.append("| :--- | :--- | :--- | :--- |")
        for tbl, col in diff.added_columns:
            lines.append(f"| `{tbl}` | `{col.name}` | ADD | `{col.data_type}` |")
        for chg in diff.altered_columns:
            flag = " (BREAKING)" if chg.breaking else ""
            lines.append(
                f"| `{chg.table}` | `{chg.column}` | ALTER{flag} | {'; '.join(chg.changes)} |"
            )
        for tbl, col in diff.dropped_columns:
            lines.append(f"| `{tbl}` | `{col.name}` | DROP (BREAKING) | `{col.data_type}` |")
        lines.append("")

    if diff.added_indexes or diff.dropped_indexes:
        lines.append("### Index Changes")
        for idx in diff.added_indexes:
            lines.append(f"- ADD `{idx.name}` ON `{idx.table}` ({', '.join(idx.columns)})")
        for idx in diff.dropped_indexes:
            lines.append(f"- DROP `{idx.name}` ON `{idx.table}`")
        lines.append("")

    return "\n".join(lines)
