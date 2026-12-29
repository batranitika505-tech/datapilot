import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url

from app.models.connection import DatabaseConnection
from app.models.schema_metadata import (
    DiscoveredColumn,
    DiscoveredIndex,
    DiscoveredRelationship,
    DiscoveredSchema,
    DiscoveredTable,
)
from app.services.connection import create_connection, delete_connection
from app.services.schema_discovery import SchemaDiscoveryError
from app.services.schema_metadata import (
    AmbiguousTableError,
    TableNotFoundError,
    get_stored_schemas,
    get_stored_table_detail,
    get_stored_tables,
    refresh_connection_schema,
)

try:
    from tests.fixtures import DatasetAPITestBase, get_test_database_url
except ImportError:
    from fixtures import DatasetAPITestBase, get_test_database_url


class TestSchemaMetadataPersistence(unittest.TestCase, DatasetAPITestBase):
    """Integration tests for schema metadata storage, fingerprinting, refresh diffs, and isolation."""

    @classmethod
    def setUpClass(cls):
        cls.init_test_database()
        cls.test_db_url = get_test_database_url()
        cls.test_url = make_url(cls.test_db_url)
        cls.ext_admin_engine = create_engine(cls.test_db_url, pool_pre_ping=True)

    @classmethod
    def tearDownClass(cls):
        if cls.ext_admin_engine is not None:
            with cls.ext_admin_engine.begin() as conn:
                conn.execute(text("DROP SCHEMA IF EXISTS meta_s1 CASCADE"))
                conn.execute(text("DROP SCHEMA IF EXISTS meta_s2 CASCADE"))
            cls.ext_admin_engine.dispose()
        cls.teardown_test_database()

    def setUp(self):
        self.setup_temp_storage_and_db()
        self.clean_connections_and_schemas()
        self.fernet_key = Fernet.generate_key().decode("utf-8")
        self.key_patcher = patch("app.services.crypto.settings.DATAPILOT_ENCRYPTION_KEY", self.fernet_key)
        self.key_patcher.start()

        with self.ext_admin_engine.begin() as conn:
            conn.execute(text("DROP SCHEMA IF EXISTS meta_s1 CASCADE"))
            conn.execute(text("DROP SCHEMA IF EXISTS meta_s2 CASCADE"))
            conn.execute(text("CREATE SCHEMA meta_s1"))
            conn.execute(text("CREATE SCHEMA meta_s2"))
            conn.execute(
                text(
                    """
                    CREATE TABLE meta_s1.users (
                        id INTEGER PRIMARY KEY,
                        username VARCHAR(100) NOT NULL
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE meta_s1.posts (
                        id INTEGER PRIMARY KEY,
                        user_id INTEGER NOT NULL REFERENCES meta_s1.users(id) ON DELETE CASCADE,
                        title TEXT NOT NULL
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE meta_s2.users (
                        id INTEGER PRIMARY KEY,
                        handle TEXT NOT NULL
                    )
                    """
                )
            )

    def tearDown(self):
        from app.services.connection_manager import connection_manager
        connection_manager.dispose_all()
        self.key_patcher.stop()
        self.clean_connections_and_schemas()
        with self.ext_admin_engine.begin() as conn:
            conn.execute(text("DROP SCHEMA IF EXISTS meta_s1 CASCADE"))
            conn.execute(text("DROP SCHEMA IF EXISTS meta_s2 CASCADE"))
        self.teardown_temp_storage_and_db()

    def clean_connections_and_schemas(self):
        with self.TestingSessionLocal() as session:
            session.query(DatabaseConnection).delete()
            session.commit()

    def _register_test_conn(self, session, name: str) -> DatabaseConnection:
        return create_connection(
            db=session,
            name=name,
            host=self.test_url.host or "localhost",
            port=self.test_url.port or 5432,
            database_name=self.test_url.database,
            username=self.test_url.username or "postgres",
            password=self.test_url.password or "",
        )

    def test_refresh_persists_metadata_deterministic_fingerprint_and_detects_changes(self):
        with self.TestingSessionLocal() as session:
            conn = self._register_test_conn(session, "meta-conn-1")

            # 1. Initial refresh
            res1 = refresh_connection_schema(session, conn.id)
            self.assertTrue(res1.changed)
            self.assertIsNone(res1.previous_fingerprint)
            self.assertIsNotNone(res1.schema_fingerprint)
            self.assertGreaterEqual(res1.tables_count, 3)
            self.assertIn("meta_s1.users", res1.diff.added_tables)
            self.assertIn("meta_s1.posts", res1.diff.added_tables)

            # Verify stored metadata in application DB
            schemas = get_stored_schemas(session, conn.id)
            schema_names = {s.schema_name for s in schemas}
            self.assertIn("meta_s1", schema_names)
            self.assertIn("meta_s2", schema_names)

            tables = get_stored_tables(session, conn.id, schema_name="meta_s1")
            self.assertEqual([t.table_name for t in tables], ["posts", "users"])

            # Ambiguous table lookup without schema_name raises AmbiguousTableError
            with self.assertRaises(AmbiguousTableError):
                get_stored_table_detail(session, conn.id, "users")

            posts_detail = get_stored_table_detail(session, conn.id, "posts", schema_name="meta_s1")
            self.assertEqual(posts_detail.primary_key_columns, ["id"])
            self.assertEqual(len(posts_detail.outgoing_relationships), 1)
            self.assertEqual(posts_detail.outgoing_relationships[0].target_table, "users")

            with self.assertRaises(TableNotFoundError):
                get_stored_table_detail(session, conn.id, "does_not_exist", schema_name="meta_s1")

            # 2. Second refresh with NO schema change -> identical fingerprint
            res2 = refresh_connection_schema(session, conn.id)
            self.assertFalse(res2.changed)
            self.assertEqual(res2.schema_fingerprint, res1.schema_fingerprint)
            self.assertEqual(res2.diff.added_tables, [])
            self.assertEqual(res2.diff.removed_tables, [])
            self.assertEqual(res2.diff.modified_tables, [])

            # 3. Mutate external schema: add table, drop table, add column, alter column type
            with self.ext_admin_engine.begin() as ext_conn:
                ext_conn.execute(text("CREATE TABLE meta_s1.comments (id INTEGER PRIMARY KEY, body TEXT)"))
                ext_conn.execute(text("DROP TABLE meta_s2.users"))
                ext_conn.execute(text("ALTER TABLE meta_s1.users ADD COLUMN email TEXT"))
                ext_conn.execute(text("ALTER TABLE meta_s1.users ALTER COLUMN username TYPE TEXT"))

            res3 = refresh_connection_schema(session, conn.id)
            self.assertTrue(res3.changed)
            self.assertNotEqual(res3.schema_fingerprint, res2.schema_fingerprint)
            self.assertIn("meta_s1.comments", res3.diff.added_tables)
            self.assertIn("meta_s2.users", res3.diff.removed_tables)

            mod_map = {m.table: m for m in res3.diff.modified_tables}
            self.assertIn("meta_s1.users", mod_map)
            self.assertEqual(mod_map["meta_s1.users"].added_columns, ["email"])
            self.assertIn("username", mod_map["meta_s1.users"].changed_columns)

    def test_failed_refresh_preserves_existing_metadata(self):
        with self.TestingSessionLocal() as session:
            conn = self._register_test_conn(session, "meta-conn-fail")
            res1 = refresh_connection_schema(session, conn.id)
            original_fp = res1.schema_fingerprint

            with patch(
                "app.services.schema_metadata.discover_postgres_schema",
                side_effect=SchemaDiscoveryError("connection_timeout", "Timed out"),
            ):
                with self.assertRaises(SchemaDiscoveryError):
                    refresh_connection_schema(session, conn.id)

            # Existing stored metadata and fingerprint must remain intact
            session.refresh(conn)
            self.assertEqual(conn.schema_fingerprint, original_fp)
            tables = get_stored_tables(session, conn.id, schema_name="meta_s1")
            self.assertEqual(len(tables), 2)

    def test_multiple_connections_isolated_and_cascade_deleted(self):
        with self.TestingSessionLocal() as session:
            conn_a = self._register_test_conn(session, "conn-a")
            conn_b = self._register_test_conn(session, "conn-b")

            refresh_connection_schema(session, conn_a.id)
            refresh_connection_schema(session, conn_b.id)

            # Delete conn_a -> conn_a metadata removed, conn_b metadata untouched
            delete_connection(session, conn_a.id)

            rem_a = session.execute(
                select(DiscoveredTable).where(DiscoveredTable.connection_id == conn_a.id)
            ).scalars().all()
            self.assertEqual(rem_a, [])

            rem_b = get_stored_tables(session, conn_b.id, schema_name="meta_s1")
            self.assertEqual(len(rem_b), 2)

    def test_partial_refresh_preserves_inaccessible_schema_and_removes_absent_schema(self):
        db_name = self.test_url.database
        with self.ext_admin_engine.begin() as ext_conn:
            ext_conn.execute(
                text(
                    f"""
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'meta_partial_reader') THEN
                            CREATE ROLE meta_partial_reader LOGIN PASSWORD 'meta_reader_pw';
                        END IF;
                    END
                    $$;
                    GRANT CONNECT ON DATABASE {db_name} TO meta_partial_reader;
                    GRANT USAGE ON SCHEMA meta_s1, meta_s2 TO meta_partial_reader;
                    GRANT SELECT ON ALL TABLES IN SCHEMA meta_s1, meta_s2 TO meta_partial_reader;
                    """
                )
            )

        try:
            with self.TestingSessionLocal() as session:
                conn = create_connection(
                    db=session,
                    name="partial-refresh-conn",
                    host=self.test_url.host or "localhost",
                    port=self.test_url.port or 5432,
                    database_name=db_name,
                    username="meta_partial_reader",
                    password="meta_reader_pw",
                )

                # 1. Both schemas accessible
                res1 = refresh_connection_schema(session, conn.id)
                self.assertFalse(res1.is_partial)
                self.assertEqual(res1.preserved_schemas, [])
                self.assertEqual(len(get_stored_tables(session, conn.id, schema_name="meta_s2")), 1)

                # 2. Revoke access to meta_s2 -> becomes inaccessible (must NOT delete stored metadata!)
                with self.ext_admin_engine.begin() as ext_conn:
                    ext_conn.execute(text("REVOKE USAGE ON SCHEMA meta_s2 FROM meta_partial_reader, PUBLIC"))

                res2 = refresh_connection_schema(session, conn.id)
                self.assertTrue(res2.is_partial)
                self.assertIn("meta_s2", res2.inaccessible_schemas)
                self.assertEqual(res2.preserved_schemas, ["meta_s2"])
                self.assertEqual(res2.removed_schemas, [])
                self.assertEqual(res2.diff.removed_tables, [])

                # Stored metadata for meta_s2 is preserved and marked is_accessible=False
                schemas_map = {s.schema_name: s for s in get_stored_schemas(session, conn.id)}
                self.assertFalse(schemas_map["meta_s2"].is_accessible)
                self.assertEqual(len(get_stored_tables(session, conn.id, schema_name="meta_s2")), 1)

                # 3. Drop meta_s2 on PostgreSQL -> confirmed absent -> removed from stored metadata
                with self.ext_admin_engine.begin() as ext_conn:
                    ext_conn.execute(text("DROP SCHEMA meta_s2 CASCADE"))

                res3 = refresh_connection_schema(session, conn.id)
                self.assertEqual(res3.removed_schemas, ["meta_s2"])
                self.assertIn("meta_s2.users", res3.diff.removed_tables)
                schemas_after = {s.schema_name for s in get_stored_schemas(session, conn.id)}
                self.assertNotIn("meta_s2", schemas_after)
        finally:
            with self.ext_admin_engine.begin() as ext_conn:
                ext_conn.execute(
                    text(
                        f"""
                        DO $$
                        BEGIN
                            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'meta_partial_reader') THEN
                                REVOKE ALL ON ALL TABLES IN SCHEMA meta_s1 FROM meta_partial_reader;
                                REVOKE ALL ON SCHEMA meta_s1 FROM meta_partial_reader;
                                REVOKE ALL ON DATABASE {db_name} FROM meta_partial_reader;
                                DROP ROLE meta_partial_reader;
                            END IF;
                        END
                        $$;
                        """
                    )
                )

    def test_relationship_and_index_diff_consistency(self):
        with self.TestingSessionLocal() as session:
            conn = self._register_test_conn(session, "diff-consistency-conn")
            res1 = refresh_connection_schema(session, conn.id)
            fp1 = res1.schema_fingerprint

            # Add an index and a new FK constraint, and alter an existing FK ON DELETE action
            with self.ext_admin_engine.begin() as ext_conn:
                ext_conn.execute(text("CREATE INDEX idx_posts_title ON meta_s1.posts (title)"))
                ext_conn.execute(
                    text(
                        """
                        ALTER TABLE meta_s1.posts
                        DROP CONSTRAINT posts_user_id_fkey,
                        ADD CONSTRAINT posts_user_id_fkey
                            FOREIGN KEY (user_id) REFERENCES meta_s1.users(id) ON DELETE RESTRICT
                        """
                    )
                )

            res2 = refresh_connection_schema(session, conn.id)
            self.assertTrue(res2.changed)
            self.assertNotEqual(res2.schema_fingerprint, fp1)

            mod_tables = {m.table: m for m in res2.diff.modified_tables}
            self.assertIn("meta_s1.posts", mod_tables)
            self.assertTrue(mod_tables["meta_s1.posts"].indexes_changed)
            self.assertEqual(mod_tables["meta_s1.posts"].added_indexes, ["idx_posts_title"])

            self.assertEqual(len(res2.diff.modified_relationships), 1)
            self.assertEqual(res2.diff.modified_relationships[0].constraint_name, "posts_user_id_fkey")
            self.assertEqual(res2.diff.modified_relationships[0].on_delete, "RESTRICT")

            # Drop the FK completely -> removed_relationships populated
            with self.ext_admin_engine.begin() as ext_conn:
                ext_conn.execute(text("ALTER TABLE meta_s1.posts DROP CONSTRAINT posts_user_id_fkey"))

            res3 = refresh_connection_schema(session, conn.id)
            self.assertTrue(res3.changed)
            self.assertEqual(len(res3.diff.removed_relationships), 1)
            self.assertEqual(res3.diff.removed_relationships[0].constraint_name, "posts_user_id_fkey")

    def test_models_package_exports_all_models(self):
        import app.models as models_pkg
        expected = {
            "Dataset",
            "DatasetImport",
            "DatabaseConnection",
            "DiscoveredSchema",
            "DiscoveredTable",
            "DiscoveredColumn",
            "DiscoveredRelationship",
            "DiscoveredIndex",
        }
        self.assertTrue(expected.issubset(set(models_pkg.__all__)))
        for name in expected:
            self.assertTrue(hasattr(models_pkg, name), f"Missing export {name} in app.models")

    def test_partial_refresh_restores_access_and_preserves_excluded_system_schemas(self):
        db_name = self.test_url.database
        with self.ext_admin_engine.begin() as ext_conn:
            ext_conn.execute(
                text(
                    f"""
                    DO $$
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'meta_restore_reader') THEN
                            CREATE ROLE meta_restore_reader LOGIN PASSWORD 'meta_restore_pw';
                        END IF;
                    END
                    $$;
                    GRANT CONNECT ON DATABASE {db_name} TO meta_restore_reader;
                    GRANT USAGE ON SCHEMA meta_s1, meta_s2 TO meta_restore_reader;
                    GRANT SELECT ON ALL TABLES IN SCHEMA meta_s1, meta_s2 TO meta_restore_reader;
                    """
                )
            )

        try:
            with self.TestingSessionLocal() as session:
                conn = create_connection(
                    db=session,
                    name="restore-and-system-conn",
                    host=self.test_url.host or "localhost",
                    port=self.test_url.port or 5432,
                    database_name=db_name,
                    username="meta_restore_reader",
                    password="meta_restore_pw",
                )

                # 1. Include system schemas initially
                res_sys = refresh_connection_schema(session, conn.id, include_system_schemas=True)
                self.assertIn("pg_catalog", {s.schema_name for s in get_stored_schemas(session, conn.id)})

                # 2. Refresh with include_system_schemas=False -> pg_catalog must NOT be deleted
                res_nosys = refresh_connection_schema(session, conn.id, include_system_schemas=False)
                self.assertEqual(res_nosys.removed_schemas, [])
                self.assertIn("pg_catalog", {s.schema_name for s in get_stored_schemas(session, conn.id)})

                # 3. Revoke meta_s2 access -> preserved as inaccessible
                with self.ext_admin_engine.begin() as ext_conn:
                    ext_conn.execute(text("REVOKE USAGE ON SCHEMA meta_s2 FROM meta_restore_reader, PUBLIC"))

                res_partial = refresh_connection_schema(session, conn.id)
                self.assertTrue(res_partial.is_partial)
                self.assertEqual(res_partial.preserved_schemas, ["meta_s2"])

                # 4. Restore access + add a new table in meta_s2 -> refreshed cleanly
                with self.ext_admin_engine.begin() as ext_conn:
                    ext_conn.execute(text("CREATE TABLE meta_s2.metrics (id INTEGER PRIMARY KEY)"))
                    ext_conn.execute(text("GRANT USAGE ON SCHEMA meta_s2 TO meta_restore_reader"))
                    ext_conn.execute(text("GRANT SELECT ON ALL TABLES IN SCHEMA meta_s2 TO meta_restore_reader"))

                res_restored = refresh_connection_schema(session, conn.id)
                self.assertFalse(res_restored.is_partial)
                self.assertEqual(res_restored.preserved_schemas, [])
                self.assertIn("meta_s2.metrics", res_restored.diff.added_tables)
                schemas_map = {s.schema_name: s for s in get_stored_schemas(session, conn.id)}
                self.assertTrue(schemas_map["meta_s2"].is_accessible)
        finally:
            with self.ext_admin_engine.begin() as ext_conn:
                ext_conn.execute(
                    text(
                        f"""
                        DO $$
                        BEGIN
                            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'meta_restore_reader') THEN
                                REVOKE ALL ON ALL TABLES IN SCHEMA meta_s1, meta_s2 FROM meta_restore_reader;
                                REVOKE ALL ON SCHEMA meta_s1, meta_s2 FROM meta_restore_reader;
                                REVOKE ALL ON DATABASE {db_name} FROM meta_restore_reader;
                                DROP ROLE meta_restore_reader;
                            END IF;
                        END
                        $$;
                        """
                    )
                )


