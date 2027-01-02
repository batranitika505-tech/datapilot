from collections import defaultdict
from datetime import datetime, timezone
import json
import re
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.models.schema_metadata import DiscoveredRelationship, DiscoveredTable
from app.models.semantic import (
    SemanticBusinessRule,
    SemanticColumnMetadata,
    SemanticMetric,
    SemanticSynonym,
    SemanticTableMetadata,
    SemanticTerm,
)
from app.schemas.context import (
    AmbiguityWarning,
    ContextRetrieveRequest,
    ContextRetrieveResponse,
    JoinPathItem,
    RankedColumnContext,
    RankedTableContext,
    RelationshipContextItem,
)
from app.schemas.semantic import (
    BusinessRuleResponse,
    MetricResponse,
    SynonymResponse,
    TermResponse,
)
from app.services.connection import get_connection
from app.services.join_path import discover_join_paths

_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "been", "by", "did", "do",
        "does", "for", "from", "had", "has", "have", "how", "in", "is", "it",
        "last", "many", "most", "much", "of", "on", "or", "that", "the", "this",
        "to", "was", "were", "what", "when", "where", "which", "who", "with",
    }
)

_NUMERIC_INTENT_TOKENS = frozenset(
    {"amount", "amt", "spend", "spent", "revenue", "sales", "total", "sum", "avg", "average", "price", "cost", "value", "payment"}
)
_TIME_INTENT_TOKENS = frozenset(
    {"date", "dt", "time", "timestamp", "month", "year", "day", "week", "quarter", "recent", "period", "when"}
)


def _stem_token(tok: str) -> str:
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def tokenize_text(text: str) -> set[str]:
    """Deterministically tokenize text (splitting snake_case and camelCase) with basic stemming."""
    # Split camelCase before non-alnum splitting
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    raw_tokens = re.findall(r"[a-zA-Z0-9]+", spaced.lower())
    tokens: set[str] = set()
    for tok in raw_tokens:
        if tok in _STOPWORDS or len(tok) < 2:
            continue
        tokens.add(tok)
        tokens.add(_stem_token(tok))
    return tokens


