# SafeYatra Uttarakhand — OSM Route Preview

A limited route-information web app for Uttarakhand. This release branch is intentionally separated from the local academic GIS/ML research version. It includes no landslide inventory, AHP map, accident dataset, exposure classes, or susceptibility predictions.

## Features

- Uttarakhand and district boundaries derived from OpenStreetMap administrative relations.
- Bounded place search with in-state validation and shortest mapped-road routes.
- Device-local saved routes, permission-based current location, installable PWA shell, and limited offline interface.
- Explicit OSM attribution, ODbL notice, source/build manifests, and download links for OSM-derived boundary, road, and route-graph database files.

Routes are shortest-distance only. They are not risk assessments, warnings, or safety guarantees. OSM road coverage/access tags can be incomplete or outdated. New searches and routes require internet access; OSM tiles are not bulk cached.

## Architecture

Flask serves the route-only interface and API. A compact SciPy CSR graph is built from a Geofabrik Central Zone OSM extract using OSM Uttarakhand/district relations. Search uses Nominatim and validates results against the OSM state geometry. The browser stores favorites locally. PostgreSQL account models and Alembic migrations are included for a separately configured database, but this candidate does not enable hosted accounts by default.

## Local installation

```powershell
python -m pip install -r requirements-public.txt
python -m pip install -e .
python scripts/build_public_osm_profile.py
$env:SAFETYATRA_PROFILE = 'public-osm'
$env:SAFETYATRA_ASSET_ROOT = 'data/external/public-osm'
$env:SECRET_KEY = 'generate-a-private-random-value'
python app.py  # local Flask server at http://127.0.0.1:5000
```

The OSM PBF and generated road graph are downloaded/built locally into ignored paths. Keep secrets out of files tracked by Git.

## Render Free deployment

`render.yaml` targets this branch (`release/public-osm`), the Free web service plan, `autoDeploy: false`, a health check, and a generated `SECRET_KEY`. Connect the private repository to Render, select this Blueprint, and verify the plan before creating the service. The build downloads the Geofabrik extract, installs the `src/` package, builds the OSM-only graph, and keeps generated data out of Git.

Render Free services can spin down when idle and use ephemeral storage; this app rebuilds its OSM data during deploy. Verify cold starts, memory, API routes, and all ODbL downloads on the actual service before publishing a URL. Do not configure an admin/migration database URL in the web service. See `docs/SUPABASE_HOSTED_SETUP.md` for a separate least-privilege database procedure.

## OSM licensing

© OpenStreetMap contributors. OSM data is licensed under ODbL 1.0. The OSM-derived database and changes are offered under ODbL; the application code is a separate work. The live map links to OSM attribution/copyright. Generated manifests contain the exact source extract and output checksums. See `docs/PUBLIC_PROFILE.md` and the [OpenStreetMap Foundation attribution guidance](https://osmfoundation.org/wiki/Licence/Attribution_Guidelines).

## Checks

```powershell
python -m pytest -q tests/test_public_osm_profile.py
node --check static/public-app.js
```

The main research checkout contains the full local test report and local screenshots. No public service URL or hosted database result is claimed by this branch until verified after deployment.