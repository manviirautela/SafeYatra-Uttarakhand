"""Build the public ODbL gazetteer from a local, pinned Geofabrik PBF."""
from argparse import ArgumentParser
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile

import numpy as np
import osmium
from scipy.spatial import cKDTree
from shapely import STRtree, from_wkb, prepare
from shapely.geometry import LineString, Point, shape
from shapely.errors import GEOSException

from safeyatra.place_search import SCHEMA, normalize

SETTLEMENTS = {"city", "town", "village", "hamlet", "isolated_dwelling", "suburb", "quarter", "neighbourhood", "locality"}
KEYS = ("place", "highway", "addr:housenumber", "addr:postcode", "postal_code",
        "amenity", "shop", "tourism", "railway", "public_transport", "historic",
        "leisure", "natural", "office", "healthcare", "man_made", "route")


def details(tags):
    kind = tags.get("place") if tags.get("place") in SETTLEMENTS else None
    name = tags.get("name:en") or tags.get("name") or tags.get("name:hi")
    street = tags.get("addr:street") or tags.get("addr:place")
    number = tags.get("addr:housenumber")
    postcode = tags.get("addr:postcode") or tags.get("postal_code")
    address = " ".join(v for v in (number, street) if v) or None
    if number and not kind:
        kind = "address"
    if kind is None:
        if tags.get("highway") == "bus_stop":
            kind = "bus_stop"
        elif tags.get("highway") and (name or tags.get("ref")):
            kind, name = "street", name or tags.get("ref")
        else:
            kind = next((tags[k] for k in KEYS[5:] if tags.get(k)), None)
    if not name:
        if number:
            name = address
        elif postcode and tags.get("boundary") == "postal_code":
            name, kind = postcode, "postcode"
        else:
            return None
    if not kind:
        return None
    aliases = ";".join(dict.fromkeys(tags[k] for k in (
        "name", "name:en", "name:hi", "alt_name", "alt_name:en", "alt_name:hi",
        "official_name", "short_name", "loc_name", "old_name", "ref",
    ) if tags.get(k)))
    priority = 0 if kind in SETTLEMENTS else 1 if kind == "street" else 2
    return (name, tags.get("name:hi"), aliases, kind, postcode, address,
            tags.get("addr:village") or tags.get("addr:suburb") or tags.get("addr:city"), priority)


def routes_for_members(pbf):
    relation_members = {}
    selected_ways = set()
    relations = osmium.FileProcessor(str(pbf), osmium.osm.RELATION).with_filter(osmium.filter.KeyFilter(*KEYS))
    for relation in relations:
        if details(dict(relation.tags)) is None:
            continue
        if relation.tags.get("type") in {"boundary", "multipolygon"}:
            continue
        way_refs = [member.ref for member in relation.members if member.type == "w"]
        relation_members[relation.id] = way_refs
        selected_ways.update(way_refs)
    return relation_members, selected_ways


