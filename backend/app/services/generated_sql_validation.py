from collections import defaultdict
from dataclasses import dataclass
from typing import Any
import uuid

from pglast import ast, parse_sql
from pglast.visitors import Visitor
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.schema_metadata import DiscoveredTable
from app.services.sql_validation import ValidatedSQL, validate_read_only_sql


class GeneratedSQLValidationError(Exception):
    """Raised when generated SQL references unknown, ambiguous, or unauthorized schema objects."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


@dataclass(frozen=True)
class ValidatedGeneratedSQL:
    validated_sql: ValidatedSQL
    referenced_tables: list[str]
    referenced_columns: list[str]


class _ReferenceCollector(Visitor):
    """Collects CTE names, RangeVar table references (with aliases), and ColumnRef references."""

    def __init__(self):
        super().__init__()
        self.cte_names: set[str] = set()
        self.cte_output_cols: set[str] = set()
        self.cte_has_star: bool = False
        self.subquery_aliases: set[str] = set()
        self.range_vars: list[tuple[str | None, str, str | None]] = []  # (schema, table, alias)
        self.column_refs: list[tuple[str, ...]] = []
        self.select_aliases: set[str] = set()

    def visit_CommonTableExpr(self, ancestors, node):
        if getattr(node, "ctename", None):
            self.cte_names.add(str(node.ctename).lower())
        for col_node in getattr(node, "aliascolnames", None) or ():
            if isinstance(col_node, ast.String) and col_node.sval:
                self.cte_output_cols.add(str(col_node.sval).lower())
        ctequery = getattr(node, "ctequery", None)
        if isinstance(ctequery, ast.SelectStmt):
            for target in getattr(ctequery, "targetList", None) or ():
                if isinstance(target, ast.ResTarget):
                    if getattr(target, "name", None):
                        self.cte_output_cols.add(str(target.name).lower())
                    else:
                        val = getattr(target, "val", None)
                        if isinstance(val, ast.ColumnRef):
                            fields = getattr(val, "fields", None) or ()
                            if any(isinstance(f, ast.A_Star) for f in fields):
                                self.cte_has_star = True
                            elif fields and isinstance(fields[-1], ast.String) and fields[-1].sval:
                                self.cte_output_cols.add(str(fields[-1].sval).lower())

    def visit_RangeSubselect(self, ancestors, node):
        alias_node = getattr(node, "alias", None)
        if alias_node and getattr(alias_node, "aliasname", None):
            self.subquery_aliases.add(str(alias_node.aliasname).lower())

    def visit_RangeVar(self, ancestors, node):
        schema_name = str(node.schemaname) if getattr(node, "schemaname", None) else None
        rel_name = str(node.relname) if getattr(node, "relname", None) else ""
        alias_node = getattr(node, "alias", None)
        alias_name = str(alias_node.aliasname).lower() if alias_node and getattr(alias_node, "aliasname", None) else None
        if rel_name:
            self.range_vars.append((schema_name, rel_name, alias_name))

    def visit_ResTarget(self, ancestors, node):
        if getattr(node, "name", None):
            self.select_aliases.add(str(node.name).lower())

    def visit_ColumnRef(self, ancestors, node):
        parts: list[str] = []
        for field in getattr(node, "fields", None) or ():
            if isinstance(field, ast.String) and field.sval:
                parts.append(str(field.sval))
            elif isinstance(field, ast.A_Star):
                parts.append("*")
        if parts:
            self.column_refs.append(tuple(parts))


def validate_generated_sql_against_schema(
    db: Session,
    connection_id: uuid.UUID,
    sql_text: str,
    *,
    parameters: list[Any] | None = None,
) -> ValidatedGeneratedSQL:
    """
    Validate generated SQL through:
    1. Phase 5 pglast AST security & parameter validation (validate_read_only_sql).
    2. Deterministic AST inspection of referenced schemas, tables, and columns
       against the connection's discovered Phase 3 metadata.
    """
    validated = validate_read_only_sql(sql_text, parameters=parameters)
    stmt = parse_sql(validated.sql)[0].stmt
    collector = _ReferenceCollector()
    collector(stmt)

    discovered_tables = list(
        db.execute(
            select(DiscoveredTable)
            .where(DiscoveredTable.connection_id == connection_id)
            .options(selectinload(DiscoveredTable.columns))
        )
        .scalars()
        .all()
    )
    by_fq: dict[str, DiscoveredTable] = {
        f"{t.schema_name}.{t.table_name}".lower(): t for t in discovered_tables
    }
    by_short: dict[str, list[DiscoveredTable]] = defaultdict(list)
    for t in discovered_tables:
        by_short[t.table_name.lower()].append(t)

    alias_to_fq: dict[str, str] = {}
    resolved_tables: list[str] = []

    for schema_name, rel_name, alias_name in collector.range_vars:
        rel_l = rel_name.lower()
        if schema_name is None and rel_l in collector.cte_names:
            if alias_name:
                alias_to_fq[alias_name] = f"__cte__.{rel_l}"
            alias_to_fq[rel_l] = f"__cte__.{rel_l}"
            continue

        if schema_name is not None:
            fq_key = f"{schema_name.lower()}.{rel_l}"
            tbl = by_fq.get(fq_key)
            if tbl is None:
                raise GeneratedSQLValidationError(
                    "unknown_table",
                    f"Referenced table '{schema_name}.{rel_name}' does not exist in discovered metadata.",
                )
            fq_actual = f"{tbl.schema_name}.{tbl.table_name}"
        else:
            matches = by_short.get(rel_l, [])
            if not matches:
                raise GeneratedSQLValidationError(
                    "unknown_table",
                    f"Referenced table '{rel_name}' does not exist in discovered metadata.",
                )
            if len(matches) > 1:
                cands = ", ".join(f"{m.schema_name}.{m.table_name}" for m in matches)
                raise GeneratedSQLValidationError(
                    "ambiguous_table",
                    f"Table '{rel_name}' is ambiguous across schemas: {cands}.",
                )
            tbl = matches[0]
            fq_actual = f"{tbl.schema_name}.{tbl.table_name}"

        if fq_actual not in resolved_tables:
            resolved_tables.append(fq_actual)
        alias_to_fq[rel_l] = fq_actual.lower()
        if alias_name:
            alias_to_fq[alias_name] = fq_actual.lower()

    cols_by_fq: dict[str, set[str]] = {
        f"{t.schema_name}.{t.table_name}".lower(): {c.column_name.lower() for c in t.columns}
        for t in discovered_tables
    }
    referenced_cols: list[str] = []

    for parts in collector.column_refs:
        if parts[-1] == "*":
            continue
        if len(parts) == 3:
            sch, tbl_n, col_n = parts[0].lower(), parts[1].lower(), parts[2].lower()
            fq_k = f"{sch}.{tbl_n}"
            if fq_k not in cols_by_fq:
                raise GeneratedSQLValidationError(
                    "unknown_table",
                    f"Column reference '{'.'.join(parts)}' refers to unknown table '{parts[0]}.{parts[1]}'.",
                )
            if col_n not in cols_by_fq[fq_k]:
                raise GeneratedSQLValidationError(
                    "unknown_column",
                    f"Column '{parts[2]}' does not exist on '{parts[0]}.{parts[1]}'.",
                )
            referenced_cols.append(f"{parts[0]}.{parts[1]}.{parts[2]}")
        elif len(parts) == 2:
            qualifier, col_n = parts[0].lower(), parts[1].lower()
            if qualifier in collector.subquery_aliases:
                continue
            mapped = alias_to_fq.get(qualifier)
            if mapped is None:
                raise GeneratedSQLValidationError(
                    "unknown_table",
                    f"Column qualifier '{parts[0]}' does not match any referenced table or CTE.",
                )
            if mapped.startswith("__cte__."):
                continue
            if col_n not in cols_by_fq.get(mapped, set()):
                raise GeneratedSQLValidationError(
                    "unknown_column",
                    f"Column '{parts[1]}' does not exist on '{mapped}'.",
                )
            referenced_cols.append(f"{mapped}.{parts[1]}")
        elif len(parts) == 1:
            col_n = parts[0].lower()
            if col_n in collector.select_aliases or not resolved_tables:
                continue
            if col_n in collector.cte_output_cols or collector.cte_has_star:
                continue
            matching_tbls = [fq for fq in resolved_tables if col_n in cols_by_fq.get(fq.lower(), set())]
            if not matching_tbls:
                raise GeneratedSQLValidationError(
                    "unknown_column",
                    f"Referenced column '{parts[0]}' does not exist on any selected table.",
                )
            if len(matching_tbls) > 1:
                raise GeneratedSQLValidationError(
                    "ambiguous_column",
                    f"Column '{parts[0]}' is ambiguous across tables: {', '.join(matching_tbls)}.",
                )
            referenced_cols.append(f"{matching_tbls[0]}.{parts[0]}")

    return ValidatedGeneratedSQL(
        validated_sql=validated,
        referenced_tables=resolved_tables,
        referenced_columns=list(dict.fromkeys(referenced_cols)),
    )
