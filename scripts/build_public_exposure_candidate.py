"""Build the geoboundary-based exposure-aware release profile from open inputs.

The default and --artifact install pinned release files without data downloads.
Explicit local modes rebuild the candidate from source inputs.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from install_exposure_snapshot import install_public_exposure

ROOT = Path(__file__).resolve().parents[1]
OSM_ROOT = ROOT / "data/external/public-osm"
PROFILE_ROOT = ROOT / "data/external/public-exposure-geoboundaries"
REQUIRED_OSM = [
    OSM_ROOT / "data/processed/uttarakhand_state.geojson",
    OSM_ROOT / "data/processed/uttarakhand_districts.geojson",
    OSM_ROOT / "data/processed/uttarakhand_osm_road_ways.geojson",
    OSM_ROOT / "data/processed/uttarakhand_osm_route_graph.npz",
    OSM_ROOT / "data/processed/uttarakhand_osm_route_nodes.npz",
]
BUILD_INTERMEDIATES = [
    PROFILE_ROOT / "data/interim/public_exposure_dem_32644_unmasked.tif",
    PROFILE_ROOT / "data/processed/uttarakhand_terrain_30m_geoboundaries.tif",
    PROFILE_ROOT / "data/processed/uttarakhand_ahp_terrain_only_score_30m.tif",
    PROFILE_ROOT / "data/processed/uttarakhand_road_exposure_terrain_only.geojson",
]
STALE_CANDIDATE_OUTPUTS = [
    PROFILE_ROOT / "data/processed/uttarakhand_ahp_terrain_only_geoboundaries_classes_30m.tif",
    PROFILE_ROOT / "data/processed/uttarakhand_ahp_terrain_only_geoboundaries_score_30m.tif",
    PROFILE_ROOT / "data_sources/terrain_only_geoboundaries_ahp_manifest.json",
    PROFILE_ROOT / "reports/terrain_only_geoboundaries_model_comparison.json",
    PROFILE_ROOT / "reports/district_geoboundaries_model_comparison.csv",
    PROFILE_ROOT / "reports/district_geoboundaries_terrain_only_classes.csv",
]
RAW_GEOB = ROOT / "data/raw/geoboundaries"
RAW_DEM = ROOT / "data/raw/copdem_glo30"


def run(script: str, env: dict[str, str]) -> None:
    subprocess.run([sys.executable, f"scripts/{script}"], cwd=ROOT, env=env, check=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reuse-osm", action="store_true", help="Local QA only: reuse an existing OSM asset root.")
    parser.add_argument("--artifact", action="store_true", help="Install the repository release snapshot (default).")
    parser.add_argument("--geofabrik", action="store_true", help="Local only: download a fresh Geofabrik extract.")
    args = parser.parse_args()
    if args.reuse_osm and (args.artifact or args.geofabrik):
        parser.error("--reuse-osm cannot be combined with --artifact or --geofabrik")
    if args.artifact and args.geofabrik:
        parser.error("--artifact cannot be combined with --geofabrik")
    if not (args.reuse_osm or args.geofabrik):
        install_public_exposure(ROOT / ".artifacts", PROFILE_ROOT)
        print("Installed verified OSM, geoBoundaries and public exposure assets from the repository.", flush=True)
        return
    if os.environ.get("RENDER") == "true":
        parser.error("Render builds must use the repository release snapshot")
    os.environ.setdefault("SAFETYATRA_ASSET_ROOT", str(PROFILE_ROOT))
    generated_profile_root = PROFILE_ROOT.resolve()
    had_boundary_inputs = {p for p in RAW_GEOB.glob("*") if p.is_file()} if RAW_GEOB.exists() else set()
    had_dem_inputs = {p for p in RAW_DEM.glob("*") if p.is_file()} if RAW_DEM.exists() else set()
    env = os.environ.copy()
    if args.geofabrik:
        if os.environ.get("ALLOW_OSM_DOWNLOAD") != "1" or os.environ.get("RENDER") == "true":
            parser.error("--geofabrik requires ALLOW_OSM_DOWNLOAD=1 and a local build")
        env["SAFETYATRA_PROFILE"] = "public-osm"
        env["SAFETYATRA_ASSET_ROOT"] = str(OSM_ROOT)
        run("build_public_osm_profile.py", env)
    missing = [str(p) for p in REQUIRED_OSM if not p.is_file()]
    if missing:
        raise FileNotFoundError("OSM build did not produce required routing inputs: " + ", ".join(missing))

    env = os.environ.copy()
    env["SAFETYATRA_PROFILE"] = "public-exposure"
    env["SAFETYATRA_ASSET_ROOT"] = str(PROFILE_ROOT)
    for script in (
        "acquire_geoboundaries_uttarakhand.py",
        "download_geoboundaries_copdem_tiles.py",
        "build_geoboundaries_terrain.py",
        "build_geoboundaries_ahp.py",
        "build_geoboundaries_exposure_road_data.py",
    ):
        run(script, env)

    # The serving app consumes these stable names. The AHP score raster and
    # full intermediate DEM are build inputs only and are removed below.
    manifest_path = PROFILE_ROOT / "data_sources/uttarakhand_road_exposure_terrain_only_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["publication_status"] = "provisional_exposure_aware_profile"
    manifest["license_gate"] = (
        "OSM road data and graph remain ODbL 1.0, with attribution and downloadable source/version/change assets. "
        "Terrain susceptibility and exposure use only independent non-OSM inputs and are consistently attached as an "
        "external property. This documented project treatment follows the OSMF Board-endorsed Collective Database "
        "Guideline and Horizontal Map Layers Guideline. It is not legal advice or a bespoke written opinion."
    )
    manifest["license_interpretation"] = (
        "OSM road graph/database remains ODbL. Exposure is an independent, non-OSM property computed from a separate "
        "terrain raster. The implementation follows the OSMF Collective Database Guideline (2016) property and "
        "external-routing examples; the raster and OSM database remain separately attributed and separately offered. "
        "The road set receives external exposure values from the raster, with explicit unknowns. This follows the published OSMF independent-property and routing examples; ODbL applies to the OSM component and its source/change assets are offered. This interpretation is not individualized legal advice."
    )
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    notice = """SafeYatra Uttarakhand exposure-aware profile: source and license notice

