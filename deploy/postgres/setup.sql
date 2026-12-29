-- Run as the superuser before migrations, on every start. Safe to repeat: it creates what is
-- missing and never drops anything. \getenv keeps passwords off the command line.
\set ON_ERROR_STOP on
\getenv owner_password OPSMIND_DB_OWNER_PASSWORD
\getenv app_password OPSMIND_DB_APP_PASSWORD
\getenv worker_password OPSMIND_DB_WORKER_PASSWORD
\getenv reader_password OPSMIND_DB_READER_PASSWORD

SELECT format('CREATE ROLE %I', name)
FROM unnest(ARRAY['opsmind_owner', 'opsmind_app', 'opsmind_worker', 'opsmind_reader']) AS name
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = name) \gexec

-- The passwords in .env always win, so changing one there takes effect on the next start.
ALTER ROLE opsmind_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD :'owner_password';
ALTER ROLE opsmind_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD :'app_password';
ALTER ROLE opsmind_worker LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD :'worker_password';
ALTER ROLE opsmind_reader LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD :'reader_password';
ALTER ROLE opsmind_reader SET default_transaction_read_only = on;

REVOKE ALL ON DATABASE opsmind FROM PUBLIC;
GRANT CONNECT ON DATABASE opsmind TO opsmind_owner, opsmind_app, opsmind_worker, opsmind_reader;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA IF NOT EXISTS opsmind AUTHORIZATION opsmind_owner;

-- LangGraph's own tables. Only the worker uses them.
CREATE SCHEMA IF NOT EXISTS checkpoints AUTHORIZATION opsmind_owner;

-- Only a superuser may install this extension. Its own schema keeps `public` closed.
CREATE SCHEMA IF NOT EXISTS extensions;
CREATE EXTENSION IF NOT EXISTS vector SCHEMA extensions;
GRANT USAGE ON SCHEMA extensions TO opsmind_owner, opsmind_app, opsmind_worker, opsmind_reader;
