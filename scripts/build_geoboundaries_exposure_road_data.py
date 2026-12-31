"""Build the release road exposure property from the external class raster.

OSM roads and the scientific raster retain their separate licenses and source
notices. Publication treatment is documented against OSMF community guidance;
that interpretation is not legal advice.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OSM_ROOT = ROOT / "data/external/public-osm"
PROFILE_ROOT = ROOT / "data/external/public-exposure-geoboundaries"
SOURCE_DIR = OSM_ROOT / "data/processed"
TARGET_DIR = PROFILE_ROOT / "data/processed"
MANIFEST_DIR = PROFILE_ROOT / "data_sources"


def main() -> None:
    terrain_manifest = json.loads((PROFILE_ROOT / "data_sources/terrain_geoboundaries_manifest.json").read_text(encoding="utf-8"))
    for name in ("uttarakhand_state.geojson", "uttarakhand_districts.geojson"):
        source = PROFILE_ROOT / "data/processed" / ("uttarakhand_state_geoboundaries_odbl.geojson" if name == "uttarakhand_state.geojson" else "uttarakhand_districts_geoboundaries_odbl.geojson")
        target = TARGET_DIR / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_file():
            shutil.copy2(source, target)
    for name in (
        "uttarakhand_osm_road_ways.geojson", "uttarakhand_osm_route_graph.npz", "uttarakhand_osm_route_nodes.npz",
    ):
        source = SOURCE_DIR / name
        if not source.is_file():
            raise FileNotFoundError(f"Missing OSM-only profile asset: {source}")
        target = TARGET_DIR / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    for name in ("osm_roads_manifest.json", "uttarakhand_routing_graph_manifest.json"):
        source = OSM_ROOT / "data_sources" / name
        if source.is_file():
            shutil.copy2(source, MANIFEST_DIR / name)
    boundary_manifest = PROFILE_ROOT / "data_sources/geoboundaries_boundary_manifest.json"
    if not boundary_manifest.is_file():
        raise FileNotFoundError("The validated geoBoundaries boundary manifest is missing.")
    notice = OSM_ROOT / "ODBL-NOTICE.txt"
    if notice.exists():
        shutil.copy2(notice, PROFILE_ROOT / "ODBL-NOTICE.txt")

    # Import the mature bounded road sampler, then point its outputs at the
    # isolated candidate. The generated SQLite/GeoJSON are intentionally local.
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_road_exposure as road

    road.WAYS = TARGET_DIR / "uttarakhand_osm_road_ways.geojson"
    road.CLASSES = PROFILE_ROOT / "data/processed/uttarakhand_ahp_terrain_only_classes_30m.tif"
    road.INDEX = PROFILE_ROOT / "data/processed/uttarakhand_ahp_terrain_only_score_30m.tif"
    road.GRAPH = TARGET_DIR / "uttarakhand_osm_route_graph.npz"
    road.NODES = TARGET_DIR / "uttarakhand_osm_route_nodes.npz"
    road.DISTRICTS = TARGET_DIR / "uttarakhand_districts.geojson"
    road.OUT = TARGET_DIR / "uttarakhand_road_exposure_terrain_only.geojson"
    road.DB = TARGET_DIR / "uttarakhand_road_exposure_terrain_only.sqlite"
    road.EDGE_CLASSES = TARGET_DIR / "uttarakhand_route_edge_terrain_only_classes.npy"
    road.MANIFEST = MANIFEST_DIR / "uttarakhand_road_exposure_terrain_only_manifest.json"

    ways, known = road.build_road_features()
    edges, known_edges = road.build_route_edge_classes()
    manifest = {
        "status": "exposure-aware public profile candidate; source license terms and OSMF property guidance recorded",
        "source_model": "3-factor terrain-only provisional AHP, masked to geoBoundaries India ADM1 (CC BY 2.5 India); no NWIC/OSM mask",
        "osm_database": "OpenStreetMap ways and routable graph; ODbL 1.0",
        "sampling": f"length-weighted road midpoints <= {road.SPACING_M:g} m; graph edge midpoint for request routing classes",
        "copernicus_license": terrain_manifest.get("copernicus_license"),
        "copernicus_license_url": terrain_manifest.get("copernicus_license_url"),
        "copernicus_source_notice": terrain_manifest.get("copernicus_source_notice"),
        "copernicus_modified_data_notice": terrain_manifest.get("copernicus_modified_data_notice"),
        "copernicus_liability_notice": terrain_manifest.get("copernicus_liability_notice"),
        "road_ways": ways, "ways_with_any_mapped_exposure": known,
        "directed_graph_edges": edges, "edges_with_mapped_class": known_edges,
        "road_geojson": str(road.OUT.relative_to(ROOT)), "road_sqlite": str(road.DB.relative_to(ROOT)),
        "route_class_array": str(road.EDGE_CLASSES.relative_to(ROOT)),
        "license_interpretation": "The exposure property is computed from the separate susceptibility raster, not from OSM tags or model-derived OSM attributes. It is consistently assigned to the routable road feature set as a mapped class or explicit unknown, with no OSM properties mixed into the exposure value. The OSM road/graph component remains ODbL and the app offers source/version/change assets. This follows the OSMF Board-endorsed Collective Database Guideline's independent-property criterion and external routing/traffic classification example; OSMF guidance is not legal advice or an individualized opinion.",
        "boundary_attribution": "geoBoundaries (William & Mary geoLab), India ADM1 2011, DataMeet India community, CC BY 2.5 India (state raster mask); separate ADM2 2021 districts, Pathways Data Pvt. Ltd./lgdirectory.gov.in, ODbL 1.0",
        "osm_attribution": "© OpenStreetMap contributors; road graph/derived database licensed ODbL 1.0; source and change offer documented in ODBL-NOTICE.txt",
        "property_license": "Independent experimental terrain exposure property, not computed from OSM data; includes transferred CC BY 4.0 class-density evidence and Copernicus DSM-derived inputs; see source manifest for attribution.",
        "limitations": ["Unknown cells are not low exposure.", "Exposure is an experimental model overlap, not accident likelihood, event probability, closure, or road failure forecast.", "Model class differences from the academic eight-factor research version are expected.", "Road exposure uses length-weighted midpoint samples at 90 m and a single midpoint class for each directed routing edge.", "OSM road mapping and access tags may be incomplete or outdated."],
    }
    MANIFEST_DIR.mkdir(parents=True, exist_ok=True)
    road.MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2), flush=True)


if __name__ == "__main__":
    main()
