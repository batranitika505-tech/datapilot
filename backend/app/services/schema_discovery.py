from dataclasses import dataclass, field
import logging

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.services.connection_manager import ExternalConnectionError, classify_driver_error

logger = logging.getLogger(__name__)

_FK_ACTION_MAP = {
    "a": "NO ACTION",
    "r": "RESTRICT",
    "c": "CASCADE",
    "n": "SET NULL",
    "d": "SET DEFAULT",
}

_RELKIND_MAP = {
    "r": "table",
    "p": "table",
    "v": "view",
    "m": "materialized_view",
}


class SchemaDiscoveryError(Exception):
    """Raised when schema discovery against an external PostgreSQL database fails."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


@dataclass
class DiscoveredColumnData:
    column_name: str
    ordinal_position: int
    data_type: str
    udt_name: str
    is_nullable: bool
    default_expression: str | None = None
    is_primary_key: bool = False
    is_foreign_key: bool = False
    description: str | None = None


@dataclass
class DiscoveredIndexData:
    index_name: str
    is_unique: bool
    is_primary: bool
    index_method: str | None
    columns_or_expressions: list[dict[str, str]] = field(default_factory=list)


@dataclass
class DiscoveredRelationshipData:
    constraint_name: str
    source_schema: str
    source_table: str
    source_columns: list[str]
    target_schema: str
    target_table: str
    target_columns: list[str]
    on_update: str
    on_delete: str
    relationship_type: str = "foreign_key"


@dataclass
class DiscoveredTableData:
    schema_name: str
    table_name: str
    table_type: str
    owner: str | None = None
    estimated_rows: int | None = None
    description: str | None = None
    columns: list[DiscoveredColumnData] = field(default_factory=list)
    primary_key_columns: list[str] = field(default_factory=list)
    indexes: list[DiscoveredIndexData] = field(default_factory=list)


@dataclass
class DiscoveredSchemaData:
    schema_name: str
    owner: str | None
    is_system: bool
    is_accessible: bool
    description: str | None = None
    tables: list[DiscoveredTableData] = field(default_factory=list)


@dataclass
class DiscoveryResult:
    database_name: str
    schemas: list[DiscoveredSchemaData] = field(default_factory=list)
    relationships: list[DiscoveredRelationshipData] = field(default_factory=list)
    is_partial: bool = False
    inaccessible_schemas: list[str] = field(default_factory=list)


def discover_postgres_schema(
    engine: Engine,
    include_system_schemas: bool = False,
    schema_names: list[str] | None = None,
) -> DiscoveryResult:
    """
    Discover schemas, tables, views, materialized views, columns, primary/foreign keys,
    indexes, and comments from an external PostgreSQL database using system catalogs.
    """
    try:
        with engine.connect() as conn:
            # Ensure read-only inspection transaction
            conn.execute(text("SET TRANSACTION READ ONLY"))

            db_name = conn.execute(text("SELECT current_database()")).scalar_one()

            # 1. Discover schemas
            schema_rows = conn.execute(
                text(
                    """
                    SELECT
                        n.oid AS schema_oid,
                        n.nspname AS schema_name,
                        pg_get_userbyid(n.nspowner) AS owner,
                        (n.nspname LIKE 'pg\\_%' OR n.nspname = 'information_schema') AS is_system,
                        has_schema_privilege(current_user, n.oid, 'USAGE') AS is_accessible,
                        obj_description(n.oid, 'pg_namespace') AS description
                    FROM pg_catalog.pg_namespace n
                    WHERE (:include_system OR (n.nspname NOT LIKE 'pg\\_%' AND n.nspname <> 'information_schema'))
                      AND (:filter_schemas IS FALSE OR n.nspname = ANY(:schema_names))
                    ORDER BY n.nspname
                    """
                ),
                {
                    "include_system": include_system_schemas,
                    "filter_schemas": bool(schema_names),
                    "schema_names": list(schema_names or []),
                },
            ).mappings().all()

            schemas_by_name: dict[str, DiscoveredSchemaData] = {}
            accessible_schema_names: list[str] = []
            inaccessible_schemas: list[str] = []

            for row in schema_rows:
                s_name = row["schema_name"]
                is_accessible = bool(row["is_accessible"])
                schema_obj = DiscoveredSchemaData(
                    schema_name=s_name,
                    owner=row["owner"],
                    is_system=bool(row["is_system"]),
                    is_accessible=is_accessible,
                    description=row["description"],
                )
                schemas_by_name[s_name] = schema_obj
                if is_accessible:
                    accessible_schema_names.append(s_name)
                else:
                    inaccessible_schemas.append(s_name)

            if not accessible_schema_names:
                return DiscoveryResult(
                    database_name=db_name,
                    schemas=list(schemas_by_name.values()),
                    relationships=[],
                    is_partial=bool(inaccessible_schemas),
                    inaccessible_schemas=inaccessible_schemas,
                )

            # 2. Discover tables, views, and materialized views in accessible schemas
            table_rows = conn.execute(
                text(
                    """
                    SELECT
                        c.oid AS table_oid,
                        n.nspname AS schema_name,
                        c.relname AS table_name,
                        c.relkind AS relkind,
                        pg_get_userbyid(c.relowner) AS owner,
                        CASE
                            WHEN c.reltuples >= 0 THEN c.reltuples::bigint
                            ELSE NULL
                        END AS estimated_rows,
                        obj_description(c.oid, 'pg_class') AS description
                    FROM pg_catalog.pg_class c
                    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = ANY(:schema_names)
                      AND c.relkind IN ('r', 'p', 'v', 'm')
                    ORDER BY n.nspname, c.relname
                    """
                ),
                {"schema_names": accessible_schema_names},
            ).mappings().all()

            tables_by_oid: dict[int, DiscoveredTableData] = {}
            table_oids: list[int] = []
            for row in table_rows:
                t_oid = int(row["table_oid"])
                t_type = _RELKIND_MAP.get(str(row["relkind"]), "table")
                table_obj = DiscoveredTableData(
                    schema_name=row["schema_name"],
                    table_name=row["table_name"],
                    table_type=t_type,
                    owner=row["owner"],
                    estimated_rows=int(row["estimated_rows"]) if row["estimated_rows"] is not None else None,
                    description=row["description"],
                )
                tables_by_oid[t_oid] = table_obj
                table_oids.append(t_oid)
                schemas_by_name[row["schema_name"]].tables.append(table_obj)

            if not table_oids:
                return DiscoveryResult(
                    database_name=db_name,
                    schemas=list(schemas_by_name.values()),
                    relationships=[],
                    is_partial=bool(inaccessible_schemas),
                    inaccessible_schemas=inaccessible_schemas,
                )

            # 3. Discover columns for all discovered tables/views
            col_rows = conn.execute(
                text(
                    """
                    SELECT
                        a.attrelid AS table_oid,
                        a.attnum AS attnum,
                        a.attname AS column_name,
                        format_type(a.atttypid, a.atttypmod) AS data_type,
                        t.typname AS udt_name,
                        NOT a.attnotnull AS is_nullable,
                        pg_get_expr(d.adbin, d.adrelid) AS default_expression,
                        col_description(a.attrelid, a.attnum) AS description
                    FROM pg_catalog.pg_attribute a
                    JOIN pg_catalog.pg_type t ON t.oid = a.atttypid
                    LEFT JOIN pg_catalog.pg_attrdef d
                        ON d.adrelid = a.attrelid AND d.adnum = a.attnum
                    WHERE a.attrelid = ANY(:table_oids)
                      AND a.attnum > 0
                      AND NOT a.attisdropped
                    ORDER BY a.attrelid, a.attnum
                    """
                ),
                {"table_oids": table_oids},
            ).mappings().all()

            cols_by_oid_attnum: dict[tuple[int, int], DiscoveredColumnData] = {}
            for row in col_rows:
                t_oid = int(row["table_oid"])
                attnum = int(row["attnum"])
                col_obj = DiscoveredColumnData(
                    column_name=row["column_name"],
                    ordinal_position=attnum,
                    data_type=row["data_type"],
                    udt_name=row["udt_name"],
                    is_nullable=bool(row["is_nullable"]),
                    default_expression=row["default_expression"],
                    description=row["description"],
                )
                tables_by_oid[t_oid].columns.append(col_obj)
                cols_by_oid_attnum[(t_oid, attnum)] = col_obj

            # 4. Discover primary keys and foreign keys via pg_constraint
            constraint_rows = conn.execute(
                text(
                    """
                    SELECT
                        con.conname AS constraint_name,
                        con.contype AS contype,
                        con.conrelid AS source_oid,
                        con.conkey AS source_attnums,
                        con.confrelid AS target_oid,
                        con.confkey AS target_attnums,
                        con.confupdtype AS confupdtype,
                        con.confdeltype AS confdeltype,
                        tn.nspname AS target_schema,
                        tc.relname AS target_table
                    FROM pg_catalog.pg_constraint con
                    LEFT JOIN pg_catalog.pg_class tc ON tc.oid = con.confrelid
                    LEFT JOIN pg_catalog.pg_namespace tn ON tn.oid = tc.relnamespace
                    WHERE con.conrelid = ANY(:table_oids)
                      AND con.contype IN ('p', 'f')
                    ORDER BY con.conrelid, con.contype, con.conname
                    """
                ),
                {"table_oids": table_oids},
            ).mappings().all()

            relationships: list[DiscoveredRelationshipData] = []
            for row in constraint_rows:
                contype = str(row["contype"])
                source_oid = int(row["source_oid"])
                source_table_obj = tables_by_oid.get(source_oid)
                if source_table_obj is None:
                    continue

                source_attnums = [int(x) for x in (row["source_attnums"] or [])]
                source_cols: list[str] = []
                for attnum in source_attnums:
                    col = cols_by_oid_attnum.get((source_oid, attnum))
                    if col is not None:
                        source_cols.append(col.column_name)
                        if contype == "p":
                            col.is_primary_key = True
                        elif contype == "f":
                            col.is_foreign_key = True

                if contype == "p":
                    source_table_obj.primary_key_columns = source_cols
                elif contype == "f":
                    target_oid = int(row["target_oid"])
                    target_attnums = [int(x) for x in (row["target_attnums"] or [])]
                    target_cols: list[str] = []
                    # Resolve target columns from cache if accessible, otherwise query pg_attribute
                    for attnum in target_attnums:
                        t_col = cols_by_oid_attnum.get((target_oid, attnum))
                        if t_col is not None:
                            target_cols.append(t_col.column_name)
                        else:
                            fetched_name = conn.execute(
                                text(
                                    """
                                    SELECT attname
                                    FROM pg_catalog.pg_attribute
                                    WHERE attrelid = :oid AND attnum = :attnum AND NOT attisdropped
                                    """
                                ),
                                {"oid": target_oid, "attnum": attnum},
                            ).scalar()
                            if fetched_name is not None:
                                target_cols.append(str(fetched_name))

                    relationships.append(
                        DiscoveredRelationshipData(
                            constraint_name=row["constraint_name"],
                            source_schema=source_table_obj.schema_name,
                            source_table=source_table_obj.table_name,
                            source_columns=source_cols,
                            target_schema=row["target_schema"] or "",
                            target_table=row["target_table"] or "",
                            target_columns=target_cols,
                            on_update=_FK_ACTION_MAP.get(str(row["confupdtype"]), "NO ACTION"),
                            on_delete=_FK_ACTION_MAP.get(str(row["confdeltype"]), "NO ACTION"),
                        )
                    )

            # 5. Discover indexes via pg_index
            index_rows = conn.execute(
                text(
                    """
                    SELECT
                        ix.indrelid AS table_oid,
                        ix.indexrelid AS index_oid,
                        ic.relname AS index_name,
                        ix.indisunique AS is_unique,
                        ix.indisprimary AS is_primary,
                        am.amname AS index_method,
                        ix.indkey::int2[] AS indkey
                    FROM pg_catalog.pg_index ix
                    JOIN pg_catalog.pg_class ic ON ic.oid = ix.indexrelid
                    JOIN pg_catalog.pg_am am ON am.oid = ic.relam
                    WHERE ix.indrelid = ANY(:table_oids)
                    ORDER BY ix.indrelid, ic.relname
                    """
                ),
                {"table_oids": table_oids},
            ).mappings().all()

            for row in index_rows:
                t_oid = int(row["table_oid"])
                index_oid = int(row["index_oid"])
                indkey = [int(x) for x in (row["indkey"] or [])]
                cols_or_exprs: list[dict[str, str]] = []
                for pos_idx, attnum in enumerate(indkey):
                    if attnum > 0:
                        col = cols_by_oid_attnum.get((t_oid, attnum))
                        if col is not None:
                            cols_or_exprs.append({"type": "column", "name": col.column_name})
                    elif attnum == 0:
                        expr = conn.execute(
                            text("SELECT pg_get_indexdef(:index_oid, :col_pos, true)"),
                            {"index_oid": index_oid, "col_pos": pos_idx + 1},
                        ).scalar()
                        cols_or_exprs.append(
                            {"type": "expression", "expression": str(expr or "")}
                        )

                tables_by_oid[t_oid].indexes.append(
                    DiscoveredIndexData(
                        index_name=row["index_name"],
                        is_unique=bool(row["is_unique"]),
                        is_primary=bool(row["is_primary"]),
                        index_method=row["index_method"],
                        columns_or_expressions=cols_or_exprs,
                    )
                )

            return DiscoveryResult(
                database_name=db_name,
                schemas=list(schemas_by_name.values()),
                relationships=relationships,
                is_partial=bool(inaccessible_schemas),
                inaccessible_schemas=inaccessible_schemas,
            )

    except SQLAlchemyError as exc:
        category, safe_message = classify_driver_error(exc)
        logger.warning(
            "Schema discovery failed category=%s exc_type=%s",
            category,
            type(exc).__name__,
        )
        raise SchemaDiscoveryError(category=category, message=safe_message) from exc
