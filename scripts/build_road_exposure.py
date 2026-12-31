"""Build AHP-derived road exposure summaries and aligned CSR edge classes.

All output is local/ignored: OSM-derived data carry ODbL obligations and the
current AHP layer is provisional. Exposure is descriptive, never probability.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import ijson
import numpy as np
import rasterio
from pyproj import Transformer
from scipy.sparse import load_npz
from shapely.geometry import LineString, shape
from shapely.prepared import prep

ROOT = Path(__file__).resolve().parents[1]
WAYS = ROOT / "data/processed/uttarakhand_osm_road_ways.geojson"
CLASSES = ROOT / "data/processed/uttarakhand_ahp_provisional_classes_30m.tif"
INDEX = ROOT / "data/processed/uttarakhand_ahp_provisional_index_30m.tif"
GRAPH = ROOT / "data/processed/uttarakhand_osm_route_graph.npz"
NODES = ROOT / "data/processed/uttarakhand_osm_route_nodes.npz"
DISTRICTS = ROOT / "data/processed/uttarakhand_districts.geojson"
OUT = ROOT / "data/processed/uttarakhand_road_exposure.geojson"
DB = ROOT / "data/processed/uttarakhand_road_exposure.sqlite"
EDGE_CLASSES = ROOT / "data/processed/uttarakhand_route_edge_ahp_classes.npy"
MANIFEST = ROOT / "data_sources/uttarakhand_road_exposure_manifest.json"
SPACING_M = 90.0
DRIVABLE = {
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
    "secondary", "secondary_link", "tertiary", "tertiary_link", "unclassified",
    "residential", "living_street", "service", "road", "track",
}
TO_METRIC = Transformer.from_crs(4326, 32644, always_xy=True)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _road_samples(geometry: dict, spacing: float = SPACING_M) -> tuple[np.ndarray, np.ndarray, float]:
    """Return projected midpoint samples, segment-length weights and length."""
    kind = geometry.get("type")
    lines = geometry.get("coordinates") or []
    if kind == "LineString":
        lines = [lines]
    elif kind != "MultiLineString":
        return np.empty((0, 2)), np.empty(0), 0.0
    point_parts: list[np.ndarray] = []
    weight_parts: list[np.ndarray] = []
    total_length = 0.0
    for line in lines:
        if len(line) < 2:
            continue
        lon = np.asarray([xy[0] for xy in line], dtype=np.float64)
        lat = np.asarray([xy[1] for xy in line], dtype=np.float64)
        x, y = TO_METRIC.transform(lon, lat)
        coords = np.column_stack((x, y))
        delta = np.diff(coords, axis=0)
        lengths = np.hypot(delta[:, 0], delta[:, 1])
        valid = lengths > 0
        segment_lengths = lengths[valid]
        if not len(segment_lengths):
            continue
        pieces = np.maximum(1, np.ceil(segment_lengths / spacing).astype(np.int32))
        segment_ids = np.repeat(np.arange(len(pieces), dtype=np.int32), pieces)
        segment_starts = np.repeat(np.cumsum(pieces, dtype=np.int64) - pieces, pieces)
        fractions = (np.arange(len(segment_ids), dtype=np.float64) - segment_starts + 0.5) / pieces[segment_ids]
        starts = coords[:-1][valid][segment_ids]
        vectors = delta[valid][segment_ids]
        point_parts.append(starts + vectors * fractions[:, None])
        weight_parts.append(segment_lengths[segment_ids] / pieces[segment_ids])
        total_length += float(segment_lengths.sum())
    if not point_parts:
        return np.empty((0, 2)), np.empty(0), 0.0
    return np.concatenate(point_parts), np.concatenate(weight_parts), total_length


def _pixel_values(ds, xy: np.ndarray) -> np.ndarray:
    if len(xy) == 0:
        return np.empty(0, dtype=ds.dtypes[0])
    vals = np.fromiter((v[0] for v in ds.sample(xy, indexes=1, masked=False)), dtype=ds.dtypes[0], count=len(xy))
    return vals


def _district_matchers():
    data = json.loads(DISTRICTS.read_text(encoding="utf-8"))
    return [(str(f.get("properties", {}).get("district_name") or f.get("properties", {}).get("district") or f.get("properties", {}).get("name") or ""), prep(shape(f["geometry"]))) for f in data["features"]]


def _district_name(geometry: dict, matchers) -> str | None:
    try:
        centroid = shape(geometry).centroid
    except (TypeError, ValueError):
        return None
    for name, boundary in matchers:
        if boundary.covers(centroid):
            return name
    return None


def _flush_road_batch(batch, classes, index, con, out, first: bool, matchers):
    if not batch:
        return first, 0, 0
    offsets = np.cumsum([0] + [len(item["weights"]) for item in batch], dtype=np.int64)
    xy = np.concatenate([item["points"] for item in batch], axis=0) if offsets[-1] else np.empty((0, 2))
    weights = np.concatenate([item["weights"] for item in batch]) if offsets[-1] else np.empty(0)
    cls = _pixel_values(classes, xy).astype(np.uint8, copy=False)
    idx = _pixel_values(index, xy).astype(np.float32, copy=False)
    written = known = 0
    for position, item in enumerate(batch):
        lo, hi = int(offsets[position]), int(offsets[position + 1])
        local_cls, local_idx, local_weights = cls[lo:hi], idx[lo:hi], weights[lo:hi]
        valid = (local_cls >= 1) & (local_cls <= 5) & np.isfinite(local_idx) & (local_idx != index.nodata)
        length_m = item["length"]
        known_length = float(local_weights[valid].sum())
        known += int(known_length > 0)
        weighted_mean = float(np.average(local_idx[valid], weights=local_weights[valid])) if known_length else None
        distribution = {}
        for class_id in range(1, 6):
            class_length = float(local_weights[local_cls == class_id].sum())
            distribution[str(class_id)] = round(class_length / length_m * 100, 3)
        geometry = item["geometry"]
        coords = geometry.get("coordinates")
        flat = [p for line in coords for p in line] if geometry.get("type") == "MultiLineString" else (coords or [])
        if not flat:
            continue
        lons = [float(p[0]) for p in flat]
        lats = [float(p[1]) for p in flat]
        props = item["properties"]
        feature_id = int(props.get("osm_way_id") or item["fallback_id"])
        exposure = {
            "osm_way_id": feature_id,
            "highway": str(props.get("highway", "unknown")),
            "ref": str(props["ref"]) if props.get("ref") is not None else None,
            "name": str(props["name"]) if props.get("name") is not None else None,
            "district_centroid": _district_name(geometry, matchers),
            "length_m": round(length_m, 2),
            "mean_ahp_index": round(weighted_mean, 7) if weighted_mean is not None else None,
            "known_coverage_pct": round(known_length / length_m * 100, 3),
            "unknown_coverage_pct": round(max(0.0, length_m - known_length) / length_m * 100, 3),
            "high_or_very_high_coverage_pct": round(distribution["4"] + distribution["5"], 3),
            "very_high_coverage_pct": distribution["5"],
            "class_length_pct": distribution,
            "relative_summary": "provisional AHP class overlay" if known_length else "unknown_no_valid_ahp_coverage",
        }
        feature = {"type": "Feature", "id": feature_id, "geometry": geometry, "properties": exposure}
        serialized = json.dumps(feature, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        con.execute("INSERT INTO features(id,json) VALUES (?,?)", (feature_id, serialized))
        con.execute("INSERT INTO feature_bounds VALUES (?,?,?,?,?)", (feature_id, min(lons), max(lons), min(lats), max(lats)))
        if not first:
            out.write(",\n")
        out.write(serialized)
        first = False
        written += 1
    con.commit()
    return first, written, known


def build_road_features() -> tuple[int, int]:
    if not all(path.is_file() for path in [WAYS, CLASSES, INDEX, DISTRICTS]):
        raise FileNotFoundError("Build OSM roads, district boundaries, and provisional AHP rasters first.")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT_TMP, DB_TMP = OUT.with_suffix(".geojson.tmp"), DB.with_suffix(".sqlite.tmp")
    if OUT_TMP.exists() and DB_TMP.exists() and OUT_TMP.stat().st_size > 1000:
        # Recover a completed feature build if finalization was interrupted.
        with OUT_TMP.open("rb") as stream:
            stream.seek(max(0, OUT_TMP.stat().st_size - 8))
            complete_json = stream.read().strip().endswith(b"]}")
        if complete_json:
            con = sqlite3.connect(DB_TMP)
            try:
                count = int(con.execute("SELECT count(*) FROM features").fetchone()[0])
                known = int(con.execute("SELECT count(*) FROM features WHERE json_extract(json,'$.properties.known_coverage_pct') > 0").fetchone()[0])
                check = con.execute("PRAGMA quick_check").fetchone()[0]
            finally:
                con.close()
            if count and check == "ok":
                OUT_TMP.replace(OUT)
                DB_TMP.replace(DB)
                return count, known
    OUT_TMP.unlink(missing_ok=True)
    DB_TMP.unlink(missing_ok=True)
    con = sqlite3.connect(DB_TMP)
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.execute("PRAGMA temp_store=FILE")
    con.execute("CREATE TABLE features (id INTEGER PRIMARY KEY, json TEXT NOT NULL)")
    con.execute("CREATE VIRTUAL TABLE feature_bounds USING rtree(id,min_lon,max_lon,min_lat,max_lat)")
    matchers = _district_matchers()
    count = known = 0
    with rasterio.open(CLASSES) as classes, rasterio.open(INDEX) as index, WAYS.open("rb") as ways, OUT_TMP.open("w", encoding="utf-8", newline="") as out:
        out.write('{"type":"FeatureCollection","name":"Uttarakhand provisional AHP road exposure","features":[\n')
        first = True
        batch = []
        point_count = 0
        for source in ijson.items(ways, "features.item", use_float=True):
            props = source.get("properties") or {}
            if props.get("highway") not in DRIVABLE:
                continue
            if any(props.get(k) in {"no", "private"} for k in ("access", "motor_vehicle", "motorcar")):
                continue
            geometry = source.get("geometry")
            points, length_weights, length_m = _road_samples(geometry or {})
            if length_m <= 0:
                continue
            batch.append({"geometry": geometry, "properties": props, "points": points, "weights": length_weights, "length": length_m, "fallback_id": count + 1})
            point_count += len(points)
            if len(batch) >= 250 or point_count >= 100_000:
                first, added, known_added = _flush_road_batch(batch, classes, index, con, out, first, matchers)
                count += added
                known += known_added
                batch, point_count = [], 0
                if count % 2000 < 250:
                    print(f"road ways processed={count:,}", flush=True)
        first, added, known_added = _flush_road_batch(batch, classes, index, con, out, first, matchers)
        count += added
        known += known_added
        out.write("\n]}\n")
    con.commit()
    con.commit()
    con.close()
    OUT_TMP.replace(OUT)
    DB_TMP.replace(DB)
    return count, known


def build_route_edge_classes() -> tuple[int, int]:
    if not GRAPH.is_file() or not NODES.is_file() or not CLASSES.is_file():
        raise FileNotFoundError("Build the OSM CSR graph and AHP classes first.")
    graph = load_npz(GRAPH).tocsr()
    nodes = np.load(NODES, allow_pickle=False)
    lonlat = nodes["lonlat"].astype(np.float64, copy=False)
    x, y = TO_METRIC.transform(lonlat[:, 0], lonlat[:, 1])
    node_xy = np.column_stack((x, y))
    rows = np.repeat(np.arange(graph.shape[0], dtype=np.int32), np.diff(graph.indptr))
    cols = graph.indices
    edge_count = len(cols)
    classes_out = np.zeros(edge_count, dtype=np.uint8)
    with rasterio.open(CLASSES) as src:
        # The compact class raster is 113 MB when expanded. This offline build
        # uses it once, then samples edge chunks without keeping other rasters.
        grid = src.read(1)
        inv = ~src.transform
        for start in range(0, edge_count, 250_000):
            end = min(edge_count, start + 250_000)
            source = rows[start:end]
            target = cols[start:end]
            mx = (node_xy[source, 0] + node_xy[target, 0]) * 0.5
            my = (node_xy[source, 1] + node_xy[target, 1]) * 0.5
            col = np.floor(inv.a * mx + inv.b * my + inv.c).astype(np.int32)
            row = np.floor(inv.d * mx + inv.e * my + inv.f).astype(np.int32)
            inside = (row >= 0) & (row < src.height) & (col >= 0) & (col < src.width)
            chunk = np.zeros(end - start, dtype=np.uint8)
            chunk[inside] = grid[row[inside], col[inside]]
            valid = (chunk >= 1) & (chunk <= 5)
            chunk[~valid] = 0
            classes_out[start:end] = chunk
            if end % 1_000_000 < 250_000 or end == edge_count:
                print(f"route graph edges sampled={end:,}/{edge_count:,}", flush=True)
    np.save(EDGE_CLASSES, classes_out, allow_pickle=False)
    return edge_count, int(np.count_nonzero(classes_out))


def main() -> None:
    road_count, known_count = build_road_features()
    edge_count = known_edges = 0
    if GRAPH.is_file() and NODES.is_file():
        edge_count, known_edges = build_route_edge_classes()
    manifest = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "status": "experimental provisional AHP road exposure; not calibrated risk or probability",
        "source_roads": "OpenStreetMap derived road ways; ODbL 1.0 obligations apply",
        "source_susceptibility": "locally generated AHP class and continuous index; model/profile specific, provisional, literature transferred, and unvalidated",
        "sampling_method": f"length-weighted midpoint samples at <= {SPACING_M:g} m intervals in EPSG:32644",
        "valid_cell_rule": "class in 1..5 and continuous index not NoData; unsampled length is unknown, never low",
        "district_method": "road-way centroid point-in-polygon; ways crossing district borders are assigned to centroid district for summary only",
        "roads": {"eligible_drivable_way_count": road_count, "ways_with_any_valid_ahp_sample": known_count, "feature_collection": str(OUT.relative_to(ROOT)), "bytes": OUT.stat().st_size, "sha256": sha256(OUT), "bbox_index": str(DB.relative_to(ROOT)), "bbox_index_bytes": DB.stat().st_size},
        "routing_edges": {"directed_edge_count": edge_count, "edges_with_valid_class": known_edges, "class_array": str(EDGE_CLASSES.relative_to(ROOT)) if edge_count else None, "bytes": EDGE_CLASSES.stat().st_size if edge_count else 0, "sha256": sha256(EDGE_CLASSES) if edge_count else None, "alignment": "array positions match CSR graph data order; edge samples use projected edge midpoints; unknown class=0"},
        "relative_class_ids": {"1": "very_low", "2": "low", "3": "moderate", "4": "high", "5": "very_high", "0": "unknown"},
        "limitations": ["Index is a literature-transferred provisional relative index, not calibrated hazard probability.", "Road exposure is descriptive spatial overlap and is not a road failure or closure forecast.", "Single edge-midpoint class may under-resolve long sparse OSM edges.", "AHP source factors include coarser-than-30m native inputs; common validity masks leave NoData unknown.", "No accident likelihood or road condition is represented.", "Do not use for emergency/operational navigation or safety guarantees."],
    }
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2), flush=True)


if __name__ == "__main__":
    main()
