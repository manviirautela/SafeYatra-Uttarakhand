# Statewide PostgreSQL migration and deployment report

## Target and application

SafeYatra-Uttarakhand runs PostgreSQL 18 on Neon Free in AWS Oregon. The target database is safeyatra. The existing Render service still serves the previous deployment. The account API uses SQLAlchemy with psycopg 3 and a maximum of two connections per worker, checkout pre-ping, no overflow, a ten-second connection timeout and transaction-local user identity. Use Neon's pooled endpoint for the runtime DATABASE_URL and a direct owner endpoint for MIGRATION_DATABASE_URL in the migration environment only. Require TLS. The database stores the selected route geometry as JSON text. Road graphs, raster layers and trained models live outside PostgreSQL.

```mermaid
erDiagram
    users ||--o{ saved_places : saves
    users ||--o{ saved_routes : saves
    users ||--o{ search_history : searches
    users { int id PK
            varchar email UK
            varchar password_hash
            timestamptz created_at }
    saved_places { int id PK
            int user_id FK
            varchar label
            float latitude
            float longitude
            timestamptz created_at }
    saved_routes { int id PK
            int user_id FK
            varchar start_label
            varchar end_label
            int distance_m
            text route_geojson
            timestamptz created_at }
    search_history { int id PK
            int user_id FK
            varchar query_text
            timestamptz created_at }
```

Each foreign key cascades on user deletion. The database enforces coordinate ranges and email uniqueness. Alembic revision 0001_accounts_rls creates the tables, indexes and forced owner policies. After migrating a fresh target, apply scripts/neon_runtime.sql once as the owner and provision the runtime password through secure provider configuration. Only saved places and saved routes grant DELETE. The API checks both the authenticated user and a CSRF token.

## Verification on December 31, 2026

- Hosted Neon returned the expected Alembic revision, three foreign keys and five policies. The runtime login could delete saved routes and could not delete users. In a rolled-back transaction the owner saw one saved place and another identity saw zero.
- An isolated local PostgreSQL server over TLS passed registration, login after Flask recreation, place and route creation and deletion, search history, two-account isolation and database stop/start recovery. The disconnected API returned 503. Twenty local history reads had median latency 7.51 ms. The account-only Python process used 69.8 MiB RSS at the end of that test.
- All 16 release-branch tests passed with local generated routing assets. Chromium at 1440x900 and 390x844 passed directions-panel toggle and horizontal overflow checks (mobile emulation).
- The existing Render health endpoint returned HTTP 200 in 1.09 s and reported 13 districts and available graph and exposure layers. That measurement precedes cutover. Production memory and Neon-backed Render persistence are unverified.

## Pending data cutover

1. Confirm the source is the distinct statewide project. Schedule a short pause in account writes before the final snapshot and keep writes paused through verification. Retain the source database.
2. Using a source role authorized to read every row, create an access-controlled encrypted backup outside Git and verify restoration in isolation. Include users, saved_places, saved_routes, search_history and their sequences. Preserve IDs, timestamps, exact password hashes and saved geometry. Compare source schema, policies and migration head against the target before importing.
3. Import the four tables into the empty migrated target in a single transaction, parents first. Use an authorized import role with full row visibility under forced RLS. Restore sequence positions. Compare counts and ordered row digests from the frozen source and destination, verify foreign keys and sequence positions, then remove temporary import access.
4. Set only the pooled safeyatra_runtime URL in the statewide Render service. Keep its existing session secret. Deploy the verified application commit. Exercise login, saving, deletion, isolation and persistence across restart before reopening writes. Before accepting production writes, rollback can point back to the frozen Supabase source. After accepting new writes, reconcile them before any rollback.

The statewide Supabase source was resumed on December 31. A single database snapshot found zero rows in each of users, saved_places, saved_routes and search_history. An encrypted application snapshot outside Git contains the empty row sets, schema metadata, policy definitions, grants and sequence positions. Windows CurrentUser DPAPI decryption reproduced the original backup bytes. Neon matched all four row counts and the source sequence positions (users 3, each child 2). This snapshot covers the application schema only. Recheck the source under a write pause immediately before switching Render because the source is accessible again. Production cutover and post-restart persistence are pending.
