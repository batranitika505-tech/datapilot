from collections import defaultdict
from dataclasses import dataclass
from typing import Any
import uuid

from pglast import ast, parse_sql
from pglast.visitors import Skip, Visitor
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


class _ExprWalker(Visitor):
    """
    Walks an expression subtree (without descending into nested SelectStmt nodes,
    which are resolved in their own lexical scope) to collect ColumnRef and SubLink nodes.
    """

    def __init__(self) -> None:
        super().__init__()
        self.column_refs: list[tuple[str, ...]] = []
        self.sublinks: list[ast.SelectStmt] = []

    def visit_SelectStmt(self, ancestors, node):
        # Nested SelectStmt belongs to a SubLink; do not walk its inner ColumnRefs here.
        return Skip

    def visit_SubLink(self, ancestors, node):
        sub = getattr(node, "subselect", None)
        if isinstance(sub, ast.SelectStmt):
            self.sublinks.append(sub)
        return Skip

    def visit_ColumnRef(self, ancestors, node):
        parts: list[str] = []
        for field in getattr(node, "fields", None) or ():
            if isinstance(field, ast.String) and field.sval:
                parts.append(str(field.sval))
            elif isinstance(field, ast.A_Star):
                parts.append("*")
        if parts:
            self.column_refs.append(tuple(parts))


def _collect_expr(node: Any) -> tuple[list[tuple[str, ...]], list[ast.SelectStmt]]:
    if node is None:
        return [], []
    walker = _ExprWalker()
    walker(node)
    return walker.column_refs, walker.sublinks


def _infer_target_output_name(target: ast.ResTarget) -> str | None:
    if getattr(target, "name", None):
        return str(target.name).lower()
    val = getattr(target, "val", None)
    if isinstance(val, ast.ColumnRef):
        fields = getattr(val, "fields", None) or ()
        if fields and isinstance(fields[-1], ast.String) and fields[-1].sval:
            return str(fields[-1].sval).lower()
    if isinstance(val, ast.FuncCall):
        parts = [
            p.sval.lower()
            for p in (getattr(val, "funcname", None) or ())
            if isinstance(p, ast.String) and p.sval
        ]
        if parts:
            return parts[-1]
    if isinstance(val, ast.TypeCast):
        arg = getattr(val, "arg", None)
        if isinstance(arg, ast.ColumnRef):
            fields = getattr(arg, "fields", None) or ()
            if fields and isinstance(fields[-1], ast.String) and fields[-1].sval:
                return str(fields[-1].sval).lower()
    return None


def _validate_column_ref(
    parts: tuple[str, ...],
    *,
    local_sources: dict[str, set[str] | None],
    source_fq_map: dict[str, str],
    outer_sources: dict[str, set[str] | None],
    cols_by_fq: dict[str, set[str]],
    select_aliases: set[str],
    referenced_cols: list[str],
) -> None:
    if not parts or parts[-1] == "*":
        return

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
        return

    if len(parts) == 2:
        qualifier, col_n = parts[0].lower(), parts[1].lower()
        if qualifier in local_sources:
            src_cols = local_sources[qualifier]
        elif qualifier in outer_sources:
            src_cols = outer_sources[qualifier]
        else:
            raise GeneratedSQLValidationError(
                "unknown_table",
                f"Column qualifier '{parts[0]}' does not match any referenced table, CTE, or subquery.",
            )

        if src_cols is not None and col_n not in src_cols:
            target_label = source_fq_map.get(qualifier, parts[0])
            raise GeneratedSQLValidationError(
                "unknown_column",
                f"Column '{parts[1]}' does not exist on '{target_label}'.",
            )
        target_label = source_fq_map.get(qualifier, parts[0])
        referenced_cols.append(f"{target_label}.{parts[1]}")
        return

    if len(parts) == 1:
        col_n = parts[0].lower()
        if col_n in select_aliases:
            return
        if not local_sources and not outer_sources:
            return

        known_matches = [
            src_name
            for src_name, src_cols in local_sources.items()
            if src_cols is not None and col_n in src_cols
        ]
        # Deduplicate aliases pointing to the same underlying table/CTE/subquery instance
        unique_targets = {source_fq_map.get(m, m) for m in known_matches}
        if len(unique_targets) > 1:
            raise GeneratedSQLValidationError(
                "ambiguous_column",
                f"Column '{parts[0]}' is ambiguous across sources: {', '.join(sorted(unique_targets))}.",
            )
        if len(unique_targets) == 1:
            target = next(iter(unique_targets))
            referenced_cols.append(f"{target}.{parts[0]}")
            return

        # If any local source has an unknown projection (None), conservatively allow
        if any(src_cols is None for src_cols in local_sources.values()):
            return

        # Check outer correlated scope before rejecting
        outer_matches = [
            src_name
            for src_name, src_cols in outer_sources.items()
            if src_cols is not None and col_n in src_cols
        ]
        if len(outer_matches) == 1:
            target = outer_matches[0]
            referenced_cols.append(f"{target}.{parts[0]}")
            return
        if len(outer_matches) > 1:
            raise GeneratedSQLValidationError(
                "ambiguous_column",
                f"Column '{parts[0]}' is ambiguous across outer sources.",
            )
        if any(src_cols is None for src_cols in outer_sources.values()):
            return

        raise GeneratedSQLValidationError(
            "unknown_column",
            f"Referenced column '{parts[0]}' does not exist on any selected table, CTE, or subquery.",
        )


