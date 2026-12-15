-- Development bootstrap. Run ONCE as the postgres superuser:
--   psql -U postgres -f infra/postgres/setup_dev.sql
--
-- TWO ROLES, ON PURPOSE:
--   pairavi_migrator  owns the tables and runs Alembic migrations.
--   pairavi_app       is what the services connect as. It owns nothing and has no
--                     BYPASSRLS, so row-level security always applies to it.
-- (Superusers and table owners bypass RLS. If the app connected as either,
--  tenant isolation would silently do nothing.)
--
-- CHANGE THESE PASSWORDS for anything that is not a throwaway laptop database.

CREATE ROLE pairavi_migrator LOGIN PASSWORD 'migrator_dev_pw' NOSUPERUSER NOBYPASSRLS;
CREATE ROLE pairavi_app      LOGIN PASSWORD 'app_dev_pw'      NOSUPERUSER NOBYPASSRLS;

CREATE DATABASE pairavi      OWNER pairavi_migrator;
CREATE DATABASE pairavi_test OWNER pairavi_migrator;

\connect pairavi
GRANT USAGE ON SCHEMA public TO pairavi_app;
ALTER DEFAULT PRIVILEGES FOR ROLE pairavi_migrator IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO pairavi_app;
ALTER DEFAULT PRIVILEGES FOR ROLE pairavi_migrator IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO pairavi_app;

\connect pairavi_test
GRANT USAGE ON SCHEMA public TO pairavi_app;
ALTER DEFAULT PRIVILEGES FOR ROLE pairavi_migrator IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO pairavi_app;
ALTER DEFAULT PRIVILEGES FOR ROLE pairavi_migrator IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO pairavi_app;