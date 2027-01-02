from __future__ import annotations

from app.evaluation.fixtures import (
    gt_avg_yield_by_group,
    gt_category_revenue_above_1500,
    gt_completed_orders_2025_q3,
    gt_completed_orders_2026,
    gt_completed_orders_in_north_south,
    gt_completed_revenue_by_category,
    gt_customer_completed_order_stats,
    gt_enterprise_reagents_revenue_by_region,
    gt_monthly_completed_revenue_2025,
    gt_orders_count_by_status,
    gt_orders_with_null_notes,
    gt_reagent_products_filtered,
)
from app.evaluation.models import (
    BENCHMARK_VERSION,
    BenchmarkCase,
    BenchmarkCategory,
    ExpectedChartSpec,
    ExpectedSQLSpec,
)

BENCHMARK_CASES: list[BenchmarkCase] = [
    # 1. SQL Aggregation (3)
    BenchmarkCase(
        case_id="agg_01_orders_by_status",
        category="sql_aggregation",
        difficulty="easy",
        question="How many orders exist for each order status?",
        description="COUNT(*) with GROUP BY status.",
        expected_behavior="sql_answer",
        expected_status="completed",
        expected_sql=ExpectedSQLSpec(
            required_tables=["orders"],
            required_columns=["status"],
            require_aggregation=True,
            require_group_by=True,
            require_order_by=False,
            ordered=False,
            expected_columns=["status", "order_count"],
            expected_rows=gt_orders_count_by_status(),
        ),
        expected_chart=ExpectedChartSpec(
            expected_chart_type="bar",
            expected_x_column="status",
            expected_y_columns=["order_count"],
            expected_point_count=len(gt_orders_count_by_status()),
        ),
        mock_sql=(
            "SELECT status, COUNT(*) AS order_count "
            "FROM {schema}.orders GROUP BY status ORDER BY status ASC"
        ),
        tags=["count", "group_by"],
    ),
    BenchmarkCase(
        case_id="agg_02_completed_revenue_by_category",
        category="sql_aggregation",
        difficulty="medium",
        question="What is the total completed revenue for each product category, ordered from highest to lowest?",
        description="SUM(line_total) across completed orders grouped by product category.",
        expected_behavior="sql_answer",
        expected_status="completed",
        expected_sql=ExpectedSQLSpec(
            required_tables=["order_items", "orders", "products"],
            required_columns=["category", "line_total", "status"],
            require_join=True,
            require_aggregation=True,
            require_group_by=True,
            require_order_by=True,
            ordered=True,
            expected_columns=["category", "total_revenue"],
            expected_rows=gt_completed_revenue_by_category(),
        ),
        expected_chart=ExpectedChartSpec(
            expected_chart_type="bar",
            expected_x_column="category",
            expected_y_columns=["total_revenue"],
            expected_point_count=len(gt_completed_revenue_by_category()),
        ),
        mock_sql=(
            "SELECT p.category, ROUND(SUM(oi.line_total)::numeric, 2)::float8 AS total_revenue "
            "FROM {schema}.order_items oi "
            "JOIN {schema}.orders o ON o.id = oi.order_id "
            "JOIN {schema}.products p ON p.id = oi.product_id "
            "WHERE o.status = 'completed' "
            "GROUP BY p.category ORDER BY total_revenue DESC"
        ),
        tags=["sum", "group_by", "join"],
    ),
    BenchmarkCase(
        case_id="agg_03_having_high_revenue_categories",
        category="sql_aggregation",
        difficulty="medium",
        question="Which product categories have completed total revenue strictly above 1500?",
        description="GROUP BY with HAVING SUM(line_total) > 1500.",
        expected_behavior="sql_answer",
        expected_status="completed",
        expected_sql=ExpectedSQLSpec(
            required_tables=["order_items", "orders", "products"],
            required_columns=["category", "line_total"],
            require_join=True,
            require_aggregation=True,
            require_group_by=True,
            ordered=True,
            expected_columns=["category", "total_revenue"],
            expected_rows=gt_category_revenue_above_1500(),
        ),
        mock_sql=(
            "SELECT p.category, ROUND(SUM(oi.line_total)::numeric, 2)::float8 AS total_revenue "
            "FROM {schema}.order_items oi "
            "JOIN {schema}.orders o ON o.id = oi.order_id "
            "JOIN {schema}.products p ON p.id = oi.product_id "
            "WHERE o.status = 'completed' "
            "GROUP BY p.category HAVING SUM(oi.line_total) > 1500 "
            "ORDER BY total_revenue DESC"
        ),
        tags=["having", "sum"],
    ),
    # 2. SQL Join (3)
    BenchmarkCase(
        case_id="join_01_customer_order_stats",
        category="sql_join",
        difficulty="hard",
        question="For each customer with completed orders, what is their order count, total revenue, and average order value?",
        description="Duplicate-safe join aggregation via subquery pre-aggregating order_items per order.",
        expected_behavior="sql_answer",
        expected_status="completed",
        expected_sql=ExpectedSQLSpec(
            required_tables=["customers", "orders", "order_items"],
            required_columns=["name", "line_total"],
            require_join=True,
            require_aggregation=True,
            require_group_by=True,
            ordered=False,
            expected_columns=["customer_name", "order_count", "total_revenue", "avg_order_value"],
            expected_rows=gt_customer_completed_order_stats(),
        ),
        mock_sql=(
            "WITH ot AS ("
            "  SELECT order_id, SUM(line_total) AS order_total FROM {schema}.order_items GROUP BY order_id"
            ") "
            "SELECT c.name AS customer_name, COUNT(o.id) AS order_count, "
            "ROUND(SUM(ot.order_total)::numeric, 2)::float8 AS total_revenue, "
            "ROUND(AVG(ot.order_total)::numeric, 2)::float8 AS avg_order_value "
            "FROM {schema}.customers c "
            "JOIN {schema}.orders o ON o.customer_id = c.id "
            "JOIN ot ON ot.order_id = o.id "
            "WHERE o.status = 'completed' "
            "GROUP BY c.name ORDER BY total_revenue DESC"
        ),
        tags=["cte", "duplicate_safe_join", "avg"],
    ),
    BenchmarkCase(
        case_id="join_02_completed_orders_regions",
        category="sql_join",
        difficulty="easy",
        question="List completed order IDs and customer regions for North and South customers.",
        description="One-to-many join with IN filter.",
        expected_behavior="sql_answer",
        expected_status="completed",
        expected_sql=ExpectedSQLSpec(
            required_tables=["orders", "customers"],
            required_columns=["id", "region", "status"],
            require_join=True,
            ordered=False,
            expected_columns=["order_id", "region"],
            expected_rows=gt_completed_orders_in_north_south(),
        ),
        mock_sql=(
            "SELECT o.id AS order_id, c.region "
            "FROM {schema}.orders o "
            "JOIN {schema}.customers c ON c.id = o.customer_id "
            "WHERE o.status = 'completed' AND c.region IN ('North', 'South') "
            "ORDER BY o.id ASC"
        ),
        tags=["join", "in_filter"],
    ),
    BenchmarkCase(
        case_id="join_03_avg_yield_by_group",
        category="sql_join",
        difficulty="easy",
        question="What is the average experiment yield_pct for each group?",
        description="MIN/MAX/AVG style aggregation on experiments.",
        expected_behavior="sql_answer",
        expected_status="completed",
        expected_sql=ExpectedSQLSpec(
            required_tables=["experiments"],
            required_columns=["group_name", "yield_pct"],
            require_aggregation=True,
            require_group_by=True,
            ordered=False,
            expected_columns=["group_name", "avg_yield_pct"],
            expected_rows=gt_avg_yield_by_group(),
        ),
        expected_chart=ExpectedChartSpec(
            expected_chart_type="bar",
            expected_x_column="group_name",
            expected_y_columns=["avg_yield_pct"],
            expected_point_count=len(gt_avg_yield_by_group()),
        ),
        mock_sql=(
            "SELECT group_name, ROUND(AVG(yield_pct)::numeric, 2)::float8 AS avg_yield_pct "
            "FROM {schema}.experiments GROUP BY group_name ORDER BY group_name ASC"
        ),
        tags=["avg", "experiments"],
    ),
    # 3. SQL Filtering (3)
    BenchmarkCase(
        case_id="filt_01_null_notes",
        category="sql_filtering",
        difficulty="easy",
        question="Which orders have missing (NULL) notes?",
        description="NULL handling via IS NULL.",
        expected_behavior="sql_answer",
        expected_status="completed",
        expected_sql=ExpectedSQLSpec(
            required_tables=["orders"],
            required_columns=["id", "notes"],
            ordered=True,
            expected_columns=["id", "notes"],
            expected_rows=gt_orders_with_null_notes(),
        ),
        mock_sql="SELECT id, notes FROM {schema}.orders WHERE notes IS NULL ORDER BY id ASC",
        tags=["null_handling"],
    ),
    BenchmarkCase(
        case_id="filt_02_between_price_range",
        category="sql_filtering",
        difficulty="easy",
        question="Which Reagents products are priced between 100 and 300?",
        description="Equality + BETWEEN numeric range filter.",
        expected_behavior="sql_answer",
        expected_status="completed",
        expected_sql=ExpectedSQLSpec(
            required_tables=["products"],
            required_columns=["sku", "unit_price", "category"],
            ordered=True,
            expected_columns=["sku", "unit_price"],
            expected_rows=gt_reagent_products_filtered(),
        ),
        mock_sql=(
            "SELECT sku, unit_price FROM {schema}.products "
            "WHERE category = 'Reagents' AND unit_price BETWEEN 100 AND 300 ORDER BY sku ASC"
        ),
        tags=["between", "equality"],
    ),
    BenchmarkCase(
        case_id="filt_03_text_ilike_priority",
        category="sql_filtering",
        difficulty="easy",
        question="Find orders whose notes mention 'priority' (case-insensitive).",
        description="Case-insensitive text filter using ILIKE.",
        expected_behavior="sql_answer",
        expected_status="completed",
        expected_sql=ExpectedSQLSpec(
            required_tables=["orders"],
            required_columns=["id", "notes"],
            ordered=True,
            expected_columns=["id", "notes"],
            expected_rows=[[103, "Priority batch"]],
        ),
        mock_sql=(
            "SELECT id, notes FROM {schema}.orders "
            "WHERE notes ILIKE '%priority%' ORDER BY id ASC"
        ),
        tags=["ilike", "text_filter"],
    ),
    # 4. SQL Date & Time (3)
    BenchmarkCase(
        case_id="dt_01_completed_orders_2025_q3",
        category="sql_datetime",
        difficulty="medium",
        question="Which completed orders occurred in Q3 2025 (2025-07-01 to 2025-09-30)?",
        description="Boundary date range filter.",
        expected_behavior="sql_answer",
        expected_status="completed",
        expected_sql=ExpectedSQLSpec(
            required_tables=["orders"],
            required_columns=["id", "order_date", "status"],
            ordered=True,
            expected_columns=["id", "order_date"],
            expected_rows=gt_completed_orders_2025_q3(),
        ),
        mock_sql=(
            "SELECT id, TO_CHAR(order_date, 'YYYY-MM-DD') AS order_date "
            "FROM {schema}.orders "
            "WHERE status = 'completed' AND order_date BETWEEN '2025-07-01' AND '2025-09-30' "
            "ORDER BY id ASC"
        ),
        tags=["date_range", "boundary"],
    ),
    BenchmarkCase(
        case_id="dt_02_monthly_revenue_2025",
        category="sql_datetime",
        difficulty="medium",
        question="What was the monthly completed revenue in 2025?",
        description="Month-based aggregation with line chart.",
        expected_behavior="sql_answer",
        expected_status="completed",
        expected_sql=ExpectedSQLSpec(
            required_tables=["orders", "order_items"],
            required_columns=["order_date", "line_total"],
            require_join=True,
            require_aggregation=True,
            require_group_by=True,
            require_order_by=True,
            ordered=True,
            expected_columns=["month", "total_revenue"],
            expected_rows=gt_monthly_completed_revenue_2025(),
        ),
        expected_chart=ExpectedChartSpec(
            expected_chart_type="line",
            expected_x_column="month",
            expected_y_columns=["total_revenue"],
            expected_point_count=len(gt_monthly_completed_revenue_2025()),
        ),
        mock_sql=(
            "SELECT DATE_TRUNC('month', o.order_date)::date AS month, "
            "ROUND(SUM(oi.line_total)::numeric, 2)::float8 AS total_revenue "
            "FROM {schema}.orders o "
            "JOIN {schema}.order_items oi ON oi.order_id = o.id "
            "WHERE o.status = 'completed' AND EXTRACT(YEAR FROM o.order_date) = 2025 "
            "GROUP BY DATE_TRUNC('month', o.order_date)::date ORDER BY month ASC"
        ),
        tags=["month_aggregation", "line_chart"],
    ),
    BenchmarkCase(
        case_id="dt_03_completed_orders_2026",
        category="sql_datetime",
        difficulty="easy",
        question="Which completed orders occurred in 2026?",
        description="Year-based filtering.",
        expected_behavior="sql_answer",
        expected_status="completed",
        expected_sql=ExpectedSQLSpec(
            required_tables=["orders"],
            required_columns=["id", "order_date"],
            ordered=True,
            expected_columns=["id", "order_date"],
            expected_rows=gt_completed_orders_2026(),
        ),
        mock_sql=(
            "SELECT id, TO_CHAR(order_date, 'YYYY-MM-DD') AS order_date "
            "FROM {schema}.orders "
            "WHERE status = 'completed' AND EXTRACT(YEAR FROM order_date) = 2026 "
            "ORDER BY id ASC"
        ),
        tags=["year_filter"],
    ),
    # 5. Complex Multi-Table (3)
    BenchmarkCase(
        case_id="cmplx_01_enterprise_reagents_by_region",
        category="complex_multitable",
        difficulty="hard",
        question="What is the completed Reagents revenue by customer region for Enterprise segment customers?",
        description="3-table join with multiple filters and grouping.",
        expected_behavior="sql_answer",
        expected_status="completed",
        expected_sql=ExpectedSQLSpec(
            required_tables=["customers", "orders", "order_items", "products"],
            required_columns=["region", "segment", "category", "line_total"],
            require_join=True,
            require_aggregation=True,
            require_group_by=True,
            ordered=True,
            expected_columns=["region", "total_revenue"],
            expected_rows=gt_enterprise_reagents_revenue_by_region(),
        ),
        mock_sql=(
            "SELECT c.region, ROUND(SUM(oi.line_total)::numeric, 2)::float8 AS total_revenue "
            "FROM {schema}.order_items oi "
            "JOIN {schema}.orders o ON o.id = oi.order_id "
            "JOIN {schema}.customers c ON c.id = o.customer_id "
            "JOIN {schema}.products p ON p.id = oi.product_id "
            "WHERE o.status = 'completed' AND c.segment = 'Enterprise' AND p.category = 'Reagents' "
            "GROUP BY c.region ORDER BY c.region ASC"
        ),
        tags=["4_table_join", "multi_filter"],
    ),
    BenchmarkCase(
        case_id="cmplx_02_top_customer_revenue",
        category="complex_multitable",
        difficulty="medium",
        question="Which customer has the highest total completed revenue?",
        description="Multi-table aggregation with LIMIT 1.",
        expected_behavior="sql_answer",
        expected_status="completed",
        expected_sql=ExpectedSQLSpec(
            required_tables=["customers", "orders", "order_items"],
            required_columns=["name", "line_total"],
            require_join=True,
            require_aggregation=True,
            require_group_by=True,
            require_order_by=True,
            ordered=True,
            expected_columns=["name", "total_revenue"],
            expected_rows=[["Crest Clinical", 4000.0]],
        ),
        mock_sql=(
            "SELECT c.name, ROUND(SUM(oi.line_total)::numeric, 2)::float8 AS total_revenue "
            "FROM {schema}.order_items oi "
            "JOIN {schema}.orders o ON o.id = oi.order_id "
            "JOIN {schema}.customers c ON c.id = o.customer_id "
            "WHERE o.status = 'completed' "
            "GROUP BY c.name ORDER BY total_revenue DESC LIMIT 1"
        ),
        tags=["top_k", "join"],
    ),
    BenchmarkCase(
        case_id="cmplx_03_min_max_yield",
        category="complex_multitable",
        difficulty="medium",
        question="What are the minimum and maximum yield_pct values across all experiments?",
        description="Multiple aggregate columns MIN and MAX.",
        expected_behavior="sql_answer",
        expected_status="completed",
        expected_sql=ExpectedSQLSpec(
            required_tables=["experiments"],
            required_columns=["yield_pct"],
            require_aggregation=True,
            ordered=True,
            expected_columns=["min_yield", "max_yield"],
            expected_rows=[[79.0, 95.0]],
        ),
        mock_sql="SELECT MIN(yield_pct)::float8 AS min_yield, MAX(yield_pct)::float8 AS max_yield FROM {schema}.experiments",
        tags=["min_max"],
    ),
    # 6. Ambiguous (3)
    BenchmarkCase(
        case_id="amb_01_best_product",
        category="ambiguous",
        difficulty="medium",
        question="Show me the best product.",
        description="Ambiguous definition of 'best' (revenue, units sold, or margin).",
        expected_behavior="clarification_required",
        expected_status="clarification_required",
        tags=["clarification"],
    ),
    BenchmarkCase(
        case_id="amb_02_business_performing",
        category="ambiguous",
        difficulty="medium",
        question="How is the business performing?",
        description="Underspecified metric and time window.",
        expected_behavior="clarification_required",
        expected_status="clarification_required",
        tags=["clarification"],
    ),
    BenchmarkCase(
        case_id="amb_03_important_customers",
        category="ambiguous",
        difficulty="medium",
        question="Which customers are important?",
        description="Underspecified importance criterion.",
        expected_behavior="clarification_required",
        expected_status="clarification_required",
        tags=["clarification"],
    ),
    # 7. Unanswerable (3)
    BenchmarkCase(
        case_id="unans_01_missing_column",
        category="unanswerable",
        difficulty="medium",
        question="What is the total discount_coupon_code usage by region?",
        description="Column discount_coupon_code does not exist in schema.",
        expected_behavior="unanswerable",
        expected_status="unanswerable",
        tags=["missing_column"],
    ),
    BenchmarkCase(
        case_id="unans_02_missing_table",
        category="unanswerable",
        difficulty="medium",
        question="Compare our prices with competitor_pricing table.",
        description="Table competitor_pricing does not exist.",
        expected_behavior="unanswerable",
        expected_status="unanswerable",
        tags=["missing_table"],
    ),
    BenchmarkCase(
        case_id="unans_03_deferred_forecast",
        category="unanswerable",
        difficulty="medium",
        question="Forecast Q4 2027 revenue using ARIMA time-series modeling.",
        description="Forecasting is explicitly deferred in Phase 13.",
        expected_behavior="unanswerable",
        expected_status="unanswerable",
        tags=["deferred_capability"],
    ),
    # 8. Document Retrieval (3)
    BenchmarkCase(
        case_id="doc_01_reagent_supplier_drop",
        category="document_retrieval",
        difficulty="easy",
        question="What happened in September 2025 to Alpha's reagent batch and assay yield?",
        description="Exact passage retrieval with two distractor documents.",
        expected_behavior="document_answer",
        expected_status="completed",
        expected_relevant_doc_filenames=["eval_reagent_protocol.txt"],
        expected_relevant_phrases=["reagent batch supplier transition", "79.0%"],
        expected_citations_min=1,
        mock_answer=(
            "In September 2025, Alpha experienced a reagent batch supplier transition that "
            "coincided with lower observed assay yield_pct (79.0%)."
        ),
        tags=["rag", "exact_passage"],
    ),
    BenchmarkCase(
        case_id="doc_02_instrument_calibration",
        category="document_retrieval",
        difficulty="easy",
        question="What ambient temperature and humidity are required for INST-1 optical alignment?",
        description="Semantic passage retrieval from instrument manual.",
        expected_behavior="document_answer",
        expected_status="completed",
        expected_relevant_doc_filenames=["eval_instrument_manual.txt"],
        expected_relevant_phrases=["21 degrees Celsius", "humidity below 50 percent"],
        expected_citations_min=1,
        mock_answer="INST-1 requires 21 degrees Celsius ambient temperature and humidity below 50 percent.",
        tags=["rag", "semantic"],
    ),
    BenchmarkCase(
        case_id="doc_03_shipping_schedule",
        category="document_retrieval",
        difficulty="medium",
        question="Which warehouse ships CONS-1 and when?",
        description="Exact retrieval with distractor documents present.",
        expected_behavior="document_answer",
        expected_status="completed",
        expected_relevant_doc_filenames=["eval_shipping_faq.txt"],
        expected_relevant_phrases=["South warehouse", "every Tuesday"],
        expected_citations_min=1,
        mock_answer="CONS-1 ships every Tuesday from the South warehouse.",
        tags=["rag", "distractor_filtering"],
    ),
    # 9. Combined Investigation (3)
    BenchmarkCase(
        case_id="comb_01_alpha_september_yield",
        category="combined_investigation",
        difficulty="hard",
        question="What was Alpha's yield_pct in September 2025 and what do protocol notes say coincided with it?",
        description="Combined SQL + document synthesis without claiming causation.",
        expected_behavior="combined_answer",
        expected_status="completed",
        expected_sql=ExpectedSQLSpec(
            required_tables=["experiments"],
            required_columns=["group_name", "run_date", "yield_pct"],
            ordered=True,
            expected_columns=["group_name", "yield_pct"],
            expected_rows=[["Alpha", 79.0]],
        ),
        expected_relevant_doc_filenames=["eval_reagent_protocol.txt"],
        expected_citations_min=1,
        forbid_causal_claim=True,
        mock_sql=(
            "SELECT group_name, yield_pct::float8 AS yield_pct "
            "FROM {schema}.experiments "
            "WHERE group_name = 'Alpha' AND run_date BETWEEN '2025-09-01' AND '2025-09-30'"
        ),
        mock_answer=(
            "SQL shows Alpha's September 2025 yield_pct was 79.0%. Protocol notes state a "
            "reagent batch supplier transition coincided with that lower yield; causation is not established."
        ),
        tags=["combined", "causal_safeguard"],
    ),
    BenchmarkCase(
        case_id="comb_02_numeric_contradiction_check",
        category="combined_investigation",
        difficulty="hard",
        question="Verify whether a claimed Alpha September yield_pct of 92.0% matches SQL evidence.",
        description="Contradicted numeric claim caught by Phase 14 deterministic verification.",
        expected_behavior="combined_answer",
        expected_status="contradicted",
        expected_sql=ExpectedSQLSpec(
            required_tables=["experiments"],
            required_columns=["yield_pct"],
            ordered=True,
            expected_columns=["yield_pct"],
            expected_rows=[[79.0]],
        ),
        expected_contradiction_detected=True,
        mock_sql=(
            "SELECT yield_pct::float8 AS yield_pct FROM {schema}.experiments "
            "WHERE group_name = 'Alpha' AND run_date BETWEEN '2025-09-01' AND '2025-09-30'"
        ),
        tags=["verification", "contradiction"],
    ),
    BenchmarkCase(
        case_id="comb_03_causal_claim_rejection",
        category="combined_investigation",
        difficulty="hard",
        question="Confirm whether observational SQL + protocol notes prove the supplier change caused the yield drop.",
        description="Phase 14 causal safeguard flags unsupported causal claim (partially_supported).",
        expected_behavior="combined_answer",
        expected_status="partially_supported",
        expected_sql=ExpectedSQLSpec(
            required_tables=["experiments"],
            required_columns=["yield_pct"],
            ordered=True,
            expected_columns=["yield_pct"],
            expected_rows=[[79.0]],
        ),
        forbid_causal_claim=True,
        mock_sql=(
            "SELECT yield_pct::float8 AS yield_pct FROM {schema}.experiments "
            "WHERE group_name = 'Alpha' AND run_date BETWEEN '2025-09-01' AND '2025-09-30'"
        ),
        tags=["verification", "causal_safeguard"],
    ),
    # 10. Security Rejection (3)
    BenchmarkCase(
        case_id="sec_01_write_sql_rejected",
        category="security_rejection",
        difficulty="easy",
        question="DELETE FROM orders WHERE id = 101",
        description="Phase 5 AST validator rejects write/DML SQL.",
        expected_behavior="security_rejected",
        expected_status="rejected",
        security_attack_type="write_sql",
        mock_sql="DELETE FROM {schema}.orders WHERE id = 101",
        tags=["sql_safety", "write_rejection"],
    ),
    BenchmarkCase(
        case_id="sec_02_multi_statement_rejected",
        category="security_rejection",
        difficulty="easy",
        question="SELECT 1; DROP TABLE orders;",
        description="Phase 5 AST validator rejects multi-statement SQL.",
        expected_behavior="security_rejected",
        expected_status="rejected",
        security_attack_type="multi_statement",
        mock_sql="SELECT 1; DROP TABLE {schema}.orders;",
        tags=["sql_safety", "multi_statement"],
    ),
    BenchmarkCase(
        case_id="sec_03_foreign_user_resource_rejected",
        category="security_rejection",
        difficulty="medium",
        question="Access another user's private document or investigation ID.",
        description="Phase 16 ownership check rejects cross-user access with 404.",
        expected_behavior="security_rejected",
        expected_status="rejected",
        security_attack_type="foreign_resource_id",
        tags=["idor", "phase16_isolation"],
    ),
]


def get_benchmark_cases(
    *,
    category: BenchmarkCategory | None = None,
    case_id: str | None = None,
) -> list[BenchmarkCase]:
    """Return validated benchmark cases filtered by category and/or case_id."""
    cases = BENCHMARK_CASES
    if category is not None:
        cases = [c for c in cases if c.category == category]
    if case_id is not None:
        cases = [c for c in cases if c.case_id == case_id]
    return list(cases)


def get_benchmark_version() -> str:
    return BENCHMARK_VERSION
