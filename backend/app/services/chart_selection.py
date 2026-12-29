import json
import logging
import math
from typing import Any
from uuid import UUID

from app.schemas.visualization import (
    VisualizationAxis,
    VisualizationMethodology,
    VisualizationResponse,
    VisualizationSeries,
)
from app.services.result_interpretation import (
    ColumnInterpretation,
    ResultInterpretation,
    interpret_query_result,
    parse_finite_float,
    parse_temporal_value,
)

logger = logging.getLogger(__name__)

MAX_CHART_POINTS = 500
MAX_BAR_CATEGORIES = 20
MAX_HISTOGRAM_BINS = 15
MAX_CHART_SERIES = 3
MAX_CHART_PAYLOAD_BYTES = 128 * 1024


def _human_label(col_name: str) -> str:
    return col_name.replace("_", " ").strip().title() or col_name


def _select_compatible_series(
    numeric_cols: list[ColumnInterpretation],
) -> list[ColumnInterpretation]:
    return numeric_cols[:MAX_CHART_SERIES]


def _build_line_chart(
    interp: ResultInterpretation,
    rows: list[list[Any]],
    *,
    query_execution_id: UUID | None,
    title_hint: str | None,
    base_limitations: list[str],
) -> VisualizationResponse | None:
    t_col = interp.temporal_columns[0]
    y_cols = _select_compatible_series(interp.numeric_columns)
    if not y_cols:
        return None

    parsed_points: list[tuple[float, str, dict[str, Any]]] = []
    null_date_count = 0
    null_y_count = 0

    for row in rows:
        raw_t = row[t_col.index] if t_col.index < len(row) else None
        t_parsed = parse_temporal_value(raw_t, t_col.raw_data_type)
        if t_parsed is None:
            null_date_count += 1
            continue
        sort_ts, label = t_parsed
        point: dict[str, Any] = {t_col.name: label}
        has_any_y = False
        for yc in y_cols:
            raw_y = row[yc.index] if yc.index < len(row) else None
            y_val = parse_finite_float(raw_y, yc.raw_data_type)
            if y_val is not None:
                has_any_y = True
            else:
                null_y_count += 1
            point[yc.name] = y_val
        if has_any_y:
            parsed_points.append((sort_ts, label, point))

    distinct_ts = {p[0] for p in parsed_points}
    if len(parsed_points) < 2 or len(distinct_ts) < 2:
        return None

    parsed_points.sort(key=lambda item: item[0])
    point_limit_applied = False
    if len(parsed_points) > MAX_CHART_POINTS:
        parsed_points = parsed_points[:MAX_CHART_POINTS]
        point_limit_applied = True

    data = [p[2] for p in parsed_points]
    primary_y = y_cols[0]
    primary_vals = [d[primary_y.name] for d in data if d.get(primary_y.name) is not None]
    if not primary_vals:
        return None

    limitations = list(base_limitations)
    if null_date_count > 0:
        limitations.append(f"Excluded {null_date_count} row(s) with missing or invalid timestamps.")
    if null_y_count > 0:
        limitations.append("Missing numeric measurements are preserved as null gaps (not zero).")
    if point_limit_applied:
        limitations.append(
            f"Chart displays the first {MAX_CHART_POINTS} chronological points; full query results remain in the table."
        )

    first_val = primary_vals[0]
    last_val = primary_vals[-1]
    min_val = min(primary_vals)
    max_val = max(primary_vals)
    if last_val > first_val:
        direction = "higher at the end than at the start"
    elif last_val < first_val:
        direction = "lower at the end than at the start"
    else:
        direction = "unchanged between the start and end"

    pattern_summary = (
        f"Across {len(data)} chronological points, {_human_label(primary_y.name)} ranges from "
        f"{min_val:g} to {max_val:g} and is {direction} ({first_val:g} to {last_val:g})."
    )

    return VisualizationResponse(
        status="available",
        chart_type="line",
        title=title_hint or f"{_human_label(primary_y.name)} over {_human_label(t_col.name)}",
        description=f"Chronological trend of {_human_label(primary_y.name)} by {_human_label(t_col.name)}.",
        x_axis=VisualizationAxis(
            column=t_col.name,
            label=_human_label(t_col.name),
            data_type=t_col.raw_data_type or "temporal",
        ),
        y_axis=VisualizationAxis(
            column=primary_y.name,
            label=_human_label(primary_y.name),
            data_type=primary_y.raw_data_type or "numeric",
        ),
        series=[
            VisualizationSeries(
                key=yc.name,
                label=_human_label(yc.name),
                data_type=yc.raw_data_type or "numeric",
            )
            for yc in y_cols
        ],
        data=data,
        methodology=VisualizationMethodology(
            selection_reason="A temporal column and numeric measurement were detected.",
            transformation="Chronological sort by temporal column"
            + (f"; truncated to {MAX_CHART_POINTS} points" if point_limit_applied else ""),
            null_handling="Rows with null timestamps omitted; null measurements kept as null (never 0).",
            point_limit_applied=point_limit_applied,
            source_query_execution_id=query_execution_id,
        ),
        pattern_summary=pattern_summary,
        limitations=limitations,
    )


