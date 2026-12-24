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
