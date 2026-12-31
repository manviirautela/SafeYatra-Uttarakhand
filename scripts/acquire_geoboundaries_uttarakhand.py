"""Acquire and validate pinned, openly licensed Uttarakhand boundaries.

The susceptibility raster is masked to the independent 2011 ADM1 outline
(CC BY 2.5 IN). The 13 2021 ADM2 polygons (ODbL 1.0) are a separate district
layer and are not used to define the raster mask. Neither layer is OSM or NWIC.
Raw downloads and derived boundary assets remain ignored under data/.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import requests
from shapely.geometry import shape, mapping
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data/raw/geoboundaries"
OUT = ROOT / "data/external/public-exposure-geoboundaries/data/processed"
SOURCES = ROOT / "data/external/public-exposure-geoboundaries/data_sources"
API = "https://www.geoboundaries.org/api/current/gbOpen/IND/{level}/"
PINNED_SHA256 = {
    "ADM1": "dd6318049544f0d13df2c66a53698e98be4f8b08c13916cce31933cf08dd4c40",
    "ADM2": "f7d1fdc9f969f3d46866f9f10a5ea1a0f7c4e02bdc0e8cc32e390bbb7bf5d657",
}
EXPECTED_DISTRICTS = {
    "Almora", "Bageshwar", "Chamoli", "Champawat", "Dehradun", "Garhwal",
    "Hardwar", "Nainital", "Pithoragarh", "Rudraprayag", "Tehri Garhwal",
    "Udham Singh Nagar", "Uttarkashi",
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def fetch(level: str) -> tuple[dict, Path]:
    RAW.mkdir(parents=True, exist_ok=True)
    response = requests.get(API.format(level=level), timeout=60)
    response.raise_for_status()
    meta = response.json()
    if isinstance(meta, list):
        if len(meta) != 1:
            raise ValueError(f"Expected one India {level} metadata record")
        meta = meta[0]
    path = RAW / f"geoBoundaries-IND-{level}.geojson"
    if not path.exists():
        data = requests.get(meta["gjDownloadURL"], timeout=180)
        data.raise_for_status()
        path.write_bytes(data.content)
    if sha256(path) != PINNED_SHA256[level]:
        raise ValueError(f"geoBoundaries {level} checksum changed; stop and review source/license metadata.")
    return meta, path


def main() -> None:
    adm1_meta, adm1_path = fetch("ADM1")
    adm2_meta, adm2_path = fetch("ADM2")
    if adm1_meta.get("boundaryLicense") != "Creative Commons Attribution 2.5 India (CC BY 2.5 IN)":
        raise ValueError("Pinned state layer license changed; stop and review terms.")
    if adm2_meta.get("boundaryLicense") != "Open Data Commons Open Database License 1.0":
        raise ValueError("Pinned district layer license changed; stop and review terms.")
    adm1 = json.loads(adm1_path.read_text(encoding="utf-8"))
    adm2 = json.loads(adm2_path.read_text(encoding="utf-8"))
    state_features = [f for f in adm1["features"] if f["properties"].get("shapeName") == "Uttarakhand"]
    if len(state_features) != 1:
        raise ValueError("geoBoundaries ADM1 must contain exactly one Uttarakhand outline")
    state = shape(state_features[0]["geometry"])
    candidates = []
    for feature in adm2["features"]:
        geom = shape(feature["geometry"])
        name = str(feature["properties"].get("shapeName", "")).strip()
        if name in EXPECTED_DISTRICTS:
            candidates.append((name, feature, geom))
    names = {name for name, _, _ in candidates}
    if len(candidates) != 13 or names != EXPECTED_DISTRICTS:
        raise ValueError(f"Expected 13 known Uttarakhand districts, found {sorted(names)}")
    if any(not geom.is_valid for _, _, geom in candidates):
        raise ValueError("An ADM2 district geometry is invalid")
    union = unary_union([geom for _, _, geom in candidates])
    if not union.is_valid or union.is_empty:
        raise ValueError("District union is invalid")
    # Explicitly assess, rather than conceal, the source boundary difference.
    union_coverage = union.intersection(state).area / state.area * 100
    state_coverage = union.intersection(state).area / union.area * 100
    OUT.mkdir(parents=True, exist_ok=True)
    district_fc = {"type": "FeatureCollection", "features": []}
    for name, feature, geom in sorted(candidates):
        district_label = {"Garhwal": "Pauri Garhwal", "Hardwar": "Haridwar"}.get(name, name)
        district_fc["features"].append({
            "type": "Feature", "geometry": mapping(geom),
            "properties": {"district_name": district_label, "source_name": name,
                            "source_id": feature["properties"].get("shapeID")},
        })
    state_fc = {"type": "FeatureCollection", "features": [{
        "type": "Feature", "geometry": mapping(state),
        "properties": {"name": "Uttarakhand", "source_name": "Uttarakhand", "source_id": state_features[0]["properties"].get("shapeID")},
    }]}
    district_path = OUT / "uttarakhand_districts_geoboundaries_odbl.geojson"
    state_path = OUT / "uttarakhand_state_geoboundaries_odbl.geojson"
    district_path.write_text(json.dumps(district_fc, separators=(",", ":")), encoding="utf-8")
    state_path.write_text(json.dumps(state_fc, separators=(",", ":")), encoding="utf-8")
    manifest = {
        "status": "validated independent non-OSM boundary sources; use each layer with its own attribution and license",
        "provider": "geoBoundaries gbOpen India ADM1 and ADM2",
        "state_adm1": {"year": "2011", "source": "DataMeet India community", "license": "CC BY 2.5 India", "url": "https://creativecommons.org/licenses/by/2.5/in/", "sha256": PINNED_SHA256["ADM1"], "use": "state mask for susceptibility raster and app boundary validation"},
        "district_adm2": {"year": "2021", "source": "Pathways Data Pvt. Ltd., lgdirectory.gov.in", "license": "ODbL 1.0", "url": "https://geonode.pathwaysdata.com/layers/geonode:IND_ADM2/metadata_detail", "sha256": PINNED_SHA256["ADM2"], "use": "separate district boundaries and descriptive district class summaries"},
        "mask_source": "India ADM1 Uttarakhand 2011, CC BY 2.5 IN; ADM2 ODbL district union is not used to clip the susceptibility raster.",
        "source_sha256": {"adm1_state_mask": sha256(adm1_path), "adm2_districts": sha256(adm2_path)},
        "district_count": len(candidates), "district_names": sorted(names),
        "geometry_valid": True, "state_union_valid": bool(union.is_valid),
        "district_union_coverage_of_adm1_pct": union_coverage,
        "adm1_coverage_of_district_union_pct": state_coverage,
        "difference_note": "The state ADM1 outline and 2021 district ADM2 layer are separate source layers and differ slightly: district union covers 99.2426% of the ADM1 polygon, and ADM1 overlaps 99.5907% of the district union. Neither source is an official cadastral boundary. The state outline alone masks the susceptibility raster.",
        "outputs": {"state": str(state_path.relative_to(ROOT)), "districts": str(district_path.relative_to(ROOT))},
    }
    SOURCES.mkdir(parents=True, exist_ok=True)
    (SOURCES / "geoboundaries_boundary_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
