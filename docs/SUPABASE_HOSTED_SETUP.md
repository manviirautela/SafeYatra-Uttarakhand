# Statewide Supabase PostgreSQL

This configuration belongs only to the separate SafeYatra-Uttarakhand Supabase project. It does not use or modify the Chamoli database.

## Current hosted status

- The existing Supabase project is on the Free/Nano plan and healthy.
- The application schema contains `users`, `saved_places`, `saved_routes`, `search_history`, and `alembic_version`. The table definitions correspond to Alembic revision `0001_accounts_rls`; the schema was applied in the Supabase SQL Editor using the migration DDL.
- The Render service uses a Supabase **session pooler** URL with `sslmode=require`, stored only as the service's `DATABASE_URL` environment secret. The migration/admin connection is not configured in Render.
- SQLAlchemy uses psycopg 3 and a bounded two-connection pool with no overflow.
- The `safeyatra_runtime` role is a login but is not a superuser, database creator, role creator, inheriting role, or RLS bypass role. It has `CONNECT` on the database, `USAGE` on the `public` schema, `SELECT`/`INSERT` on the four account tables, and sequence `USAGE` only. `UPDATE`, `DELETE`, sequence `SELECT`, and schema `CREATE` are revoked/not granted.
- The `users` table has RLS enabled. The server-only runtime role has `SELECT` and `INSERT` policies so registration can check email uniqueness and login can find a password hash before a session user ID exists. The application role is never sent to the browser.
- `saved_places`, `saved_routes`, and `search_history` have RLS both enabled and forced. Their owner policies are granted only to `safeyatra_runtime` and compare `user_id` against the transaction-local `app.current_user_id` set from the authenticated Flask session.

## Verified hosted account flow

Against the public Render service, a synthetic account successfully registered, logged in, logged out, and logged in again. It created/listed one saved place, saved a genuine route returned by the route API, and created/listed search history. The records remained after a Render restart. A second pass after narrowing table grants also succeeded. Synthetic account rows and cascaded children were deleted and a follow-up query found zero matching rows.

The application does not currently provide account or saved-item deletion endpoints; removal of the synthetic verification account was performed through the Supabase SQL Editor. The test used a `.invalid` mailbox and a random one-time password; neither was committed or included in deployment documentation.

## Reprovisioning a separate project

Use only the statewide Supabase project. Keep the project on its free plan. Use the dashboard's session pooler for schema work and require TLS. Do not copy any Chamoli connection settings.

Create the login role using a password entry method that does not place the password in SQL history:

```sql
CREATE ROLE safeyatra_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
```

Create the schema with the Alembic migration (`alembic upgrade head`) using a temporary owner/admin session-pooler connection. Never put that connection in Render. Then grant only the runtime operations the Flask API uses:

```sql
GRANT CONNECT ON DATABASE postgres TO safeyatra_runtime;
GRANT USAGE ON SCHEMA public TO safeyatra_runtime;
GRANT SELECT, INSERT ON TABLE public.users, public.saved_places, public.saved_routes, public.search_history TO safeyatra_runtime;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO safeyatra_runtime;
REVOKE UPDATE, DELETE ON TABLE public.users, public.saved_places, public.saved_routes, public.search_history FROM safeyatra_runtime;
REVOKE SELECT ON ALL SEQUENCES IN SCHEMA public FROM safeyatra_runtime;
```

Create the server-only account policies:

```sql
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
CREATE POLICY safeyatra_runtime_users_select ON public.users FOR SELECT TO safeyatra_runtime USING (true);
CREATE POLICY safeyatra_runtime_users_insert ON public.users FOR INSERT TO safeyatra_runtime WITH CHECK (true);
```

The migration creates forced owner policies on the three saved-data tables. Restrict those policies to the runtime login after creating the role:

```sql
ALTER POLICY saved_places_owner_policy ON public.saved_places TO safeyatra_runtime;
ALTER POLICY saved_routes_owner_policy ON public.saved_routes TO safeyatra_runtime;
ALTER POLICY search_history_owner_policy ON public.search_history TO safeyatra_runtime;
```

The SQL above is a setup reference, not an idempotent migration; do not rerun `CREATE POLICY` statements over existing policies. Inspect `pg_policies`, role attributes, table privileges, sequence privileges, foreign keys, coordinate checks, and `alembic_version` before changing an existing project.

## Render environment

Set only the runtime URL in the separate statewide Render service's Environment screen as `DATABASE_URL`. Use the session-pooler host, port, and username shown by that project's dashboard, URL-encode reserved password characters, and include `sslmode=require`. Never set the project-owner or migration URL in Render. Do not expose the URL in chat, logs, screenshots, issues, or Git.

The application uses a generated Render `SECRET_KEY`. It does not need an admin database password, a Supabase service-role key, or client-side database access.

## Limits

The database supports accounts and persistent user records. It does not make the OSM-only preview exposure-aware. Susceptibility and per-road exposure remain excluded from the public release until their source licensing and OSM/ODbL relationship are cleared.