def _resolve_select_stmt(
    stmt: ast.SelectStmt,
    *,
    outer_ctes: dict[str, set[str] | None],
    outer_sources: dict[str, set[str] | None],
    by_fq: dict[str, DiscoveredTable],
    by_short: dict[str, list[DiscoveredTable]],
    cols_by_fq: dict[str, set[str]],
    resolved_tables: list[str],
    referenced_cols: list[str],
) -> set[str] | None:
    local_ctes = dict(outer_ctes)

    # 1. Resolve WITH CTEs in order (supports chained CTEs)
    with_clause = getattr(stmt, "withClause", None)
    if with_clause is not None:
        for cte in getattr(with_clause, "ctes", None) or ():
            if not isinstance(cte, ast.CommonTableExpr):
                continue
            cte_name = str(cte.ctename).lower() if getattr(cte, "ctename", None) else ""
            cte_query = getattr(cte, "ctequery", None)
            cte_cols: set[str] | None = None
            if isinstance(cte_query, ast.SelectStmt):
                cte_cols = _resolve_select_stmt(
                    cte_query,
                    outer_ctes=local_ctes,
                    outer_sources=outer_sources,
                    by_fq=by_fq,
                    by_short=by_short,
                    cols_by_fq=cols_by_fq,
                    resolved_tables=resolved_tables,
                    referenced_cols=referenced_cols,
                )
            alias_cols = [
                str(c.sval).lower()
                for c in (getattr(cte, "aliascolnames", None) or ())
                if isinstance(c, ast.String) and c.sval
            ]
            if alias_cols:
                cte_cols = set(alias_cols)
            if cte_name:
                local_ctes[cte_name] = cte_cols

    # 2. Handle set operations (UNION / INTERSECT / EXCEPT)
    if getattr(stmt, "larg", None) is not None and getattr(stmt, "rarg", None) is not None:
        larg_cols = _resolve_select_stmt(
            stmt.larg,
            outer_ctes=local_ctes,
            outer_sources=outer_sources,
            by_fq=by_fq,
            by_short=by_short,
            cols_by_fq=cols_by_fq,
            resolved_tables=resolved_tables,
            referenced_cols=referenced_cols,
        )
        _resolve_select_stmt(
            stmt.rarg,
            outer_ctes=local_ctes,
            outer_sources=outer_sources,
            by_fq=by_fq,
            by_short=by_short,
            cols_by_fq=cols_by_fq,
            resolved_tables=resolved_tables,
            referenced_cols=referenced_cols,
        )
        return larg_cols

    # 3. Resolve FROM clause (tables, CTE references, derived subqueries, joins)
    local_sources: dict[str, set[str] | None] = {}
    source_fq_map: dict[str, str] = {}
    join_qual_nodes: list[Any] = []

    def _walk_from(node: Any) -> None:
        if node is None:
            return
        if isinstance(node, ast.RangeVar):
            schema_name = str(node.schemaname) if getattr(node, "schemaname", None) else None
            rel_name = str(node.relname) if getattr(node, "relname", None) else ""
            alias_node = getattr(node, "alias", None)
            alias_name = (
                str(alias_node.aliasname).lower()
                if alias_node and getattr(alias_node, "aliasname", None)
                else None
            )
            rel_l = rel_name.lower()
            if not rel_l:
                return

            if schema_name is None and rel_l in local_ctes:
                cte_cols = local_ctes[rel_l]
                key = alias_name or rel_l
                local_sources[key] = cte_cols
                source_fq_map[key] = f"cte.{rel_l}"
                return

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
            tbl_cols = cols_by_fq.get(fq_actual.lower(), set())
            key = alias_name or rel_l
            local_sources[key] = tbl_cols
            source_fq_map[key] = fq_actual
            return

        if isinstance(node, ast.RangeSubselect):
            subquery = getattr(node, "subquery", None)
            alias_node = getattr(node, "alias", None)
            alias_name = (
                str(alias_node.aliasname).lower()
                if alias_node and getattr(alias_node, "aliasname", None)
                else "__subquery__"
            )
            sub_cols: set[str] | None = None
            if isinstance(subquery, ast.SelectStmt):
                sub_cols = _resolve_select_stmt(
                    subquery,
                    outer_ctes=local_ctes,
                    outer_sources=outer_sources,
                    by_fq=by_fq,
                    by_short=by_short,
                    cols_by_fq=cols_by_fq,
                    resolved_tables=resolved_tables,
                    referenced_cols=referenced_cols,
                )
            col_aliases = [
                str(c.sval).lower()
                for c in (getattr(alias_node, "colnames", None) or ())
                if isinstance(c, ast.String) and c.sval
            ] if alias_node else []
            if col_aliases:
                sub_cols = set(col_aliases)
            local_sources[alias_name] = sub_cols
            source_fq_map[alias_name] = alias_name
            return

        if isinstance(node, ast.JoinExpr):
            _walk_from(getattr(node, "larg", None))
            _walk_from(getattr(node, "rarg", None))
            if getattr(node, "quals", None) is not None:
                join_qual_nodes.append(node.quals)

    for from_item in getattr(stmt, "fromClause", None) or ():
        _walk_from(from_item)

    # 4. Validate targetList & compute projected columns
    projected_cols: set[str] | None = set()
    select_aliases: set[str] = set()
    target_list = getattr(stmt, "targetList", None) or ()

    for target in target_list:
        if isinstance(target, ast.ResTarget) and getattr(target, "name", None):
            select_aliases.add(str(target.name).lower())

    merged_outer_for_sublinks = {**outer_sources, **local_sources}

    for target in target_list:
        if not isinstance(target, ast.ResTarget):
            continue
        val = getattr(target, "val", None)
        if isinstance(val, ast.ColumnRef):
            fields = getattr(val, "fields", None) or ()
            if fields and isinstance(fields[-1], ast.A_Star):
                if len(fields) == 1:
                    if not local_sources or any(c is None for c in local_sources.values()):
                        projected_cols = None
                    elif projected_cols is not None:
                        for cset in local_sources.values():
                            if cset is not None:
                                projected_cols.update(cset)
                elif len(fields) == 2 and isinstance(fields[0], ast.String) and fields[0].sval:
                    qual = str(fields[0].sval).lower()
                    if qual not in local_sources:
                        raise GeneratedSQLValidationError(
                            "unknown_table",
                            f"Wildcard qualifier '{fields[0].sval}' does not match any referenced table, CTE, or subquery.",
                        )
                    src_cols = local_sources[qual]
                    if src_cols is None:
                        projected_cols = None
                    elif projected_cols is not None:
                        projected_cols.update(src_cols)
                else:
                    projected_cols = None
                continue

        col_refs, sublinks = _collect_expr(val)
        for cref in col_refs:
            _validate_column_ref(
                cref,
                local_sources=local_sources,
                source_fq_map=source_fq_map,
                outer_sources=outer_sources,
                cols_by_fq=cols_by_fq,
                select_aliases=set(),
                referenced_cols=referenced_cols,
            )
        for sub in sublinks:
            _resolve_select_stmt(
                sub,
                outer_ctes=local_ctes,
                outer_sources=merged_outer_for_sublinks,
                by_fq=by_fq,
                by_short=by_short,
                cols_by_fq=cols_by_fq,
                resolved_tables=resolved_tables,
                referenced_cols=referenced_cols,
            )

        out_name = _infer_target_output_name(target)
        if out_name is None:
            projected_cols = None
        elif projected_cols is not None:
            projected_cols.add(out_name)

    # 5. Validate JOIN ON, WHERE, GROUP BY, HAVING, ORDER BY, DISTINCT ON expressions
    clause_nodes = list(join_qual_nodes)
    for attr in ("whereClause", "groupClause", "havingClause", "sortClause", "distinctClause"):
        node = getattr(stmt, attr, None)
        if node is not None:
            if isinstance(node, (list, tuple)):
                clause_nodes.extend(node)
            else:
                clause_nodes.append(node)

    for clause_node in clause_nodes:
        col_refs, sublinks = _collect_expr(clause_node)
        for cref in col_refs:
            _validate_column_ref(
                cref,
                local_sources=local_sources,
                source_fq_map=source_fq_map,
                outer_sources=outer_sources,
                cols_by_fq=cols_by_fq,
                select_aliases=select_aliases,
                referenced_cols=referenced_cols,
            )
        for sub in sublinks:
            _resolve_select_stmt(
                sub,
                outer_ctes=local_ctes,
                outer_sources=merged_outer_for_sublinks,
                by_fq=by_fq,
                by_short=by_short,
                cols_by_fq=cols_by_fq,
                resolved_tables=resolved_tables,
                referenced_cols=referenced_cols,
            )

    return projected_cols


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
    2. Scope-aware pglast AST inspection of referenced schemas, tables, CTEs,
       derived subqueries, wildcards, and columns against discovered metadata.
    """
    validated = validate_read_only_sql(sql_text, parameters=parameters)
    stmt = parse_sql(validated.sql)[0].stmt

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

    cols_by_fq: dict[str, set[str]] = {
        f"{t.schema_name}.{t.table_name}".lower(): {c.column_name.lower() for c in t.columns}
        for t in discovered_tables
    }

    resolved_tables: list[str] = []
    referenced_cols: list[str] = []

    if isinstance(stmt, ast.SelectStmt):
        _resolve_select_stmt(
            stmt,
            outer_ctes={},
            outer_sources={},
            by_fq=by_fq,
            by_short=by_short,
            cols_by_fq=cols_by_fq,
            resolved_tables=resolved_tables,
            referenced_cols=referenced_cols,
        )

    return ValidatedGeneratedSQL(
        validated_sql=validated,
        referenced_tables=resolved_tables,
        referenced_columns=list(dict.fromkeys(referenced_cols)),
    )
