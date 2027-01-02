from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import logging
from typing import Sequence
import uuid

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from app.models.schema_metadata import (
    DiscoveredColumn,
    DiscoveredIndex,
    DiscoveredRelationship,
    DiscoveredSchema,
    DiscoveredTable,
)
from app.services.connection import ConnectionConfigurationError, get_connection
from app.services.connection_manager import connection_manager
from app.services.crypto import CryptoError
from app.services.schema_discovery import (
    DiscoveredColumnData,
    DiscoveredIndexData,
    DiscoveredRelationshipData,
    DiscoveredSchemaData,
    DiscoveredTableData,
    DiscoveryResult,
    SchemaDiscoveryError,
    discover_postgres_schema,
)

logger = logging.getLogger(__name__)


class MetadataServiceError(Exception):
    """Base exception for schema metadata storage and retrieval."""


class MetadataPersistenceError(MetadataServiceError):
    """Raised when persisting or querying stored schema metadata fails."""


class TableNotFoundError(MetadataServiceError):
    """Raised when a requested table is not found in stored metadata."""


class AmbiguousTableError(MetadataServiceError):
    """Raised when a table name exists in multiple schemas and no schema_name was specified."""


@dataclass(frozen=True)
class RelationshipChange:
    constraint_name: str
    source_schema: str
    source_table: str
    source_columns: list[str]
    target_schema: str
    target_table: str
    target_columns: list[str]
    on_update: str
    on_delete: str


@dataclass(frozen=True)
class TableDiff:
    table: str
    table_type_changed: bool = False
    old_table_type: str | None = None
    new_table_type: str | None = None
    added_columns: list[str] = field(default_factory=list)
    removed_columns: list[str] = field(default_factory=list)
    changed_columns: list[str] = field(default_factory=list)
    primary_key_changed: bool = False
    added_indexes: list[str] = field(default_factory=list)
    removed_indexes: list[str] = field(default_factory=list)
    modified_indexes: list[str] = field(default_factory=list)
    indexes_changed: bool = False


@dataclass(frozen=True)
class SchemaDiff:
    added_tables: list[str] = field(default_factory=list)
    removed_tables: list[str] = field(default_factory=list)
    modified_tables: list[TableDiff] = field(default_factory=list)
    added_relationships: list[RelationshipChange] = field(default_factory=list)
    removed_relationships: list[RelationshipChange] = field(default_factory=list)
    modified_relationships: list[RelationshipChange] = field(default_factory=list)


@dataclass(frozen=True)
class SchemaRefreshResult:
    connection_id: uuid.UUID
    schema_fingerprint: str
    previous_fingerprint: str | None
    changed: bool
    is_partial: bool
    inaccessible_schemas: list[str]
    preserved_schemas: list[str]
    removed_schemas: list[str]
    schemas_count: int
    tables_count: int
    relationships_count: int
    refreshed_at: datetime
    diff: SchemaDiff


def compute_schema_fingerprint(discovery: DiscoveryResult) -> str:
    """
    Compute a deterministic SHA-256 fingerprint of discovered schema structure.
    Excludes unstable fields like timestamps and estimated_rows.
    """
    canonical = {
        "schemas": [
            {
                "schema_name": s.schema_name,
                "is_system": s.is_system,
                "is_accessible": s.is_accessible,
                "tables": [
                    {
                        "table_name": t.table_name,
                        "table_type": t.table_type,
                        "primary_key_columns": list(t.primary_key_columns),
                        "columns": [
                            {
                                "column_name": c.column_name,
                                "ordinal_position": c.ordinal_position,
                                "data_type": c.data_type,
                                "udt_name": c.udt_name,
                                "is_nullable": c.is_nullable,
                                "default_expression": c.default_expression,
                                "is_primary_key": c.is_primary_key,
                                "is_foreign_key": c.is_foreign_key,
                            }
                            for c in sorted(t.columns, key=lambda col: col.ordinal_position)
                        ],
                        "indexes": [
                            {
                                "index_name": ix.index_name,
                                "is_unique": ix.is_unique,
                                "is_primary": ix.is_primary,
                                "index_method": ix.index_method,
                                "columns_or_expressions": ix.columns_or_expressions,
                            }
                            for ix in sorted(t.indexes, key=lambda idx: idx.index_name)
                        ],
                    }
                    for t in sorted(s.tables, key=lambda tbl: tbl.table_name)
                ],
            }
            for s in sorted(discovery.schemas, key=lambda sch: sch.schema_name)
        ],
        "relationships": [
            {
                "constraint_name": r.constraint_name,
                "source_schema": r.source_schema,
                "source_table": r.source_table,
                "source_columns": list(r.source_columns),
                "target_schema": r.target_schema,
                "target_table": r.target_table,
                "target_columns": list(r.target_columns),
                "on_update": r.on_update,
                "on_delete": r.on_delete,
                "relationship_type": r.relationship_type,
            }
            for r in sorted(
                discovery.relationships,
                key=lambda rel: (rel.source_schema, rel.source_table, rel.constraint_name),
            )
        ],
    }

    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _rel_tuple(rel: DiscoveredRelationship | DiscoveredRelationshipData) -> tuple:
    return (
        tuple(rel.source_columns),
        rel.target_schema,
        rel.target_table,
        tuple(rel.target_columns),
        rel.on_update,
        rel.on_delete,
        rel.relationship_type,
    )