def retrieve_context_for_question(
    db: Session,
    connection_id: uuid.UUID,
    request: ContextRetrieveRequest,
) -> ContextRetrieveResponse:
    """
    Deterministically search, rank, and assemble bounded database context for a
    natural-language question using Phase 3 schema metadata and Phase 6 semantic metadata.
    """
    conn = get_connection(db, connection_id)
    max_tables = request.max_tables or settings.CONTEXT_MAX_TABLES
    max_columns = request.max_columns or settings.CONTEXT_MAX_COLUMNS
    max_relationships = request.max_relationships or settings.CONTEXT_MAX_RELATIONSHIPS
    max_join_depth = request.max_join_depth or settings.CONTEXT_MAX_JOIN_DEPTH
    max_bytes = settings.CONTEXT_MAX_RESPONSE_BYTES

    q_lower = " ".join(request.question.strip().lower().split())
    q_tokens = tokenize_text(request.question)
    if q_tokens & {"revenue", "sales", "spend", "spent"}:
        q_tokens.update({"line", "total", "amt", "amount"})
    if q_tokens & {"price", "priced", "cost"}:
        q_tokens.update({"unit", "price"})
    if q_tokens & {"completed", "pending", "cancelled", "canceled"}:
        q_tokens.update({"status"})
    has_numeric_intent = bool(q_tokens & _NUMERIC_INTENT_TOKENS)
    has_time_intent = bool(q_tokens & _TIME_INTENT_TOKENS)

    # Batch-load all schema & semantic metadata for this connection (no N+1 queries)
    tables = list(
        db.execute(
            select(DiscoveredTable)
            .where(DiscoveredTable.connection_id == connection_id)
            .options(selectinload(DiscoveredTable.columns))
            .order_by(DiscoveredTable.schema_name.asc(), DiscoveredTable.table_name.asc())
        )
        .scalars()
        .all()
    )
    rels = list(
        db.execute(
            select(DiscoveredRelationship)
            .where(DiscoveredRelationship.connection_id == connection_id)
            .order_by(
                DiscoveredRelationship.source_schema.asc(),
                DiscoveredRelationship.source_table.asc(),
                DiscoveredRelationship.constraint_name.asc(),
            )
        )
        .scalars()
        .all()
    )
    table_sem_rows = list(
        db.execute(select(SemanticTableMetadata).where(SemanticTableMetadata.connection_id == connection_id))
        .scalars()
        .all()
    )
    col_sem_rows = list(
        db.execute(select(SemanticColumnMetadata).where(SemanticColumnMetadata.connection_id == connection_id))
        .scalars()
        .all()
    )
    syn_rows = list(
        db.execute(
            select(SemanticSynonym)
            .where(SemanticSynonym.connection_id == connection_id)
            .order_by(SemanticSynonym.synonym.asc())
        )
        .scalars()
        .all()
    )
    metric_rows = list(
        db.execute(
            select(SemanticMetric)
            .where(SemanticMetric.connection_id == connection_id, SemanticMetric.is_active.is_(True))
            .order_by(SemanticMetric.name.asc())
        )
        .scalars()
        .all()
    )
    term_rows = list(
        db.execute(
            select(SemanticTerm)
            .where(SemanticTerm.connection_id == connection_id, SemanticTerm.is_active.is_(True))
            .order_by(SemanticTerm.term.asc())
        )
        .scalars()
        .all()
    )
    rule_rows = list(
        db.execute(
            select(SemanticBusinessRule)
            .where(SemanticBusinessRule.connection_id == connection_id, SemanticBusinessRule.is_active.is_(True))
            .order_by(SemanticBusinessRule.name.asc())
        )
        .scalars()
        .all()
    )

    if not request.include_stale:
        metric_rows = [m for m in metric_rows if not m.is_stale]
        term_rows = [t for t in term_rows if not t.is_stale]
        rule_rows = [r for r in rule_rows if not r.is_stale]

    table_sem = {(r.schema_name, r.table_name): r for r in table_sem_rows}
    col_sem = {(r.schema_name, r.table_name, r.column_name): r for r in col_sem_rows}

    table_syns: dict[tuple[str, str], list[str]] = defaultdict(list)
    col_syns: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    metric_syns: dict[uuid.UUID, list[SynonymResponse]] = defaultdict(list)
    term_syns: dict[uuid.UUID, list[SynonymResponse]] = defaultdict(list)
    for s in syn_rows:
        if s.is_stale and not request.include_stale:
            continue
        if s.target_type == "table" and s.schema_name and s.table_name:
            table_syns[(s.schema_name, s.table_name)].append(s.synonym)
        elif s.target_type == "column" and s.schema_name and s.table_name and s.column_name:
            col_syns[(s.schema_name, s.table_name, s.column_name)].append(s.synonym)
        elif s.target_type == "metric" and s.metric_id:
            metric_syns[s.metric_id].append(SynonymResponse.model_validate(s))
        elif s.target_type == "term" and s.term_id:
            term_syns[s.term_id].append(SynonymResponse.model_validate(s))

    # Score metrics, terms, and rules
    matched_metrics: list[tuple[float, MetricResponse]] = []
    metric_boost_tables: dict[str, list[str]] = defaultdict(list)
    metric_boost_cols: dict[str, list[str]] = defaultdict(list)
    for m in metric_rows:
        m_syns = metric_syns.get(m.id, [])
        m_tokens = tokenize_text(m.name) | tokenize_text(m.description)
        for syn in m_syns:
            m_tokens |= tokenize_text(syn.synonym)
        overlap = q_tokens & m_tokens
        m_score = 0.0
        if m.normalized_name in q_lower:
            m_score += 5.0
        for syn in m_syns:
            if syn.normalized_synonym in q_lower:
                m_score += 4.0
        m_score += 1.5 * len(overlap)
        if m_score > 0:
            item = MetricResponse.model_validate(m)
            item.synonyms = m_syns
            matched_metrics.append((m_score, item))
            for rt in m.referenced_tables or []:
                metric_boost_tables[rt].append(f"matched metric: {m.name}")
            for rc in m.referenced_columns or []:
                metric_boost_cols[rc].append(f"matched metric: {m.name}")

    matched_terms: list[tuple[float, TermResponse]] = []
    term_boost_tables: dict[str, list[str]] = defaultdict(list)
    term_boost_cols: dict[str, list[str]] = defaultdict(list)
    for tm in term_rows:
        t_syns = term_syns.get(tm.id, [])
        t_tokens = tokenize_text(tm.term) | tokenize_text(tm.definition)
        for syn in t_syns:
            t_tokens |= tokenize_text(syn.synonym)
        overlap = q_tokens & t_tokens
        t_score = 0.0
        if tm.normalized_term in q_lower:
            t_score += 5.0
        for syn in t_syns:
            if syn.normalized_synonym in q_lower:
                t_score += 4.0
        t_score += 1.5 * len(overlap)
        if t_score > 0:
            item = TermResponse.model_validate(tm)
            item.synonyms = t_syns
            matched_terms.append((t_score, item))
            for rt in tm.related_tables or []:
                term_boost_tables[rt].append(f"matched term: {tm.term}")
            for rc in tm.related_columns or []:
                term_boost_cols[rc].append(f"matched term: {tm.term}")

    matched_rules: list[tuple[float, BusinessRuleResponse]] = []
    rule_boost_tables: dict[str, list[str]] = defaultdict(list)
    rule_boost_cols: dict[str, list[str]] = defaultdict(list)
    for br in rule_rows:
        r_tokens = tokenize_text(br.name) | tokenize_text(br.description)
        overlap = q_tokens & r_tokens
        r_score = 0.0
        if br.normalized_name in q_lower:
            r_score += 4.5
        r_score += 1.2 * len(overlap)
        if r_score > 0:
            matched_rules.append((r_score, BusinessRuleResponse.model_validate(br)))
            for rt in br.associated_tables or []:
                rule_boost_tables[rt].append(f"matched rule: {br.name}")
            for rc in br.associated_columns or []:
                rule_boost_cols[rc].append(f"matched rule: {br.name}")

    # Score tables and columns deterministically
    table_raw_scores: dict[str, float] = {}
    table_reasons: dict[str, list[str]] = {}
    col_scored_by_table: dict[str, list[tuple[float, list[str], object]]] = {}

    for t in tables:
        fq = f"{t.schema_name}.{t.table_name}"
        t_sem_row = table_sem.get((t.schema_name, t.table_name))
        if t_sem_row and t_sem_row.is_stale and not request.include_stale:
            t_sem_row = None
        t_syns = table_syns.get((t.schema_name, t.table_name), [])

        raw_t_score = 0.0
        reasons: list[str] = []

        if t.schema_name.lower() in q_lower:
            raw_t_score += 6.0
            reasons.append(f"matched schema: {t.schema_name}")
        else:
            schema_ov = q_tokens & tokenize_text(t.schema_name)
            if schema_ov:
                raw_t_score += 2.5 * len(schema_ov)
                reasons.append(f"matched schema tokens: {', '.join(sorted(schema_ov))}")

        if t.table_name.lower() in q_lower or fq.lower() in q_lower:
            raw_t_score += 5.0
            reasons.append(f"matched table: {fq}")

        for syn in t_syns:
            syn_l = " ".join(syn.lower().split())
            if syn_l in q_lower:
                raw_t_score += 4.5
                reasons.append(f"matched synonym: {syn}")
            else:
                syn_ov = q_tokens & tokenize_text(syn)
                if syn_ov:
                    raw_t_score += 2.0 * len(syn_ov)
                    reasons.append(f"matched synonym tokens: {', '.join(sorted(syn_ov))}")

        name_ov = q_tokens & tokenize_text(t.table_name)
        if name_ov:
            raw_t_score += 2.0 * len(name_ov)
            reasons.append(f"matched table tokens: {', '.join(sorted(name_ov))}")

        desc_text = " ".join(
            part for part in (t.description, t_sem_row.business_description if t_sem_row else None) if part
        )
        desc_ov = q_tokens & tokenize_text(desc_text)
        if desc_ov:
            raw_t_score += 1.2 * len(desc_ov)
            reasons.append(f"matched description: {', '.join(sorted(desc_ov))}")

        for r in metric_boost_tables.get(fq, []):
            raw_t_score += 2.5
            reasons.append(r)
        for r in term_boost_tables.get(fq, []):
            raw_t_score += 2.5
            reasons.append(r)
        for r in rule_boost_tables.get(fq, []):
            raw_t_score += 2.0
            reasons.append(r)

        # Score columns of this table
        scored_cols: list[tuple[float, list[str], object]] = []
        top_col_bonus = 0.0
        for c in t.columns:
            col_fq = f"{fq}.{c.column_name}"
            c_sem_row = col_sem.get((t.schema_name, t.table_name, c.column_name))
            if c_sem_row and c_sem_row.is_stale and not request.include_stale:
                c_sem_row = None
            c_syns = col_syns.get((t.schema_name, t.table_name, c.column_name), [])

            c_score = 0.0
            c_reasons: list[str] = []

            if c.column_name.lower() in q_lower:
                c_score += 4.0
                c_reasons.append(f"matched column: {c.column_name}")

            for syn in c_syns:
                syn_l = " ".join(syn.lower().split())
                if syn_l in q_lower:
                    c_score += 3.5
                    c_reasons.append(f"matched synonym: {syn}")
                else:
                    syn_ov = q_tokens & tokenize_text(syn)
                    if syn_ov:
                        c_score += 1.8 * len(syn_ov)
                        c_reasons.append(f"matched synonym tokens: {', '.join(sorted(syn_ov))}")

            c_name_ov = q_tokens & tokenize_text(c.column_name)
            if c_name_ov:
                c_score += 1.8 * len(c_name_ov)
                c_reasons.append(f"matched column tokens: {', '.join(sorted(c_name_ov))}")

            c_desc = " ".join(
                part for part in (c.description, c_sem_row.business_description if c_sem_row else None) if part
            )
            c_desc_ov = q_tokens & tokenize_text(c_desc)
            if c_desc_ov:
                c_score += 1.0 * len(c_desc_ov)
                c_reasons.append(f"matched description: {', '.join(sorted(c_desc_ov))}")

            for r in metric_boost_cols.get(col_fq, []):
                c_score += 2.0
                c_reasons.append(r)
            for r in term_boost_cols.get(col_fq, []):
                c_score += 2.0
                c_reasons.append(r)
            for r in rule_boost_cols.get(col_fq, []):
                c_score += 1.5
                c_reasons.append(r)

            udt_l = c.udt_name.lower()
            if c_score > 0 or raw_t_score > 0:
                if has_numeric_intent and udt_l in ("numeric", "decimal", "int4", "int8", "float8", "float4", "money"):
                    c_score += 0.6
                    c_reasons.append("numeric type relevance")
                if has_time_intent and ("date" in udt_l or "time" in udt_l):
                    c_score += 0.6
                    c_reasons.append("temporal type relevance")

            if c_score > 0:
                if c.column_name.lower() in q_lower or c_name_ov or c_syns or c_desc_ov or metric_boost_cols.get(col_fq):
                    reasons.append(f"matched column: {c.column_name}")
                top_col_bonus += min(c_score * 0.4, 2.0)

            scored_cols.append((c_score, c_reasons, c))

        raw_t_score += min(top_col_bonus, 6.0)
        if raw_t_score > 0 and t_sem_row and t_sem_row.is_confirmed:
            raw_t_score += 0.3

        table_raw_scores[fq] = raw_t_score
        table_reasons[fq] = list(dict.fromkeys(reasons))
        col_scored_by_table[fq] = scored_cols

    # FK connectivity expansion:
    # - 1-hop parent lookup (any matched child -> parent) across schemas
    # - 1-hop same-schema child lookup (parent in strong_tables <- child)
    # - 2-hop same-schema parent lookup from hop1_added (e.g. products <- order_items -> orders)
    strong_tables = {fq for fq, sc in table_raw_scores.items() if sc >= 2.0}
    matched_tables = {fq for fq, sc in table_raw_scores.items() if sc > 0.0}
    hop1_added: set[str] = set()
    for r in rels:
        src = f"{r.source_schema}.{r.source_table}"
        tgt = f"{r.target_schema}.{r.target_table}"
        if src in matched_tables and tgt in table_raw_scores:
            if table_raw_scores[tgt] > 0:
                if src in strong_tables:
                    table_raw_scores[tgt] += 1.0
            else:
                table_raw_scores[tgt] += 0.8
                hop1_added.add(tgt)
            if f"connected via FK to {src}" not in table_reasons[tgt]:
                table_reasons[tgt].append(f"connected via FK to {src}")
        if tgt in strong_tables and src in table_raw_scores:
            if table_raw_scores[src] > 0:
                table_raw_scores[src] += 1.0
                if f"connected via FK to {tgt}" not in table_reasons[src]:
                    table_reasons[src].append(f"connected via FK to {tgt}")
            elif r.source_schema == r.target_schema:
                table_raw_scores[src] += 0.8
                hop1_added.add(src)
                if f"connected via FK to {tgt}" not in table_reasons[src]:
                    table_reasons[src].append(f"connected via FK to {tgt}")

    if hop1_added:
        for r in rels:
            src = f"{r.source_schema}.{r.source_table}"
            tgt = f"{r.target_schema}.{r.target_table}"
            if (
                src in hop1_added
                and r.source_schema == r.target_schema
                and tgt in table_raw_scores
                and table_raw_scores[tgt] == 0.0
            ):
                table_raw_scores[tgt] += 0.5
                if f"connected via 2-hop FK to {src}" not in table_reasons[tgt]:
                    table_reasons[tgt].append(f"connected via 2-hop FK to {src}")

    candidate_tables = [t for t in tables if table_raw_scores.get(f"{t.schema_name}.{t.table_name}", 0.0) > 0]
    if not candidate_tables and tables:
        candidate_tables = list(tables)
        for t in candidate_tables:
            fq = f"{t.schema_name}.{t.table_name}"
            table_reasons[fq] = ["discovered schema fallback (no direct lexical match)"]
    max_raw = max((table_raw_scores[f"{t.schema_name}.{t.table_name}"] for t in candidate_tables), default=1.0)
    max_raw = max(max_raw, 1.0)

    candidate_tables.sort(
        key=lambda t: (
            -table_raw_scores[f"{t.schema_name}.{t.table_name}"],
            t.schema_name,
            t.table_name,
        )
    )

    truncation_reasons: list[str] = []
    truncated = False
    if len(candidate_tables) > max_tables:
        truncated = True
        truncation_reasons.append(f"max_tables={max_tables}")
    selected_tables = candidate_tables[:max_tables]
    selected_fq = {f"{t.schema_name}.{t.table_name}" for t in selected_tables}

    # Assemble ranked tables and columns within max_columns budget
    ranked_tables: list[RankedTableContext] = []
    remaining_cols = max_columns
    for t in selected_tables:
        fq = f"{t.schema_name}.{t.table_name}"
        t_sem_row = table_sem.get((t.schema_name, t.table_name))
        if t_sem_row and t_sem_row.is_stale and not request.include_stale:
            t_sem_row = None

        cols_data = col_scored_by_table[fq]
        max_col_raw = max((cs[0] for cs in cols_data), default=1.0)
        max_col_raw = max(max_col_raw, 1.0)
        # Prioritize matched columns + PK/FK columns deterministically
        sorted_cols = sorted(
            cols_data,
            key=lambda item: (
                -item[0],
                -(1 if (item[2].is_primary_key or item[2].is_foreign_key) else 0),
                item[2].ordinal_position,
            ),
        )
        ranked_cols: list[RankedColumnContext] = []
        for c_raw, c_reasons, c in sorted_cols:
            if remaining_cols <= 0:
                truncated = True
                if f"max_columns={max_columns}" not in truncation_reasons:
                    truncation_reasons.append(f"max_columns={max_columns}")
                break
            c_sem_row = col_sem.get((t.schema_name, t.table_name, c.column_name))
            if c_sem_row and c_sem_row.is_stale and not request.include_stale:
                c_sem_row = None
            ranked_cols.append(
                RankedColumnContext(
                    schema_name=t.schema_name,
                    table_name=t.table_name,
                    column_name=c.column_name,
                    data_type=c.data_type,
                    is_nullable=c.is_nullable,
                    is_primary_key=c.is_primary_key,
                    is_foreign_key=c.is_foreign_key,
                    score=round(c_raw / max_col_raw, 4) if c_raw > 0 else 0.0,
                    matched_reasons=c_reasons,
                    db_comment=c.description,
                    business_description=c_sem_row.business_description if c_sem_row else None,
                    semantic_classification=c_sem_row.semantic_classification if c_sem_row else None,
                    unit_or_format=c_sem_row.unit_or_format if c_sem_row else None,
                    synonyms=col_syns.get((t.schema_name, t.table_name, c.column_name), []),
                    is_confirmed=bool(c_sem_row.is_confirmed) if c_sem_row else False,
                )
            )
            remaining_cols -= 1

        ranked_tables.append(
            RankedTableContext(
                schema_name=t.schema_name,
                table_name=t.table_name,
                full_name=fq,
                table_type=t.table_type,
                score=round(table_raw_scores[fq] / max_raw, 4),
                matched_reasons=table_reasons[fq],
                estimated_rows=t.estimated_rows,
                primary_key_columns=list(t.primary_key_columns or []),
                db_comment=t.description,
                business_description=t_sem_row.business_description if t_sem_row else None,
                description_source=t_sem_row.source if t_sem_row else ("postgres_comment" if t.description else None),
                is_confirmed=bool(t_sem_row.is_confirmed) if t_sem_row else False,
                synonyms=table_syns.get((t.schema_name, t.table_name), []),
                columns=ranked_cols,
            )
        )

    # Join paths between top selected tables (reusing preloaded rels without extra DB queries)
    join_paths: list[JoinPathItem] = []
    top_for_joins = [t.full_name for t in ranked_tables[:4]]
    for i in range(len(top_for_joins)):
        for j in range(i + 1, len(top_for_joins)):
            paths = discover_join_paths(
                db,
                connection_id,
                top_for_joins[i],
                top_for_joins[j],
                max_depth=max_join_depth,
                max_paths=2,
                relationships=rels,
                skip_connection_check=True,
            )
            join_paths.extend(paths)
    join_paths.sort(key=lambda p: (p.path_length, -p.score, p.source_table, p.target_table))
    join_paths = join_paths[:max_relationships]

    # Include intermediate bridge tables discovered in multi-hop join_paths if budget permits
    tables_by_fq = {f"{t.schema_name}.{t.table_name}": t for t in tables}
    bridge_fqs: list[str] = []
    for jp in join_paths:
        for hop in jp.relationships:
            for node in (hop.source_table, hop.target_table):
                if node not in selected_fq and node in tables_by_fq and node not in bridge_fqs:
                    bridge_fqs.append(node)

    for bridge_fq in bridge_fqs:
        if len(ranked_tables) >= max_tables:
            truncated = True
            if f"max_tables={max_tables}" not in truncation_reasons:
                truncation_reasons.append(f"max_tables={max_tables}")
            break
        bt = tables_by_fq[bridge_fq]
        t_sem_row = table_sem.get((bt.schema_name, bt.table_name))
        if t_sem_row and t_sem_row.is_stale and not request.include_stale:
            t_sem_row = None
        bridge_cols: list[RankedColumnContext] = []
        for c in sorted(bt.columns, key=lambda col: (-(1 if (col.is_primary_key or col.is_foreign_key) else 0), col.ordinal_position)):
            if remaining_cols <= 0:
                truncated = True
                if f"max_columns={max_columns}" not in truncation_reasons:
                    truncation_reasons.append(f"max_columns={max_columns}")
                break
            c_sem_row = col_sem.get((bt.schema_name, bt.table_name, c.column_name))
            if c_sem_row and c_sem_row.is_stale and not request.include_stale:
                c_sem_row = None
            bridge_cols.append(
                RankedColumnContext(
                    schema_name=bt.schema_name,
                    table_name=bt.table_name,
                    column_name=c.column_name,
                    data_type=c.data_type,
                    is_nullable=c.is_nullable,
                    is_primary_key=c.is_primary_key,
                    is_foreign_key=c.is_foreign_key,
                    score=0.25 if (c.is_primary_key or c.is_foreign_key) else 0.0,
                    matched_reasons=["join key column"] if (c.is_primary_key or c.is_foreign_key) else [],
                    db_comment=c.description,
                    business_description=c_sem_row.business_description if c_sem_row else None,
                    semantic_classification=c_sem_row.semantic_classification if c_sem_row else None,
                    unit_or_format=c_sem_row.unit_or_format if c_sem_row else None,
                    synonyms=col_syns.get((bt.schema_name, bt.table_name, c.column_name), []),
                    is_confirmed=bool(c_sem_row.is_confirmed) if c_sem_row else False,
                )
            )
            remaining_cols -= 1
        selected_fq.add(bridge_fq)
        ranked_tables.append(
            RankedTableContext(
                schema_name=bt.schema_name,
                table_name=bt.table_name,
                full_name=bridge_fq,
                table_type=bt.table_type,
                score=0.25,
                matched_reasons=["intermediate join bridge table"],
                estimated_rows=bt.estimated_rows,
                primary_key_columns=list(bt.primary_key_columns or []),
                db_comment=bt.description,
                business_description=t_sem_row.business_description if t_sem_row else None,
                description_source=t_sem_row.source if t_sem_row else ("postgres_comment" if bt.description else None),
                is_confirmed=bool(t_sem_row.is_confirmed) if t_sem_row else False,
                synonyms=table_syns.get((bt.schema_name, bt.table_name), []),
                columns=bridge_cols,
            )
        )

    # Relevant direct relationships between selected (including bridge) tables
    rel_items: list[RelationshipContextItem] = []
    for r in rels:
        src = f"{r.source_schema}.{r.source_table}"
        tgt = f"{r.target_schema}.{r.target_table}"
        if src in selected_fq and tgt in selected_fq:
            rel_items.append(
                RelationshipContextItem(
                    constraint_name=r.constraint_name,
                    source_schema=r.source_schema,
                    source_table=r.source_table,
                    source_columns=list(r.source_columns or []),
                    target_schema=r.target_schema,
                    target_table=r.target_table,
                    target_columns=list(r.target_columns or []),
                    on_update=r.on_update,
                    on_delete=r.on_delete,
                    relationship_type=r.relationship_type,
                )
            )
    if len(rel_items) > max_relationships:
        truncated = True
        truncation_reasons.append(f"max_relationships={max_relationships}")
        rel_items = rel_items[:max_relationships]

    # Ambiguity detection among selected/all tables with matching names
    ambiguities: list[AmbiguityWarning] = []
    all_by_name: dict[str, list[str]] = defaultdict(list)
    for t in tables:
        all_by_name[t.table_name.lower()].append(f"{t.schema_name}.{t.table_name}")
    for rt in ranked_tables:
        cands = sorted(set(all_by_name.get(rt.table_name.lower(), [])))
        if len(cands) > 1 and not any(a.identifier == rt.table_name.lower() and a.object_type == "table" for a in ambiguities):
            ambiguities.append(
                AmbiguityWarning(
                    identifier=rt.table_name.lower(),
                    object_type="table",
                    candidates=cands,
                    message=f"Table '{rt.table_name}' exists in multiple schemas: {', '.join(cands)}.",
                )
            )

    # Missing metadata warnings
    missing_warnings: list[str] = []
    for rt in ranked_tables:
        if not rt.business_description and not rt.db_comment:
            missing_warnings.append(f"Table '{rt.full_name}' has no business description or database comment.")
    if has_numeric_intent and not matched_metrics:
        missing_warnings.append("Question implies numeric/monetary aggregation, but no matching business metric is defined.")

    matched_metrics.sort(key=lambda item: (-item[0], item[1].name))
    matched_terms.sort(key=lambda item: (-item[0], item[1].term))
    matched_rules.sort(key=lambda item: (-item[0], item[1].name))

    response = ContextRetrieveResponse(
        connection_id=conn.id,
        connection_name=conn.name,
        database_name=conn.database_name,
        question=request.question.strip(),
        schema_fingerprint=conn.schema_fingerprint,
        retrieved_at=datetime.now(timezone.utc),
        relevant_schemas=sorted({rt.schema_name for rt in ranked_tables}),
        tables=ranked_tables,
        relationships=rel_items,
        join_paths=join_paths,
        metrics=[m for _, m in matched_metrics[:10]],
        terms=[t for _, t in matched_terms[:10]],
        business_rules=[r for _, r in matched_rules[:10]],
        ambiguities=ambiguities,
        missing_metadata_warnings=missing_warnings,
        limits={
            "max_tables": max_tables,
            "max_columns": max_columns,
            "max_relationships": max_relationships,
            "max_join_depth": max_join_depth,
            "max_response_bytes": max_bytes,
        },
        truncated=truncated,
        truncation_reasons=truncation_reasons,
    )

    def _serialized_size(resp_obj: ContextRetrieveResponse) -> int:
        return len(json.dumps(resp_obj.model_dump(mode="json"), separators=(",", ":")).encode("utf-8"))

    def _mark_byte_truncated() -> None:
        response.truncated = True
        reason = f"max_response_bytes={max_bytes}"
        if reason not in response.truncation_reasons:
            response.truncation_reasons.append(reason)

    # Strictly enforce CONTEXT_MAX_RESPONSE_BYTES across tables, secondary lists, and columns
    while _serialized_size(response) > max_bytes and len(response.tables) > 1:
        _mark_byte_truncated()
        response.tables.pop()

    for attr in ("join_paths", "relationships", "business_rules", "terms", "metrics", "missing_metadata_warnings", "ambiguities"):
        seq = getattr(response, attr)
        while _serialized_size(response) > max_bytes and seq:
            _mark_byte_truncated()
            seq.pop()

    while _serialized_size(response) > max_bytes and response.tables and response.tables[0].columns:
        _mark_byte_truncated()
        response.tables[0].columns.pop()

    if _serialized_size(response) > max_bytes and response.tables:
        _mark_byte_truncated()
        response.tables.clear()

    response.relevant_schemas = sorted({rt.schema_name for rt in response.tables})
    return response
