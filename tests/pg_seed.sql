-- Synthetic stand-in for four tables of the BIRD dump, so CI does not download 801 MB.
-- It holds only what tests/test_postgres.py reads. Load it into an empty database.
CREATE TABLE district (
    district_id bigint PRIMARY KEY,
    a2 text,
    a3 text
);
CREATE TABLE account (
    account_id bigint PRIMARY KEY,
    district_id bigint REFERENCES district,
    frequency text,
    date date
);
CREATE TABLE client (
    client_id bigint PRIMARY KEY,
    gender text,
    birth_date date,
    district_id bigint REFERENCES district
);
-- not in the table list of the tests: the agent must not see it
-- no foreign key to account: it would block the DELETE in the write test and hide a broken guard
CREATE TABLE trans (
    trans_id bigint PRIMARY KEY,
    account_id bigint
);

INSERT INTO district VALUES (1, 'Town 1', 'Prague'), (2, 'Town 2', 'east Bohemia'), (3, 'Town 3', 'north Moravia');
INSERT INTO account SELECT i, i % 3 + 1, 'monthly', DATE '1995-01-01' + i % 365 FROM generate_series(1, 4500) AS i;
INSERT INTO client VALUES (1, 'F', '1970-12-13', 1), (2, 'M', '1945-02-04', 2);
INSERT INTO trans VALUES (1, 1);
ANALYZE client;  -- fills pg_stats, which holds sample values of each column

-- same SELECT-only role as scripts/pg_bird.sh; this password is only for a throwaway test database
CREATE ROLE agent_ro LOGIN PASSWORD 'agent_ro';
GRANT USAGE ON SCHEMA public TO agent_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO agent_ro;
ALTER ROLE agent_ro SET default_transaction_read_only = on;
