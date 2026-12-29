from dataclasses import dataclass

from pglast import ast, parse_sql
from pglast.parser import ParseError
from pglast.visitors import Visitor

from app.config import settings

BLOCKED_FUNCTIONS = frozenset(
    {
        # Sleep / DoS
        "pg_sleep",
        "pg_sleep_for",
        "pg_sleep_until",
        # Filesystem / large object / external network access / dynamic SQL helpers
        "pg_read_file",
        "pg_read_file_old",
        "pg_read_binary_file",
        "pg_stat_file",
        "pg_ls_dir",
        "pg_ls_logdir",
        "pg_ls_waldir",
        "pg_ls_tmpdir",
        "pg_ls_archive_statusdir",
        "pg_ls_logicalmapdir",
        "pg_ls_logicalsnapdir",
        "pg_ls_replslotdir",
        "pg_execute_server_program",
        "pg_import_system_collations",
        "query_to_xml",
        "query_to_xml_and_xmlschema",
        "table_to_xml",
        "query_to_json",
        "lo_import",
        "lo_export",
        "lo_create",
        "lo_unlink",
        "lo_put",
        "lo_get",
        "dblink",
        "dblink_exec",
        "dblink_connect",
        "dblink_connect_u",
        # Advisory locks
        "pg_advisory_lock",
        "pg_advisory_lock_shared",
        "pg_try_advisory_lock",
        "pg_try_advisory_lock_shared",
        "pg_advisory_xact_lock",
        "pg_advisory_xact_lock_shared",
        "pg_try_advisory_xact_lock",
        "pg_try_advisory_xact_lock_shared",
        "pg_advisory_unlock",
        "pg_advisory_unlock_shared",
        "pg_advisory_unlock_all",
        # Session / server control
        "set_config",
        "pg_reload_conf",
        "pg_rotate_logfile",
        "pg_terminate_backend",
        "pg_cancel_backend",
        # Sequence state mutation
        "nextval",
        "setval",
    }
)

_DISALLOWED_NESTED_STMT_TYPES = tuple(
    t
    for t in (
        getattr(ast, "InsertStmt", None),
        getattr(ast, "UpdateStmt", None),
        getattr(ast, "DeleteStmt", None),
        getattr(ast, "MergeStmt", None),
        getattr(ast, "CreateTableAsStmt", None),
        getattr(ast, "CreateStmt", None),
        getattr(ast, "DropStmt", None),
        getattr(ast, "AlterTableStmt", None),
        getattr(ast, "TruncateStmt", None),
        getattr(ast, "CopyStmt", None),
        getattr(ast, "GrantStmt", None),
        getattr(ast, "CallStmt", None),
        getattr(ast, "DoStmt", None),
        getattr(ast, "TransactionStmt", None),
        getattr(ast, "VariableSetStmt", None),
    )
    if t is not None
)


class SQLValidationError(Exception):
    """Raised when SQL fails structural, syntactic, or security validation."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


@dataclass(frozen=True)
class ValidatedSQL:
    sql: str
    statement_type: str = "SELECT"


class _SelectASTValidator(Visitor):
    """Walks the parsed SelectStmt AST to reject unsafe nested constructs and functions."""

    def visit(self, ancestors, node):
        if isinstance(node, _DISALLOWED_NESTED_STMT_TYPES):
            raise SQLValidationError(
                "unsupported_sql",
                f"Disallowed nested SQL statement: {type(node).__name__}. Only read-only SELECT queries are permitted.",
            )

        if isinstance(node, ast.SelectStmt):
            if getattr(node, "intoClause", None) is not None:
                raise SQLValidationError(
                    "unsupported_sql",
                    "SELECT INTO is not permitted. Only read-only SELECT queries are permitted.",
                )
            if getattr(node, "lockingClause", None):
                raise SQLValidationError(
                    "unsupported_sql",
                    "Row-locking clauses (FOR UPDATE / FOR SHARE) are not permitted.",
                )

        if isinstance(node, ast.FuncCall):
            parts = [
                p.sval.lower()
                for p in (node.funcname or ())
                if isinstance(p, ast.String) and p.sval
            ]
            if parts:
                func_name = parts[-1]
                if func_name in BLOCKED_FUNCTIONS:
                    raise SQLValidationError(
                        "blocked_function",
                        f"Function '{func_name}' is not permitted in analytical queries.",
                    )


def validate_read_only_sql(
    sql_text: str,
    max_length: int | None = None,
) -> ValidatedSQL:
    """
    Parse and structurally validate a PostgreSQL query using libpg_query (pglast).

    Allows only a single read-only SELECT statement (including CTEs, JOINs, subqueries,
    and set operations). Rejects multiple statements, DDL/DML, data-modifying CTEs,
    SELECT INTO, locking clauses, and blocked system/sleep/mutation functions.
    """
    if not isinstance(sql_text, str) or not sql_text.strip():
        raise SQLValidationError("empty_sql", "SQL query must not be empty.")

    limit = max_length if max_length is not None else settings.QUERY_MAX_SQL_LENGTH
    if len(sql_text) > limit:
        raise SQLValidationError(
            "sql_too_long",
            f"SQL query exceeds maximum allowed length of {limit} characters.",
        )

    try:
        stmts = parse_sql(sql_text)
    except ParseError as exc:
        raise SQLValidationError("sql_syntax_error", f"SQL syntax error: {exc}") from exc

    if not stmts:
        raise SQLValidationError("empty_sql", "SQL query must not be empty.")

    if len(stmts) > 1:
        raise SQLValidationError(
            "multiple_statements",
            "Multiple SQL statements are not permitted. Submit a single SELECT query.",
        )

    root_stmt = stmts[0].stmt
    if not isinstance(root_stmt, ast.SelectStmt):
        raise SQLValidationError(
            "unsupported_sql",
            f"Statement type '{type(root_stmt).__name__}' is not permitted. Only read-only SELECT queries are allowed.",
        )

    _SelectASTValidator()(root_stmt)

    return ValidatedSQL(sql=sql_text.strip().rstrip(";").strip(), statement_type="SELECT")