OpenStreetMap: routable road ways and graph are © OpenStreetMap contributors and are made available under ODbL 1.0.
Source/version manifests and road, node, graph and routing assets are downloadable from /api/osm-assets.
License: https://opendatacommons.org/licenses/odbl/1-0/ . Please attribute: © OpenStreetMap contributors.

Exposure/susceptibility: the terrain class raster is an independent scientific layer, not derived from OSM roads.
Terrain inputs use Copernicus DEM GLO-30. Source notice: © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH
2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved. Modified-data notice:
produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided
under COPERNICUS by the European Union and ESA; all rights reserved. No-liability notice: The organisations in
charge of the Copernicus programme by law or by delegation do not incur any liability for any use of the Copernicus
WorldDEM-30. Terms: https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/DEM/resources/license/License-COPDEM-30.pdf

State mask: geoBoundaries (William & Mary geoLab), gbOpen India ADM1 Uttarakhand (2011); source DataMeet India
community / Election Commission of India; CC BY 2.5 India. District layer: geoBoundaries gbOpen India ADM2 (2021),
source Pathways Data Pvt. Ltd., lgdirectory.gov.in; ODbL 1.0. The ADM2 polygons are not used to clip the raster.
See data_sources/geoboundaries_boundary_manifest.json for source hashes and measured boundary differences. Neither
source is a cadastral boundary.

