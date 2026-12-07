# Exposure-aware public profile: sources and licensing

This release profile uses only the source inputs listed below. The public OSM-only service remains the rollback target until the exposure-aware profile completes its deployment checks.

| Input/output | License and source | Publication treatment |
| --- | --- | --- |
| Uttarakhand state mask | geoBoundaries gbOpen India ADM1, 2011; source DataMeet India community / Election Commission of India; CC BY 2.5 India | Used to define the raster extent/mask. Attribute the boundary source and link the license. It is not a cadastral boundary. |
| 13 district geometries | geoBoundaries gbOpen India ADM2, 2021; source Pathways Data Pvt. Ltd. / LGDirectory; ODbL 1.0 | Separate district layer and district summaries. Provide ODbL attribution, source/version metadata, and the boundary source dataset. |
| Terrain | Copernicus DEM GLO-30 Public, DSM; license permits public distribution and adaptation subject to source, modified-data and no-liability notices | The builder derives a fresh 30 m grid from the original source tiles and geoBoundaries ADM1 mask; no NWIC, OSM, or prior restricted raster/grid is read. |
| AHP class evidence | Chauhan, Gupta & Dixit (2025), Table 3, CC BY 4.0 | Only cited class-density ratios are adapted; the paper’s map, landslide inventory, and other predictors are not copied into this profile. |
| Road network/routing graph | OpenStreetMap contributors; ODbL 1.0 | Preserve visible attribution. The app publishes the OSM-derived road, graph, node, boundary-source, routing-source and ODbL notice downloads at `/api/osm-assets`. |
| Weather | Open-Meteo forecast API; CC BY 4.0 | Attribute Open-Meteo in the route weather panel. Values are model-based estimates, not official warnings. |
| Base map | OpenStreetMap standard tiles | Keep live attribution; service worker does not cache or bulk-download tiles; comply with the tile usage policy. |

## Exposure and ODbL treatment

The susceptibility raster is generated from Copernicus terrain and the cited non-OSM class-rating evidence. OSM roads, tags, and accident data are not predictors in that raster. Route exposure is an external property: each route edge is sampled against the independent class raster, and uncovered edges are explicitly `unknown`; unknown values are never assigned the lowest exposure.

This architecture follows the OSM Foundation’s Board-endorsed [Collective Database Guideline](https://osmfoundation.org/wiki/Licence/Community_Guidelines/Collective_Database_Guideline_Guideline). That guideline permits a non-OSM database to add an independently sourced property to OSM primary features when the property is consistently from non-OSM data, and gives external traffic categorization for routing as an example. This is the basis for treating mapped exposure as a separate property. It is not a claim that using separate files or transient computation alone avoids ODbL obligations. OSM-derived roads and graph remain under ODbL and are offered for download; the scientific layer retains its own source terms.

The map overlay follows the OSMF [Horizontal Map Layers Guideline](https://osmfoundation.org/wiki/Licence/Community_Guidelines/Horizontal_Map_Layers_-_Guideline), which addresses independent scientific layers displayed over OSM. The public API may return a route geometry with external exposure metrics as a produced route result; it does not publish a general, OSM-ID-keyed road-risk database. Saved route records are user-scoped, never aggregated for download, and contain the route geometry/summary the user chose to save.

These are project compliance decisions based on the published license terms and OSMF community guidelines, not legal advice or a bespoke written legal opinion. The OSMF FAQ expressly says its guidance is not legal advice. A project-specific written opinion would be an additional assurance step, not a missing source-provider license: the model sources used here permit the stated reuse when their notices and terms are followed.

## Excluded inputs

The release builder does not read or publish NWIC boundary files, the eight-factor research raster, GEM fault traces, NASA/UGLC/GSI/SeDiRe inventories, government accident tables, existing research model outputs, or private evaluation files. The clean release branch contains only code, manifests, source citations, and build instructions; generated GIS assets are acquired and rebuilt in the deployment process.

## Model disclosure

The existing three-factor provisional AHP is retained: slope, elevation, and aspect derived from the same Copernicus DSM. Weights are analyst-declared (`2/3`, `2/9`, `1/9`), not elicited from a local expert panel. The deliberately consistent pairwise matrix has CR 0 by construction, not independent validation. Five classes use Fisher–Jenks breaks from a deterministic bounded sample. Values are relative susceptibility/exposure indicators, not probabilities, warnings, or safety guarantees. There is no validated real-time landslide forecasting model.

## Reproduction and attribution

From a clean checkout, install `requirements-public.txt` and `requirements-data.txt`, then run `python scripts/build_public_exposure_candidate.py`. The build downloads the pinned OSM, geoBoundaries and Copernicus sources, validates checksums/licenses, rebuilds the terrain mask and AHP outputs, and constructs the route exposure property. It removes only its own temporary terrain/DEM products from the deployment root; original inputs are preserved. The build fails closed if the pinned boundary checksum/license changes.
