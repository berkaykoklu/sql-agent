-- Two example roles. Each role is its own login with its own grants: the database, not the prompt, decides what a
-- question can read. Run it as an admin on the database that scripts/pg_bird.sh or tests/pg_seed.sql made:
--   psql -v analyst_password=... -v support_password=... -f scripts/pg_roles.sql
-- Do not replace this with one shared login and SET ROLE: a SELECT can call set_config('role', ...) and leave the role.
CREATE ROLE analyst LOGIN PASSWORD :'analyst_password';
CREATE ROLE support LOGIN PASSWORD :'support_password';
GRANT USAGE ON SCHEMA public TO analyst, support;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO analyst;
GRANT SELECT ON district, account TO support;
GRANT SELECT (client_id, gender) ON client TO support;  -- not the birth date, and not where the client lives
ALTER ROLE analyst SET default_transaction_read_only = on;
ALTER ROLE support SET default_transaction_read_only = on;
-- without this, each user of a role can read the SQL of its other users in pg_stat_activity
ALTER ROLE analyst SET track_activities = off;
ALTER ROLE support SET track_activities = off;
-- a big sort writes temporary files; without a limit, one query can fill the disk
ALTER ROLE analyst SET temp_file_limit = '1GB';
ALTER ROLE support SET temp_file_limit = '1GB';

-- Every login can call these functions in a read-only SELECT. They stop the queries of other users, take all the locks
-- of the server, or write to its disk. PostgreSQL cannot take them from one role only, so this changes the database for
-- everybody: if another application needs one of them, grant it back to the login of that application.
DO $$
DECLARE f regprocedure;
BEGIN
    FOR f IN SELECT oid FROM pg_proc WHERE pronamespace = 'pg_catalog'::regnamespace AND proname ~
        '^pg_(terminate_backend|cancel_backend|logical_emit_message|(try_)?advisory_(xact_)?lock(_shared)?)$'
    LOOP
        EXECUTE format('REVOKE EXECUTE ON FUNCTION %s FROM PUBLIC', f);
    END LOOP;
END $$;

-- The extension pg_stat_statements shows its view, with the queries of all users, to everybody.
DO $$
DECLARE v regclass;
BEGIN
    FOR v IN SELECT c.oid FROM pg_class c JOIN pg_depend d ON d.objid = c.oid AND d.deptype = 'e'
        JOIN pg_extension e ON e.oid = d.refobjid WHERE e.extname = 'pg_stat_statements' AND c.relkind = 'v'
    LOOP
        EXECUTE format('REVOKE SELECT ON %s FROM PUBLIC', v);
    END LOOP;
END $$;

-- Example of a masked view: the login "support" sees the year of birth, but not the date. See "masked view" in README.md.
-- CREATE SCHEMA masked;
-- CREATE VIEW masked.client WITH (security_barrier) AS
--     SELECT client_id, gender, extract(year FROM birth_date)::int AS birth_year FROM public.client;
-- REVOKE SELECT ON public.client FROM support;  -- also takes back the grants on single columns
-- GRANT USAGE ON SCHEMA masked TO support;
-- GRANT SELECT ON masked.client TO support;
-- ALTER ROLE support SET search_path = masked, public;
