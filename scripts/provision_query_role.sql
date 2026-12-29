-- Administrator script to provision the restricted read-only analytical query role
-- and controlled non-superuser NOLOGIN managed-schema ownership for DataPilot AI (`datapilot_data`).
--
-- Usage (production default query reader 'datapilot_query_reader'):
--   Replace 'CHANGE_ME_STRONG_PASSWORD' with a strong secret password.
--   Run as a PostgreSQL administrator / superuser against the target DataPilot database:
--     psql -d datapilot -f scripts/provision_query_role.sql
--
-- Optional configurable overrides (safe identifiers via session settings):
--   SET datapilot.query_reader_role = 'custom_query_reader';
--   SET datapilot.managed_schema_owner = 'custom_nologin_managed_owner';
--   SET datapilot.fallback_managed_schema_owner = 'custom_nologin_fallback_owner';
--   SET datapilot.managed_schema_ingestion_role = 'custom_ingestion_login';
--   \i scripts/provision_query_role.sql
--
-- Non-superuser NOLOGIN managed-schema ownership & ingestion model:
--   - `datapilot_data` is ALWAYS owned by a single controlled non-superuser NOLOGIN role
--     satisfying: NOLOGIN, NOSUPERUSER, NOCREATEDB, NOCREATEROLE, NOINHERIT, NOREPLICATION, NOBYPASSRLS.
--   - Existing schema or database owners that have LOGIN are NEVER silently converted to NOLOGIN;
--     instead, ownership of `datapilot_data` is transferred to the dedicated NOLOGIN managed owner
--     (`datapilot_data_owner` by default, or `datapilot.managed_schema_owner`).
--   - If `datapilot.managed_schema_owner` is explicitly set to a role with LOGIN or SUPERUSER,
--     provisioning fails with an explicit error rather than weakening the policy or mutating LOGIN.
--   - When `datapilot.managed_schema_ingestion_role` is configured, it must be an existing
--     non-superuser LOGIN role distinct from the owner and query reader, granted
--     `WITH INHERIT FALSE, SET TRUE, ADMIN FALSE` membership in the managed owner.
--   - `backend/app/services/ingestion.py` does NOT create `datapilot_data`; it requires the
--     administrator-provisioned schema, executes `SET LOCAL ROLE <managed_owner>` before
--     DDL/COPY, and restores via `RESET ROLE` (or `db.rollback()` on failure).
--   - `CREATE` on `datapilot_data` is revoked from `PUBLIC` and all other non-superuser roles,
--     and unintended memberships in `v_managed_owner` (`pg_auth_members`) are revoked.
--   - Global `ALTER DEFAULT PRIVILEGES` revokes `EXECUTE ON FUNCTIONS FROM PUBLIC` and grants
--     `SELECT ON TABLES` for the actual object-creating roles (`v_managed_owner`, plus
--     `current_user` only if superuser).
--   - Limitation: PostgreSQL superusers inherently bypass schema ACL and `SET ROLE` checks;
--     do not use additional superuser roles to create untrusted objects in `datapilot_data`.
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
    v_current_super    boolean := false;
    v_db_owner         text;
    v_db_owner_super   boolean := false;
    v_db_owner_login   boolean := false;
    v_schema_owner     text;
    v_schema_super     boolean := false;
    v_schema_login     boolean := false;
    v_explicit_owner   text := NULLIF(btrim(current_setting('datapilot.managed_schema_owner', true)), '');
    v_explicit_super   boolean;
    v_explicit_login   boolean;
    v_ingestion_role   text := NULLIF(btrim(current_setting('datapilot.managed_schema_ingestion_role', true)), '');
    v_ing_super        boolean;
    v_ing_login        boolean;
    v_managed_owner    text;
    v_fallback_owner   text := COALESCE(
        NULLIF(btrim(current_setting('datapilot.fallback_managed_schema_owner', true)), ''),
        'datapilot_data_owner'
    );
    v_fallback_super   boolean;
    v_fallback_login   boolean;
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
    IF length(v_fallback_owner) > 63 THEN
        RAISE EXCEPTION 'Configured fallback managed schema owner name exceeds 63 characters';
    END IF;

    SELECT rolsuper INTO v_current_super FROM pg_roles WHERE rolname = v_current_user;

    SELECT r.rolname, r.rolsuper, r.rolcanlogin
      INTO v_db_owner, v_db_owner_super, v_db_owner_login
      FROM pg_database d
      JOIN pg_roles r ON r.oid = d.datdba
     WHERE d.datname = v_db_name;

    -- Validate optional ingestion LOGIN role
    IF v_ingestion_role IS NOT NULL THEN
        IF length(v_ingestion_role) > 63 THEN
            RAISE EXCEPTION 'Configured ingestion role name exceeds 63 characters';
        END IF;
        SELECT rolsuper, rolcanlogin
          INTO v_ing_super, v_ing_login
          FROM pg_roles
         WHERE rolname = v_ingestion_role;
        IF v_ing_super IS NULL THEN
            RAISE EXCEPTION 'Configured managed_schema_ingestion_role % does not exist', v_ingestion_role;
        END IF;
        IF v_ing_super THEN
            RAISE EXCEPTION 'Configured managed_schema_ingestion_role % must not be a PostgreSQL superuser', v_ingestion_role;
        END IF;
        IF NOT v_ing_login THEN
            RAISE EXCEPTION 'Configured managed_schema_ingestion_role % must have LOGIN', v_ingestion_role;
        END IF;
        IF v_ingestion_role = v_reader_role THEN
            RAISE EXCEPTION 'Ingestion role and query reader role must be distinct identities';
        END IF;
    END IF;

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

    SELECT r.rolname, r.rolsuper, r.rolcanlogin
      INTO v_schema_owner, v_schema_super, v_schema_login
      FROM pg_namespace n
      JOIN pg_roles r ON r.oid = n.nspowner
     WHERE n.nspname = 'datapilot_data';

    -- Select a single controlled NON-SUPERUSER NOLOGIN managed-schema owner.
    -- Never silently disable LOGIN on an existing LOGIN schema or database owner.
    IF v_explicit_owner IS NOT NULL THEN
        IF v_explicit_owner = v_reader_role OR v_explicit_owner = v_ingestion_role THEN
            RAISE EXCEPTION 'Managed schema owner % must be distinct from query reader and ingestion roles', v_explicit_owner;
        END IF;
        SELECT rolsuper, rolcanlogin
          INTO v_explicit_super, v_explicit_login
          FROM pg_roles
         WHERE rolname = v_explicit_owner;
        IF v_explicit_super IS NULL THEN
            RAISE EXCEPTION 'Configured managed_schema_owner % does not exist', v_explicit_owner;
        END IF;
        IF v_explicit_super THEN
            RAISE EXCEPTION 'Configured managed_schema_owner % must not be a PostgreSQL superuser', v_explicit_owner;
        END IF;
        IF v_explicit_login THEN
            RAISE EXCEPTION 'Configured managed_schema_owner % must be NOLOGIN; refusing to disable LOGIN on an existing login role', v_explicit_owner;
        END IF;
        v_managed_owner := v_explicit_owner;
        EXECUTE format(
            'ALTER ROLE %I WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS',
            v_managed_owner
        );
    ELSIF v_schema_owner IS NOT NULL
      AND NOT v_schema_super
      AND NOT v_schema_login
      AND v_schema_owner <> v_reader_role
      AND (v_ingestion_role IS NULL OR v_schema_owner <> v_ingestion_role) THEN
        v_managed_owner := v_schema_owner;
        EXECUTE format(
            'ALTER ROLE %I WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS',
            v_managed_owner
        );
    ELSIF v_db_owner IS NOT NULL
      AND NOT v_db_owner_super
      AND NOT v_db_owner_login
      AND v_db_owner <> v_reader_role
      AND (v_ingestion_role IS NULL OR v_db_owner <> v_ingestion_role) THEN
        v_managed_owner := v_db_owner;
        EXECUTE format(
            'ALTER ROLE %I WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS',
            v_managed_owner
        );
    ELSE
        v_managed_owner := v_fallback_owner;
        IF v_managed_owner = v_reader_role OR v_managed_owner = v_ingestion_role THEN
            RAISE EXCEPTION 'Fallback managed_schema_owner % must be distinct from query reader and ingestion roles', v_managed_owner;
        END IF;
        SELECT rolsuper, rolcanlogin
          INTO v_fallback_super, v_fallback_login
          FROM pg_roles
         WHERE rolname = v_managed_owner;
        IF v_fallback_super IS NULL THEN
            EXECUTE format(
                'CREATE ROLE %I WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS',
                v_managed_owner
            );
        ELSE
            IF v_fallback_super OR v_fallback_login THEN
                RAISE EXCEPTION 'Fallback managed_schema_owner % must be a non-superuser NOLOGIN role', v_managed_owner;
            END IF;
            EXECUTE format(
                'ALTER ROLE %I WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS',
                v_managed_owner
            );
        END IF;
    END IF;

    -- Transfer managed schema ownership to the controlled non-superuser NOLOGIN owner if needed
    IF v_schema_owner IS DISTINCT FROM v_managed_owner THEN
        EXECUTE format('ALTER SCHEMA datapilot_data OWNER TO %I', v_managed_owner);
    END IF;

    -- Authorized object-creating roles covered by default-privilege rules:
    -- v_managed_owner (used via SET LOCAL ROLE during ingestion) plus current_user if superuser.
    v_auth_owners := ARRAY[v_managed_owner];
    IF v_current_super AND NOT (v_current_user = ANY(v_auth_owners)) THEN
        v_auth_owners := array_append(v_auth_owners, v_current_user);
    END IF;

    -- Block PUBLIC and query reader from accessing `public` schema objects,
    -- while preserving `public` access for owners and the ingestion login.
    EXECUTE format('REVOKE ALL ON SCHEMA public FROM %I, PUBLIC', v_reader_role);
    FOREACH v_auth_owner IN ARRAY v_auth_owners LOOP
        EXECUTE format('GRANT USAGE, CREATE ON SCHEMA public TO %I', v_auth_owner);
    END LOOP;
    IF v_db_owner IS NOT NULL THEN
        EXECUTE format('GRANT USAGE, CREATE ON SCHEMA public TO %I', v_db_owner);
    END IF;
    IF v_ingestion_role IS NOT NULL THEN
        EXECUTE format('GRANT USAGE ON SCHEMA public TO %I', v_ingestion_role);
    END IF;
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

    -- 2. Revoke any unintended role memberships in v_managed_owner from non-superuser roles
    --    (preserving only the explicitly authorized ingestion role, which gets SET-only below).
    FOR v_member_role IN
        SELECT m.rolname
          FROM pg_auth_members am
          JOIN pg_roles r ON r.oid = am.roleid
          JOIN pg_roles m ON m.oid = am.member
         WHERE r.rolname = v_managed_owner
           AND NOT m.rolsuper
           AND m.rolname !~ '^pg_'
           AND (v_ingestion_role IS NULL OR m.rolname <> v_ingestion_role)
    LOOP
        EXECUTE format('REVOKE %I FROM %I', v_managed_owner, v_member_role);
    END LOOP;

    -- 3. Grant controlled SET ROLE (INHERIT FALSE, SET TRUE, ADMIN FALSE) to the ingestion login.
    IF v_ingestion_role IS NOT NULL THEN
        EXECUTE format(
            'GRANT %I TO %I WITH INHERIT FALSE, SET TRUE, ADMIN FALSE',
            v_managed_owner,
            v_ingestion_role
        );
        EXECUTE format('GRANT USAGE ON SCHEMA datapilot_data TO %I', v_ingestion_role);
    END IF;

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

    -- Safe default search_path and read-only session defaults for query reader
    EXECUTE format('ALTER ROLE %I SET search_path = datapilot_data', v_reader_role);
    EXECUTE format('ALTER ROLE %I SET default_transaction_read_only = on', v_reader_role);
END
$$;
