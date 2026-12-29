import csv
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
from typing import Sequence
import uuid

MAX_PG_IDENTIFIER_BYTES = 63
MAX_TABLE_BASE_BYTES = 52  # Leaves room for _v{N} suffix

RESERVED_SQL_KEYWORDS = frozenset(
    {
        "all", "analyse", "analyze", "and", "any", "array", "as", "asc",
        "asymmetric", "authorization", "between", "binary", "both", "case",
        "cast", "check", "collate", "column", "concurrently", "constraint",
        "create", "cross", "current_catalog", "current_date", "current_role",
        "current_schema", "current_time", "current_timestamp", "current_user",
        "date", "default", "deferrable", "desc", "distinct", "do", "else",
        "end", "except", "false", "fetch", "for", "foreign", "freeze", "from",
        "full", "grant", "group", "having", "ilike", "in", "index", "initially",
        "inner", "insert", "intersect", "into", "is", "isnull", "join", "key",
        "leading", "left", "like", "limit", "localtime", "localtimestamp",
        "natural", "not", "notnull", "null", "offset", "on", "only", "or",
        "order", "outer", "overlaps", "placing", "primary", "references",
        "returning", "right", "schema", "select", "session_user", "similar",
        "some", "symmetric", "table", "tablesample", "then", "time",
        "timestamp", "to", "trailing", "true", "type", "union", "unique",
        "update", "user", "using", "values", "variadic", "verbose", "when",
        "where", "window", "with",
    }
)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_INT32_MIN = -2147483648
_INT32_MAX = 2147483647
_INT64_MIN = -9223372036854775808
_INT64_MAX = 9223372036854775807


