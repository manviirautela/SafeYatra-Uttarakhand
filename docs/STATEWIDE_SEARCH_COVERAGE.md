# Statewide search and driving coverage

The public search index uses OpenStreetMap nodes, ways and spatially resolvable
relations from the Geofabrik Central Zone snapshot recorded on 5 December 2026.
The source PBF hash matches the existing road-source manifest. The ADM1 filter is
the same pinned geoBoundaries outline used by the public app.

The SQLite FTS5 index contains 30,363 records on disk (9,699,328 bytes).
There are 21,910 nodes, 8,099 ways and 354 relations. Source tags provide 352
explicit Hindi names, 3,067 records with PIN codes and 1,450 records with
address information. Address information can be partial. Street counts are
searchable OSM objects, including named roads or route references, and can
include several ways with the same name. POIs exclude settlement/locality,
street, address and postal categories. Schools, clinics, hospitals, places of
worship, shops, fuel, railway stops and tourist features are among the indexed
categories where named records exist.

| District | Indexed | Villages | Hamlets | Streets | POIs | Routable ways |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Almora | 3,092 | 505 | 1,975 | 198 | 270 | 1,379 |
| Bageshwar | 1,471 | 113 | 909 | 96 | 184 | 500 |
| Chamoli | 2,329 | 233 | 911 | 416 | 650 | 1,546 |
| Champawat | 405 | 67 | 80 | 106 | 133 | 828 |
| Dehradun | 3,666 | 156 | 767 | 1,009 | 1,366 | 34,361 |
| Haridwar | 1,191 | 42 | 43 | 523 | 543 | 22,056 |
| Nainital | 5,312 | 346 | 929 | 1,485 | 2,206 | 22,597 |
| Pauri Garhwal | 3,637 | 353 | 2,446 | 279 | 455 | 2,600 |
| Pithoragarh | 1,561 | 154 | 612 | 259 | 374 | 1,008 |
| Rudraprayag | 1,077 | 62 | 567 | 189 | 210 | 629 |
| Tehri Garhwal | 3,285 | 162 | 1,640 | 240 | 829 | 2,348 |
| Udham Singh Nagar | 1,279 | 42 | 2 | 512 | 687 | 31,762 |
| Uttarkashi | 1,837 | 175 | 687 | 283 | 477 | 1,356 |
| Unassigned by district geometry | 221 | 4 | 18 | 115 | 79 | 2,766 |
| Total | 30,363 | 2,414 | 11,586 | 5,710 | 8,463 | 125,736 |

Search assigns the indexed position to a district polygon. Road counts use
each way's midpoint and count each way once. The unassigned road group includes
ways whose midpoint is outside the district union, including cross-boundary
ways. Search results always stay inside the app's state boundary.

## Search and routing behavior

Search returns up to eight results with mapped aliases, prefix matching and
a bounded typo fallback. Use the name first and add a district or locality
to narrow it down. Nearby town labels are approximate nearest mapped context,
using distance and the same district. Autocomplete queries do not use
Nominatim. The map-pin controls support locations absent from search.
Leaflet's OpenStreetMap basemap supplies street and settlement labels at
detailed zooms and loads only visible tiles.

Local verification found 103 of 103 selected town, village, hamlet and street
queries with their district qualifiers. The named examples include Dwarahat,
Dunagiri, Kausani, Gwaldam, Mandal and Sari. The current index has a Mandal
record in Dehradun. It does not establish a matching Mandal record in Chamoli.
Dwarahat and Gwaldam matched English queries; the tested Hindi spellings
did not match an indexed record. Hindi search depends on available OSM
names and aliases. The verification script prints ambiguous names and the
districts represented in their suggestions.

The driving graph has 4,320,156 directed edges. The refresh respects common
vehicle and direction tags, including implied motorway and roundabout
one-way rules. It conservatively excludes restricted-access roads and tracks
tagged as unsuitable for ordinary passenger cars. Walking trails remain
searchable when named, and are excluded from the driving graph. The 18
directed edges absent from the prior graph are classified as unknown.
Existing terrain values carry over only for the same directed node pair.
Conditional restrictions, turn restrictions, live closures, vehicle size
and ground conditions are outside the graph's model. A searchable location
can be beyond the engine's 2 km road snap limit or on a disconnected road.

## Reproduce and audit

The local sample of 122 lookups measured 1.75 ms median and 5.67 ms at
the 95th percentile. Tested routes included Dwarahat–Dunagiri in Almora
(14.08 km), Sari–Ukhimath (14.02 km), Gwaldam–Kausani in Bageshwar
(41.17 km shortest, 41.52 km lower exposure), and Subhash Road–Rajpur Road
in Dehradun (3.87 km). New Tehri–Uttarkashi returned both candidates.
The Chamoli Dunagiri peak returned the expected outside-road-snap message.

Build the gazetteer with `scripts/build_osm_gazetteer.py` and the pinned local
PBF. Rebuild the graph using `scripts/build_uttarakhand_routing_graph.py --pbf`
in a separate asset directory, then run `scripts/remap_public_edge_exposure.py`
with the previous and updated profile roots. Use
`scripts/package_navigation_snapshot.py` to pack the fixed navigation
allowlist into Git parts and generate the SHA-256 manifest. See each
script's command-line help for its arguments. Render uses these Git parts
and the existing verified OSM and exposure snapshots. It does not regenerate
or download GIS inputs during the build.

The index and OSM derivatives are available under ODbL 1.0 from
`/api/osm-assets` with attribution to OpenStreetMap contributors. Run
`python scripts/verify_statewide_coverage.py RUNTIME_ROOT` to repeat the
coverage sample and measure lookup latency with the installed index.
The documented snapshot is community mapping, so untagged names, incomplete
addresses, missing relation geometry and unmapped roads can leave gaps.
