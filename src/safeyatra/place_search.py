"""Bounded, read-only search over the public OSM gazetteer."""
from contextlib import closing
from difflib import SequenceMatcher
import re
import sqlite3
import unicodedata
from pathlib import Path


SCHEMA = """
CREATE TABLE places (
    id INTEGER PRIMARY KEY, osm_type TEXT NOT NULL, osm_id INTEGER NOT NULL,
    name TEXT NOT NULL, hindi TEXT, aliases TEXT, kind TEXT NOT NULL,
    lat REAL NOT NULL, lon REAL NOT NULL, locality TEXT, nearby_town TEXT,
    district TEXT, postcode TEXT, address TEXT, priority INTEGER NOT NULL,
    UNIQUE (osm_type, osm_id)
);
CREATE VIRTUAL TABLE place_fts USING fts5(
    names, context, prefix='2 3 4',
    tokenize="unicode61 remove_diacritics 2 categories 'L* N* Co M*'"
);
"""


def normalize(value):
    value = unicodedata.normalize("NFKC", value).casefold()
    return " ".join("".join(c if unicodedata.category(c)[0] in "LNM" else " " for c in value).split())


def name_key(value):
    result = []
    latin = False
    for char in unicodedata.normalize("NFD", normalize(value)):
        if unicodedata.category(char).startswith("M"):
            if latin:
                continue
        else:
            latin = "LATIN" in unicodedata.name(char, "")
        result.append(char)
    return "".join(result)


def _matches(db, terms):
    # The first token must match a name or address. Remaining tokens can
    # match village, district or POI type as well as the name.
    expression = " AND ".join(f'{"names:" if i == 0 else ""}"{word}"*' for i, word in enumerate(terms))
    return db.execute("""
        SELECT p.*, bm25(place_fts, 8.0, 1.0) AS score
        FROM place_fts JOIN places p ON p.id = place_fts.rowid
        WHERE place_fts MATCH ? ORDER BY score LIMIT 80
    """, (expression,)).fetchall()


def search_places(path: Path, query: str):
    normalized = normalize(query[:120])
    terms = normalized.split()[:8]
    if not terms:
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA cache_size=-2048")
        db.execute("PRAGMA temp_store=MEMORY")
        # Bound SQL work even for very broad prefixes and unusual input.
        steps = iter(range(500))
        db.set_progress_handler(lambda: int(next(steps, None) is None), 1000)
        rows = _matches(db, terms) if len(terms) > 1 or len(terms[0]) >= 2 else []
        fuzzy = not rows and len(terms[0]) >= 5
        if fuzzy:
            rows = _matches(db, [terms[0][:3], *terms[1:]])
    hindi_query = bool(re.search(r"[\u0900-\u097f]", normalized))
    ranked = []
    for row in rows:
        names = [name_key(n) for n in (row["name"], row["hindi"] or "", *(row["aliases"] or "").split(";")) if n]
        query_key = name_key(normalized)
        qualifiers = {name_key(row[key] or "") for key in ("kind", "district", "locality", "nearby_town")}
        exact = any(query_key == name or any(query_key == f"{name} {q}" for q in qualifiers if q) for name in names)
        prefix = any(name.startswith(query_key) for name in names)
        similarity = max((SequenceMatcher(None, name_key(terms[0]), name).ratio()
                          for name in names), default=0.0) if fuzzy else 0.0
        if fuzzy and similarity < 0.72:
            continue
        ranked.append(((not exact, not prefix, -similarity if fuzzy else 0, row["priority"], row["score"], row["id"]), row))
    results, seen = [], set()
    for _, row in sorted(ranked, key=lambda item: item[0]):
        title = (row["hindi"] if hindi_query else row["name"]) or row["name"]
        key = (normalize(title), round(row["lat"], 4), round(row["lon"], 4))
        if key in seen:
            continue
        seen.add(key)
        context = list(dict.fromkeys(s for s in (
            row["locality"], f"near {row['nearby_town']}" if row["nearby_town"] else None,
            f"{row['district']} district" if row["district"] else "Uttarakhand",
            row["postcode"],
        ) if s and normalize(s) != normalize(title)))
        results.append({
            "label": " · ".join([title, *context]), "name": row["name"], "name_hi": row["hindi"],
            "lat": row["lat"], "lon": row["lon"], "kind": row["kind"],
            "district": row["district"], "locality": row["locality"], "nearby_town": row["nearby_town"],
            "postcode": row["postcode"], "address": row["address"],
            "osm_type": row["osm_type"], "osm_id": row["osm_id"],
        })
        if len(results) == 8:
            break
    return results
