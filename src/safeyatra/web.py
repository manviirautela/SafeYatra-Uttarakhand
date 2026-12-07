"""Local, evidence-first Flask API for the statewide prototype."""
from __future__ import annotations

import threading
import time
import csv
import json
import os
import secrets
from pathlib import Path

import requests
from flask import Flask, Response, jsonify, render_template, request, send_file, session
from shapely.geometry import Point, shape

from .routing import (
    MAX_COVERAGE_DIFFERENCE_PP,
    MIN_MAPPED_COVERAGE_FOR_COMPARISON,
    CompactRouteEngine,
    exposure_comparison,
)

ROOT = Path(__file__).resolve().parents[2]
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_USER_AGENT = "SafeYatra-Uttarakhand/0.1 (https://github.com/manviirautela/SafeYatra-Uttarakhand)"


def create_app(data_root: Path | str | None = None, *, database_url: str | None = None, secret_key: str | None = None) -> Flask:
    root = Path(data_root) if data_root else Path(os.environ.get("SAFETYATRA_ASSET_ROOT", ROOT))
    deployment_profile = os.environ.get("SAFETYATRA_PROFILE", "academic").strip().lower()
    configured_secret = secret_key or os.environ.get("SECRET_KEY")
    if os.environ.get("FLASK_ENV") == "production" and not configured_secret:
        raise RuntimeError("SECRET_KEY must be securely configured for production; refusing an ephemeral session key.")
    app = Flask(
        __name__,
        template_folder=str(ROOT / "templates"),
        static_folder=str(ROOT / "static"),
    )
    app.config.update(SECRET_KEY=configured_secret or secrets.token_urlsafe(32),
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
                      SESSION_COOKIE_SECURE=os.environ.get("FLASK_ENV") == "production")
    from .accounts import integrate_accounts
    integrate_accounts(app, database_url)
    state_path = root / "data/processed/uttarakhand_state.geojson"
    districts_path = root / "data/processed/uttarakhand_districts.geojson"
    inventory_path = root / "data/processed/uttarakhand_inventory_points.geojson"
    graph_path = root / "data/processed/uttarakhand_osm_route_graph.npz"
    nodes_path = root / "data/processed/uttarakhand_osm_route_nodes.npz"
    places_path = root / "data/processed/uttarakhand_osm_places.geojson"
    ahp_raster_path = root / "data/processed/uttarakhand_ahp_provisional_classes_30m.tif"
    route_edge_classes_path = root / "data/processed/uttarakhand_route_edge_ahp_classes.npy"
    road_exposure_index_path = root / "data/processed/uttarakhand_road_exposure.sqlite"
    road_exposure_manifest_path = root / "data_sources/uttarakhand_road_exposure_manifest.json"
    accident_stats_path = root / "data/processed/uttarakhand_official_district_accidents_2023_2024.csv"
    ahp_manifest_path = root / "data_sources/ahp_provisional_manifest.json"
    ahp_district_stats_path = root / "reports/ahp_evaluation/district_susceptibility_area.csv"
    ahp_evaluation_path = root / "reports/ahp_evaluation/ahp_evaluation.json"
    predictor_screening_path = root / "reports/feature_screening/feature_screening.json"
    predictor_catalog_path = root / "data_sources/predictor_catalog.json"
    predictor_coverage_path = root / "reports/feature_screening/coverage.json"
    coordinate_uncertainty_path = root / "reports/ahp_evaluation/inventory_coordinate_uncertainty.csv"
    threshold_comparison_path = root / "reports/ahp_evaluation/classification_threshold_comparison.csv"
    state_fc = districts_fc = inventory_fc = places_fc = state_geom = None
    if state_path.exists() and districts_path.exists():
        import json

        state_fc = json.loads(state_path.read_text(encoding="utf-8"))
        districts_fc = json.loads(districts_path.read_text(encoding="utf-8"))
        state_geom = shape(state_fc["features"][0]["geometry"])
    if inventory_path.exists():
        import json

        inventory_fc = json.loads(inventory_path.read_text(encoding="utf-8"))
    if places_path.exists():
        places_fc = json.loads(places_path.read_text(encoding="utf-8"))

    engine: CompactRouteEngine | None = None
    engine_init_lock = threading.Lock()
    route_semaphore = threading.BoundedSemaphore(1)
    geocode_lock = threading.Lock()
    last_geocode = [0.0]

    @app.get("/")
    def index():
        template = "public.html" if deployment_profile == "public-osm" else "index.html"
        return render_template(template)

    @app.get("/manifest.webmanifest")
    def pwa_manifest():
        description = "OSM route preview for Uttarakhand; route search requires internet." if deployment_profile == "public-osm" else "Research mapping and route comparison for Uttarakhand"
        return Response(json.dumps({"id": "/", "name": "SafeYatra Uttarakhand", "short_name": "SafeYatra", "description": description, "start_url": "/", "scope": "/", "display": "standalone", "background_color": "#eef3f1", "theme_color": "#123c47", "icons": [{"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"}, {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"}, {"src": "/static/icons/maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}]}), mimetype="application/manifest+json")

    @app.get("/service-worker.js")
    def service_worker():
        worker_name = "public-service-worker.js" if deployment_profile == "public-osm" else "service-worker.js"
        response = Response((ROOT / "static" / worker_name).read_text(encoding="utf-8"), mimetype="application/javascript")
        response.headers["Service-Worker-Allowed"] = "/"
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/api/validate-location")
    def validate_location():
        try:
            lat, lon = float(request.args["lat"]), float(request.args["lon"])
        except (KeyError, TypeError, ValueError):
            return jsonify({"valid": False, "error": "Provide valid latitude and longitude."}), 400
        if state_geom is None:
            return jsonify({"valid": False, "error": "State boundary data is not available."}), 503
        return jsonify({"valid": bool(state_geom.covers(Point(lon, lat))), "scope": "Uttarakhand state boundary"})

    @app.get("/api/health")
    def health():
        ahp_ready = ahp_raster_path.is_file() and ahp_manifest_path.is_file()
        return jsonify({
            "status": "ready" if state_geom else "boundary_data_unavailable",
            "district_count": len(districts_fc["features"]) if districts_fc else 0,
            "route_graph_available": graph_path.exists() and nodes_path.exists(),
            "place_search_index_available": places_path.is_file(),
            "provisional_ahp_layer_available": ahp_ready,
            "road_exposure_available": road_exposure_index_path.is_file() and road_exposure_manifest_path.is_file(),
            "route_exposure_available": route_edge_classes_path.is_file(),
            "statewide_susceptibility": "provisional_literature_transfer_not_validated" if ahp_ready else "unavailable_no_statewide_map",
            "data_scope": "OSM-only public route profile; no susceptibility or accident layers" if deployment_profile == "public-osm" else "local research prototype",
            "boundary_source": "OpenStreetMap ODbL community administrative relations; not an official cadastral boundary" if deployment_profile == "public-osm" else "local research boundary",
        })

    @app.get("/api/osm-assets")
    def osm_assets():
        if deployment_profile != "public-osm":
            return jsonify({"available": False}), 404
        files = {
            "state_boundary": root / "data/processed/uttarakhand_state.geojson",
            "district_boundaries": root / "data/processed/uttarakhand_districts.geojson",
            "road_ways": root / "data/processed/uttarakhand_osm_road_ways.geojson",
            "places_index": places_path,
            "route_graph": root / "data/processed/uttarakhand_osm_route_graph.npz",
            "route_nodes": root / "data/processed/uttarakhand_osm_route_nodes.npz",
            "boundary_manifest": root / "data_sources/osm_public_boundaries_manifest.json",
            "road_manifest": root / "data_sources/osm_roads_manifest.json",
            "routing_manifest": root / "data_sources/uttarakhand_routing_graph_manifest.json",
            "odbl_notice": root / "ODBL-NOTICE.txt",
        }
        return jsonify({"available": all(path.is_file() for path in files.values()),
                        "license": "ODbL 1.0", "attribution": "© OpenStreetMap contributors",
                        "files": [{"name": key, "bytes": path.stat().st_size,
                                   "url": f"/download/osm/{key}"} for key, path in files.items() if path.is_file()],
                        "note": "OSM-derived database and changes are available under ODbL. Non-OSM SafeYatra code is separate."})

    @app.get("/download/osm/<asset_name>")
    def download_osm_asset(asset_name: str):
        if deployment_profile != "public-osm":
            return jsonify({"error": "OSM download package is not enabled in this profile."}), 404
        files = {
            "state_boundary": root / "data/processed/uttarakhand_state.geojson",
            "district_boundaries": root / "data/processed/uttarakhand_districts.geojson",
            "road_ways": root / "data/processed/uttarakhand_osm_road_ways.geojson",
            "places_index": places_path,
            "route_graph": root / "data/processed/uttarakhand_osm_route_graph.npz",
            "route_nodes": root / "data/processed/uttarakhand_osm_route_nodes.npz",
            "boundary_manifest": root / "data_sources/osm_public_boundaries_manifest.json",
            "road_manifest": root / "data_sources/osm_roads_manifest.json",
            "routing_manifest": root / "data_sources/uttarakhand_routing_graph_manifest.json",
            "odbl_notice": root / "ODBL-NOTICE.txt",
        }
        path = files.get(asset_name)
        if path is None or not path.is_file():
            return jsonify({"error": "Requested OSM source/derivative asset is unavailable."}), 404
        return send_file(path, as_attachment=True, download_name=path.name, conditional=True)

    @app.get("/api/ahp")
    def ahp_info():
        if not ahp_raster_path.is_file() or not ahp_manifest_path.is_file():
            return jsonify({"available": False, "message": "The provisional AHP raster is not built in this local data workspace."}), 404
        try:
            info = json.loads(ahp_manifest_path.read_text(encoding="utf-8"))
            district_stats = []
            if ahp_district_stats_path.is_file():
                with ahp_district_stats_path.open(encoding="utf-8", newline="") as stream:
                    district_stats = list(csv.DictReader(stream))
            return jsonify({
                "available": True,
                "validated": False,
                "status": info.get("model_status"),
                "crs": info.get("crs"),
                "resolution_m": info.get("resolution_m"),
                "class_breaks": info.get("class_breaks"),
                "factors": info.get("included_factors"),
                "consistency_ratio": info.get("factor_consistency_ratio"),
                "consistency_warning": info.get("consistency_warning"),
                "district_statistics": district_stats,
                "limitations": info.get("limitations", []),
            })
        except (OSError, ValueError, csv.Error):
            return jsonify({"available": False, "message": "The local AHP manifest or district statistics could not be read."}), 500

    @app.get("/tiles/ahp/<int:z>/<int:x>/<int:y>.png")
    def ahp_tile(z: int, x: int, y: int):
        if z < 5 or z > 15 or x < 0 or y < 0 or x >= 2**z or y >= 2**z:
            return jsonify({"error": "Invalid web-map tile coordinates."}), 400
        if not ahp_raster_path.is_file():
            return jsonify({"error": "The local provisional AHP tile source is not available."}), 404
        try:
            from .tiles import render_ahp_class_tile
            png = render_ahp_class_tile(str(ahp_raster_path.resolve()), z, x, y)
        except (ImportError, OSError, ValueError, RuntimeError):
            return jsonify({"error": "The local provisional AHP tile could not be rendered."}), 503
        response = Response(png, mimetype="image/png")
        response.headers["Cache-Control"] = "public, max-age=3600"
        return response

    @app.get("/tiles/coverage/<int:z>/<int:x>/<int:y>.png")
    def ahp_coverage_tile(z: int, x: int, y: int):
        if z < 5 or z > 15 or x < 0 or y < 0 or x >= 2**z or y >= 2**z:
            return jsonify({"error": "Invalid web-map tile coordinates."}), 400
        if not ahp_raster_path.is_file() or state_geom is None:
            return jsonify({"error": "The local AHP coverage sources are not available."}), 404
        try:
            from .tiles import render_ahp_coverage_tile
            png=render_ahp_coverage_tile(str(ahp_raster_path.resolve()),z,x,y,state_geom.wkb)
        except (ImportError,OSError,ValueError,RuntimeError):
            return jsonify({"error": "The AHP coverage tile could not be rendered."}), 503
        response=Response(png,mimetype="image/png");response.headers["Cache-Control"]="public, max-age=3600";return response

    @app.get("/api/road-exposure")
    def road_exposure():
        if not road_exposure_index_path.is_file():
            return jsonify({"error": "Road exposure layer is unavailable: local OSM road summaries have not been generated from the provisional AHP raster."}), 404
        bounds = state_geom.bounds if state_geom is not None else None
        try:
            if request.args.get("bbox"):
                values = [float(part) for part in request.args["bbox"].split(",")]
                if len(values) != 4 or not all(map(lambda v: v == v and abs(v) < float("inf"), values)):
                    raise ValueError
                west, south, east, north = values
            elif bounds:
                west, south, east, north = bounds
            else:
                raise ValueError
            if west >= east or south >= north or west < -180 or east > 180 or south < -90 or north > 90:
                raise ValueError
        except (TypeError, ValueError):
            return jsonify({"error": "Provide bbox=west,south,east,north in longitude/latitude."}), 400
        import sqlite3
        try:
            with sqlite3.connect(f"file:{road_exposure_index_path.resolve().as_posix()}?mode=ro", uri=True, timeout=5) as con:
                rows = con.execute(
                    "SELECT f.json FROM feature_bounds b JOIN features f ON f.id=b.id "
                    "WHERE b.max_lon>=? AND b.min_lon<=? AND b.max_lat>=? AND b.min_lat<=? LIMIT 2001",
                    (west, east, south, north),
                ).fetchall()
            truncated = len(rows) > 2000
            features = [json.loads(row[0]) for row in rows[:2000]]
            return jsonify({"type": "FeatureCollection", "features": features, "truncated": truncated, "limit": 2000,
                            "method": "length-weighted provisional AHP overlap; unknown coverage is reported separately",
                            "status": "research visualization only; not calibrated road risk or a safety warning"})
        except (OSError, sqlite3.Error, ValueError):
            return jsonify({"error": "The local road exposure index could not be read."}), 503

    @app.get("/api/boundaries")
    def boundaries():
        if not state_fc or not districts_fc:
            return jsonify({"error": "Boundary data has not been acquired locally."}), 503
        return jsonify({"state": state_fc, "districts": districts_fc})

    @app.get("/api/analytics")
    def analytics():
        if not districts_fc:
            return jsonify({"error": "District boundaries are not available."}), 503
        counts = {}
        for feature in (inventory_fc or {}).get("features", []):
            district = feature.get("properties", {}).get("district")
            if district:
                counts[district] = counts.get(district, 0) + 1
        return jsonify({
            "metric": "catalog point records after exact source-ID/date/coordinate de-duplication",
            "is_hazard_score": False,
            "is_complete_inventory": False,
            "records": sum(counts.values()),
            "districts": [
                {"name": f["properties"].get("district_name"), "catalog_record_count": counts.get(f["properties"].get("district_name"), 0)}
                for f in districts_fc["features"]
            ],
            "limitations": ["Catalog coverage is incomplete and biased.", "Counts are not relative district hazard or incidence.", "No statewide susceptibility score is available."],
        })

    @app.get("/api/accident-statistics")
    def accident_statistics():
        """Serve district aggregates only; they are never attached to road edges."""
        year_text = request.args.get("year", "2024")
        if year_text not in {"2023", "2024"}:
            return jsonify({"error": "Choose an available year (2023 or 2024).", "code": "invalid_year"}), 400
        if not accident_stats_path.is_file():
            return jsonify({
                "available": False,
                "error": "District accident statistics are not in this workspace. Obtain the official Transport Department yearbook and clear its reuse terms before adding the local table.",
                "code": "accident_data_unavailable",
            }), 404
        try:
            with accident_stats_path.open(encoding="utf-8-sig", newline="") as stream:
                rows = [row for row in csv.DictReader(stream) if row.get("year") == year_text]
            districts = [{
                "district": row["district"],
                "accidents": int(row["accidents"]),
                "killed": int(row["killed"]),
                "injured": int(row["injured"]),
                "source_pdf_page": row.get("source_pdf_page"),
            } for row in rows]
            if len(districts) != 13:
                raise ValueError("Expected 13 district rows for the selected year")
            totals = {field: sum(row[field] for row in districts) for field in ("accidents", "killed", "injured")}
            expected = {"2023": {"accidents": 1691, "killed": 1054, "injured": 1488},
                        "2024": {"accidents": 1747, "killed": 1090, "injured": 1547}}[year_text]
            if totals != expected:
                raise ValueError("District totals do not match the yearbook totals")
            return jsonify({
                "available": True,
                "year": int(year_text),
                "scope": "district aggregates; not point events and not allocated to roads",
                "source": "Uttarakhand Road Safety Year Book 2023 & 2024, district summary maps/tables",
                "source_url": "https://transport.uk.gov.in/document-category/road-safety-accident-data/",
                "districts": districts,
                "totals": totals,
                "limitations": ["Aggregate counts describe reporting, not road-specific exposure or landslide risk.",
                                "No accident geometry or road-chainage crosswalk is provided.",
                                "Reuse terms for the yearbook extract require review before public redistribution."],
            })
        except (OSError, KeyError, TypeError, ValueError, csv.Error):
            return jsonify({"available": False, "error": "The local accident statistics table failed validation.", "code": "accident_data_invalid"}), 503

    @app.get("/api/research-diagnostics")
    def research_diagnostics():
        if not (ahp_manifest_path.is_file() and ahp_evaluation_path.is_file() and predictor_screening_path.is_file() and predictor_catalog_path.is_file()):
            return jsonify({"available": False, "message": "Local AHP and predictor-screening reports have not been generated in this workspace."}), 404
        try:
            ahp = json.loads(ahp_manifest_path.read_text(encoding="utf-8"))
            evaluation = json.loads(ahp_evaluation_path.read_text(encoding="utf-8"))
            screening = json.loads(predictor_screening_path.read_text(encoding="utf-8"))
            catalog = json.loads(predictor_catalog_path.read_text(encoding="utf-8"))
            coverage = json.loads(predictor_coverage_path.read_text(encoding="utf-8")) if predictor_coverage_path.is_file() else None
            district_statistics = []
            if ahp_district_stats_path.is_file():
                with ahp_district_stats_path.open(encoding="utf-8", newline="") as stream:
                    district_statistics = list(csv.DictReader(stream))
            coordinate_uncertainty = []
            if coordinate_uncertainty_path.is_file():
                with coordinate_uncertainty_path.open(encoding="utf-8", newline="") as stream:
                    coordinate_uncertainty = list(csv.DictReader(stream))
            threshold_comparison = []
            if threshold_comparison_path.is_file():
                with threshold_comparison_path.open(encoding="utf-8", newline="") as stream:
                    threshold_comparison = list(csv.DictReader(stream))
            return jsonify({
                "available": True,
                "validated": False,
                "ahp": {
                    "status": ahp.get("model_status"),
                    "factors": [{"name": item.get("factor"), "weight": item.get("local_normalized_weight")} for item in ahp.get("included_factors", [])],
                    "source_weight_sum": evaluation.get("source_study_weight_sum_for_eight_included_factors"),
                    "sample_count": evaluation.get("sample", {}).get("count"),
                    "reconstruction_max_abs_error": evaluation.get("sample", {}).get("max_abs_difference_reconstructed_index"),
                    "sensitivity": evaluation.get("leave_one_factor_out", []),
                    "classification_comparison": evaluation.get("classification_comparison", []),
                    "inventory_background": evaluation.get("inventory_background"),
                    "limitations": evaluation.get("limitations", []),
                },
                "feature_screening": {
                    "sample_cells": screening.get("sample_cells"),
                    "vif": screening.get("vif", {}),
                    "predictors": screening.get("predictors", []),
                    "pearson": screening.get("pearson", []),
                    "spearman": screening.get("spearman", []),
                    "pairwise_discretized_mutual_information_nats": screening.get("pairwise_discretized_mutual_information_nats", []),
                    "high_correlation_pairs": screening.get("high_spearman_pairs_abs_0_85_or_more", []),
                    "scope_warning": screening.get("scope_warning"),
                    "supervised_selection": screening.get("supervised_selection"),
                    "limitations": screening.get("limitations", []),
                },
                "predictor_catalog": catalog,
                "coverage": coverage,
                "district_susceptibility_statistics": district_statistics,
                "coordinate_uncertainty_sensitivity": coordinate_uncertainty,
                "classification_threshold_comparison": threshold_comparison,
                "ml": {
                    "trained": False,
                    "reason": "The higher-quality inventory contains 41 report-based candidate presences in 13 spatial blocks and seven districts, without verified stable/event-free labels or sufficiently independent spatial validation folds.",
                    "metrics": None,
                    "feature_importance": None,
                },
            })
        except (OSError, ValueError, TypeError):
            return jsonify({"available": False, "message": "A local research diagnostic manifest is invalid."}), 503

    @app.get("/api/search")
    def search():
        if state_geom is None or districts_fc is None:
            return jsonify({"error": "Boundary data is unavailable."}), 503
        query = (request.args.get("q") or "").strip()[:120]
        if len(query) < 2:
            return jsonify({"error": "Enter at least two characters."}), 400
        for feature in districts_fc["features"]:
            props = feature.get("properties", {})
            name = str(props.get("district_name") or props.get("name") or "")
            if query.casefold() == name.casefold():
                point = shape(feature["geometry"]).representative_point()
                return jsonify({"results": [{"label": f"{name} district", "lat": point.y, "lon": point.x, "kind": "district"}]})
        local_matches = []
        query_folded = query.casefold()
        for feature in (places_fc or {}).get("features", []):
            props = feature.get("properties", {})
            names = [props.get("name"), props.get("name:en"), props.get("official_name")]
            names.extend(str(props.get("alt_name", "")).split(";"))
            names = [str(name).strip() for name in names if name and str(name).strip()]
            matches = [name.casefold() for name in names]
            if not matches or not any(query_folded == name or query_folded in name for name in matches):
                continue
            try:
                lon, lat = map(float, feature["geometry"]["coordinates"][:2])
            except (KeyError, TypeError, ValueError):
                continue
            if not state_geom.covers(Point(lon, lat)):
                continue
            exact = any(query_folded == name for name in matches)
            label_name = str(props.get("name:en") or props.get("name") or names[0])
            local_matches.append((0 if exact else 1, label_name.casefold(), {
                "label": f"{label_name} ({props.get('place', 'mapped place')})",
                "lat": lat,
                "lon": lon,
                "kind": "place",
            }))
        if local_matches:
            local_matches.sort(key=lambda item: (item[0], item[1]))
            results = []
            seen = set()
            for _, _, item in local_matches:
                coordinate_key = (round(item["lat"], 6), round(item["lon"], 6))
                if coordinate_key in seen:
                    continue
                seen.add(coordinate_key)
                results.append(item)
                if len(results) == 5:
                    break
            return jsonify({"results": results, "message": None})
        bounds = state_geom.bounds
        params = {
            "q": query,
            "format": "jsonv2",
            "limit": 5,
            "countrycodes": "in",
            "viewbox": f"{bounds[0]},{bounds[3]},{bounds[2]},{bounds[1]}",
            "bounded": 1,
        }
        with geocode_lock:
            wait = 1.05 - (time.monotonic() - last_geocode[0])
            if wait > 0:
                time.sleep(wait)
            last_geocode[0] = time.monotonic()
        try:
            response = requests.get(NOMINATIM_URL, params=params, headers={"User-Agent": NOMINATIM_USER_AGENT}, timeout=(5, 12))
            response.raise_for_status()
            candidates = response.json()
        except requests.RequestException:
            return jsonify({"error": "Location search service is temporarily unavailable. Try again when connected."}), 503
        results = []
        for item in candidates:
            try:
                lat, lon = float(item["lat"]), float(item["lon"])
            except (KeyError, TypeError, ValueError):
                continue
            if state_geom.covers(Point(lon, lat)):
                results.append({"label": item.get("display_name", query), "lat": lat, "lon": lon, "kind": "place"})
        account_store = app.extensions.get("safeyatra_accounts") or {}
        if results and session.get("user_id") and account_store.get("record_search"):
            account_store["record_search"](query, session["user_id"])
        return jsonify({"results": results, "message": None if results else "No result in Uttarakhand. Search is limited to the state boundary."})

    @app.post("/api/route")
    def route():
        nonlocal engine
        if state_geom is None:
            return jsonify({"error": "Boundary data is unavailable."}), 503
        payload = request.get_json(silent=True) or {}
        try:
            start = (float(payload["start"]["lon"]), float(payload["start"]["lat"]))
            end = (float(payload["end"]["lon"]), float(payload["end"]["lat"]))
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "Provide valid start and end longitude/latitude coordinates."}), 400
        if not state_geom.covers(Point(*start)) or not state_geom.covers(Point(*end)):
            return jsonify({"error": "Both route endpoints must be inside Uttarakhand.", "code": "outside_state"}), 422
        if not graph_path.exists() or not nodes_path.exists():
            return jsonify({"error": "The local OSM shortest-distance graph has not been built yet.", "code": "route_graph_unavailable"}), 503
        if not route_semaphore.acquire(blocking=False):
            return jsonify({"error": "The route engine is busy. Retry shortly.", "code": "route_engine_busy"}), 429
        try:
            with engine_init_lock:
                if engine is None:
                    engine = CompactRouteEngine(graph_path, nodes_path, route_edge_classes_path)
            try:
                exposure_preference = float(payload.get("exposure_preference", 2.0))
            except (TypeError, ValueError):
                return jsonify({"error": "Exposure preference must be a number from 0 to 5.", "code": "invalid_exposure_preference"}), 400
            route_options = engine.compare_routes(start, end, exposure_preference)
            result = route_options[0][1]
        except ValueError as exc:
            return jsonify({"error": str(exc), "code": "invalid_location"}), 422
        except LookupError as exc:
            return jsonify({"error": str(exc), "code": "disconnected_roads"}), 422
        finally:
            route_semaphore.release()
        shortest_result = route_options[0][1]
        candidate_result = route_options[1][1] if len(route_options) > 1 else None
        candidate_is_lower, comparison_note = (
            exposure_comparison(shortest_result, candidate_result)
            if candidate_result is not None else (False, "No distinct AHP-weighted route was found.")
        )
        routes = [{
            "id": route_id,
            "label": "Shortest mapped-road distance" if route_id == "shortest" else (
                "Lower mapped AHP-class overlap (experimental)" if candidate_is_lower
                else "AHP-weighted candidate (comparison inconclusive)"
            ),
            "geometry": {"type": "LineString", "coordinates": route.coordinates},
            "distance_m": route.distance_m,
            "start_snap_m": route.start_snap_m,
            "end_snap_m": route.end_snap_m,
            "traversed_nodes": route.traversed_nodes,
            "mapped_coverage_pct": route.mapped_coverage_pct,
            "mean_relative_class": route.mean_relative_class,
            "high_very_high_pct": route.high_very_high_pct,
            "unknown_distance_m": route.unknown_distance_m,
            "comparison_note": comparison_note if route_id != "shortest" else None,
        } for route_id, route in route_options]
        return jsonify({
            "geometry": {"type": "LineString", "coordinates": result.coordinates},
            "distance_m": result.distance_m,
            "start_snap_m": result.start_snap_m,
            "end_snap_m": result.end_snap_m,
            "traversed_nodes": result.traversed_nodes,
            "method": "shortest distance on locally acquired OSM drivable-road topology",
            "routes": routes,
            "exposure_comparison": ({
                "status": "not_available_in_public_profile",
                "note": "Hazard and exposure layers are deliberately excluded from the OSM-only public profile.",
            } if deployment_profile == "public-osm" else {
                "candidate_is_lower_mapped_exposure": candidate_is_lower,
                "minimum_mapped_coverage_pct": MIN_MAPPED_COVERAGE_FOR_COMPARISON,
                "maximum_coverage_difference_percentage_points": MAX_COVERAGE_DIFFERENCE_PP,
                "status": "comparable_and_lower" if candidate_is_lower else ("inconclusive" if candidate_result is not None else "no_distinct_candidate"),
                "note": comparison_note,
                "thresholds_are_reporting_safeguards_not_validation_cutoffs": True,
            }),
            "exposure_preference": exposure_preference,
            "exposure_method": None if deployment_profile == "public-osm" else "experimental distance multiplied by (1 + preference × (class−1)/4) for mapped edges; unknown edges receive distance-only cost and remain unknown in coverage metrics",
            "alternatives_message": ("Exposure comparison is not available in this public OSM-only profile." if deployment_profile == "public-osm" else ("No distinct AHP-weighted route exists for these endpoints." if len(routes) == 1 and route_edge_classes_path.is_file() else None)),
            "safety_claim": None,
        })

    return app
