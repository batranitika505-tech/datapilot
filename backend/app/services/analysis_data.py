from dataclasses import dataclass, field
from typing import Any
import uuid

import pandas as pd
from sqlalchemy.orm import Session

from app.models.query_execution import QueryExecution
from app.services.analysis_validation import AnalysisValidationError, validate_dataframe_bounds


@dataclass(frozen=True)
class PreparedAnalysisData:
    df: pd.DataFrame
    query_execution_id: uuid.UUID | None = None
    connection_id: uuid.UUID | None = None
    limitations: list[str] = field(default_factory=list)


def load_analysis_dataframe(
    db: Session,
    *,
    query_execution_id: uuid.UUID | None = None,
    columns: list[str] | None = None,
    rows: list[list[Any]] | None = None,
) -> PreparedAnalysisData:
    """
    Build a bounded DataFrame from either a persisted Phase 5/7 QueryExecution
    or an explicit validated columns/rows payload.
    """
    limitations: list[str] = []
    conn_id: uuid.UUID | None = None

    if query_execution_id is not None:
        qe = db.get(QueryExecution, query_execution_id)
        if qe is None:
            raise AnalysisValidationError("query_not_found", "Referenced query execution was not found.")
        if qe.status != "completed":
            raise AnalysisValidationError(
                "query_not_completed",
                f"Referenced query execution has status '{qe.status}' and cannot be analyzed.",
            )
        col_meta = qe.result_columns_json or []
        col_names = [str(c["name"]) if isinstance(c, dict) else str(c) for c in col_meta]
        raw_rows = qe.result_rows_json or []
        conn_id = qe.connection_id
        if qe.truncated:
            limitations.append(
                "Source SQL result was truncated at query execution limits; analysis covers returned rows only."
            )
    else:
        col_names = list(columns or [])
        raw_rows = list(rows or [])

    if not col_names:
        raise AnalysisValidationError("empty_schema", "No columns provided for statistical analysis.")

    if len(set(col_names)) != len(col_names):
        raise AnalysisValidationError("duplicate_columns", "Duplicate column names are not permitted.")

    df = pd.DataFrame(raw_rows, columns=col_names)
    validate_dataframe_bounds(df)
    return PreparedAnalysisData(
        df=df,
        query_execution_id=query_execution_id,
        connection_id=conn_id,
        limitations=limitations,
    )