def _build_bar_chart(
    interp: ResultInterpretation,
    rows: list[list[Any]],
    *,
    query_execution_id: UUID | None,
    title_hint: str | None,
    base_limitations: list[str],
) -> VisualizationResponse | None:
    cat_col = interp.categorical_columns[0]
    y_cols = _select_compatible_series(interp.numeric_columns)
    if not y_cols:
        return None

    data: list[dict[str, Any]] = []
    null_cat_count = 0
    null_y_count = 0

    for row in rows:
        raw_cat = row[cat_col.index] if cat_col.index < len(row) else None
        if raw_cat is None:
            cat_label = "(null)"
            null_cat_count += 1
        else:
            cat_label = str(raw_cat)

        point: dict[str, Any] = {cat_col.name: cat_label}
        has_any_y = False
        for yc in y_cols:
            raw_y = row[yc.index] if yc.index < len(row) else None
            y_val = parse_finite_float(raw_y, yc.raw_data_type)
            if y_val is not None:
                has_any_y = True
            else:
                null_y_count += 1
            point[yc.name] = y_val
        if has_any_y:
            data.append(point)

    if len(data) < 2:
        return None

    category_limit_applied = False
    total_categories = len(data)
    if len(data) > MAX_BAR_CATEGORIES:
        data = data[:MAX_BAR_CATEGORIES]
        category_limit_applied = True

    primary_y = y_cols[0]
    valid_pairs = [
        (d[cat_col.name], d[primary_y.name])
        for d in data
        if d.get(primary_y.name) is not None
    ]
    if not valid_pairs:
        return None

    max_pair = max(valid_pairs, key=lambda p: p[1])
    min_pair = min(valid_pairs, key=lambda p: p[1])

    limitations = list(base_limitations)
    if category_limit_applied:
        limitations.append(
            f"Chart displays the first {MAX_BAR_CATEGORIES} of {total_categories} categories in SQL result order; full results remain in the table."
        )
    if null_cat_count > 0:
        limitations.append("Rows with null category values are explicitly labeled '(null)'.")
    if null_y_count > 0:
        limitations.append("Missing numeric values are preserved as null (not zero).")

    pattern_summary = (
        f"Across {len(data)} displayed categories, '{max_pair[0]}' has the highest "
        f"{_human_label(primary_y.name)} ({max_pair[1]:g}) and '{min_pair[0]}' has the lowest ({min_pair[1]:g})."
    )

    return VisualizationResponse(
        status="available",
        chart_type="bar",
        title=title_hint or f"{_human_label(primary_y.name)} by {_human_label(cat_col.name)}",
        description=f"Categorical comparison of {_human_label(primary_y.name)} across {_human_label(cat_col.name)}.",
        x_axis=VisualizationAxis(
            column=cat_col.name,
            label=_human_label(cat_col.name),
            data_type=cat_col.raw_data_type or "text",
        ),
        y_axis=VisualizationAxis(
            column=primary_y.name,
            label=_human_label(primary_y.name),
            data_type=primary_y.raw_data_type or "numeric",
        ),
        series=[
            VisualizationSeries(
                key=yc.name,
                label=_human_label(yc.name),
                data_type=yc.raw_data_type or "numeric",
            )
            for yc in y_cols
        ],
        data=data,
        methodology=VisualizationMethodology(
            selection_reason="A categorical grouping column and numeric measurement were detected.",
            transformation=(
                f"Preserved SQL row order; limited chart display to first {MAX_BAR_CATEGORIES} categories"
                if category_limit_applied
                else "Preserved SQL row order"
            ),
            null_handling="Null categories labeled '(null)'; null measurements omitted from bars without converting to 0.",
            category_limit_applied=category_limit_applied,
            source_query_execution_id=query_execution_id,
        ),
        pattern_summary=pattern_summary,
        limitations=limitations,
    )


