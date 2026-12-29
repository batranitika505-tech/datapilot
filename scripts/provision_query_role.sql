-- Administrator script to provision the restricted read-only analytical query role
-- for DataPilot AI's managed schema (datapilot_data).
--
-- Usage:
--   Replace 'CHANGE_ME_STRONG_PASSWORD' with a strong secret password,
--   and replace 'postgres' in ALTER DEFAULT PRIVILEGES if your application owner role differs.
--   Run as a PostgreSQL administrator/superuser against the target DataPilot database.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datapilot_query_reader') THEN
        CREATE ROLE datapilot_query_reader
            WITH LOGIN
            PASSWORD 'CHANGE_ME_STRONG_PASSWORD'
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOINHERIT
            NOREPLICATION;
    END IF;
END
$$;

-- Ensure managed schema exists
CREATE SCHEMA IF NOT EXISTS datapilot_data;

-- Revoke access to internal application tables and public schema
REVOKE ALL ON SCHEMA public FROM datapilot_query_reader;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM datapilot_query_reader;
REVOKE CREATE ON SCHEMA datapilot_data FROM datapilot_query_reader;

-- Grant read-only access strictly to datapilot_data
GRANT CONNECT ON DATABASE datapilot TO datapilot_query_reader;
GRANT USAGE ON SCHEMA datapilot_data TO datapilot_query_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA datapilot_data TO datapilot_query_reader;

-- Automatically grant SELECT on future CSV-imported tables created by the app owner
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA datapilot_data
    GRANT SELECT ON TABLES TO datapilot_query_reader;

-- Set safe default search_path and read-only session defaults
ALTER ROLE datapilot_query_reader SET search_path = datapilot_data;
ALTER ROLE datapilot_query_reader SET default_transaction_read_only = on;