def _to_rel_change(rel: DiscoveredRelationship | DiscoveredRelationshipData) -> RelationshipChange:
    return RelationshipChange(
        constraint_name=rel.constraint_name,
        source_schema=rel.source_schema,
        source_table=rel.source_table,
        source_columns=list(rel.source_columns),
        target_schema=rel.target_schema,
        target_table=rel.target_table,
        target_columns=list(rel.target_columns),
        on_update=rel.on_update,
        on_delete=rel.on_delete,
    )


def compute_schema_diff(
    existing_tables: Sequence[DiscoveredTable],
    new_discovery: DiscoveryResult,
    existing_relationships: Sequence[DiscoveredRelationship] | None = None,
    preserved_schemas: set[str] | None = None,
    ignored_schemas: set[str] | None = None,
) -> SchemaDiff:
    """
    Compare existing stored tables and relationships against a fresh DiscoveryResult.
    Tables and relationships belonging to preserved (inaccessible) or ignored schemas
    are excluded from removal diffs so inaccessible schemas are not treated as deleted.
    """
    skip_schemas = (preserved_schemas or set()) | (ignored_schemas or set())

    old_map: dict[str, DiscoveredTable] = {
        f"{t.schema_name}.{t.table_name}": t
        for t in existing_tables
        if t.schema_name not in skip_schemas
    }
    new_map: dict[str, DiscoveredTableData] = {}
    for s in new_discovery.schemas:
        if s.schema_name in skip_schemas:
            continue
        for t in s.tables:
            new_map[f"{t.schema_name}.{t.table_name}"] = t

    old_keys = set(old_map.keys())
    new_keys = set(new_map.keys())

    added_tables = sorted(new_keys - old_keys)
    removed_tables = sorted(old_keys - new_keys)
    modified_tables: list[TableDiff] = []

    for key in sorted(old_keys & new_keys):
        old_t = old_map[key]
        new_t = new_map[key]

        table_type_changed = old_t.table_type != new_t.table_type

        old_cols = {
            c.column_name: (
                c.ordinal_position,
                c.data_type,
                c.udt_name,
                c.is_nullable,
                c.default_expression,
                c.is_primary_key,
                c.is_foreign_key,
            )
            for c in old_t.columns
        }
        new_cols = {
            c.column_name: (
                c.ordinal_position,
                c.data_type,
                c.udt_name,
                c.is_nullable,
                c.default_expression,
                c.is_primary_key,
                c.is_foreign_key,
            )
            for c in new_t.columns
        }

        added_cols = sorted(set(new_cols.keys()) - set(old_cols.keys()))
        removed_cols = sorted(set(old_cols.keys()) - set(new_cols.keys()))
        changed_cols = sorted(
            col_name
            for col_name in (set(old_cols.keys()) & set(new_cols.keys()))
            if old_cols[col_name] != new_cols[col_name]
        )

        pk_changed = list(old_t.primary_key_columns or []) != list(new_t.primary_key_columns)

        old_idx_map = {
            ix.index_name: (
                ix.is_unique,
                ix.is_primary,
                ix.index_method,
                json.dumps(ix.columns_or_expressions, sort_keys=True),
            )
            for ix in old_t.indexes
        }
        new_idx_map = {
            ix.index_name: (
                ix.is_unique,
                ix.is_primary,
                ix.index_method,
                json.dumps(ix.columns_or_expressions, sort_keys=True),
            )
            for ix in new_t.indexes
        }
        added_indexes = sorted(set(new_idx_map.keys()) - set(old_idx_map.keys()))
        removed_indexes = sorted(set(old_idx_map.keys()) - set(new_idx_map.keys()))
        modified_indexes = sorted(
            ix_name
            for ix_name in (set(old_idx_map.keys()) & set(new_idx_map.keys()))
            if old_idx_map[ix_name] != new_idx_map[ix_name]
        )
        idx_changed = bool(added_indexes or removed_indexes or modified_indexes)

        if (
            table_type_changed
            or added_cols
            or removed_cols
            or changed_cols
            or pk_changed
            or idx_changed
        ):
            modified_tables.append(
                TableDiff(
                    table=key,
                    table_type_changed=table_type_changed,
                    old_table_type=old_t.table_type if table_type_changed else None,
                    new_table_type=new_t.table_type if table_type_changed else None,
                    added_columns=added_cols,
                    removed_columns=removed_cols,
                    changed_columns=changed_cols,
                    primary_key_changed=pk_changed,
                    added_indexes=added_indexes,
                    removed_indexes=removed_indexes,
                    modified_indexes=modified_indexes,
                    indexes_changed=idx_changed,
                )
            )

    # Compare relationships (foreign keys)
    if existing_relationships is None:
        old_rels_list = [rel for t in existing_tables for rel in t.outgoing_relationships]
    else:
        old_rels_list = list(existing_relationships)

    old_rel_map = {
        (r.source_schema, r.source_table, r.constraint_name): r
        for r in old_rels_list
        if r.source_schema not in skip_schemas
    }
    new_rel_map = {
        (r.source_schema, r.source_table, r.constraint_name): r
        for r in new_discovery.relationships
        if r.source_schema not in skip_schemas
    }

    old_rel_keys = set(old_rel_map.keys())
    new_rel_keys = set(new_rel_map.keys())

    added_relationships = [
        _to_rel_change(new_rel_map[k]) for k in sorted(new_rel_keys - old_rel_keys)
    ]
    removed_relationships = [
        _to_rel_change(old_rel_map[k]) for k in sorted(old_rel_keys - new_rel_keys)
    ]
    modified_relationships = [
        _to_rel_change(new_rel_map[k])
        for k in sorted(old_rel_keys & new_rel_keys)
        if _rel_tuple(old_rel_map[k]) != _rel_tuple(new_rel_map[k])
    ]

    return SchemaDiff(
        added_tables=added_tables,
        removed_tables=removed_tables,
        modified_tables=modified_tables,
        added_relationships=added_relationships,
        removed_relationships=removed_relationships,
        modified_relationships=modified_relationships,
    )


