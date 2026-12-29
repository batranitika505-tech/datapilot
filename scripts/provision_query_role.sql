-- Administrator script to provision the restricted read-only analytical query role
-- for DataPilot AI's managed schema (datapilot_data).
--
-- Usage (production default role 'datapilot_query_reader'):
--   Replace 'CHANGE_ME_STRONG_PASSWORD' with a strong secret password.
--   Run as a PostgreSQL administrator / superuser against the target DataPilot database:
--     psql -d datapilot -f scripts/provision_query_role.sql
--
-- Optional configurable overrides (safe identifiers via session settings):
--   SET datapilot.query_reader_role = 'custom_query_reader';
--   SET datapilot.managed_schema_owner = 'custom_app_owner';
--   \i scripts/provision_query_role.sql
--
-- Non-superuser managed-schema ownership policy:
--   - `datapilot_data` MUST be owned by a single controlled non-superuser role.
--   - If `datapilot.managed_schema_owner` is set, that role must exist and be non-superuser.
--   - Otherwise, the script selects an existing non-superuser `datapilot_data` schema owner
--     or non-superuser database owner; if both are superusers (e.g., `postgres`), it provisions
--     a dedicated non-superuser NOLOGIN role `datapilot_data_owner` and transfers ownership
--     of `datapilot_data` to it (never leaving `datapilot_data` owned by a superuser).
--   - `CREATE` on `datapilot_data` is revoked from `PUBLIC` and all other non-superuser roles,
--     and any unintended role memberships in `v_managed_owner` are revoked from non-superuser
--     roles so no unauthorized role can inherit `CREATE` on `datapilot_data`.
--   - Every authorized object-creating role (`v_managed_owner`, plus `v_db_owner` and `current_user`
--     if distinct) receives global `ALTER DEFAULT PRIVILEGES ... REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC`
--     and `ALTER DEFAULT PRIVILEGES ... IN SCHEMA datapilot_data GRANT SELECT ON TABLES`.
--   - Operational assumption: In production, the application/ingestion role should be the
--     non-superuser `v_managed_owner` (or connect as a superuser in local development).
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
    v_db_name          text := current_database();
    v_current_user     text := current_user;
    v_db_owner         text;
    v_db_owner_super   boolean := false;
    v_schema_owner     text;
    v_schema_super     boolean := false;
    v_explicit_owner   text := NULLIF(btrim(current_setting('datapilot.managed_schema_owner', true)), '');
    v_explicit_super   boolean;
    v_managed_owner    text;
    v_reader_role      text := COALESCE(
        NULLIF(btrim(current_setting('datapilot.query_reader_role', true)), ''),
        'datapilot_query_reader'
    );
    v_other_role       text;
    v_member_role      text;
    v_auth_owner       text;
    v_auth_owners      text[];
BEGIN
    IF length(v_reader_role) > 63 THEN
        RAISE EXCEPTION 'Configured query reader role name exceeds 63 characters';
    END IF;

    SELECT r.rolname, r.rolsuper
      INTO v_db_owner, v_db_owner_super
      FROM pg_database d
      JOIN pg_roles r ON r.oid = d.datdba
     WHERE d.datname = v_db_name;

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

    SELECT r.rolname, r.rolsuper
      INTO v_schema_owner, v_schema_super
      FROM pg_namespace n
      JOIN pg_roles r ON r.oid = n.nspowner
     WHERE n.nspname = 'datapilot_data';

    -- Select a single controlled NON-SUPERUSER managed-schema owner
    IF v_explicit_owner IS NOT NULL THEN
        SELECT rolsuper INTO v_explicit_super FROM pg_roles WHERE rolname = v_explicit_owner;
        IF v_explicit_super IS NULL THEN
            RAISE EXCEPTION 'Configured managed_schema_owner % does not exist', v_explicit_owner;
        END IF;
        IF v_explicit_super THEN
            RAISE EXCEPTION 'Configured managed_schema_owner % must not be a PostgreSQL superuser', v_explicit_owner;
        END IF;
        v_managed_owner := v_explicit_owner;
    ELSIF v_schema_owner IS NOT NULL AND NOT v_schema_super AND v_schema_owner <> v_reader_role THEN
        v_managed_owner := v_schema_owner;
    ELSIF v_db_owner IS NOT NULL AND NOT v_db_owner_super AND v_db_owner <> v_reader_role THEN
        v_managed_owner := v_db_owner;
    ELSE
        v_managed_owner := 'datapilot_data_owner';
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = v_managed_owner) THEN
            EXECUTE format(
                'CREATE ROLE %I WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS',
                v_managed_owner
            );
        ELSE
            EXECUTE format(
                'ALTER ROLE %I WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS',
                v_managed_owner
            );
        END IF;
    END IF;

    -- Transfer managed schema ownership to the controlled non-superuser owner if needed
    IF v_schema_owner IS DISTINCT FROM v_managed_owner THEN
        EXECUTE format('ALTER SCHEMA datapilot_data OWNER TO %I', v_managed_owner);
    END IF;

    -- Authorized object-creating roles covered by default-privilege rules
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

    -- Enforce single controlled non-superuser owner on datapilot_data:
    -- 1. Revoke all schema privileges from PUBLIC and CREATE from every other non-superuser role.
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

    -- 2. Revoke any unintended role membership in v_managed_owner from non-superuser roles
    --    so no unauthorized role can inherit CREATE on datapilot_data.
    FOR v_member_role IN
        SELECT m.rolname
          FROM pg_auth_members am
          JOIN pg_roles r ON r.oid = am.roleid
          JOIN pg_roles m ON m.oid = am.member
         WHERE r.rolname = v_managed_owner
           AND NOT m.rolsuper
           AND m.rolname !~ '^pg_'
    LOOP
        EXECUTE format('REVOKE %I FROM %I', v_managed_owner, v_member_role);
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
