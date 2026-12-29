-- Administrator script to provision the restricted read-only analytical query role
-- for DataPilot AI's managed schema (datapilot_data).
--
-- Usage:
--   Replace 'CHANGE_ME_STRONG_PASSWORD' with a strong secret password.
--   Run as a PostgreSQL administrator / superuser against the target DataPilot database:
--     psql -d datapilot -f scripts/provision_query_role.sql
--
-- Permission boundary & PUBLIC scope notice:
--   1. Role attributes (enforced on both new and pre-existing datapilot_query_reader):
--      LOGIN, NOSUPERUSER, NOCREATEDB, NOCREATEROLE, NOINHERIT, NOREPLICATION, NOBYPASSRLS.
--   2. Database-wide PUBLIC revocations (required in PostgreSQL so datapilot_query_reader
--      cannot inherit access via the PUBLIC pseudo-role):
--      - REVOKE ALL ON SCHEMA public FROM datapilot_query_reader, PUBLIC;
--      - REVOKE ALL ON ALL TABLES/SEQUENCES IN SCHEMA public FROM datapilot_query_reader, PUBLIC;
--      - REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public, datapilot_data FROM datapilot_query_reader, PUBLIC;
--      - ALTER DEFAULT PRIVILEGES FOR ROLE <owner> REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
--      Impact on unrelated roles: Any other non-superuser database role that previously relied on
--      PUBLIC for `public` schema USAGE or default function EXECUTE will also lose that implicit
--      access. Grant explicit `USAGE ON SCHEMA public` or `EXECUTE ON FUNCTION ...` to those
--      specific application roles if your deployment uses multiple non-owner database roles.
--   3. Preserved privileges:
--      - USAGE, CREATE on `public` are explicitly granted to the database/schema owners and current_user.
--      - Built-in `pg_catalog` analytical functions (COUNT, SUM, AVG, MIN, MAX, DATE_TRUNC, LOWER, etc.)
--        remain available; dangerous pg_catalog functions are blocked by the SQL AST validator.
--      - SELECT on existing and future tables in `datapilot_data` is granted to datapilot_query_reader.

DO $$
DECLARE
    v_db_name      text := current_database();
    v_current_user text := current_user;
    v_db_owner     text;
    v_schema_owner text;
    v_owner        text;
    v_owners       text[];
BEGIN
    SELECT pg_get_userbyid(datdba)
      INTO v_db_owner
      FROM pg_database
     WHERE datname = v_db_name;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datapilot_query_reader') THEN
        CREATE ROLE datapilot_query_reader
            WITH LOGIN
            PASSWORD 'CHANGE_ME_STRONG_PASSWORD'
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOINHERIT
            NOREPLICATION
            NOBYPASSRLS;
    ELSE
        ALTER ROLE datapilot_query_reader
            WITH LOGIN
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOINHERIT
            NOREPLICATION
            NOBYPASSRLS;
    END IF;

    -- Ensure managed schema exists
    EXECUTE 'CREATE SCHEMA IF NOT EXISTS datapilot_data';

    SELECT pg_get_userbyid(nspowner)
      INTO v_schema_owner
      FROM pg_namespace
     WHERE nspname = 'datapilot_data';

    -- Collect distinct actual object owners (current_user, DB owner, managed schema owner)
    v_owners := ARRAY[v_current_user];
    IF v_db_owner IS NOT NULL AND NOT (v_db_owner = ANY(v_owners)) THEN
        v_owners := array_append(v_owners, v_db_owner);
    END IF;
    IF v_schema_owner IS NOT NULL AND NOT (v_schema_owner = ANY(v_owners)) THEN
        v_owners := array_append(v_owners, v_schema_owner);
    END IF;

    -- Block PUBLIC and datapilot_query_reader from accessing `public` schema objects,
    -- while preserving `public` access for the actual application/database owners.
    EXECUTE 'REVOKE ALL ON SCHEMA public FROM datapilot_query_reader, PUBLIC';
    FOREACH v_owner IN ARRAY v_owners LOOP
        EXECUTE format('GRANT USAGE, CREATE ON SCHEMA public TO %I', v_owner);
    END LOOP;
    EXECUTE 'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM datapilot_query_reader, PUBLIC';
    EXECUTE 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM datapilot_query_reader, PUBLIC';
    EXECUTE 'REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM datapilot_query_reader, PUBLIC';

    -- Prevent creation of objects or execution of UDFs / SECURITY DEFINER functions in managed schema
    EXECUTE 'REVOKE CREATE ON SCHEMA datapilot_data FROM datapilot_query_reader, PUBLIC';
    EXECUTE 'REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA datapilot_data FROM datapilot_query_reader, PUBLIC';

    -- Grant read-only access strictly to datapilot_data on the current database
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO datapilot_query_reader', v_db_name);
    EXECUTE 'GRANT USAGE ON SCHEMA datapilot_data TO datapilot_query_reader';
    EXECUTE 'GRANT SELECT ON ALL TABLES IN SCHEMA datapilot_data TO datapilot_query_reader';

    -- Global default privileges for each actual object owner:
    -- PostgreSQL requires global ALTER DEFAULT PRIVILEGES (without IN SCHEMA) to override
    -- the built-in default EXECUTE grant to PUBLIC for newly created functions.
    FOREACH v_owner IN ARRAY v_owners LOOP
        EXECUTE format(
            'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA datapilot_data GRANT SELECT ON TABLES TO datapilot_query_reader',
            v_owner
        );
        EXECUTE format(
            'ALTER DEFAULT PRIVILEGES FOR ROLE %I REVOKE EXECUTE ON FUNCTIONS FROM datapilot_query_reader, PUBLIC',
            v_owner
        );
    END LOOP;
END
$$;

-- Set safe default search_path and read-only session defaults
ALTER ROLE datapilot_query_reader SET search_path = datapilot_data;
ALTER ROLE datapilot_query_reader SET default_transaction_read_only = on;
