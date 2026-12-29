-- Administrator script to provision the restricted read-only analytical query role
-- for DataPilot AI's managed schema (datapilot_data).
--
-- Usage:
--   Replace 'CHANGE_ME_STRONG_PASSWORD' with a strong secret password.
--   Run as the DataPilot application database owner / PostgreSQL administrator
--   against the target DataPilot database (e.g., psql -d datapilot -f scripts/provision_query_role.sql).
--
-- Permission boundary:
--   - LOGIN, NOSUPERUSER, NOCREATEDB, NOCREATEROLE, NOINHERIT, NOREPLICATION, NOBYPASSRLS
--   - Enforced on both new and pre-existing datapilot_query_reader roles
--   - No access to schema `public` (including internal application tables and functions)
--   - No EXECUTE privilege on user-defined / SECURITY DEFINER functions in `public` or `datapilot_data`
--   - No CREATE privilege in `datapilot_data` or `public`
--   - Read-only SELECT on existing and future tables in `datapilot_data` created by current_user

DO $$
DECLARE
    v_db_name text := current_database();
    v_owner   text := current_user;
BEGIN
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

    -- Block PUBLIC and datapilot_query_reader from accessing `public` schema objects,
    -- while preserving `public` usage for the current application/migration owner.
    EXECUTE 'REVOKE ALL ON SCHEMA public FROM datapilot_query_reader, PUBLIC';
    EXECUTE format('GRANT USAGE, CREATE ON SCHEMA public TO %I', v_owner);
    EXECUTE 'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM datapilot_query_reader, PUBLIC';
    EXECUTE 'REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM datapilot_query_reader, PUBLIC';
    EXECUTE 'REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM datapilot_query_reader, PUBLIC';

    -- Prevent execution of user-defined / SECURITY DEFINER functions in managed schema
    EXECUTE 'REVOKE CREATE ON SCHEMA datapilot_data FROM datapilot_query_reader, PUBLIC';
    EXECUTE 'REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA datapilot_data FROM datapilot_query_reader, PUBLIC';

    -- Grant read-only access strictly to datapilot_data on the current database
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO datapilot_query_reader', v_db_name);
    EXECUTE 'GRANT USAGE ON SCHEMA datapilot_data TO datapilot_query_reader';
    EXECUTE 'GRANT SELECT ON ALL TABLES IN SCHEMA datapilot_data TO datapilot_query_reader';

    -- Default privileges for future tables and functions created by the current application owner.
    -- Note: PostgreSQL requires global ALTER DEFAULT PRIVILEGES (without IN SCHEMA) to override
    -- the built-in default EXECUTE grant to PUBLIC for newly created functions.
    EXECUTE format(
        'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA datapilot_data GRANT SELECT ON TABLES TO datapilot_query_reader',
        v_owner
    );
    EXECUTE format(
        'ALTER DEFAULT PRIVILEGES FOR ROLE %I REVOKE EXECUTE ON FUNCTIONS FROM datapilot_query_reader, PUBLIC',
        v_owner
    );
END
$$;

-- Set safe default search_path and read-only session defaults
ALTER ROLE datapilot_query_reader SET search_path = datapilot_data;
ALTER ROLE datapilot_query_reader SET default_transaction_read_only = on;