def _build_scatter_plot(
    interp: ResultInterpretation,
    rows: list[list[Any]],
    *,
    query_execution_id: UUID | None,
    title_hint: str | None,
    base_limitations: list[str],
) -> VisualizationResponse | None:
    x_col = interp.numeric_columns[0]
    y_col = interp.numeric_columns[1]

    points: list[dict[str, Any]] = []
    omitted_count = 0
    for idx, row in enumerate(rows):
        raw_x = row[x_col.index] if x_col.index < len(row) else None
        raw_y = row[y_col.index] if y_col.index < len(row) else None
        xv = parse_finite_float(raw_x, x_col.raw_data_type)
        yv = parse_finite_float(raw_y, y_col.raw_data_type)
        if xv is None or yv is None:
            omitted_count += 1
            continue
        points.append({x_col.name: xv, y_col.name: yv, "_row_index": idx})

    if len(points) < 3:
        return None

    point_limit_applied = False
    total_valid = len(points)
    if len(points) > MAX_CHART_POINTS:
        points = points[:MAX_CHART_POINTS]
        point_limit_applied = True

    xs = [p[x_col.name] for p in points]
    ys = [p[y_col.name] for p in points]

    limitations = list(base_limitations)
    limitations.append("Scatter plot shows observed pairs only and does not establish correlation or causation.")
    if omitted_count > 0:
        limitations.append(f"Excluded {omitted_count} row(s) with null or non-finite X/Y values.")
    if point_limit_applied:
        limitations.append(
            f"Plotted first {MAX_CHART_POINTS} of {total_valid} valid pairs; full results remain in the table."
        )

    pattern_summary = (
        f"Plotted {len(points)} observation pairs with {_human_label(x_col.name)} spanning "
        f"[{min(xs):g}, {max(xs):g}] and {_human_label(y_col.name)} spanning [{min(ys):g}, {max(ys):g}]."
    )

    return VisualizationResponse(
        status="available",
        chart_type="scatter",
        title=title_hint or f"{_human_label(y_col.name)} vs {_human_label(x_col.name)}",
        description=f"Observed relationship between {_human_label(x_col.name)} and {_human_label(y_col.name)}.",
        x_axis=VisualizationAxis(
            column=x_col.name,
            label=_human_label(x_col.name),
            data_type=x_col.raw_data_type or "numeric",
        ),
        y_axis=VisualizationAxis(
            column=y_col.name,
            label=_human_label(y_col.name),
            data_type=y_col.raw_data_type or "numeric",
        ),
        series=[
            VisualizationSeries(
                key=y_col.name,
                label=_human_label(y_col.name),
                data_type=y_col.raw_data_type or "numeric",
            )
        ],
        data=points,
        methodology=VisualizationMethodology(
            selection_reason="Two numeric columns with at least 3 valid pairs were detected.",
            transformation=(
                f"Truncated to first {MAX_CHART_POINTS} valid pairs"
                if point_limit_applied
                else "None"
            ),
            null_handling="Rows with null or non-finite X or Y values were excluded.",
            point_limit_applied=point_limit_applied,
            source_query_execution_id=query_execution_id,
        ),
        pattern_summary=pattern_summary,
        limitations=limitations,
    )