def _schema_data_from_model(
    schema_model: DiscoveredSchema,
    is_accessible_override: bool | None = None,
) -> tuple[DiscoveredSchemaData, list[DiscoveredRelationshipData]]:
    """Convert a preserved DiscoveredSchema ORM tree back into DiscoveryResult dataclasses for fingerprinting."""
    tables_data: list[DiscoveredTableData] = []
    rels_data: list[DiscoveredRelationshipData] = []
    for t in schema_model.tables:
        cols_data = [
            DiscoveredColumnData(
                column_name=c.column_name,
                ordinal_position=c.ordinal_position,
                data_type=c.data_type,
                udt_name=c.udt_name,
                is_nullable=c.is_nullable,
                default_expression=c.default_expression,
                is_primary_key=c.is_primary_key,
                is_foreign_key=c.is_foreign_key,
                description=c.description,
            )
            for c in t.columns
        ]
        idxs_data = [
            DiscoveredIndexData(
                index_name=ix.index_name,
                is_unique=ix.is_unique,
                is_primary=ix.is_primary,
                index_method=ix.index_method,
                columns_or_expressions=list(ix.columns_or_expressions),
            )
            for ix in t.indexes
        ]
        tables_data.append(
            DiscoveredTableData(
                schema_name=t.schema_name,
                table_name=t.table_name,
                table_type=t.table_type,
                owner=t.owner,
                estimated_rows=t.estimated_rows,
                description=t.description,
                columns=cols_data,
                primary_key_columns=list(t.primary_key_columns or []),
                indexes=idxs_data,
            )
        )
        for r in t.outgoing_relationships:
            rels_data.append(
                DiscoveredRelationshipData(
                    constraint_name=r.constraint_name,
                    source_schema=r.source_schema,
                    source_table=r.source_table,
                    source_columns=list(r.source_columns),
                    target_schema=r.target_schema,
                    target_table=r.target_table,
                    target_columns=list(r.target_columns),
                    on_update=r.on_update,
                    on_delete=r.on_delete,
                    relationship_type=r.relationship_type,
                )
            )

    s_data = DiscoveredSchemaData(
        schema_name=schema_model.schema_name,
        owner=schema_model.owner,
        is_system=schema_model.is_system,
        is_accessible=(
            is_accessible_override
            if is_accessible_override is not None
            else schema_model.is_accessible
        ),
        description=schema_model.description,
        tables=tables_data,
    )
    return s_data, rels_data


