# Separate statewide Supabase PostgreSQL setup

This is for the existing **isolated Uttarakhand Supabase project only**. The dashboard currently shows it Healthy on the Free/Nano plan, but reports no migrations. Do not use, inspect, or paste the Chamoli database URL or password. The previously verified PostgreSQL 17.12 test used a disposable local database; no hosted Supabase database has been migrated or tested.

## Configure the free Supabase project

1. Open the existing `safeyatra-uttarakhand` project and keep it on the free plan. If its database password is unknown, reset it in Supabase and store it in the account password manager. Choose a strong database password and store it in the account's password manager. Do not put it in Git, an issue, a screenshot, or chat.
2. In the Supabase dashboard, open **Connect** and select the **Session pooler** connection string. Render services may need the IPv4-compatible pooler. Use the session pooler for Alembic/migration work; do not use transaction mode for schema migration. Require TLS with `sslmode=require`.
3. Keep the dashboard-provided migration/admin connection local and temporary. Use it only to create the app role and apply the Alembic migration. Never configure it in the web service.

## Create least-privilege runtime role and migrate

Using `psql` connected as the project owner through the session pooler, create the runtime login without embedding a password in SQL history:

```sql
CREATE ROLE safeyatra_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
```

Then set its password interactively in `psql`:

```text
\password safeyatra_runtime
```

Set `DATABASE_URL` in the current local process to the temporary migration connection (session pooler URI, TLS enabled), then run:

```powershell
python -m pip install -r requirements-public.txt
alembic upgrade head
alembic current
```

Inspect the schema as the project owner. Expected tables: `users`, `saved_places`, `saved_routes`, `search_history`, and `alembic_version`. Confirm the three child tables have `user_id` foreign keys with `ON DELETE CASCADE`, coordinate checks on `saved_places`, and forced row-level security with owner policies. The `users` table intentionally has no per-row RLS because the server login must query an email before a session user ID exists; the role must remain server-only.

Grant the runtime login only the application operations it needs after migration:

```sql
GRANT CONNECT ON DATABASE postgres TO safeyatra_runtime;
GRANT USAGE ON SCHEMA public TO safeyatra_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE users, saved_places, saved_routes, search_history TO safeyatra_runtime;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO safeyatra_runtime;
```

Do not make the runtime role a table/schema owner and do not grant `CREATE`, `CREATEROLE`, `CREATEDB`, `BYPASSRLS`, or superuser. The Flask application sets `app.current_user_id` transaction-locally on authenticated requests; validate that cross-user reads/writes are rejected before production use.

## Configure Render securely

In the separate statewide Render service, set only the runtime URL in **Environment** (`DATABASE_URL`). The Blueprint declares `DATABASE_URL` with `sync: false`, so no credential is stored in the repository. Use the Supabase session pooler host/port/username shown by the dashboard and runtime-role password. Encode reserved URI characters correctly and include `sslmode=require`. The application normalizes `postgresql://` to psycopg 3 and creates a two-connection pool with zero overflow. Do not set the migration/admin URL in Render.

After verifying `alembic current`, remove the temporary migration URL from the local shell and never add it as a Render variable. The hosted app needs only the runtime `DATABASE_URL` and generated `SECRET_KEY`.

## Verify before enabling accounts

Use a clearly synthetic test mailbox and one-time random password. Verify registration, login, logout, place save/list/delete, route save/list/delete, search history, invalid CSRF rejection, and two-user row isolation. Restart/redeploy the service and verify the synthetic user's data remains. Delete the synthetic account and all child rows afterwards. Save a redacted result summary containing no email, password, URL, host, token, or database record. No account functionality should be claimed as hosted until these checks have actually run.

The local disposable PostgreSQL tests are already complete and must not be repeated unless the schema/code changes. Supabase setup, migrations and hosted persistence remain pending until the project owner provides the connection configuration and the separate Render service is created/configured.
