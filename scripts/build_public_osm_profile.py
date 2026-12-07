"""Build an isolated OSM-only asset root; no research inventory/risk inputs used."""
from __future__ import annotations

import os
import json
import subprocess
import sys
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSET_ROOT = Path(os.environ.get("SAFETYATRA_ASSET_ROOT", ROOT / "data/external/public-osm")).resolve()


def cleanup_created_path(path: Path, existed_before_build: bool) -> None:
    """Remove this build's temporary file or directory, preserving pre-existing inputs."""
    if existed_before_build:
        return
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def main() -> None:
    ASSET_ROOT.mkdir(parents=True, exist_ok=True)
    # On a clean deployment build the large regional PBF and sparse node index
    # are temporary inputs. Record pre-existing local assets and remove only
    # files/directories this build created; never delete a developer's inputs.
    pbf = ROOT / "data/raw/osm/central-zone-latest.osm.pbf"
    region = ROOT / "data/raw/osm/central-zone.geojson"
    node_index = ROOT / "data/interim/osm-central-node-location-cache"
    download_parts = ROOT / "data/interim/osm-central-download-parts"
    had_inputs = {path: path.exists() for path in (pbf, region, node_index, download_parts)}
    env = os.environ.copy()
    env["SAFETYATRA_ASSET_ROOT"] = str(ASSET_ROOT)
    env["SAFETYATRA_PROFILE"] = "public-osm"
    steps = build_commands()
    for command in steps:
        subprocess.run(command, cwd=ROOT, env=env, check=True)
    # Waterways are not used by this route-only service; omit them from its package.
    (ASSET_ROOT / "data/processed/uttarakhand_osm_waterways.geojson").unlink(missing_ok=True)
    roads_manifest = ASSET_ROOT / "data_sources/osm_roads_manifest.json"
    roads = json.loads(roads_manifest.read_text(encoding="utf-8"))
    roads["public_profile_waterways_included"] = False
    roads["public_profile_note"] = "Waterways are omitted; the public profile retains OSM road ways, route graph, and a named-place index for local search."
    roads_manifest.write_text(json.dumps(roads, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for path in (pbf, region):
        if not had_inputs[path]:
            path.unlink(missing_ok=True)
    for path in (node_index, download_parts):
        cleanup_created_path(path, had_inputs[path])
    notice = """SafeYatra Uttarakhand public OSM route profile\n\nThis asset database contains OpenStreetMap administrative boundaries, road ways, a named-place search index, and a routable graph derived from the Geofabrik Central Zone extract. © OpenStreetMap contributors. The OSM-derived database is made available under the Open Database License 1.0 (ODbL); see https://opendatacommons.org/licenses/odbl/1-0/.\n\nThe build manifests in data_sources record source extract version/checksum and output checksums. The administrative relations are community contributed and are not official cadastral boundaries. Road coverage, access tags, place names and geometry may be incomplete or outdated.\n\nSafeYatra application code and non-OSM assets are separate works; no landslide inventory, AHP raster, accident statistics, or non-OSM risk score is included in this asset root.\n"""
    (ASSET_ROOT / "ODBL-NOTICE.txt").write_text(notice, encoding="utf-8")
    print(f"Public OSM-only asset profile built at {ASSET_ROOT}")


def build_commands() -> list[list[str]]:
    """Download the regional PBF before either public extractor needs it."""
    return [
        [sys.executable, "scripts/extract_osm_roads.py", "--download-only"],
        [sys.executable, "scripts/extract_osm_admin_public.py"],
        [sys.executable, "scripts/extract_osm_roads.py"],
        [sys.executable, "scripts/build_uttarakhand_routing_graph.py"],
    ]


if __name__ == "__main__":
    main()
