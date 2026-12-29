from dataclasses import dataclass
from datetime import date, datetime
import json
import math
from typing import Any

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


MAX_QUERY_PARAMETERS = 50
MAX_QUERY_PARAMETERS_BYTES = 16 * 1024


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
    param_refs: tuple[tuple[int, int], ...] = ()


class _SelectASTValidator(Visitor):
    """Walks the parsed SelectStmt AST to reject unsafe nested constructs and functions."""

    def __init__(self) -> None:
        super().__init__()
        self.param_refs: list[tuple[int, int]] = []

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

        if isinstance(node, ast.ParamRef):
            number = getattr(node, "number", None)
            location = getattr(node, "location", None)
            if number is None or number <= 0 or location is None or location < 0:
                raise SQLValidationError(
                    "invalid_parameters",
                    "Only numbered positional parameters ($1, $2, ...) are permitted.",
                )
            self.param_refs.append((int(number), int(location)))


def _validate_parameter_values(
    parameters: list[Any] | tuple[Any, ...] | None,
) -> tuple[Any, ...]:
    if parameters is None:
        return ()
    if not isinstance(parameters, (list, tuple)):
        raise SQLValidationError(
            "invalid_parameters",
            "Query parameters must be provided as a list of scalar values.",
        )
    if len(parameters) > MAX_QUERY_PARAMETERS:
        raise SQLValidationError(
            "invalid_parameters",
            f"Too many query parameters (maximum {MAX_QUERY_PARAMETERS}).",
        )

    for idx, value in enumerate(parameters, start=1):
        if value is None or isinstance(value, (bool, int, str, date, datetime)):
            if isinstance(value, str) and "\x00" in value:
                raise SQLValidationError(
                    "invalid_parameters",
                    f"Parameter ${idx} contains an invalid NUL byte.",
                )
            continue
        if isinstance(value, float):
            if not math.isfinite(value):
                raise SQLValidationError(
                    "invalid_parameters",
                    f"Parameter ${idx} must be a finite number.",
                )
            continue
        raise SQLValidationError(
            "invalid_parameters",
            f"Parameter ${idx} has unsupported type '{type(value).__name__}'. Only scalar values are permitted.",
        )

    try:
        encoded = json.dumps(list(parameters), default=str).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise SQLValidationError(
            "invalid_parameters",
            "Query parameters could not be serialized safely.",
        ) from exc
    if len(encoded) > MAX_QUERY_PARAMETERS_BYTES:
        raise SQLValidationError(
            "invalid_parameters",
            f"Query parameters exceed maximum total size of {MAX_QUERY_PARAMETERS_BYTES} bytes.",
        )

    return tuple(parameters)


def prepare_psycopg_parameters(
    sql_text: str,
    param_refs: tuple[tuple[int, int], ...],
    parameters: list[Any] | tuple[Any, ...] | None,
) -> tuple[str, list[Any]]:
    """
    Convert PostgreSQL $1, $2, ... parameter placeholders at exact AST byte offsets
    into psycopg %s placeholders and return (exec_sql, ordered_exec_params).
    """
    if not param_refs:
        return sql_text, []

    params_tuple = _validate_parameter_values(parameters)
    sorted_asc = sorted(param_refs, key=lambda pair: pair[1])
    exec_params: list[Any] = []
    for num, _loc in sorted_asc:
        if num < 1 or num > len(params_tuple):
            raise SQLValidationError(
                "invalid_parameters",
                f"SQL references parameter ${num}, but only {len(params_tuple)} parameter(s) were provided.",
            )
        exec_params.append(params_tuple[num - 1])

    sql_bytes = bytearray(sql_text.encode("utf-8"))
    for num, loc in sorted(param_refs, key=lambda pair: pair[1], reverse=True):
        token = f"${num}".encode("utf-8")
        if sql_bytes[loc : loc + len(token)] != token:
            raise SQLValidationError(
                "invalid_parameters",
                f"Could not safely bind parameter ${num} at offset {loc}.",
            )
        sql_bytes[loc : loc + len(token)] = b"%s"

    return sql_bytes.decode("utf-8"), exec_params


def validate_read_only_sql(
    sql_text: str,
    max_length: int | None = None,
    parameters: list[Any] | tuple[Any, ...] | None = None,
) -> ValidatedSQL:
    """
    Parse and structurally validate a PostgreSQL query using libpg_query (pglast).

    Allows only a single read-only SELECT statement (including CTEs, JOINs, subqueries,
    and set operations). Rejects multiple statements, DDL/DML, data-modifying CTEs,
    SELECT INTO, locking clauses, and blocked system/sleep/mutation functions.
    """
    if not isinstance(sql_text, str) or not sql_text.strip():
        raise SQLValidationError("empty_sql", "SQL query must not be empty.")

    cleaned_sql = sql_text.strip().rstrip(";").strip()
    if not cleaned_sql:
        raise SQLValidationError("empty_sql", "SQL query must not be empty.")

    limit = max_length if max_length is not None else settings.QUERY_MAX_SQL_LENGTH
    if len(cleaned_sql) > limit:
        raise SQLValidationError(
            "sql_too_long",
            f"SQL query exceeds maximum allowed length of {limit} characters.",
        )

    validated_params = _validate_parameter_values(parameters)

    try:
        stmts = parse_sql(cleaned_sql)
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

    validator = _SelectASTValidator()
    validator(root_stmt)

    param_refs = tuple(validator.param_refs)
    if param_refs:
        referenced_nums = {num for num, _ in param_refs}
        max_num = max(referenced_nums)
        if max_num > len(validated_params):
            raise SQLValidationError(
                "invalid_parameters",
                f"SQL references parameter ${max_num}, but only {len(validated_params)} parameter(s) were provided.",
            )
        missing_or_unused = set(range(1, len(validated_params) + 1)) - referenced_nums
        if missing_or_unused:
            unused_str = ", ".join(f"${n}" for n in sorted(missing_or_unused))
            raise SQLValidationError(
                "invalid_parameters",
                f"Parameter(s) {unused_str} were provided but not referenced in SQL.",
            )
    elif validated_params:
        raise SQLValidationError(
            "invalid_parameters",
            "Query parameters were provided, but the SQL query contains no $N placeholders.",
        )

    return ValidatedSQL(
        sql=cleaned_sql,
        statement_type="SELECT",
        param_refs=param_refs,
    )
