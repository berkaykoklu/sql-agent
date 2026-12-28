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
