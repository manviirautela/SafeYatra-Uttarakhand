# Public OSM profile

This branch provides only an OSM-derived administrative boundary and shortest mapped-road routing profile. It excludes susceptibility, landslide, accident, hazard, exposure, and research-result layers.

The builder uses OpenStreetMap administrative relations from the Geofabrik Central Zone PBF, then extracts drivable OSM road ways and builds a directed CSR route graph. The build is deterministic with respect to its inputs and records source/output metadata and checksums. The administrative geometry is community contributed, not an official or cadastral boundary.

The web interface displays © OpenStreetMap contributors and links to the OSM copyright page. The generated asset package includes an ODbL 1.0 notice, build/source manifests, and HTTP download endpoints for boundaries, road ways and the graph/node database. Do not deploy unless these endpoints remain available to users and the source/version/checksum metadata is included. Never bulk-cache the OSM standard tile service.

The public app reports route distance only. It provides no hazard prediction, current road closure, traffic, or safe-route guarantee. New search and route requests require connectivity. Device-local saved routes remain on the user's browser.

## Local build

Install `requirements-public.txt` and this package with `pip install -e .`, then run `python scripts/build_public_osm_profile.py`. The generated data lives under `data/external/public-osm/`, ignored by Git.

## Release checks

Before enabling a hosted service, confirm ODbL notice and attribution, test all download links and checksums on the actual host, verify browser/PWA behavior, measure actual host memory and test free-plan cold-start behavior. A local successful build is not proof of production deployment or bandwidth compliance.