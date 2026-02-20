"""Zero-dependency SQL DDL schema diff & migration generator."""

from .parser import Column, Index, Schema, Table, parse_sql
from .diff import SchemaDiff, diff_schemas, render_markdown, render_sql

__all__ = [
    "Column",
    "Index",
    "Schema",
    "Table",
    "SchemaDiff",
    "parse_sql",
    "diff_schemas",
    "render_sql",
    "render_markdown",
]
__version__ = "1.0.0"