def refresh_connection_schema(
    db: Session,
    connection_id: uuid.UUID,
    include_system_schemas: bool = False,
    schema_names: list[str] | None = None,
) -> SchemaRefreshResult:
    """
    Discover external PostgreSQL schema and update stored metadata atomically:
    - Accessible schemas: replaced with fresh metadata.
    - Inaccessible schemas: existing stored metadata is preserved and marked is_accessible=False.
    - Absent schemas: confirmed-dropped schemas are removed cleanly.
    If discovery or persistence fails, existing stored metadata is left untouched.
    """
    conn = get_connection(db, connection_id)

    try:
        ext_engine = connection_manager.get_engine(conn)
    except CryptoError as exc:
        raise ConnectionConfigurationError(str(exc)) from exc

    # Run external discovery BEFORE mutating any internal metadata
    try:
        discovery = discover_postgres_schema(
            ext_engine,
            include_system_schemas=include_system_schemas,
            schema_names=schema_names,
        )
    except SchemaDiscoveryError as exc:
        conn.status = "failed"
        conn.last_error_category = exc.category
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        raise

    previous_fingerprint = conn.schema_fingerprint
    refreshed_at = datetime.now(timezone.utc)

    try:
        existing_schemas = (
            db.execute(
                select(DiscoveredSchema)
                .where(DiscoveredSchema.connection_id == connection_id)
                .options(
                    selectinload(DiscoveredSchema.tables).selectinload(DiscoveredTable.columns),
                    selectinload(DiscoveredSchema.tables).selectinload(DiscoveredTable.indexes),
                    selectinload(DiscoveredSchema.tables).selectinload(DiscoveredTable.outgoing_relationships),
                )
            )
            .scalars()
            .all()
        )
        existing_schemas_by_name = {s.schema_name: s for s in existing_schemas}
        existing_tables = [t for s in existing_schemas for t in s.tables]
        existing_relationships = [r for t in existing_tables for r in t.outgoing_relationships]

        discovered_by_name = {s.schema_name: s for s in discovery.schemas}

        preserved_schemas: list[str] = []
        removed_schemas: list[str] = []
        ignored_schemas: set[str] = set()

        # 1. Identify inaccessible schemas to preserve vs. absent schemas to remove
        for s_name, s_data in discovered_by_name.items():
            if not s_data.is_accessible and s_name in existing_schemas_by_name:
                preserved_schemas.append(s_name)

        for old_name, old_schema in existing_schemas_by_name.items():
            if old_name not in discovered_by_name:
                # If include_system_schemas=False, don't treat system schemas as deleted
                if old_schema.is_system and not include_system_schemas:
                    ignored_schemas.add(old_name)
                else:
                    removed_schemas.append(old_name)

        removed_schemas.sort()
        preserved_schemas.sort()

        diff = compute_schema_diff(
            existing_tables,
            discovery,
            existing_relationships=existing_relationships,
            preserved_schemas=set(preserved_schemas),
            ignored_schemas=ignored_schemas,
        )

        # 2. Build effective DiscoveryResult (including preserved inaccessible schemas) for fingerprint
        effective_schemas: list[DiscoveredSchemaData] = []
        effective_relationships: list[DiscoveredRelationshipData] = list(discovery.relationships)

        for s_data in discovery.schemas:
            if not s_data.is_accessible and s_data.schema_name in existing_schemas_by_name:
                preserved_s_data, preserved_rels = _schema_data_from_model(
                    existing_schemas_by_name[s_data.schema_name],
                    is_accessible_override=False,
                )
                effective_schemas.append(preserved_s_data)
                effective_relationships.extend(preserved_rels)
            else:
                effective_schemas.append(s_data)

        for ign_name in sorted(ignored_schemas):
            ign_s_data, ign_rels = _schema_data_from_model(existing_schemas_by_name[ign_name])
            effective_schemas.append(ign_s_data)
            effective_relationships.extend(ign_rels)

        effective_discovery = DiscoveryResult(
            database_name=discovery.database_name,
            schemas=effective_schemas,
            relationships=effective_relationships,
            is_partial=discovery.is_partial,
            inaccessible_schemas=discovery.inaccessible_schemas,
        )
        new_fingerprint = compute_schema_fingerprint(effective_discovery)

        # 3. Apply atomic metadata updates inside this single transaction
        # Delete confirmed-absent schemas and accessible schemas (to be re-inserted cleanly)
        for old_name in removed_schemas:
            db.delete(existing_schemas_by_name[old_name])

        for s_data in discovery.schemas:
            if s_data.is_accessible and s_data.schema_name in existing_schemas_by_name:
                db.delete(existing_schemas_by_name[s_data.schema_name])

        db.flush()

        table_models_by_key: dict[tuple[str, str], DiscoveredTable] = {}
        total_tables = 0
        total_relationships = 0

        for s_data in discovery.schemas:
            if not s_data.is_accessible and s_data.schema_name in existing_schemas_by_name:
                # Preserve existing inaccessible schema & its tables/columns/indexes/relationships
                old_schema = existing_schemas_by_name[s_data.schema_name]
                old_schema.is_accessible = False
                old_schema.owner = s_data.owner
                old_schema.description = s_data.description
                # Intentionally keep old_schema.discovered_at to reflect last successful refresh time
                total_tables += len(old_schema.tables)
                for t in old_schema.tables:
                    total_relationships += len(t.outgoing_relationships)
                continue

            schema_model = DiscoveredSchema(
                connection_id=connection_id,
                schema_name=s_data.schema_name,
                owner=s_data.owner,
                is_system=s_data.is_system,
                is_accessible=s_data.is_accessible,
                description=s_data.description,
                discovered_at=refreshed_at,
            )
            db.add(schema_model)
            db.flush()

            for t_data in s_data.tables:
                total_tables += 1
                table_model = DiscoveredTable(
                    connection_id=connection_id,
                    schema_id=schema_model.id,
                    schema_name=t_data.schema_name,
                    table_name=t_data.table_name,
                    table_type=t_data.table_type,
                    owner=t_data.owner,
                    estimated_rows=t_data.estimated_rows,
                    primary_key_columns=list(t_data.primary_key_columns),
                    description=t_data.description,
                    discovered_at=refreshed_at,
                )
                db.add(table_model)
                db.flush()
                table_models_by_key[(t_data.schema_name, t_data.table_name)] = table_model

                for c_data in t_data.columns:
                    db.add(
                        DiscoveredColumn(
                            table_id=table_model.id,
                            column_name=c_data.column_name,
                            ordinal_position=c_data.ordinal_position,
                            data_type=c_data.data_type,
                            udt_name=c_data.udt_name,
                            is_nullable=c_data.is_nullable,
                            default_expression=c_data.default_expression,
                            is_primary_key=c_data.is_primary_key,
                            is_foreign_key=c_data.is_foreign_key,
                            description=c_data.description,
                        )
                    )

                for ix_data in t_data.indexes:
                    db.add(
                        DiscoveredIndex(
                            table_id=table_model.id,
                            index_name=ix_data.index_name,
                            is_unique=ix_data.is_unique,
                            is_primary=ix_data.is_primary,
                            index_method=ix_data.index_method,
                            columns_or_expressions=list(ix_data.columns_or_expressions),
                        )
                    )

        for r_data in discovery.relationships:
            src_table = table_models_by_key.get((r_data.source_schema, r_data.source_table))
            if src_table is None:
                continue
            total_relationships += 1
            db.add(
                DiscoveredRelationship(
                    connection_id=connection_id,
                    source_table_id=src_table.id,
                    constraint_name=r_data.constraint_name,
                    source_schema=r_data.source_schema,
                    source_table=r_data.source_table,
                    source_columns=list(r_data.source_columns),
                    target_schema=r_data.target_schema,
                    target_table=r_data.target_table,
                    target_columns=list(r_data.target_columns),
                    on_update=r_data.on_update,
                    on_delete=r_data.on_delete,
                    relationship_type=r_data.relationship_type,
                )
            )

        for ign_name in ignored_schemas:
            ign_schema = existing_schemas_by_name[ign_name]
            total_tables += len(ign_schema.tables)
            for t in ign_schema.tables:
                total_relationships += len(t.outgoing_relationships)

        conn.schema_fingerprint = new_fingerprint
        conn.last_refreshed_at = refreshed_at
        conn.status = "connected"
        conn.last_error_category = None

        from app.services.semantic_metadata import reconcile_semantic_metadata

        reconcile_semantic_metadata(db, connection_id)

        db.commit()

        return SchemaRefreshResult(
            connection_id=connection_id,
            schema_fingerprint=new_fingerprint,
            previous_fingerprint=previous_fingerprint,
            changed=(previous_fingerprint != new_fingerprint),
            is_partial=discovery.is_partial,
            inaccessible_schemas=discovery.inaccessible_schemas,
            preserved_schemas=preserved_schemas,
            removed_schemas=removed_schemas,
            schemas_count=len(effective_schemas),
            tables_count=total_tables,
            relationships_count=total_relationships,
            refreshed_at=refreshed_at,
            diff=diff,
        )
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Failed to persist schema metadata for connection_id=%s", connection_id)
        raise MetadataPersistenceError("Failed to save discovered schema metadata.") from exc