def _build_histogram(
    interp: ResultInterpretation,
    rows: list[list[Any]],
    *,
    query_execution_id: UUID | None,
    title_hint: str | None,
    base_limitations: list[str],
) -> VisualizationResponse | None:
    num_col = interp.numeric_columns[0]
    values: list[float] = []
    null_count = 0

    for row in rows:
        raw_v = row[num_col.index] if num_col.index < len(row) else None
        fv = parse_finite_float(raw_v, num_col.raw_data_type)
        if fv is None:
            null_count += 1
        else:
            values.append(fv)

    if len(values) < 3:
        return None

    min_v = min(values)
    max_v = max(values)
    if max_v <= min_v:
        return None

    n = len(values)
    bin_count = min(MAX_HISTOGRAM_BINS, max(3, min(n, round(1 + math.log2(n)))))
    width = (max_v - min_v) / bin_count
    counts = [0] * bin_count
    for v in values:
        if v == max_v:
            idx = bin_count - 1
        else:
            idx = min(bin_count - 1, max(0, int((v - min_v) / width)))
        counts[idx] += 1

    bins_data: list[dict[str, Any]] = []
    for i in range(bin_count):
        b_start = min_v + i * width
        b_end = max_v if i == bin_count - 1 else min_v + (i + 1) * width
        bins_data.append(
            {
                "bin_label": f"{b_start:g}–{b_end:g}",
                "bin_start": round(b_start, 6),
                "bin_end": round(b_end, 6),
                "count": counts[i],
            }
        )

    is_agg = num_col.is_aggregated_name
    subject_desc = (
        f"binned SQL result values for {_human_label(num_col.name)}"
        if is_agg
        else f"distribution of observed {_human_label(num_col.name)} values"
    )
    limitations = list(base_limitations)
    if is_agg:
        limitations.append(
            "Input column appears to be an aggregated SQL metric; bins reflect returned result rows, not raw underlying records."
        )
    if null_count > 0:
        limitations.append(f"Excluded {null_count} null or non-finite value(s) from binning.")

    pattern_summary = (
        f"Grouped {n} finite values of {_human_label(num_col.name)} into {bin_count} equal-width bins "
        f"spanning [{min_v:g}, {max_v:g}]."
    )

    return VisualizationResponse(
        status="available",
        chart_type="histogram",
        title=title_hint or f"Distribution of {_human_label(num_col.name)}",
        description=f"Histogram showing {subject_desc}.",
        x_axis=VisualizationAxis(
            column="bin_label",
            label=f"{_human_label(num_col.name)} (Bins)",
            data_type="range",
        ),
        y_axis=VisualizationAxis(
            column="count",
            label="Count",
            data_type="integer",
        ),
        series=[VisualizationSeries(key="count", label="Count", data_type="integer")],
        data=bins_data,
        methodology=VisualizationMethodology(
            selection_reason="A single numeric column with varying values was detected.",
            transformation=f"Equal-width binning into {bin_count} bins across [{min_v:g}, {max_v:g}]",
            null_handling="Null and non-finite values excluded prior to binning.",
            source_query_execution_id=query_execution_id,
        ),
        pattern_summary=pattern_summary,
        limitations=limitations,
    )


