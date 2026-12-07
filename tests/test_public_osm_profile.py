import json

import pytest

from safeyatra.web import create_app


def test_public_profile_build_downloads_pbf_before_extracting_boundaries():
    from scripts.build_public_osm_profile import build_commands

    commands = build_commands()
    assert commands[0][1:] == ["scripts/extract_osm_roads.py", "--download-only"]
    assert commands[1][1:] == ["scripts/extract_osm_admin_public.py"]
    assert commands[2][1:] == ["scripts/extract_osm_roads.py"]
    assert commands[3][1:] == ["scripts/build_uttarakhand_routing_graph.py"]


def test_render_blueprint_installs_src_package_and_uses_filtered_branch():
    from pathlib import Path

    blueprint = (Path(__file__).resolve().parents[1] / "render.yaml").read_text(encoding="utf-8")
    assert "branch: release/public-osm" in blueprint
    assert "pip install -e ." in blueprint
    assert "key: DATABASE_URL\n        sync: false" in blueprint


def test_geofabrik_redirect_is_upgraded_to_allowlisted_https_url():
    from scripts.extract_osm_roads import secure_geofabrik_url

    assert secure_geofabrik_url(
        "http://download.geofabrik.de/asia/india/central-zone/central-zone-261206.osm.pbf"
    ) == "https://download.geofabrik.de/asia/india/central-zone/central-zone-261206.osm.pbf"
    with pytest.raises(RuntimeError, match="not allowlisted"):
        secure_geofabrik_url("http://example.invalid/central-zone-261206.osm.pbf")


def test_public_builder_removes_created_temp_files_but_preserves_existing_inputs(tmp_path):
    from scripts.build_public_osm_profile import cleanup_created_path

    generated_file = tmp_path / "created-index"
    generated_file.write_text("temporary")
    cleanup_created_path(generated_file, existed_before_build=False)
    assert not generated_file.exists()

    generated_dir = tmp_path / "created-download-parts"
    generated_dir.mkdir()
    (generated_dir / "part").write_text("temporary")
    cleanup_created_path(generated_dir, existed_before_build=False)
    assert not generated_dir.exists()

    existing_file = tmp_path / "developer-input"
    existing_file.write_text("keep")
    cleanup_created_path(existing_file, existed_before_build=True)
    assert existing_file.read_text() == "keep"


def _profile_root(tmp_path):
    processed = tmp_path / "data/processed"
    processed.mkdir(parents=True)
    state_geometry = {"type": "Polygon", "coordinates": [[[78, 29], [80, 29], [80, 31], [78, 31], [78, 29]]]}
    district_geometry = {"type": "Polygon", "coordinates": [[[78.1, 29.1], [79, 29.1], [79, 30], [78.1, 30], [78.1, 29.1]]]}
    (processed / "uttarakhand_state.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": "Uttarakhand"}, "geometry": state_geometry}]}))
    (processed / "uttarakhand_districts.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": "Sample District", "district_name": "Sample District"}, "geometry": district_geometry}]}))
    return tmp_path


def test_public_osm_profile_only_serves_limited_route_shell(tmp_path, monkeypatch):
    monkeypatch.setenv("SAFETYATRA_PROFILE", "public-osm")
    app = create_app(_profile_root(tmp_path), secret_key="test-public-profile")
    client = app.test_client()
    home = client.get("/")
    assert home.status_code == 200
    assert b"Route information only" in home.data
    assert b"AHP" not in home.data
    assert b"Road accident statistics" not in home.data
    health = client.get("/api/health").get_json()
    assert health["data_scope"].startswith("OSM-only public route profile")
    assert health["boundary_source"].startswith("OpenStreetMap ODbL")
    assert health["provisional_ahp_layer_available"] is False
    assert client.get("/api/search?q=Sample%20District").get_json()["results"][0]["kind"] == "district"
    assert client.get("/api/osm-assets").get_json()["available"] is False
    worker = client.get("/service-worker.js")
    assert worker.status_code == 200
    assert b"/static/public-app.js" in worker.data
    assert b"/static/app.js" not in worker.data
    assert b"/api/analytics" not in worker.data


def test_public_osm_profile_exposes_only_allowlisted_odbl_downloads(tmp_path, monkeypatch):
    monkeypatch.setenv("SAFETYATRA_PROFILE", "public-osm")
    root = _profile_root(tmp_path)
    (root / "ODBL-NOTICE.txt").write_text("© OpenStreetMap contributors; ODbL 1.0")
    app = create_app(root, secret_key="test-public-download")
    client = app.test_client()
    manifest = client.get("/api/osm-assets").get_json()
    assert manifest["available"] is False  # all graph/road source files are required
    assert client.get("/download/osm/../../.env").status_code == 404
    assert client.get("/download/osm/odbl_notice").status_code == 200


def test_production_refuses_ephemeral_secret_key(monkeypatch):
    monkeypatch.setenv("FLASK_ENV", "production")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError, match="SECRET_KEY must be securely configured"):
        create_app(secret_key=None)


def test_osm_only_route_api_uses_real_public_graph_when_built(monkeypatch):
    import json
    from pathlib import Path
    from shapely.geometry import Point, shape

    root = Path(__file__).resolve().parents[1] / "data/external/public-osm"
    if not (root / "data/processed/uttarakhand_osm_route_graph.npz").is_file():
        pytest.skip("The separate OSM-only public graph is built by the local asset preparation command.")
    monkeypatch.setenv("SAFETYATRA_PROFILE", "public-osm")
    app = create_app(root, secret_key="test-osm-route")
    response = app.test_client().post("/api/route", json={
        "start": {"lon": 79.2899889, "lat": 30.0546199},
        "end": {"lon": 79.2170691, "lat": 30.259647},
    })
    assert response.status_code == 200
    result = response.get_json()
    assert len(result["routes"]) == 1
    assert result["routes"][0]["id"] == "shortest"
    assert result["routes"][0]["distance_m"] > 0
    state = shape(json.loads((root / "data/processed/uttarakhand_state.geojson").read_text())["features"][0]["geometry"])
    assert all(state.covers(Point(coordinate)) for coordinate in result["geometry"]["coordinates"])
