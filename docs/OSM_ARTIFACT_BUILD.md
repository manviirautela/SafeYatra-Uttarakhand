# Public OSM artifact workflow

The Render build reads five normal Git files under `.artifacts/`, in lexical
order from `uttarakhand-public-osm.tar.gz.part-aa` to `.part-ae`. It joins
them in a temporary directory, verifies the pinned SHA-256, stages extraction,
and removes the temporary archive. The original archive and other generated
files remain ignored.

## Create an artifact locally

After acquiring the permitted regional OSM extract and running the local OSM
profile build, package only the generated runtime assets:

```powershell
python scripts/package_public_osm_artifact.py `
  --asset-root data/external/public-osm `
  --output .artifacts/uttarakhand-public-osm.tar.gz `
  --source-url https://download.geofabrik.de/asia/india/central-zone/central-zone-latest.osm.pbf
```

The command emits a SHA-256 digest and writes a sidecar manifest containing the
source URL, acquisition time, file list and sizes. Keep the ODbL notice and
source/version manifests in the packaged asset. When replacing the pinned
snapshot, split the archive into the five named parts, update the pinned
digest, and verify that joining the parts reproduces the original archive.

## Configure Render

The `render.yaml` build command invokes
`python scripts/build_public_exposure_candidate.py --artifact`. The OSM
inputs come from the checkout. The existing geoBoundaries and Copernicus
acquisition stages still run separately.

For local development, an existing asset root can be reused with
`--reuse-osm`. A fresh Geofabrik download is available only when explicitly
requested with `--geofabrik` and `ALLOW_OSM_DOWNLOAD=1`.

## Publication and licensing

The artifact contains OSM-derived road and routing assets only, with the
required OpenStreetMap attribution and ODbL 1.0 notice. Do not package
restricted research rasters, ML outputs or credentials.
