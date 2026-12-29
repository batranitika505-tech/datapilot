-- Administrator script to provision the restricted read-only analytical query role
-- for DataPilot AI's managed schema (datapilot_data).
--
-- Usage (production default role 'datapilot_query_reader'):
--   Replace 'CHANGE_ME_STRONG_PASSWORD' with a strong secret password.
--   Run as a PostgreSQL administrator / superuser against the target DataPilot database:
--     psql -d datapilot -f scripts/provision_query_role.sql
--
-- Optional configurable role override (safe identifier via session setting):
--   SET datapilot.query_reader_role = 'custom_query_reader';
--   \i scripts/provision_query_role.sql
--
-- Managed-schema ownership policy:
--   - Single controlled non-superuser object-creation owner for `datapilot_data`
--     (the `datapilot_data` schema owner, or database owner if newly created).
--   - `CREATE` on `datapilot_data` is revoked from `PUBLIC` and all other non-superuser
--     roles so unauthorized roles cannot create functions or tables in `datapilot_data`.
--   - Every authorized object-creating role (`v_managed_owner` and `current_user` if distinct)
--     is provisioned with global `ALTER DEFAULT PRIVILEGES ... REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC`
--     and `ALTER DEFAULT PRIVILEGES ... IN SCHEMA datapilot_data GRANT SELECT ON TABLES`.
--   - Limitation: PostgreSQL superusers inherently bypass schema ACL checks; do not use
--     additional superuser roles to create untrusted objects in `datapilot_data`.
--
-- Database-wide PUBLIC scope notice:
--   - Revoking `USAGE`/`CREATE` on `public` and default function `EXECUTE` from `PUBLIC`
--     is database-wide and affects any other non-superuser roles that previously relied on
--     `PUBLIC` for `public` schema access or function execution. Grant explicit
--     `USAGE ON SCHEMA public` or `EXECUTE ON FUNCTION ...` to other legitimate app roles.

DO $$
DECLARE
    v_db_name       text := current_database();
    v_current_user  text := current_user;
    v_db_owner      text;
    v_schema_owner  text;
    v_managed_owner text;
    v_reader_role   text := COALESCE(
        NULLIF(btrim(current_setting('datapilot.query_reader_role', true)), ''),
        'datapilot_query_reader'
    );
    v_other_role    text;
    v_auth_owner    text;
    v_auth_owners   text[];
BEGIN
    IF length(v_reader_role) > 63 THEN
        RAISE EXCEPTION 'Configured query reader role name exceeds 63 characters';
    END IF;

    SELECT pg_get_userbyid(datdba)
      INTO v_db_owner
      FROM pg_database
     WHERE datname = v_db_name;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = v_reader_role) THEN
        EXECUTE format(
            'CREATE ROLE %I WITH LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS',
            v_reader_role,
            'CHANGE_ME_STRONG_PASSWORD'
        );
    ELSE
        EXECUTE format(
            'ALTER ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS',
            v_reader_role
        );
    END IF;

    -- Ensure managed schema exists
    EXECUTE 'CREATE SCHEMA IF NOT EXISTS datapilot_data';

    SELECT pg_get_userbyid(nspowner)
      INTO v_schema_owner
      FROM pg_namespace
     WHERE nspname = 'datapilot_data';

    -- Single controlled non-superuser object-creation owner for datapilot_data
    v_managed_owner := COALESCE(v_schema_owner, v_db_owner, v_current_user);

    -- Authorized object-creating roles covered by default-privilege rules:
    -- the controlled managed-schema owner, plus current_user if an admin/migration role differs.
    v_auth_owners := ARRAY[v_managed_owner];
    IF NOT (v_current_user = ANY(v_auth_owners)) THEN
        v_auth_owners := array_append(v_auth_owners, v_current_user);
    END IF;
    IF v_db_owner IS NOT NULL AND NOT (v_db_owner = ANY(v_auth_owners)) THEN
        v_auth_owners := array_append(v_auth_owners, v_db_owner);
    END IF;

    -- Block PUBLIC and query reader from accessing `public` schema objects,
    -- while preserving `public` access for the authorized application/database owners.
    EXECUTE format('REVOKE ALL ON SCHEMA public FROM %I, PUBLIC', v_reader_role);
    FOREACH v_auth_owner IN ARRAY v_auth_owners LOOP
        EXECUTE format('GRANT USAGE, CREATE ON SCHEMA public TO %I', v_auth_owner);
    END LOOP;
    EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM %I, PUBLIC', v_reader_role);
    EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM %I, PUBLIC', v_reader_role);
    EXECUTE format('REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM %I, PUBLIC', v_reader_role);

    -- Enforce single controlled object-creation owner on datapilot_data:
    -- revoke all schema privileges from PUBLIC and revoke CREATE from every other non-superuser role.
    EXECUTE 'REVOKE ALL ON SCHEMA datapilot_data FROM PUBLIC';
    FOR v_other_role IN
        SELECT rolname
          FROM pg_roles
         WHERE NOT rolsuper
           AND rolname <> v_managed_owner
           AND rolname !~ '^pg_'
    LOOP
        EXECUTE format('REVOKE CREATE ON SCHEMA datapilot_data FROM %I', v_other_role);
    END LOOP;
    EXECUTE format('GRANT USAGE, CREATE ON SCHEMA datapilot_data TO %I', v_managed_owner);
    EXECUTE format('REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA datapilot_data FROM %I, PUBLIC', v_reader_role);

    -- Grant read-only access strictly to datapilot_data on the current database
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO %I', v_db_name, v_reader_role);
    EXECUTE format('GRANT USAGE ON SCHEMA datapilot_data TO %I', v_reader_role);
    EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA datapilot_data TO %I', v_reader_role);

    -- Global default privileges for each authorized object-creating role
    FOREACH v_auth_owner IN ARRAY v_auth_owners LOOP
        EXECUTE format(
            'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA datapilot_data GRANT SELECT ON TABLES TO %I',
            v_auth_owner,
            v_reader_role
        );
        EXECUTE format(
            'ALTER DEFAULT PRIVILEGES FOR ROLE %I REVOKE EXECUTE ON FUNCTIONS FROM %I, PUBLIC',
            v_auth_owner,
            v_reader_role
        );
    END LOOP;

    -- Safe default search_path and read-only session defaults
    EXECUTE format('ALTER ROLE %I SET search_path = datapilot_data', v_reader_role);
    EXECUTE format('ALTER ROLE %I SET default_transaction_read_only = on', v_reader_role);
END
$$;