def extract(db, pbf, state, districts, district_tree):
    members, selected_ways = routes_for_members(pbf)
    processor = (osmium.FileProcessor(str(pbf)).with_locations("sparse_file_array")
                 .with_areas(osmium.filter.KeyFilter(*KEYS)).with_filter(osmium.filter.KeyFilter(*KEYS)))
    factory = osmium.geom.WKBFactory()
    ways_in_state = {}
    counters = Counter()

    def save(kind, osm_id, attributes, point):
        name, hindi, aliases, category, postcode, address, locality, priority = attributes
        hits = district_tree.query(point, predicate="intersects")
        district = districts[int(hits[0])][0] if len(hits) else None
        db.execute("""INSERT OR REPLACE INTO places
            (osm_type,osm_id,name,hindi,aliases,kind,lat,lon,locality,district,postcode,address,priority)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (kind, osm_id, name, hindi, aliases, category, point.y, point.x, locality,
             district, postcode, address, priority))
        counters[kind] += 1

    for obj in processor:
        kind = obj.type_str()
        attributes = details(dict(obj.tags))
        tracked_way = kind == "w" and obj.id in selected_ways
        if not attributes and not tracked_way:
            continue
        try:
            if kind == "n":
                point = Point(obj.location.lon, obj.location.lat)
            elif kind == "w":
                coords = [(n.location.lon, n.location.lat) for n in obj.nodes if n.location.valid()]
                if len(coords) < 2:
                    continue
                line = LineString(coords)
                if not state.intersects(line):
                    continue
                point = (line if state.covers(line) else state.intersection(line)).representative_point()
                if tracked_way:
                    ways_in_state[obj.id] = point
            elif kind == "a":
                geometry = from_wkb(bytes.fromhex(factory.create_multipolygon(obj)))
                if not state.intersects(geometry):
                    continue
                point = (geometry if state.covers(geometry) else state.intersection(geometry)).representative_point()
            elif kind == "r" and obj.id in members:
                points = []
                for member in obj.members:
                    if member.type != "n" or member.role not in {"label", "admin_centre", "stop", "platform"}:
                        continue
                    try:
                        loc = processor.node_location_storage.get(member.ref)
                    except KeyError:
                        continue
                    if loc.valid():
                        point = Point(loc.lon, loc.lat)
                        if state.covers(point):
                            points.append(point)
                point = next(iter(points), None)
                if point is None:
                    point = next((ways_in_state[ref] for ref in members[obj.id] if ref in ways_in_state), None)
                if point is None:
                    continue
            else:
                continue
        except (RuntimeError, ValueError, IndexError, GEOSException):
            counters["geometry_skipped"] += 1
            continue
        if attributes and state.covers(point):
            kind, osm_id = (("w" if obj.from_way() else "r"), obj.orig_id()) if kind == "a" else (kind, obj.id)
            save(kind, osm_id, attributes, point)
    return counters


def context_and_fts(db):
    groups = {}
    for district, in db.execute("SELECT DISTINCT district FROM places"):
        for name, kinds in (
            ("village", ("village", "hamlet", "suburb", "neighbourhood", "quarter")),
            ("town", ("town", "city")),
        ):
            tokens = ",".join("?" for _ in kinds)
            rows = db.execute(f"SELECT id,name,lon,lat FROM places WHERE district IS ? AND kind IN ({tokens})",
                              (district, *kinds)).fetchall()
            if rows:
                points = np.array([(r[2] * 96, r[3] * 111) for r in rows])
                groups[district, name] = (cKDTree(points), rows)

    def nearest(district, kind, x, y, limit, row_id):
        group = groups.get((district, kind))
        if group is None:
            return None
        tree, values = group
        distances, indices = tree.query([x * 96, y * 111], k=2, distance_upper_bound=limit)
        return next((values[i][1] for d, i in zip(distances, indices)
                     if np.isfinite(d) and values[i][0] != row_id), None)

    rows = db.execute("SELECT id,name,hindi,aliases,kind,lon,lat,locality,district,postcode,address FROM places ORDER BY id")
    for row_id, name, hindi, aliases, kind, lon, lat, locality, district, postcode, address in rows:
        if not locality and kind not in SETTLEMENTS:
            locality = nearest(district, "village", lon, lat, 8, row_id)
        town = nearest(district, "town", lon, lat, 35, row_id)
        db.execute("UPDATE places SET locality=?,nearby_town=? WHERE id=?", (locality, town, row_id))
        names = normalize(" ".join(s for s in (name, hindi, aliases, address, postcode) if s))
        context = normalize(" ".join(s for s in (locality, town, district, kind) if s))
        db.execute("INSERT INTO place_fts(rowid,names,context) VALUES (?,?,?)", (row_id, names, context))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("pbf", type=Path)
    parser.add_argument("profile", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    source = json.loads((args.profile / "data_sources/osm_roads_manifest.json").read_text(encoding="utf-8"))
    with args.pbf.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != source["extract_sha256"]:
        parser.error("Local PBF does not match the published road-source manifest.")
    processed = args.profile / "data/processed"
    state = shape(json.loads((processed / "uttarakhand_state.geojson").read_bytes())["features"][0]["geometry"])
    district_features = json.loads((processed / "uttarakhand_districts.geojson").read_bytes())["features"]
    districts = [(f["properties"]["district_name"], shape(f["geometry"])) for f in district_features]
    tree = STRtree([geometry for _, geometry in districts])
    prepare(state)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temporary:
        path = Path(temporary) / "places.sqlite"
        with closing(sqlite3.connect(path)) as db:
            db.executescript("PRAGMA journal_mode=OFF; PRAGMA temp_store=FILE; PRAGMA cache_size=-16000;" + SCHEMA)
            counts = extract(db, args.pbf, state, districts, tree)
            print(f"Extracted feature events: {dict(counts)}", flush=True)
            context_and_fts(db)
            db.execute("INSERT INTO place_fts(place_fts) VALUES ('optimize')")
            db.commit()
            db.execute("VACUUM")
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            coverage = {}
            for district, kind, count in db.execute("SELECT district,kind,count(*) FROM places GROUP BY district,kind"):
                coverage.setdefault(district or "District boundary gap", {})[kind] = count
            totals = db.execute("""SELECT count(*),sum(hindi IS NOT NULL),sum(postcode IS NOT NULL),
                                  sum(address IS NOT NULL) FROM places""").fetchone()
            objects = dict(db.execute("SELECT osm_type,count(*) FROM places GROUP BY osm_type"))
        path.replace(args.output)
    report = {
        "attribution": "© OpenStreetMap contributors", "license": "ODbL 1.0",
        "source_url": source["source_url"], "pbf_sha256": digest,
        "pbf_last_modified": source["extract_last_modified"], "districts": coverage,
        "indexed": totals[0], "with_hindi_name": totals[1], "with_postcode": totals[2],
        "with_address": totals[3], "objects": objects, "sqlite_bytes": args.output.stat().st_size,
    }
    args.output.with_suffix(".json").write_text(json.dumps(report, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "districts"}, ensure_ascii=True))


if __name__ == "__main__":
    main()
