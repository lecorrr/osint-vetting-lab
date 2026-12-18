-- Run once per database by a superuser:
--   psql -v owner_password=... -v app_password=... -v database=vetlab -f roles.sql
-- vetlab_owner owns the schema and runs migrations. vetlab_app is what the API and the CLI
-- use: data access only, and only reading and appending on the audit log (the migration
-- revokes the rest).
\set ON_ERROR_STOP on

SELECT format('CREATE ROLE vetlab_owner LOGIN PASSWORD %L', :'owner_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'vetlab_owner') \gexec

SELECT format('CREATE ROLE vetlab_app LOGIN PASSWORD %L', :'app_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'vetlab_app') \gexec

SELECT format('ALTER DATABASE %I OWNER TO vetlab_owner', :'database') \gexec

\connect :database

-- pg_trgm needs a superuser on PostgreSQL before 13 and a trusted-extension owner after;
-- creating it here keeps the migration free of either requirement.
CREATE EXTENSION IF NOT EXISTS pg_trgm;
ALTER SCHEMA public OWNER TO vetlab_owner;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO vetlab_app;

ALTER DEFAULT PRIVILEGES FOR ROLE vetlab_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO vetlab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE vetlab_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO vetlab_app;
ALTER DEFAULT PRIVILEGES FOR ROLE vetlab_owner IN SCHEMA public
    GRANT EXECUTE ON FUNCTIONS TO vetlab_app;