def get_stored_schemas(
    db: Session,
    connection_id: uuid.UUID,
) -> Sequence[DiscoveredSchema]:
    """List stored schemas for a registered connection."""
    get_connection(db, connection_id)
    try:
        statement = (
            select(DiscoveredSchema)
            .where(DiscoveredSchema.connection_id == connection_id)
            .order_by(DiscoveredSchema.schema_name)
        )
        return db.execute(statement).scalars().all()
    except SQLAlchemyError as exc:
        raise MetadataPersistenceError("Failed to retrieve stored schemas.") from exc


def get_stored_tables(
    db: Session,
    connection_id: uuid.UUID,
    schema_name: str | None = None,
) -> Sequence[DiscoveredTable]:
    """List stored tables and views for a registered connection, optionally filtered by schema."""
    get_connection(db, connection_id)
    try:
        statement = select(DiscoveredTable).where(
            DiscoveredTable.connection_id == connection_id
        )
        if schema_name is not None:
            statement = statement.where(DiscoveredTable.schema_name == schema_name)
        statement = statement.order_by(
            DiscoveredTable.schema_name, DiscoveredTable.table_name
        )
        return db.execute(statement).scalars().all()
    except SQLAlchemyError as exc:
        raise MetadataPersistenceError("Failed to retrieve stored tables.") from exc


