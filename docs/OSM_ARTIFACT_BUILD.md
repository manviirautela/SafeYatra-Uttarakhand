# Public OSM artifact workflow

The public Render build installs a prebuilt, verified OSM runtime artifact. It
does not download a Geofabrik extract during every deployment. This avoids
depending on outbound access from the Render build network and makes the
runtime inputs reproducible.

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
source/version manifests in the packaged asset. Upload the archive to an
authorized HTTPS object store; do not commit the archive or its credentials.

## Configure Render

Set these environment variables on `safeyatra-uttarakhand-osm` as secret or
private values:

* `OSM_ARTIFACT_URL`: HTTPS URL of the authorized archive.
* `OSM_ARTIFACT_SHA256`: the exact 64-character SHA-256 digest printed by the
  packaging command.

The `render.yaml` build command invokes
`python scripts/build_public_exposure_candidate.py --artifact`. It retries
transient downloads with bounded exponential backoff, verifies the digest and
extracts into a staging directory before replacing the runtime directory.
Missing or invalid settings fail the build with an actionable error.

For local development, an existing asset root can be reused with
`--reuse-osm`. A fresh Geofabrik download is available only when explicitly
requested with `--geofabrik`; that mode is not used by Render.

## Publication and licensing

The artifact contains OSM-derived road and routing assets only, with the
required OpenStreetMap attribution and ODbL 1.0 notice. Do not package
restricted research rasters, ML outputs or credentials. The artifact URL and
checksum must be supplied by an authorized project owner before a production
deployment can be triggered.