class TestSchemaDiffAndFingerprintUnit(unittest.TestCase):
    """Focused unit tests for schema_fingerprint and compute_schema_diff consistency."""

    @staticmethod
    def _make_discovery(
        *,
        table_type: str = "table",
        col_a_pos: int = 1,
        col_b_pos: int = 2,
        col_b_nullable: bool = True,
        col_b_default: str | None = None,
        col_b_type: str = "text",
        idx_unique: bool = False,
        include_idx: bool = True,
        fk_cols: list[str] | None = None,
        fk_target_cols: list[str] | None = None,
        include_fk: bool = True,
        estimated_rows: int = 100,
        description: str | None = "desc",
        owner: str = "postgres",
    ):
        from app.services.schema_discovery import (
            DiscoveredColumnData,
            DiscoveredIndexData,
            DiscoveredRelationshipData,
            DiscoveredSchemaData,
            DiscoveredTableData,
            DiscoveryResult,
        )

        indexes = []
        if include_idx:
            indexes.append(
                DiscoveredIndexData(
                    index_name="idx_b",
                    is_unique=idx_unique,
                    is_primary=False,
                    index_method="btree",
                    columns_or_expressions=[{"type": "column", "name": "b"}],
                )
            )

        rels = []
        if include_fk:
            rels.append(
                DiscoveredRelationshipData(
                    constraint_name="fk_ab",
                    source_schema="public",
                    source_table="t1",
                    source_columns=fk_cols or ["a", "b"],
                    target_schema="public",
                    target_table="parent",
                    target_columns=fk_target_cols or ["id1", "id2"],
                    on_update="NO ACTION",
                    on_delete="CASCADE",
                )
            )

        t1 = DiscoveredTableData(
            schema_name="public",
            table_name="t1",
            table_type=table_type,
            owner=owner,
            estimated_rows=estimated_rows,
            description=description,
            primary_key_columns=["a"],
            columns=[
                DiscoveredColumnData("a", col_a_pos, "integer", "int4", False, None, True, include_fk, description),
                DiscoveredColumnData("b", col_b_pos, col_b_type, col_b_type, col_b_nullable, col_b_default, False, include_fk, description),
            ],
            indexes=indexes,
        )
        return DiscoveryResult(
            database_name="testdb",
            schemas=[DiscoveredSchemaData("public", owner, False, True, description, tables=[t1])],
            relationships=rels,
        )

    @staticmethod
    def _to_orm_tables(discovery):
        tables = []
        for s in discovery.schemas:
            for t in s.tables:
                orm_t = DiscoveredTable(
                    schema_name=t.schema_name,
                    table_name=t.table_name,
                    table_type=t.table_type,
                    primary_key_columns=list(t.primary_key_columns),
                    columns=[
                        DiscoveredColumn(
                            column_name=c.column_name,
                            ordinal_position=c.ordinal_position,
                            data_type=c.data_type,
                            udt_name=c.udt_name,
                            is_nullable=c.is_nullable,
                            default_expression=c.default_expression,
                            is_primary_key=c.is_primary_key,
                            is_foreign_key=c.is_foreign_key,
                        )
                        for c in t.columns
                    ],
                    indexes=[
                        DiscoveredIndex(
                            index_name=ix.index_name,
                            is_unique=ix.is_unique,
                            is_primary=ix.is_primary,
                            index_method=ix.index_method,
                            columns_or_expressions=list(ix.columns_or_expressions),
                        )
                        for ix in t.indexes
                    ],
                    outgoing_relationships=[
                        DiscoveredRelationship(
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
                        for r in discovery.relationships
                        if r.source_schema == t.schema_name and r.source_table == t.table_name
                    ],
                )
                tables.append(orm_t)
        return tables

    def test_table_type_column_properties_and_index_diffs(self):
        from app.services.schema_metadata import compute_schema_diff, compute_schema_fingerprint

        base = self._make_discovery()
        base_fp = compute_schema_fingerprint(base)
        base_orm = self._to_orm_tables(base)

        # 1. Table type change (table -> view)
        d_type = self._make_discovery(table_type="view")
        self.assertNotEqual(compute_schema_fingerprint(d_type), base_fp)
        diff_type = compute_schema_diff(base_orm, d_type)
        self.assertTrue(diff_type.modified_tables[0].table_type_changed)
        self.assertEqual(diff_type.modified_tables[0].old_table_type, "table")
        self.assertEqual(diff_type.modified_tables[0].new_table_type, "view")

        # 2. Column ordinal_position change
        d_pos = self._make_discovery(col_a_pos=2, col_b_pos=1)
        self.assertNotEqual(compute_schema_fingerprint(d_pos), base_fp)
        diff_pos = compute_schema_diff(base_orm, d_pos)
        self.assertEqual(diff_pos.modified_tables[0].changed_columns, ["a", "b"])

        # 3. Column nullability, default_expression, and data_type changes
        d_col = self._make_discovery(col_b_nullable=False, col_b_default="'x'::text", col_b_type="character varying(50)")
        self.assertNotEqual(compute_schema_fingerprint(d_col), base_fp)
        diff_col = compute_schema_diff(base_orm, d_col)
        self.assertEqual(diff_col.modified_tables[0].changed_columns, ["b"])

        # 4. Index modification and index removal
        d_idx_mod = self._make_discovery(idx_unique=True)
        self.assertNotEqual(compute_schema_fingerprint(d_idx_mod), base_fp)
        diff_idx_mod = compute_schema_diff(base_orm, d_idx_mod)
        self.assertEqual(diff_idx_mod.modified_tables[0].modified_indexes, ["idx_b"])

        d_idx_rem = self._make_discovery(include_idx=False)
        self.assertNotEqual(compute_schema_fingerprint(d_idx_rem), base_fp)
        diff_idx_rem = compute_schema_diff(base_orm, d_idx_rem)
        self.assertEqual(diff_idx_rem.modified_tables[0].removed_indexes, ["idx_b"])

    def test_foreign_key_addition_removal_and_composite_ordering_diff(self):
        from app.services.schema_metadata import compute_schema_diff, compute_schema_fingerprint

        no_fk = self._make_discovery(include_fk=False)
        with_fk = self._make_discovery(include_fk=True, fk_cols=["a", "b"], fk_target_cols=["id1", "id2"])
        reordered_fk = self._make_discovery(include_fk=True, fk_cols=["b", "a"], fk_target_cols=["id2", "id1"])

        # Addition
        diff_add = compute_schema_diff(self._to_orm_tables(no_fk), with_fk)
        self.assertEqual(len(diff_add.added_relationships), 1)
        self.assertEqual(diff_add.added_relationships[0].source_columns, ["a", "b"])
        self.assertNotEqual(compute_schema_fingerprint(no_fk), compute_schema_fingerprint(with_fk))

        # Removal
        diff_rem = compute_schema_diff(self._to_orm_tables(with_fk), no_fk)
        self.assertEqual(len(diff_rem.removed_relationships), 1)

        # Composite FK ordering change
        diff_ord = compute_schema_diff(self._to_orm_tables(with_fk), reordered_fk)
        self.assertEqual(len(diff_ord.modified_relationships), 1)
        self.assertEqual(diff_ord.modified_relationships[0].source_columns, ["b", "a"])
        self.assertNotEqual(compute_schema_fingerprint(with_fk), compute_schema_fingerprint(reordered_fk))

    def test_descriptive_and_volatile_fields_do_not_change_fingerprint_or_diff(self):
        from app.services.schema_metadata import compute_schema_diff, compute_schema_fingerprint

        d1 = self._make_discovery(estimated_rows=10, description="old", owner="alice")
        d2 = self._make_discovery(estimated_rows=999999, description="new", owner="bob")

        self.assertEqual(compute_schema_fingerprint(d1), compute_schema_fingerprint(d2))
        diff = compute_schema_diff(self._to_orm_tables(d1), d2)
        self.assertEqual(diff.added_tables, [])
        self.assertEqual(diff.removed_tables, [])
        self.assertEqual(diff.modified_tables, [])
        self.assertEqual(diff.added_relationships, [])
        self.assertEqual(diff.removed_relationships, [])
        self.assertEqual(diff.modified_relationships, [])


if __name__ == "__main__":
    unittest.main()