def get_stored_table_detail(
    db: Session,
    connection_id: uuid.UUID,
    table_name: str,
    schema_name: str | None = None,
) -> DiscoveredTable:
    """
    Retrieve detailed stored metadata (columns, indexes, relationships) for a table or view.
    If schema_name is omitted and multiple schemas contain table_name, raises AmbiguousTableError.
    """
    get_connection(db, connection_id)
    try:
        statement = (
            select(DiscoveredTable)
            .where(
                DiscoveredTable.connection_id == connection_id,
                DiscoveredTable.table_name == table_name,
            )
            .options(
                selectinload(DiscoveredTable.columns),
                selectinload(DiscoveredTable.indexes),
                selectinload(DiscoveredTable.outgoing_relationships),
            )
        )
        if schema_name is not None:
            statement = statement.where(DiscoveredTable.schema_name == schema_name)

        matches = db.execute(statement).scalars().all()
    except SQLAlchemyError as exc:
        raise MetadataPersistenceError("Failed to retrieve table metadata.") from exc

    if not matches:
        raise TableNotFoundError("Table not found in stored connection metadata.")
    if len(matches) > 1:
        schemas = ", ".join(sorted(m.schema_name for m in matches))
        raise AmbiguousTableError(
            f"Table '{table_name}' exists in multiple schemas ({schemas}); specify schema_name."
        )
    return matches[0]
