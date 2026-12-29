from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import math
import re
from typing import Any

_NUMERIC_PG_TYPES = frozenset(
    {
        "int2",
        "int4",
        "int8",
        "smallint",
        "integer",
        "bigint",
        "float4",
        "float8",
        "real",
        "double precision",
        "numeric",
        "decimal",
    }
)

_TEMPORAL_PG_TYPES = frozenset(
    {
        "date",
        "timestamp",
        "timestamptz",
        "timestamp without time zone",
        "timestamp with time zone",
    }
)

_BOOLEAN_PG_TYPES = frozenset({"bool", "boolean"})
_IDENTIFIER_PG_TYPES = frozenset({"uuid"})
_UNSUPPORTED_PG_TYPES = frozenset({"json", "jsonb", "bytea", "xml"})

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?$"
)
_NUMERIC_STR_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
_AGG_COL_RE = re.compile(
    r"(?:^|_)(count|cnt|sum|total|avg|mean|min|max|pct|percent|rate)(?:$|_)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ColumnInterpretation:
    name: str
    index: int
    raw_data_type: str | None
    semantic_role: str  # numeric | temporal | categorical | identifier | free_text | boolean | unsupported
    non_null_count: int
    null_count: int
    distinct_count: int
    is_all_unique: bool
    is_aggregated_name: bool

    @property
    def is_numeric(self) -> bool:
        return self.semantic_role == "numeric"

    @property
    def is_temporal(self) -> bool:
        return self.semantic_role == "temporal"

    @property
    def is_categorical(self) -> bool:
        return self.semantic_role == "categorical"


@dataclass(frozen=True)
class ResultInterpretation:
    row_count: int
    column_count: int
    columns: list[ColumnInterpretation]
    numeric_columns: list[ColumnInterpretation]
    temporal_columns: list[ColumnInterpretation]
    categorical_columns: list[ColumnInterpretation]
    chartable: bool
    reason: str


def parse_finite_float(val: Any, raw_data_type: str | None = None) -> float | None:
    """Conservatively parse a value into a finite float without converting booleans or NaN/Inf."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return f if math.isfinite(f) else None
    if isinstance(val, Decimal):
        f = float(val)
        return f if math.isfinite(f) else None
    if isinstance(val, str):
        dtype_l = (raw_data_type or "").lower()
        s = val.strip()
        if not s:
            return None
        if dtype_l in _NUMERIC_PG_TYPES or (not dtype_l and _NUMERIC_STR_RE.match(s)):
            try:
                f = float(Decimal(s))
                return f if math.isfinite(f) else None
            except (InvalidOperation, ValueError):
                return None
    return None


def parse_temporal_value(
    val: Any, raw_data_type: str | None = None
) -> tuple[float, str] | None:
    """
    Parse a date/datetime or ISO-8601 string into (utc_epoch_seconds_for_sorting, display_label).
    Does not silently reinterpret timezone labels in the display string.
    """
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, datetime):
        dt = val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
        return dt.timestamp(), val.isoformat()
    if isinstance(val, date):
        dt = datetime(val.year, val.month, val.day, tzinfo=timezone.utc)
        return dt.timestamp(), val.isoformat()
    if isinstance(val, str):
        s = val.strip()
        dtype_l = (raw_data_type or "").lower()
        if not s:
            return None
        if dtype_l in _TEMPORAL_PG_TYPES or _ISO_DATE_RE.match(s) or _ISO_DATETIME_RE.match(s):
            norm = s[:-1] + "+00:00" if s.endswith("Z") else s
            try:
                parsed = datetime.fromisoformat(norm)
            except ValueError:
                return None
            dt = parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
            return dt.timestamp(), s
    return None


def _is_likely_identifier(
    col_name: str,
    raw_data_type: str | None,
    non_null_vals: list[Any],
    distinct_count: int,
) -> bool:
    dtype_l = (raw_data_type or "").lower()
    if dtype_l in _IDENTIFIER_PG_TYPES:
        return True
    name_l = col_name.lower()
    is_all_unique = len(non_null_vals) > 0 and distinct_count == len(non_null_vals)
    if (name_l == "id" or name_l.endswith("_id")) and is_all_unique and len(non_null_vals) >= 3:
        return True
    return False


def interpret_query_result(
    columns: list[dict[str, Any]],
    rows: list[list[Any]],
) -> ResultInterpretation:
    """Classify query result columns and assess overall chartability."""
    row_count = len(rows)
    col_count = len(columns)

    if row_count == 0 or col_count == 0:
        return ResultInterpretation(
            row_count=row_count,
            column_count=col_count,
            columns=[],
            numeric_columns=[],
            temporal_columns=[],
            categorical_columns=[],
            chartable=False,
            reason="Query returned no rows." if row_count == 0 else "Query returned no columns.",
        )

    interpreted: list[ColumnInterpretation] = []
    for idx, col_meta in enumerate(columns):
        name = str(col_meta.get("name") or f"col_{idx}")
        raw_dtype = col_meta.get("data_type")
        dtype_l = (str(raw_dtype).lower() if raw_dtype is not None else "").strip()

        col_vals = [row[idx] if idx < len(row) else None for row in rows]
        non_null_vals = [v for v in col_vals if v is not None]
        null_count = len(col_vals) - len(non_null_vals)
        non_null_count = len(non_null_vals)

        distinct_keys: set[str] = set()
        for v in non_null_vals:
            try:
                distinct_keys.add(f"{type(v).__name__}:{v}")
            except Exception:
                distinct_keys.add(repr(v))
        distinct_count = len(distinct_keys)
        is_all_unique = non_null_count > 0 and distinct_count == non_null_count
        is_agg = bool(_AGG_COL_RE.search(name))

        # Determine semantic role
        if dtype_l in _UNSUPPORTED_PG_TYPES:
            role = "unsupported"
        elif dtype_l in _BOOLEAN_PG_TYPES or (
            non_null_count > 0 and all(isinstance(v, bool) for v in non_null_vals)
        ):
            role = "boolean"
        elif dtype_l in _IDENTIFIER_PG_TYPES:
            role = "identifier"
        elif dtype_l in _TEMPORAL_PG_TYPES:
            role = "temporal"
        elif dtype_l in _NUMERIC_PG_TYPES:
            if _is_likely_identifier(name, raw_dtype, non_null_vals, distinct_count):
                role = "identifier"
            else:
                role = "numeric"
        else:
            # Conservative value inspection when data_type is text/unknown
            if non_null_count == 0:
                role = "unsupported"
            elif all(parse_temporal_value(v, raw_dtype) is not None for v in non_null_vals):
                role = "temporal"
            elif not dtype_l and all(
                parse_finite_float(v, raw_dtype) is not None for v in non_null_vals
            ):
                role = (
                    "identifier"
                    if _is_likely_identifier(name, raw_dtype, non_null_vals, distinct_count)
                    else "numeric"
                )
            elif _is_likely_identifier(name, raw_dtype, non_null_vals, distinct_count):
                role = "identifier"
            else:
                str_lens = [len(str(v)) for v in non_null_vals]
                avg_len = sum(str_lens) / len(str_lens)
                if avg_len > 60 and distinct_count / non_null_count > 0.8:
                    role = "free_text"
                else:
                    role = "categorical"

        interpreted.append(
            ColumnInterpretation(
                name=name,
                index=idx,
                raw_data_type=raw_dtype,
                semantic_role=role,
                non_null_count=non_null_count,
                null_count=null_count,
                distinct_count=distinct_count,
                is_all_unique=is_all_unique,
                is_aggregated_name=is_agg,
            )
        )

    numeric_cols = [c for c in interpreted if c.is_numeric]
    temporal_cols = [c for c in interpreted if c.is_temporal]
    categorical_cols = [c for c in interpreted if c.is_categorical]

    if row_count == 1:
        return ResultInterpretation(
            row_count=row_count,
            column_count=col_count,
            columns=interpreted,
            numeric_columns=numeric_cols,
            temporal_columns=temporal_cols,
            categorical_columns=categorical_cols,
            chartable=False,
            reason="Single-row or scalar result is best presented as a table.",
        )

    chartable = bool(
        (temporal_cols and numeric_cols)
        or (categorical_cols and numeric_cols)
        or (len(numeric_cols) >= 2 and row_count >= 3)
        or (len(numeric_cols) == 1 and row_count >= 3)
    )
    reason = (
        "Result structure supports deterministic visualization."
        if chartable
        else "Result columns do not form a suitable chart structure; displaying table."
    )

    return ResultInterpretation(
        row_count=row_count,
        column_count=col_count,
        columns=interpreted,
        numeric_columns=numeric_cols,
        temporal_columns=temporal_cols,
        categorical_columns=categorical_cols,
        chartable=chartable,
        reason=reason,
    )
