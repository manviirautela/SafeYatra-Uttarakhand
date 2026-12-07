# SafeYatra Uttarakhand — Public OSM Preview

[Open the live preview](https://safeyatra-uttarakhand-osm.onrender.com)

This free Render service is an initial, publication-compliant OSM navigation preview. It is **not the completed exposure-aware SafeYatra application**. Its active profile is limited to shortest-distance routing over OSM-mapped roads. It does not provide landslide susceptibility or road-exposure assessment, verified accident warnings, weather, voice guidance, or live turn-by-turn GPS navigation.

## Available in this preview

- OSM-derived Uttarakhand and 13 district boundaries, with a district selector.
- A named-place index generated from OSM place nodes, bounded to the state. Nominatim is used only as a fallback for names absent from the local index; its availability is not guaranteed.
- Shortest mapped-road route calculation and route distance.
- Browser-permission current-location selection and state-boundary validation. Location is not stored by this feature.
- PWA manifest, installable interface, service worker, and limited offline shell. New searches and routes need a network connection.
- Device-local saved route favorites, separate from account storage.
- Optional hosted accounts backed by Supabase PostgreSQL: registration/login, saved places, saved routes, and search history.
- OSM attribution, ODbL notice, source manifests, and downloads for the OSM-derived boundary, named-place index, road, and graph data.

Routes are not risk assessments, warnings, or safety guarantees. OSM road access, coverage, place names, and geometry may be incomplete or outdated. The public tile layer is not bulk-cached.

## Current publication boundary

The live branch intentionally excludes landslide inventory, AHP susceptibility rasters, road exposure classes, accident datasets, and non-OSM risk scores. The complete academic research checkout remains separate. Exposure-aware publishing is still blocked pending a defensible licensing determination for per-road exposure data joined to the OSM road database and its route outputs. No restricted research data is included in this branch.

The final project still requires a publishable susceptibility map and exposure-aware route comparison. This preview must not be presented as project completion or as a safer-route recommender.

## Architecture

Flask serves the PWA and JSON APIs. A build step downloads a versioned Geofabrik Central Zone extract, extracts OSM state/district relations, named place nodes and road ways, then creates a compact SciPy CSR route graph. The search index is generated from the same OSM extract, so its OSM-derived database is offered under ODbL alongside the boundary, road, and graph downloads. Place search validates every result against the OSM state geometry; names not found locally fall back to the Nominatim public API.

SQLAlchemy models and Alembic migrations define `users`, `saved_places`, `saved_routes`, and `search_history`. The separate statewide Supabase PostgreSQL project stores authenticated user records. Runtime credentials are configured only in Render's environment. The runtime role is non-superuser, cannot create databases or roles, cannot bypass RLS, and has only the table operations used by the application. Saved-data tables enforce forced RLS owner policies.

## Deployment and verification

- Public URL: <https://safeyatra-uttarakhand-osm.onrender.com>
- Render service: `safeyatra-uttarakhand-osm`, Free plan, sourced from `release/public-osm`.
- Running application commit: `6ad43637146fb84830b8f617f470e1fb0a3c425a`.
- Render cold starts may take 50 seconds or longer. OSM-derived build assets are regenerated on deployment because the free service has ephemeral storage.
- Health, 13-district boundary, OSM asset manifest, PWA manifest, and service worker returned HTTP 200. The health endpoint reports the OSM-only profile and confirms the route graph and local place index are available.
- Public local place search returned in-state results for Joshimath, Jyotirmath, Gopeshwar, Auli, and Chamoli. Public route checks returned a real 57.6 km Gopeshwar–Joshimath route and a 13.7 km Joshimath–Auli route. This profile exposes one shortest route per request; it does not compare exposure alternatives.
- PostgreSQL registration, login/logout, saved places, a saved route, and search history passed. The same account and its three records persisted after a Render restart; the synthetic test account was then deleted.
- The service responds with 13 districts and a built route graph. Susceptibility/exposure availability is intentionally false for this limited profile.
- The built release extracted 132,863 in-state highway ways, 15,520 named-place features, 125,765 drivable ways, 2,135,781 graph nodes, and 4,322,176 directed edges. Render's build output reports successful asset generation and health checks.

These checks describe the OSM preview only. They do not validate susceptibility predictions, landslide exposure, accident analytics, weather, or live GPS navigation.

## Local installation

```powershell
python -m pip install -r requirements-public.txt
python -m pip install -e .
python scripts/build_public_osm_profile.py
$env:SAFETYATRA_PROFILE = 'public-osm'
$env:SAFETYATRA_ASSET_ROOT = 'data/external/public-osm'
$env:SECRET_KEY = 'generate-a-private-random-value'
python app.py
```

The OSM PBF and generated assets are kept in ignored local paths. Keep database URLs, passwords, and session keys out of Git, issues, screenshots, and chat. See [`docs/SUPABASE_HOSTED_SETUP.md`](docs/SUPABASE_HOSTED_SETUP.md) for the separate statewide database configuration.

## OSM licensing

© OpenStreetMap contributors. OSM-derived boundaries, place index, road ways, routing graph, and changes are offered under ODbL 1.0 with attribution and applicable share-alike obligations. SafeYatra application code is a separate work. The exact source extract and generated checksums are recorded in the build manifests and download package.
