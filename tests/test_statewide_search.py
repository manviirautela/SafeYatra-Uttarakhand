import sqlite3

import numpy as np
from scipy.sparse import csr_matrix

from safeyatra.place_search import SCHEMA, normalize, search_places
from scripts.build_uttarakhand_routing_graph import directions
from scripts.remap_public_edge_exposure import remap


def test_local_fts_prefix_hindi_alias_typo_and_duplicate_context(tmp_path):
    path = tmp_path / "places.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript(SCHEMA)
        for ident, (name, hindi, aliases, kind, district) in enumerate((
            ("Mandal", "मंडल", "Mandala", "village", "Chamoli"),
            ("Mandal", None, "", "hamlet", "Pauri"),
            ("Dwarahat", "द्वाराहाट", "Dwarhat", "town", "Almora"),
            ("Mall Road", "माल रोड", "", "street", "Nainital"),
        ), 1):
            db.execute("""INSERT INTO places
                (id,osm_type,osm_id,name,hindi,aliases,kind,lat,lon,district,priority)
                VALUES (?,'n',?,?,?,?,?,30,?,?,0)""",
                (ident, ident, name, hindi, aliases, kind, 79 + ident / 10, district))
            db.execute("INSERT INTO place_fts(rowid,names,context) VALUES (?,?,?)",
                       (ident, normalize(f"{name} {hindi or ''} {aliases}"), normalize(district)))
    assert search_places(path, "द्वारा")[0]["name"] == "Dwarahat"
    assert search_places(path, "dwarahat Alm")[0]["name"] == "Dwarahat"
    assert search_places(path, "Dwaraht")[0]["name"] == "Dwarahat"
    assert search_places(path, "mal roa")[0]["kind"] == "street"
    labels = [row["label"] for row in search_places(path, "Mandal")]
    assert len(labels) == 2 and any("Chamoli" in label for label in labels)
    assert search_places(path, '""" OR *') == []


def test_motorcar_access_direction_and_tracks():
    assert directions({"highway": "motorway"}) == (True, False)
    assert directions({"highway": "residential", "junction": "roundabout", "oneway": "no"}) == (True, True)
    assert directions({"highway": "service", "access": "private", "motorcar": "yes", "oneway": "-1"}) == (False, True)
    assert directions({"highway": "service", "motorcar:backward": "no"}) == (True, False)
    assert directions({"highway": "residential", "motorcar": "destination"}) == (False, False)
    assert directions({"highway": "track", "tracktype": "grade5"}) == (False, False)
    assert directions({"highway": "track", "tracktype": "grade2"}) == (True, True)
    assert directions({"highway": "footway", "motorcar": "yes"}) == (False, False)


def test_remapping_passes_through_only_identical_directed_edges():
    old = csr_matrix(([10, 11], ([0, 1], [1, 2])), shape=(3, 3))
    new = csr_matrix(([10, 11, 12], ([0, 1, 2], [1, 2, 0])), shape=(3, 3))
    values, matched = remap(old, np.array([1, 2, 3]), np.array([3, 5], dtype=np.uint8),
                            new, np.array([1, 2, 4]))
    assert values.tolist() == [3, 0, 0]
    assert matched == 1
