"""Lightweight SQL DDL parser supporting PostgreSQL and MySQL CREATE TABLE / CREATE INDEX."""

from __future__ import annotations

from dataclasses import dataclass, field
import re


@dataclass(frozen=True)
class Column:
    name: str
    data_type: str
    nullable: bool = True
    default: str | None = None
    primary_key: bool = False
    unique: bool = False
    references: str | None = None

    def normalized_type(self) -> str:
        t = re.sub(r"\s+", " ", self.data_type.strip().upper())
        aliases = {
            "INT": "INTEGER",
            "INT4": "INTEGER",
            "INT8": "BIGINT",
            "BOOL": "BOOLEAN",
            "CHARACTER VARYING": "VARCHAR",
        }
        for src, dst in aliases.items():
            if t == src or t.startswith(f"{src}("):
                t = dst + t[len(src):]
        return t


@dataclass(frozen=True)
class Index:
    name: str
    table: str
    columns: tuple[str, ...]
    unique: bool = False


@dataclass
class Table:
    name: str
    columns: dict[str, Column] = field(default_factory=dict)
    primary_keys: list[str] = field(default_factory=list)
    raw_sql: str = ""


@dataclass
class Schema:
    tables: dict[str, Table] = field(default_factory=dict)
    indexes: dict[str, Index] = field(default_factory=dict)


def strip_sql_comments(sql: str) -> str:
    """Remove -- line comments and /* ... */ block comments while preserving string literals."""
    out: list[str] = []
    i = 0
    n = len(sql)
    in_single = False
    in_double = False
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if ch == "'" and not in_double:
            in_single = not in_single
            out.append(ch)
            i += 1
        elif ch == '"' and not in_single:
            in_double = not in_double
            out.append(ch)
            i += 1
        elif not in_single and not in_double and ch == "-" and nxt == "-":
            while i < n and sql[i] != "\n":
                i += 1
        elif not in_single and not in_double and ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _clean_ident(raw: str) -> str:
    cleaned = raw.strip().strip('`"[]')
    if "." in cleaned:
        cleaned = cleaned.split(".")[-1].strip('`"[]')
    return cleaned.lower()


def _split_top_level_commas(body: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    in_single = False
    for ch in body:
        if ch == "'":
            in_single = not in_single
        elif not in_single:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
            elif ch == "," and depth == 0:
                segment = "".join(buf).strip()
                if segment:
                    parts.append(segment)
                buf = []
                continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _extract_balanced_parens(text: str, open_idx: int) -> tuple[str, int]:
    depth = 0
    in_single = False
    for idx in range(open_idx, len(text)):
        ch = text[idx]
        if ch == "'":
            in_single = not in_single
        elif not in_single:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return text[open_idx + 1 : idx], idx
    raise ValueError("Unbalanced parentheses in SQL DDL statement")


_CONSTRAINT_PREFIXES = (
    "PRIMARY KEY",
    "FOREIGN KEY",
    "UNIQUE",
    "CHECK",
    "CONSTRAINT",
    "KEY",
    "INDEX",
)


def _parse_column_def(defn: str) -> Column | None:
    upper = defn.strip().upper()
    for prefix in _CONSTRAINT_PREFIXES:
        if upper.startswith(prefix + " ") or upper.startswith(prefix + "("):
            return None

    m = re.match(r'^([`"\[\]\w]+)\s+(.+)$', defn.strip(), flags=re.DOTALL)
    if not m:
        return None

    name = _clean_ident(m.group(1))
    rest = re.sub(r"\s+", " ", m.group(2).strip())

    # Extract data type (e.g. VARCHAR(255), DECIMAL(12, 2), TIMESTAMP WITH TIME ZONE, BIGINT UNSIGNED)
    type_match = re.match(
        r"^([A-Za-z_][A-Za-z0-9_]*(?:\s+WITH(?:OUT)?\s+TIME\s+ZONE|\s+VARYING|\s+PRECISION)?"
        r"(?:\s*\([^)]+\))?(?:\s+UNSIGNED)?(?:\[\])?)",
        rest,
        flags=re.IGNORECASE,
    )
    if not type_match:
        return None

    data_type = type_match.group(1).strip()
    modifiers = rest[type_match.end() :].strip()
    mod_upper = modifiers.upper()

    primary_key = "PRIMARY KEY" in mod_upper
    nullable = False if ("NOT NULL" in mod_upper or primary_key) else True
    unique = "UNIQUE" in mod_upper

    default: str | None = None
    def_match = re.search(
        r"\bDEFAULT\s+((?:'[^']*')|(?:[A-Za-z0-9_]+\([^)]*\))|(?:\S+))",
        modifiers,
        flags=re.IGNORECASE,
    )
    if def_match:
        default = def_match.group(1).strip()

    references: str | None = None
    ref_match = re.search(
        r"\bREFERENCES\s+([`\"\w.]+(?:\s*\([^)]+\))?)",
        modifiers,
        flags=re.IGNORECASE,
    )
    if ref_match:
        references = re.sub(r"\s+", "", ref_match.group(1))

    return Column(
        name=name,
        data_type=data_type,
        nullable=nullable,
        default=default,
        primary_key=primary_key,
        unique=unique,
        references=references,
    )


def parse_sql(sql: str) -> Schema:
    """Parse CREATE TABLE and CREATE INDEX statements from SQL DDL text."""
    cleaned = strip_sql_comments(sql)
    schema = Schema()

    # 1. Parse CREATE TABLE blocks
    table_pattern = re.compile(
        r"\bCREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([`\"\[\]\w.]+)\s*\(",
        flags=re.IGNORECASE,
    )
    pos = 0
    while True:
        match = table_pattern.search(cleaned, pos)
        if not match:
            break
        table_name = _clean_ident(match.group(1))
        open_paren_idx = match.end() - 1
        body, close_idx = _extract_balanced_parens(cleaned, open_paren_idx)
        semi_idx = cleaned.find(";", close_idx)
        end_idx = semi_idx + 1 if semi_idx != -1 else close_idx + 1
        raw_stmt = cleaned[match.start() : end_idx].strip()

        table = Table(name=table_name, raw_sql=raw_stmt)
        for item in _split_top_level_commas(body):
            pk_match = re.match(
                r"^(?:CONSTRAINT\s+\S+\s+)?PRIMARY\s+KEY\s*\(([^)]+)\)",
                item.strip(),
                flags=re.IGNORECASE,
            )
            if pk_match:
                cols = [_clean_ident(c) for c in pk_match.group(1).split(",")]
                table.primary_keys.extend(cols)
                continue

            col = _parse_column_def(item)
            if col:
                table.columns[col.name] = col
                if col.primary_key and col.name not in table.primary_keys:
                    table.primary_keys.append(col.name)

        schema.tables[table_name] = table
        pos = end_idx

    # 2. Parse CREATE [UNIQUE] INDEX statements
    idx_pattern = re.compile(
        r"\bCREATE\s+(UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?"
        r"([`\"\[\]\w.]+)\s+ON\s+([`\"\[\]\w.]+)\s*(?:USING\s+\w+\s*)?\(([^)]+)\)",
        flags=re.IGNORECASE,
    )
    for match in idx_pattern.finditer(cleaned):
        unique = bool(match.group(1))
        idx_name = _clean_ident(match.group(2))
        tbl_name = _clean_ident(match.group(3))
        cols = tuple(_clean_ident(c.split()[0]) for c in match.group(4).split(","))
        schema.indexes[idx_name] = Index(
            name=idx_name,
            table=tbl_name,
            columns=cols,
            unique=unique,
        )

    return schema
