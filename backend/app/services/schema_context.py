from collections import defaultdict
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.models.schema_metadata import (
    DiscoveredRelationship,
    DiscoveredSchema,
    DiscoveredTable,
)
from app.models.semantic import (
    SemanticColumnMetadata,
    SemanticSynonym,
    SemanticTableMetadata,
)
from app.schemas.context import (
    AmbiguityWarning,
    ColumnContextItem,
    IndexContextItem,
    RelationshipContextItem,
    SchemaContextOverview,
    SchemaSummaryItem,
    TableContextItem,
)
from app.services.connection import get_connection
from app.services.schema_metadata import TableNotFoundError


def _load_semantic_maps(db: Session, connection_id: uuid.UUID):
    table_sem_rows = list(
        db.execute(
            select(SemanticTableMetadata).where(
                SemanticTableMetadata.connection_id == connection_id
            )
        )
        .scalars()
        .all()
    )
    col_sem_rows = list(
        db.execute(
            select(SemanticColumnMetadata).where(
                SemanticColumnMetadata.connection_id == connection_id
            )
        )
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

    table_sem = {(r.schema_name, r.table_name): r for r in table_sem_rows}
    col_sem = {(r.schema_name, r.table_name, r.column_name): r for r in col_sem_rows}
    table_syns: dict[tuple[str, str], list[str]] = defaultdict(list)
    col_syns: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    for s in syn_rows:
        if s.target_type == "table" and s.schema_name and s.table_name:
            table_syns[(s.schema_name, s.table_name)].append(s.synonym)
        elif s.target_type == "column" and s.schema_name and s.table_name and s.column_name:
            col_syns[(s.schema_name, s.table_name, s.column_name)].append(s.synonym)

    return table_sem, col_sem, table_syns, col_syns


def _build_table_context_item(
    t: DiscoveredTable,
    *,
    table_sem: dict,
    col_sem: dict,
    table_syns: dict,
    col_syns: dict,
    all_rels: list[DiscoveredRelationship],
    column_filter: set[str] | None = None,
    max_columns: int | None = None,
) -> TableContextItem:
    t_sem = table_sem.get((t.schema_name, t.table_name))
    cols: list[ColumnContextItem] = []
    for c in sorted(t.columns, key=lambda col: col.ordinal_position):
        if column_filter is not None and c.column_name.lower() not in column_filter:
            continue
        c_sem = col_sem.get((t.schema_name, t.table_name, c.column_name))
        cols.append(
            ColumnContextItem(
                column_name=c.column_name,
                ordinal_position=c.ordinal_position,
                data_type=c.data_type,
                udt_name=c.udt_name,
                is_nullable=c.is_nullable,
                default_expression=c.default_expression,
                is_primary_key=c.is_primary_key,
                is_foreign_key=c.is_foreign_key,
                db_comment=c.description,
                business_description=c_sem.business_description if c_sem else None,
                semantic_classification=c_sem.semantic_classification if c_sem else None,
                unit_or_format=c_sem.unit_or_format if c_sem else None,
                synonyms=col_syns.get((t.schema_name, t.table_name, c.column_name), []),
                description_source=c_sem.source if c_sem else ("postgres_comment" if c.description else None),
                is_confirmed=bool(c_sem.is_confirmed) if c_sem else False,
                is_stale=bool(c_sem.is_stale) if c_sem else False,
            )
        )
        if max_columns is not None and len(cols) >= max_columns:
            break

    idxs = [
        IndexContextItem(
            index_name=ix.index_name,
            is_unique=ix.is_unique,
            is_primary=ix.is_primary,
            index_method=ix.index_method,
            columns_or_expressions=list(ix.columns_or_expressions or []),
        )
        for ix in sorted(t.indexes, key=lambda i: i.index_name)
    ]

    rel_items = [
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
        for r in all_rels
        if (r.source_schema == t.schema_name and r.source_table == t.table_name)
        or (r.target_schema == t.schema_name and r.target_table == t.table_name)
    ]

    return TableContextItem(
        schema_name=t.schema_name,
        table_name=t.table_name,
        full_name=f"{t.schema_name}.{t.table_name}",
        table_type=t.table_type,
        estimated_rows=t.estimated_rows,
        primary_key_columns=list(t.primary_key_columns or []),
        db_comment=t.description,
        business_description=t_sem.business_description if t_sem else None,
        description_source=t_sem.source if t_sem else ("postgres_comment" if t.description else None),
        is_confirmed=bool(t_sem.is_confirmed) if t_sem else False,
        is_stale=bool(t_sem.is_stale) if t_sem else False,
        synonyms=table_syns.get((t.schema_name, t.table_name), []),
        columns=cols,
        indexes=idxs,
        relationships=rel_items,
    )


def detect_ambiguities(tables: list[DiscoveredTable]) -> list[AmbiguityWarning]:
    """Detect duplicate table names across schemas and duplicate column names across tables."""
    warnings: list[AmbiguityWarning] = []
    by_table_name: dict[str, list[str]] = defaultdict(list)
    by_col_name: dict[str, list[str]] = defaultdict(list)

    for t in tables:
        fq = f"{t.schema_name}.{t.table_name}"
        by_table_name[t.table_name.lower()].append(fq)
        for c in t.columns:
            by_col_name[c.column_name.lower()].append(f"{fq}.{c.column_name}")

    for name in sorted(by_table_name):
        cands = sorted(set(by_table_name[name]))
        if len(cands) > 1:
            warnings.append(
                AmbiguityWarning(
                    identifier=name,
                    object_type="table",
                    candidates=cands,
                    message=f"Table name '{name}' appears in multiple schemas: {', '.join(cands)}.",
                )
            )

    for col_name in sorted(by_col_name):
        cands = sorted(set(by_col_name[col_name]))
        if len(cands) > 1:
            warnings.append(
                AmbiguityWarning(
                    identifier=col_name,
                    object_type="column",
                    candidates=cands,
                    message=f"Column '{col_name}' appears in multiple tables: {', '.join(cands)}.",
                )
            )
    return warnings


def get_schema_context_overview(
    db: Session,
    connection_id: uuid.UUID,
    *,
    schema_name: str | None = None,
    table_filter: str | None = None,
    max_tables: int | None = None,
    max_columns: int | None = None,
) -> SchemaContextOverview:
    conn = get_connection(db, connection_id)
    limit_tables = max_tables if max_tables is not None else settings.CONTEXT_MAX_TABLES
    limit_columns = max_columns if max_columns is not None else settings.CONTEXT_MAX_COLUMNS

    schemas = list(
        db.execute(
            select(DiscoveredSchema)
            .where(DiscoveredSchema.connection_id == connection_id)
            .order_by(DiscoveredSchema.schema_name.asc())
        )
        .scalars()
        .all()
    )

    stmt = (
        select(DiscoveredTable)
        .where(DiscoveredTable.connection_id == connection_id)
        .options(
            selectinload(DiscoveredTable.columns),
            selectinload(DiscoveredTable.indexes),
        )
        .order_by(DiscoveredTable.schema_name.asc(), DiscoveredTable.table_name.asc())
    )
    if schema_name:
        stmt = stmt.where(DiscoveredTable.schema_name == schema_name)
    if table_filter:
        stmt = stmt.where(DiscoveredTable.table_name.ilike(f"%{table_filter.strip()}%"))

    all_tables = list(db.execute(stmt).scalars().all())
    all_rels = list(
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
    table_sem, col_sem, table_syns, col_syns = _load_semantic_maps(db, connection_id)

    table_counts_by_schema: dict[str, int] = defaultdict(int)
    for t in all_tables:
        table_counts_by_schema[t.schema_name] += 1

    schema_summaries = [
        SchemaSummaryItem(
            schema_name=s.schema_name,
            is_accessible=s.is_accessible,
            description=s.description,
            table_count=table_counts_by_schema.get(s.schema_name, 0),
        )
        for s in schemas
    ]

    truncated = len(all_tables) > limit_tables
    selected_tables = all_tables[:limit_tables]

    remaining_cols = limit_columns
    table_items: list[TableContextItem] = []
    for t in selected_tables:
        if remaining_cols <= 0:
            truncated = True
            break
        item = _build_table_context_item(
            t,
            table_sem=table_sem,
            col_sem=col_sem,
            table_syns=table_syns,
            col_syns=col_syns,
            all_rels=all_rels,
            max_columns=remaining_cols,
        )
        if len(item.columns) < len(t.columns):
            truncated = True
        remaining_cols -= len(item.columns)
        table_items.append(item)

    return SchemaContextOverview(
        connection_id=conn.id,
        connection_name=conn.name,
        db_type=conn.db_type,
        database_name=conn.database_name,
        schema_fingerprint=conn.schema_fingerprint,
        last_refreshed_at=conn.last_refreshed_at,
        schemas=schema_summaries,
        tables=table_items,
        ambiguities=detect_ambiguities(selected_tables),
        total_tables=len(all_tables),
        truncated=truncated,
    )


def get_table_context(
    db: Session,
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    *,
    column_names: list[str] | None = None,
) -> TableContextItem:
    get_connection(db, connection_id)
    table = db.execute(
        select(DiscoveredTable)
        .where(
            DiscoveredTable.connection_id == connection_id,
            DiscoveredTable.schema_name == schema_name,
            DiscoveredTable.table_name == table_name,
        )
        .options(
            selectinload(DiscoveredTable.columns),
            selectinload(DiscoveredTable.indexes),
        )
    ).scalar_one_or_none()
    if table is None:
        raise TableNotFoundError(f"Table '{schema_name}.{table_name}' not found.")

    all_rels = list(
        db.execute(
            select(DiscoveredRelationship).where(
                DiscoveredRelationship.connection_id == connection_id
            )
        )
        .scalars()
        .all()
    )
    table_sem, col_sem, table_syns, col_syns = _load_semantic_maps(db, connection_id)
    col_filter = {c.strip().lower() for c in column_names} if column_names else None
    return _build_table_context_item(
        table,
        table_sem=table_sem,
        col_sem=col_sem,
        table_syns=table_syns,
        col_syns=col_syns,
        all_rels=all_rels,
        column_filter=col_filter,
    )


def get_relationships_context(
    db: Session,
    connection_id: uuid.UUID,
    *,
    schema_name: str | None = None,
    table_name: str | None = None,
    max_relationships: int | None = None,
) -> list[RelationshipContextItem]:
    get_connection(db, connection_id)
    limit = max_relationships if max_relationships is not None else settings.CONTEXT_MAX_RELATIONSHIPS
    stmt = (
        select(DiscoveredRelationship)
        .where(DiscoveredRelationship.connection_id == connection_id)
        .order_by(
            DiscoveredRelationship.source_schema.asc(),
            DiscoveredRelationship.source_table.asc(),
            DiscoveredRelationship.constraint_name.asc(),
        )
    )
    rels = list(db.execute(stmt).scalars().all())
    if schema_name and table_name:
        rels = [
            r
            for r in rels
            if (r.source_schema == schema_name and r.source_table == table_name)
            or (r.target_schema == schema_name and r.target_table == table_name)
        ]
    elif schema_name:
        rels = [
            r for r in rels if r.source_schema == schema_name or r.target_schema == schema_name
        ]
    return [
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
        for r in rels[:limit]
    ]