def _validate_chart_compatibility(
    viz: VisualizationResponse,
    columns: list[dict[str, Any]],
) -> VisualizationResponse:
    if viz.status != "available":
        return viz

    col_names = {str(c.get("name") or "") for c in columns}
    if not viz.data or viz.x_axis is None or viz.y_axis is None:
        return VisualizationResponse(
            status="unavailable",
            chart_type="table",
            fallback_reason="Chart data or axis metadata was incomplete.",
        )

    if viz.chart_type != "histogram":
        if viz.x_axis.column not in col_names:
            return VisualizationResponse(
                status="unavailable",
                chart_type="table",
                fallback_reason=f"X-axis column '{viz.x_axis.column}' not present in query columns.",
            )
        for s in viz.series:
            if s.key not in col_names:
                return VisualizationResponse(
                    status="unavailable",
                    chart_type="table",
                    fallback_reason=f"Series column '{s.key}' not present in query columns.",
                )

    for row in viz.data:
        for s in viz.series:
            val = row.get(s.key)
            if val is not None and (not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(float(val))):
                return VisualizationResponse(
                    status="unavailable",
                    chart_type="table",
                    fallback_reason=f"Non-numeric or non-finite value encountered for '{s.key}'.",
                )

    payload_bytes = len(
        json.dumps(viz.model_dump(mode="json"), separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    )
    if payload_bytes > MAX_CHART_PAYLOAD_BYTES:
        return VisualizationResponse(
            status="unavailable",
            chart_type="table",
            fallback_reason=f"Chart payload exceeded maximum size of {MAX_CHART_PAYLOAD_BYTES} bytes.",
        )

    return viz


def build_visualization(
    columns: list[dict[str, Any]],
    rows: list[list[Any]],
    *,
    query_execution_id: UUID | None = None,
    title_hint: str | None = None,
    result_truncated: bool = False,
) -> VisualizationResponse:
    """
    Deterministically interpret query results, select the most appropriate chart type,
    construct chart data, validate compatibility, and return a VisualizationResponse.
    Never executes SQL or raises to break a successful query execution.
    """
    try:
        interp = interpret_query_result(columns, rows)
        if interp.row_count == 0:
            return VisualizationResponse(
                status="empty",
                chart_type=None,
                description="No rows were returned by the query.",
                methodology=VisualizationMethodology(
                    selection_reason="Query returned 0 rows.",
                    null_handling="Not applicable (empty result).",
                    source_query_execution_id=query_execution_id,
                ),
                fallback_reason="Query returned no rows to visualize.",
            )

        if not interp.chartable:
            return VisualizationResponse(
                status="not_applicable",
                chart_type="table",
                description="Results are best presented as a table.",
                methodology=VisualizationMethodology(
                    selection_reason=interp.reason,
                    null_handling="Preserved in table cells.",
                    source_query_execution_id=query_execution_id,
                ),
                fallback_reason=interp.reason,
            )

        base_limitations: list[str] = []
        if result_truncated:
            base_limitations.append(
                "Underlying query results were truncated by server row/byte limits; chart reflects only the returned rows."
            )

        candidate: VisualizationResponse | None = None
        if interp.temporal_columns and interp.numeric_columns:
            candidate = _build_line_chart(
                interp,
                rows,
                query_execution_id=query_execution_id,
                title_hint=title_hint,
                base_limitations=base_limitations,
            )
        if candidate is None and interp.categorical_columns and interp.numeric_columns:
            candidate = _build_bar_chart(
                interp,
                rows,
                query_execution_id=query_execution_id,
                title_hint=title_hint,
                base_limitations=base_limitations,
            )
        if candidate is None and len(interp.numeric_columns) >= 2:
            candidate = _build_scatter_plot(
                interp,
                rows,
                query_execution_id=query_execution_id,
                title_hint=title_hint,
                base_limitations=base_limitations,
            )
        if candidate is None and len(interp.numeric_columns) == 1:
            candidate = _build_histogram(
                interp,
                rows,
                query_execution_id=query_execution_id,
                title_hint=title_hint,
                base_limitations=base_limitations,
            )

        if candidate is None:
            return VisualizationResponse(
                status="not_applicable",
                chart_type="table",
                description="Results could not be reliably charted; displaying table.",
                methodology=VisualizationMethodology(
                    selection_reason="Insufficient valid points or variation for an automatic chart.",
                    null_handling="Preserved in table cells.",
                    source_query_execution_id=query_execution_id,
                ),
                fallback_reason="Insufficient valid points or variation for an automatic chart.",
            )

        return _validate_chart_compatibility(candidate, columns)
    except Exception:
        logger.exception("Unexpected error during deterministic visualization generation")
        return VisualizationResponse(
            status="unavailable",
            chart_type="table",
            fallback_reason="Chart generation encountered an unexpected error; showing table results.",
        )
