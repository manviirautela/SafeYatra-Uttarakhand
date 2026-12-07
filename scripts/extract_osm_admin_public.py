"""Extract OSM-only Uttarakhand and district relations for public route profile.

No NWIC geometry is read or used by this script. Outputs are OpenStreetMap
derived database contents subject to ODbL attribution and share-alike duties.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import osmium
from shapely.geometry import shape, mapping
from shapely.validation import make_valid

ROOT = Path(__file__).resolve().parents[1]
ASSET_ROOT = Path(os.environ.get("SAFETYATRA_ASSET_ROOT", ROOT)).resolve()
PBF = ROOT / "data/raw/osm/central-zone-latest.osm.pbf"
DISTRICTS = {
    "Almora", "Bageshwar", "Chamoli", "Champawat", "Dehradun", "Haridwar",
    "Nainital", "Pauri Garhwal", "Pithoragarh", "Rudraprayag", "Tehri Garhwal",
    "Udham Singh Nagar", "Uttarkashi",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    if not PBF.is_file():
        raise FileNotFoundError(f"Geofabrik Central Zone PBF is unavailable: {PBF}")
    target = ASSET_ROOT / "data/processed"
    manifest_dir = ASSET_ROOT / "data_sources"
    target.mkdir(parents=True, exist_ok=True)
    manifest_dir.mkdir(parents=True, exist_ok=True)
    wanted = {"Uttarakhand": 4, **{name: 5 for name in DISTRICTS}}
    found: dict[str, dict] = {}
    factory = osmium.geom.GeoJSONFactory()

    class Handler(osmium.SimpleHandler):
        def area(self, area) -> None:
            tags = {tag.k: tag.v for tag in area.tags}
            if tags.get("boundary") != "administrative":
                return
            level = tags.get("admin_level")
            if level not in {"4", "5"}:
                return
            raw = tags.get("name:en") or tags.get("name") or ""
            name = re.sub(r"\s+district$", "", raw.strip(), flags=re.I)
            name = " ".join(name.split())
            if wanted.get(name) != int(level):
                return
            geometry = shape(json.loads(factory.create_multipolygon(area)))
            if not geometry.is_valid:
                geometry = make_valid(geometry)
            if geometry.is_empty or geometry.geom_type not in {"Polygon", "MultiPolygon"}:
                raise ValueError(f"Invalid OSM boundary for {name}: {geometry.geom_type}")
            if name in found:
                raise ValueError(f"Duplicate OSM boundary relation for {name}")
            found[name] = {
                "type": "Feature",
                "properties": {"name": name, "district_name": name if level == "5" else None,
                               "admin_level": int(level), "osm_relation_id": int(area.orig_id())},
                "geometry": mapping(geometry),
            }

    Handler().apply_file(str(PBF), locations=True, idx="flex_mem")
    missing = sorted(set(wanted) - set(found))
    if missing:
        raise ValueError(f"Missing OSM administrative relations: {missing}")
    state = {"type": "FeatureCollection", "features": [found["Uttarakhand"]]}
    districts = {"type": "FeatureCollection", "features": [found[name] for name in sorted(DISTRICTS)]}
    state_path = target / "uttarakhand_state.geojson"
    districts_path = target / "uttarakhand_districts.geojson"
    state_path.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")
    districts_path.write_text(json.dumps(districts, separators=(",", ":")), encoding="utf-8")
    state_geom = shape(state["features"][0]["geometry"])
    union = shape(districts["features"][0]["geometry"])
    for feature in districts["features"][1:]:
        union = union.union(shape(feature["geometry"]))
    coverage = union.intersection(state_geom).area / state_geom.area
    if coverage < 0.999:
        raise ValueError(f"OSM district union covers only {coverage:.4%} of OSM state geometry")
    manifest = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "source": "OpenStreetMap contributors via Geofabrik Central Zone regional PBF",
        "source_url": "https://download.geofabrik.de/asia/india/central-zone/central-zone-latest.osm.pbf",
        "license": "Open Database License 1.0 (ODbL); attribution and derived-database share-alike apply",
        "attribution": "© OpenStreetMap contributors",
        "coordinate_reference_system": "EPSG:4326; GeoJSON longitude/latitude",
        "pbf_sha256": sha256(PBF), "pbf_bytes": PBF.stat().st_size,
        "state_relation_id": found["Uttarakhand"]["properties"]["osm_relation_id"],
        "district_count": len(districts["features"]),
        "district_relation_ids": {name: found[name]["properties"]["osm_relation_id"] for name in sorted(DISTRICTS)},
        "district_union_coverage_of_osm_state": coverage,
        "state_sha256": sha256(state_path), "districts_sha256": sha256(districts_path),
        "limitation": "Community-contributed OSM administrative relations; not an official cadastral boundary or surveyed district register.",
        "derivation_note": "Built from OSM relations only. No NWIC boundary was read or used in this public-profile asset build.",
    }
    (manifest_dir / "osm_public_boundaries_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: manifest[key] for key in ("pbf_sha256", "district_count", "district_union_coverage_of_osm_state", "state_sha256", "districts_sha256")}, indent=2))


if __name__ == "__main__":
    main()
