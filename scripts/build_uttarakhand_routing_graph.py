"""Build a disk-backed OSM road graph and compact CSR routing artifacts."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import ijson
import numpy as np
from pyproj import Geod
from scipy.sparse import csr_matrix, save_npz

ROOT = Path(__file__).resolve().parents[1]
ASSET_ROOT = Path(os.environ.get("SAFETYATRA_ASSET_ROOT", ROOT)).resolve()
WAYS = ASSET_ROOT / "data/processed/uttarakhand_osm_road_ways.geojson"
TMP = ASSET_ROOT / "data/interim/uttarakhand_route_build.sqlite"
GRAPH = ASSET_ROOT / "data/processed/uttarakhand_osm_route_graph.npz"
NODES = ASSET_ROOT / "data/processed/uttarakhand_osm_route_nodes.npz"
MANIFEST = ASSET_ROOT / "data_sources/uttarakhand_routing_graph_manifest.json"
GEOD = Geod(ellps="WGS84")
DRIVABLE_HIGHWAYS = {
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
    "secondary", "secondary_link", "tertiary", "tertiary_link", "unclassified",
    "residential", "living_street", "service", "road", "track",
}


def allowed(tags: dict) -> bool:
    highway = tags.get("highway")
    if highway not in DRIVABLE_HIGHWAYS:
        return False
    for key in ("access", "motor_vehicle", "motorcar"):
        if tags.get(key) in {"no", "private"}:
            return False
    return True


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def main() -> None:
    if not WAYS.exists():
        raise FileNotFoundError(WAYS)
    for directory in (TMP.parent, GRAPH.parent, NODES.parent, MANIFEST.parent):
        directory.mkdir(parents=True, exist_ok=True)
    TMP.parent.mkdir(parents=True, exist_ok=True)
    if TMP.exists():
        TMP.unlink()
    con = sqlite3.connect(TMP)
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.execute("PRAGMA temp_store=FILE")
    con.execute("PRAGMA cache_size=-65536")
    con.executescript("""
        CREATE TABLE nodes (node_id INTEGER PRIMARY KEY, lon REAL NOT NULL, lat REAL NOT NULL);
        CREATE TABLE edges (src INTEGER NOT NULL, dst INTEGER NOT NULL, meters REAL NOT NULL, PRIMARY KEY(src,dst)) WITHOUT ROWID;
    """)
    scanned = kept_ways = skipped_misaligned = 0
    cursor = con.cursor()
    with WAYS.open("rb") as stream:
        for feature in ijson.items(stream, "features.item"):
            scanned += 1
            tags = feature.get("properties") or {}
            if not allowed(tags):
                continue
            ids = tags.get("osm_node_ids") or []
            coords = feature.get("geometry", {}).get("coordinates") or []
            if len(ids) != len(coords) or len(ids) < 2:
                skipped_misaligned += 1
                continue
            try:
                nodes = [(int(node_id), float(point[0]), float(point[1])) for node_id, point in zip(ids, coords)]
            except (TypeError, ValueError, IndexError):
                skipped_misaligned += 1
                continue
            cursor.executemany("INSERT OR IGNORE INTO nodes VALUES (?,?,?)", nodes)
            reverse = str(tags.get("oneway", "")).lower() in {"-1", "reverse"}
            one_way = str(tags.get("oneway", "")).lower() in {"yes", "true", "1", "-1", "reverse"}
            sequence = list(reversed(nodes)) if reverse else nodes
            edges = []
            for left, right in zip(sequence, sequence[1:]):
                if left[0] == right[0]:
                    continue
                _, _, meters = GEOD.inv(left[1], left[2], right[1], right[2])
                if meters <= 0:
                    continue
                edges.append((left[0], right[0], meters))
                if not one_way:
                    edges.append((right[0], left[0], meters))
            cursor.executemany(
                "INSERT INTO edges(src,dst,meters) VALUES (?,?,?) "
                "ON CONFLICT(src,dst) DO UPDATE SET meters=min(meters,excluded.meters)",
                edges,
            )
            kept_ways += 1
            if scanned % 10_000 == 0:
                con.commit()
                print(f"scanned ways={scanned:,}; drivable ways={kept_ways:,}", flush=True)
    con.commit()

    node_count = con.execute("SELECT count(*) FROM nodes").fetchone()[0]
    edge_count = con.execute("SELECT count(*) FROM edges").fetchone()[0]
    node_ids = np.empty(node_count, dtype=np.int64)
    lonlat = np.empty((node_count, 2), dtype=np.float64)
    for i, (node_id, lon, lat) in enumerate(con.execute("SELECT node_id,lon,lat FROM nodes ORDER BY node_id")):
        node_ids[i], lonlat[i, 0], lonlat[i, 1] = node_id, lon, lat
    edge_rows = np.fromiter((row[0] for row in con.execute("SELECT src FROM edges ORDER BY src,dst")), dtype=np.int64, count=edge_count)
    edge_cols = np.fromiter((row[0] for row in con.execute("SELECT dst FROM edges ORDER BY src,dst")), dtype=np.int64, count=edge_count)
    weights = np.fromiter((row[0] for row in con.execute("SELECT meters FROM edges ORDER BY src,dst")), dtype=np.float64, count=edge_count)
    cursor.close()
    con.close()
    TMP.unlink(missing_ok=True)
    rows = np.searchsorted(node_ids, edge_rows)
    cols = np.searchsorted(node_ids, edge_cols)
    if not np.array_equal(node_ids[rows], edge_rows) or not np.array_equal(node_ids[cols], edge_cols):
        raise ValueError("Edge endpoint absent from node coordinate table")
    graph = csr_matrix((weights, (rows, cols)), shape=(node_count, node_count), dtype=np.float64)
    graph.sort_indices()
    save_npz(GRAPH, graph, compressed=True)
    np.savez_compressed(NODES, node_ids=node_ids, lonlat=lonlat)
    manifest = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "source": str(WAYS.relative_to(ROOT)),
        "source_license": "OpenStreetMap ODbL 1.0; local derived network; comply with attribution/share-alike",
        "source_way_count": scanned,
        "drivable_way_count": kept_ways,
        "skipped_misaligned_way_count": skipped_misaligned,
        "node_count": int(node_count),
        "node_coordinate_reference_system": "EPSG:4326; longitude/latitude",
        "edge_weight_unit": "geodesic metres",
        "directed_edge_count": int(graph.nnz),
        "road_access_filter": "drivable highway classes; exclude access/motor_vehicle/motorcar=no or private; respect OSM oneway tags",
        "routing_method": "SciPy CSR graph with directed Dijkstra shortest-distance weights in geodesic metres; no NetworkX multigraph copy",
        "artifacts": {
            "graph": {"path": str(GRAPH.relative_to(ROOT)), "bytes": GRAPH.stat().st_size, "sha256": sha256(GRAPH)},
            "nodes": {"path": str(NODES.relative_to(ROOT)), "bytes": NODES.stat().st_size, "sha256": sha256(NODES)},
        },
        "limitations": [
            "OSM coverage and access tags may be incomplete or stale.",
            "No live road closures, traffic, landslide closures, width, vehicle restrictions beyond common access tags, or safety condition is modeled.",
            "Public-use distribution requires ODbL attribution, a license notice, provenance, and access to the OSM-derived database/changes.",
        ],
    }
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2), flush=True)


if __name__ == "__main__":
    main()