def _truncate_utf8_bytes(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore").rstrip("_")


def _sanitize_identifier(raw: str, fallback: str, leading_digit_prefix: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_]+", "_", raw.strip().lower())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        cleaned = fallback
    if cleaned and cleaned[0].isdigit():
        cleaned = f"{leading_digit_prefix}{cleaned}"
    return cleaned


def normalize_table_base_name(filename: str) -> str:
    """Derive a safe, deterministic PostgreSQL table base name from a CSV filename."""
    stem = filename[:-4] if filename.lower().endswith(".csv") else filename
    base = _sanitize_identifier(stem, fallback="dataset", leading_digit_prefix="t_")
    if base in RESERVED_SQL_KEYWORDS:
        base = f"{base}_tbl"
    return _truncate_utf8_bytes(base, MAX_TABLE_BASE_BYTES)


def normalize_custom_table_name(table_name: str) -> str:
    """Normalize and validate a user-provided destination table name."""
    if not table_name or not table_name.strip():
        raise ValueError("Table name must not be blank.")
    cleaned = _sanitize_identifier(table_name, fallback="", leading_digit_prefix="t_")
    if not cleaned:
        raise ValueError("Table name must contain alphanumeric characters.")
    if cleaned in RESERVED_SQL_KEYWORDS:
        cleaned = f"{cleaned}_tbl"
    return _truncate_utf8_bytes(cleaned, MAX_PG_IDENTIFIER_BYTES)


def normalize_column_name(header: str, ordinal_position: int) -> str:
    """Normalize a single CSV header into a safe PostgreSQL column identifier."""
    cleaned = _sanitize_identifier(
        header,
        fallback=f"col_{ordinal_position}",
        leading_digit_prefix="c_",
    )
    if cleaned in RESERVED_SQL_KEYWORDS:
        cleaned = f"{cleaned}_col"
    return _truncate_utf8_bytes(cleaned, MAX_PG_IDENTIFIER_BYTES)


def normalize_column_names(headers: Sequence[str]) -> list[str]:
    """Normalize a list of CSV headers, deterministically resolving duplicates."""
    seen: dict[str, int] = {}
    result: list[str] = []

    for idx, header in enumerate(headers, start=1):
        base = normalize_column_name(str(header), idx)
        if base not in seen:
            seen[base] = 1
            result.append(base)
        else:
            count = seen[base] + 1
            while True:
                suffix = f"_{count}"
                max_base_bytes = MAX_PG_IDENTIFIER_BYTES - len(suffix.encode("utf-8"))
                candidate = f"{_truncate_utf8_bytes(base, max_base_bytes)}{suffix}"
                if candidate not in seen:
                    seen[base] = count
                    seen[candidate] = 1
                    result.append(candidate)
                    break
                count += 1

    return result


def _has_leading_zero_int_part(token: str) -> bool:
    """
    Detect numeric-looking identifiers with leading zeros (e.g. '00123', '07', '-007')
    that would lose formatting if cast to INTEGER/BIGINT/NUMERIC.
    Allows '0', '-0', '0.5', '-0.5'.
    """
    unsigned = token[1:] if token.startswith(("+", "-")) else token
    int_part = unsigned.split(".", 1)[0]
    return len(int_part) > 1 and int_part.startswith("0")


@dataclass
class _ColumnTypeTracker:
    original_name: str
    normalized_name: str
    ordinal_position: int
    has_nulls: bool = False
    non_null_count: int = 0
    sample_values: list[str] = field(default_factory=list)
    _seen_samples: set[str] = field(default_factory=set)

    can_bool: bool = True
    can_int32: bool = True
    can_int64: bool = True
    can_numeric: bool = True
    can_uuid: bool = True
    can_date: bool = True
    can_timestamp: bool = True
    can_timestamptz: bool = True
    leading_zero_warning: bool = False

    def observe(self, raw_value: str) -> None:
        stripped = raw_value.strip()
        if stripped == "":
            self.has_nulls = True
            return

        self.non_null_count += 1
        if len(self.sample_values) < 5 and stripped not in self._seen_samples:
            self._seen_samples.add(stripped)
            self.sample_values.append(stripped)

        if self.can_bool:
            if stripped.lower() not in ("true", "false"):
                self.can_bool = False

        if self.can_int32 or self.can_int64:
            if _has_leading_zero_int_part(stripped):
                self.can_int32 = False
                self.can_int64 = False
                self.can_numeric = False
                self.leading_zero_warning = True
            else:
                try:
                    val = int(stripped)
                    if not (_INT32_MIN <= val <= _INT32_MAX):
                        self.can_int32 = False
                    if not (_INT64_MIN <= val <= _INT64_MAX):
                        self.can_int64 = False
                except ValueError:
                    self.can_int32 = False
                    self.can_int64 = False

        if self.can_numeric:
            if _has_leading_zero_int_part(stripped):
                self.can_numeric = False
                self.leading_zero_warning = True
            else:
                try:
                    d = Decimal(stripped)
                    if not d.is_finite():
                        self.can_numeric = False
                except InvalidOperation:
                    self.can_numeric = False

        if self.can_uuid:
            try:
                uuid.UUID(stripped)
            except ValueError:
                self.can_uuid = False

        if self.can_date:
            if not _ISO_DATE_RE.match(stripped):
                self.can_date = False
            else:
                try:
                    date.fromisoformat(stripped)
                except ValueError:
                    self.can_date = False

        if self.can_timestamp or self.can_timestamptz:
            if _ISO_DATE_RE.match(stripped):
                self.can_timestamp = False
                self.can_timestamptz = False
            else:
                iso_str = stripped[:-1] + "+00:00" if stripped.endswith("Z") else stripped
                try:
                    dt = datetime.fromisoformat(iso_str)
                    if dt.tzinfo is None:
                        self.can_timestamptz = False
                    else:
                        self.can_timestamp = False
                except ValueError:
                    self.can_timestamp = False
                    self.can_timestamptz = False

    def inferred_type(self) -> str:
        if self.non_null_count == 0:
            return "TEXT"
        if self.can_bool:
            return "BOOLEAN"
        if self.can_int32:
            return "INTEGER"
        if self.can_int64:
            return "BIGINT"
        if self.can_numeric:
            return "NUMERIC"
        if self.can_uuid:
            return "UUID"
        if self.can_date:
            return "DATE"
        if self.can_timestamp:
            return "TIMESTAMP"
        if self.can_timestamptz:
            return "TIMESTAMPTZ"
        return "TEXT"


@dataclass(frozen=True)
class InferredColumnInfo:
    original_name: str
    normalized_name: str
    ordinal_position: int
    inferred_type: str
    nullable: bool
    sample_values: list[str]
    warnings: list[str]
    name_transformed: bool


@dataclass(frozen=True)
class InferredCSVSchema:
    total_rows: int
    total_columns: int
    columns: list[InferredColumnInfo]


def infer_csv_schema_from_path(csv_path: Path) -> InferredCSVSchema:
    """
    Stream a CSV file from disk in bounded memory to normalize headers,
    validate structural row integrity, and infer PostgreSQL column types.
    """
    try:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f, strict=True)
            try:
                headers = next(reader)
            except StopIteration:
                raise ValueError("CSV contains no data or column headers")

            if len(headers) == 0:
                raise ValueError("CSV must contain at least one column")

            normalized_names = normalize_column_names(headers)
            trackers = [
                _ColumnTypeTracker(
                    original_name=str(orig),
                    normalized_name=norm,
                    ordinal_position=idx,
                )
                for idx, (orig, norm) in enumerate(zip(headers, normalized_names), start=1)
            ]

            total_rows = 0
            expected_cols = len(headers)
            for row_num, row in enumerate(reader, start=2):
                if len(row) != expected_cols:
                    raise ValueError(
                        f"Malformed CSV at row {row_num}: expected {expected_cols} columns, got {len(row)}"
                    )
                total_rows += 1
                for tracker, val in zip(trackers, row):
                    tracker.observe(val)

    except UnicodeDecodeError as exc:
        raise ValueError("Invalid CSV character encoding") from exc
    except csv.Error as exc:
        raise ValueError("Invalid CSV format or quoting") from exc

    columns: list[InferredColumnInfo] = []
    for tracker in trackers:
        warnings: list[str] = []
        name_transformed = tracker.original_name != tracker.normalized_name
        if name_transformed:
            warnings.append(
                f"Column header '{tracker.original_name}' normalized to '{tracker.normalized_name}'."
            )
        if tracker.leading_zero_warning:
            warnings.append(
                "Leading zeros detected; preserved as TEXT to avoid losing identifier formatting."
            )
        if tracker.non_null_count == 0:
            warnings.append("All values are empty/NULL; defaulted to TEXT.")

        columns.append(
            InferredColumnInfo(
                original_name=tracker.original_name,
                normalized_name=tracker.normalized_name,
                ordinal_position=tracker.ordinal_position,
                inferred_type=tracker.inferred_type(),
                nullable=tracker.has_nulls or tracker.non_null_count == 0,
                sample_values=tracker.sample_values,
                warnings=warnings,
                name_transformed=name_transformed,
            )
        )

    return InferredCSVSchema(
        total_rows=total_rows,
        total_columns=len(columns),
        columns=columns,
    )