Class-rating evidence: adapted from Chauhan et al. (2025), Table 3, CC BY 4.0. This is a provisional transfer of
published class-density ratios and is not the published map. See data_sources/ahp_class_rating_evidence.csv and the
model manifest for citation, weights and limitations.

OSM roads and the external exposure property are treated as independent data types under the OSMF Collective Database
Guideline. Exposure values derive only from the external class raster; all routable edges receive a sampled class or
explicit unknown. This project interpretation is not legal advice. All susceptibility/routing outputs are experimental
relative exposure, not a probability, real-time forecast, closure report, or safety guarantee.
"""
    (PROFILE_ROOT / "PUBLIC-DATA-NOTICES.txt").write_text(notice, encoding="utf-8")
    odbl_notice = """SafeYatra Uttarakhand OSM-derived road database\n\nThe routable road ways, graph, nodes, and changes derived from the regional Geofabrik Central Zone extract are © OpenStreetMap contributors and are offered under ODbL 1.0. Source/version manifests and road, graph, node, and routing assets are downloadable from /api/osm-assets. License text: https://opendatacommons.org/licenses/odbl/1-0/. The geoBoundaries state and district polygons are separate non-OSM layers with their own attribution and license notices.\n"""
    (PROFILE_ROOT / "ODBL-NOTICE.txt").write_text(odbl_notice, encoding="utf-8")
    evidence_copy = PROFILE_ROOT / "data_sources/ahp_class_rating_evidence.csv"
    evidence_copy.parent.mkdir(parents=True, exist_ok=True)
    evidence_copy.write_bytes((ROOT / "data_sources/ahp_class_rating_evidence.csv").read_bytes())

    # Do not ship a raster data lake or redundant road GeoJSON in the runtime
    # image. The serving app needs the compact five-class raster, edge classes,
    # graph and SQLite index only. Preserve anything that predates this build.
    for path in BUILD_INTERMEDIATES:
        resolved = path.resolve()
        try:
            resolved.relative_to(generated_profile_root)
        except ValueError as error:
            raise ValueError("Refusing to clean a build intermediate outside the isolated candidate profile") from error
        if resolved.is_file():
            resolved.unlink()
    for path in STALE_CANDIDATE_OUTPUTS:
        resolved = path.resolve()
        try:
            resolved.relative_to(generated_profile_root)
        except ValueError as error:
            raise ValueError("Refusing to clean an outdated asset outside the isolated candidate profile") from error
        if resolved.is_file():
            resolved.unlink()
    if not had_boundary_inputs and RAW_GEOB.exists():
        for path in RAW_GEOB.glob("*"):
            if path.is_file():
                path.unlink()
    if not had_dem_inputs:
        dem_manifest_path = PROFILE_ROOT / "data_sources/copdem_tiles_manifest.json"
        if dem_manifest_path.is_file():
            dem_manifest = json.loads(dem_manifest_path.read_text(encoding="utf-8"))
            for record in dem_manifest.get("tiles", []):
                path = (ROOT / Path(record["path"])).resolve()
                try:
                    path.relative_to(RAW_DEM.resolve())
                except ValueError as error:
                    raise ValueError("Refusing to clean a Copernicus input outside the designated raw tile directory") from error
                if path.is_file():
                    path.unlink()
    print(json.dumps({
        "profile": "public-exposure",
        "assets_root": str(PROFILE_ROOT),
        "osm_assets": len(REQUIRED_OSM),
        "class_raster": str(PROFILE_ROOT / "data/processed/uttarakhand_ahp_terrain_only_classes_30m.tif"),
        "edge_exposure": str(PROFILE_ROOT / "data/processed/uttarakhand_route_edge_terrain_only_classes.npy"),
        "road_index": str(PROFILE_ROOT / "data/processed/uttarakhand_road_exposure_terrain_only.sqlite"),
        "notice": str(PROFILE_ROOT / "PUBLIC-DATA-NOTICES.txt"),
    }, indent=2), flush=True)


if __name__ == "__main__":
    main()
