"""Measure real location coverage and lookup latency in a built statewide profile."""
import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from statistics import median, quantiles
from time import perf_counter

from shapely.geometry import Point, shape

from safeyatra.place_search import search_places


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    args = parser.parse_args()
    processed = args.runtime / "data/processed"
    path = processed / "uttarakhand_osm_gazetteer.sqlite"
    state = shape(json.loads((processed / "uttarakhand_state.geojson").read_bytes())["features"][0]["geometry"])
    timings = []

    def search(query):
        start = perf_counter()
        matches = search_places(path, query)
        timings.append((perf_counter() - start) * 1000)
        assert all(state.covers(Point(r["lon"], r["lat"])) for r in matches), query
        return matches

    checks = {}
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        for district, in db.execute("SELECT DISTINCT district FROM places WHERE district IS NOT NULL ORDER BY district"):
            checks[district] = {}
            for kind in ("town", "village", "hamlet", "street"):
                rows = db.execute("""
                    SELECT name, MIN(osm_id) FROM places WHERE district=? AND kind=?
                    GROUP BY name HAVING length(name) >= 4 ORDER BY name LIMIT 2
                """, (district, kind)).fetchall()
                matches = []
                for name, _ in rows:
                    found = search(f"{name} {district}")
                    matches.append({"query": name, "found": any(r["district"] == district and r["kind"] == kind for r in found)})
                checks[district][kind] = matches
        summary = {query: [{k: r[k] for k in ("name", "district", "kind", "osm_type", "osm_id")}
                           for r in search(query)[:3]]
                   for query in ("Dwarahat", "Dunagiri", "Kausani", "Gwaldam", "Mandal", "Sari village",
                                 "द्वाराहाट", "ग्वालदम", "Dwaraht", "Dwara", "Mandal Chamoli")}
        object_types = dict(db.execute("SELECT osm_type, count(*) FROM places GROUP BY osm_type"))
        duplicates = db.execute("""
            SELECT name FROM places WHERE kind IN ('village','hamlet') AND district IS NOT NULL
            GROUP BY name HAVING count(DISTINCT district)>1 ORDER BY count(DISTINCT district) DESC LIMIT 8
        """).fetchall()
        duplicate_labels = {}
        for name, in duplicates:
            matches = search(name)
            by_district = sorted(set(row["district"] for row in matches if row["district"]))
            if len(by_district) > 1:
                duplicate_labels[name] = by_district
    counts = Counter(r["found"] for kinds in checks.values() for rows in kinds.values() for r in rows)
    report = {"districts": checks, "sample_matches": counts[True], "sample_misses": counts[False],
              "specific_queries": summary, "ambiguous_names": duplicate_labels, "osm_objects": object_types,
              "local_sqlite_ms": {"queries": len(timings), "median": round(median(timings), 2),
                                  "p95": round(quantiles(timings, n=100)[94], 2), "max": round(max(timings), 2)}}
    print(json.dumps(report, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
