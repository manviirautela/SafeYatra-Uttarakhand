# SafeYatra Uttarakhand

SafeYatra is an experimental, exposure-aware navigation application for Uttarakhand’s 13 districts. It compares mapped-road distance with a candidate route that reduces mapped landslide susceptibility where a distinct route has lower exposure and comparable data coverage.

The existing OSM-only deployment is kept as the rollback target until the exposure-aware release is rebuilt and verified. The OSM-only profile is a limited preview, not project completion.

## Exposure-aware features

- Shortest-distance route and lower-exposure alternative when supported by the mapped data.
- Five-class provisional AHP susceptibility overlay and mapped road exposure visualization.
- Coverage-aware route metrics; unknown exposure stays unknown and cannot count as low exposure.
- Continuous browser GPS tracking, spoken directions, and automatic off-route recalculation.
- Route-corridor weather estimates from Open-Meteo.
- Installable PWA with limited offline interface support; route calculations, new searches and fresh weather require an internet connection.
- PostgreSQL accounts, saved places, saved routes and search history. Account credentials and database connection strings belong in the hosting environment only.

Routes are not guaranteed safe. The public AHP model is a provisional relative index; it is not a probability, a validated landslide forecast, an official warning, or a road-closure feed. GPS and weather functionality depends on device permission, connectivity, external browser APIs and third-party availability. No accident or historical inventory is included in this publication profile.

## Public model and source boundary

The publication profile rebuilds the existing three-factor terrain-only AHP from source inputs, without reading NWIC, the eight-factor research raster, GEM faults, UGLC/NASA/GSI/SeDiRe inventories, or accident records.

- **Terrain:** Copernicus DEM GLO-30 DSM. Terrain derivatives are freshly computed on a 30 m projected grid.
- **State mask:** geoBoundaries gbOpen India ADM1 Uttarakhand (2011), DataMeet India community, CC BY 2.5 India.
- **Districts:** geoBoundaries gbOpen India ADM2 (2021), Pathways Data Pvt. Ltd./LGDirectory, ODbL 1.0. The district layer is separate and is not used to clip the susceptibility raster.
- **AHP class evidence:** Chauhan, Gupta & Dixit (2025), Table 3, CC BY 4.0. Class-density ratios are adapted with attribution; their map and training inventory are not copied.
- **Roads:** OpenStreetMap contributors, ODbL 1.0. OSM road geometry is used for routing and as the sampling locations for the independent exposure property. Each routable edge receives a mapped class or explicit unknown.
- **Weather:** Open-Meteo; attribution and source limitations are included in the application.

The source licenses, checksums, boundary validation, methodology, and OSMF collective-database interpretation are documented in [PUBLICATION_COMPLIANCE.md](docs/PUBLICATION_COMPLIANCE.md). Data and model notices appear in the application and at `/data-notices`. OSM road and graph assets are offered at `/api/osm-assets`; the susceptibility raster and model inputs are linked from the map page.

### AHP interpretation

Factors are slope, elevation, and slope aspect from the same Copernicus DSM. The analyst-declared weights are 2/3, 2/9 and 1/9; they are not elicited from a local expert panel. The matrix is consistent by construction, so CR=0 is not independent validation. Five classes use Fisher–Jenks breaks from a deterministic bounded raster sample. The map describes relative model classes, not calibrated probabilities.

## Architecture

Flask serves the Leaflet interface, PWA, raster tiles, location search, route comparison, weather and authentication APIs. A compact OSM graph supports distance-optimal and exposure-weighted searches. The external susceptibility raster remains an independent scientific layer; OSM source assets remain under ODbL and are downloadable. Route exposure uses request-specific weights, explicit unknown coverage and the same metrics shown on the selected route.

SQLAlchemy models and Alembic migrations define `users`, `saved_places`, `saved_routes` and `search_history`. The statewide Supabase database is the migration source. The separate Neon Free target has the matching schema and restricted runtime role. See the [database architecture, ER diagram and cutover report](docs/NEON_MIGRATION.md). Production credentials are not stored in this repository. Render runs one Gunicorn worker with bounded threads to control memory.

## Local setup

Use Python 3.11 or newer. The public exposure builder acquires pinned public sources and creates ignored files under `data/`.

```powershell
python -m pip install -r requirements-public.txt
python -m pip install -e .
python scripts/build_public_exposure_candidate.py
$env:SAFETYATRA_PROFILE = 'public-exposure'
$env:SAFETYATRA_ASSET_ROOT = 'data/external/public-exposure-geoboundaries'
$env:SECRET_KEY = 'a-new-random-local-value'
python app.py
```

For local QA only, `python scripts/build_public_exposure_candidate.py --reuse-osm` reuses an existing OSM asset root. Generated raw inputs and GIS assets are ignored by Git. The build fails closed if the pinned geoBoundaries source checksum or license changes.

## Deployment

The release configuration targets the existing Render Free service and uses the existing source database until verified cutover to Neon. The Render service must use `release/public-exposure`, set `SAFETYATRA_PROFILE=public-exposure` and `SAFETYATRA_ASSET_ROOT=data/external/public-exposure-geoboundaries`, and keep its existing `DATABASE_URL` and `SECRET_KEY` environment values. No paid service or database is created. Do not switch the service until a clean build succeeds; if deployment checks fail, return it to `release/public-osm`.

See [Deployment](docs/DEPLOYMENT.md), [Supabase setup](docs/SUPABASE_HOSTED_SETUP.md), and [PWA/navigation details](docs/ADVANCED_NAVIGATION_WEATHER.md).

## License

Application code follows the repository license. Each source and generated data type retains the separate terms and notices listed in [PUBLICATION_COMPLIANCE.md](docs/PUBLICATION_COMPLIANCE.md) and `/data-notices`. © OpenStreetMap contributors; OSM-derived data are offered under ODbL 1.0. Copernicus attribution, modified-data notice, and no-liability statement are required. The experimental model must not be represented as a safety guarantee.
