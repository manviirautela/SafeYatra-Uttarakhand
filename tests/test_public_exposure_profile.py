from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from safeyatra.web import create_app


def _profile_root(tmp_path):
    processed = tmp_path / "data/processed"
    processed.mkdir(parents=True)
    state = {"type": "Polygon", "coordinates": [[[78, 29], [80, 29], [80, 31], [78, 31], [78, 29]]]}
    district = {"type": "Polygon", "coordinates": [[[78.1, 29.1], [79, 29.1], [79, 30], [78.1, 30], [78.1, 29.1]]]}
    (processed / "uttarakhand_state.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": "Uttarakhand"}, "geometry": state}]}))
    (processed / "uttarakhand_districts.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": "Sample", "district_name": "Sample"}, "geometry": district}]}))
    return tmp_path


def test_public_exposure_profile_uses_sanitized_shell_and_excludes_unlicensed_research(monkeypatch, tmp_path):
    monkeypatch.setenv("SAFETYATRA_PROFILE", "public-exposure")
    client = create_app(_profile_root(tmp_path), secret_key="public-exposure-test").test_client()
    page = client.get("/")
    assert page.status_code == 200
    assert b'id="directions-panel"' in page.data
    assert b"about mapped exposure" in page.data.lower()
    assert b"NASA historical reports" not in page.data
    assert b"Road accident statistics" not in page.data
    assert b"Optional account sync" not in page.data
    worker = client.get("/service-worker.js").get_data(as_text=True)
    assert "public-exposure.js" in worker
    assert "public-app.js" not in worker
    assert "/api/osm-assets" not in worker
    # Tile paths are deliberately excluded from fetch handling/cache storage;
    # the worker contains a guard for them, so test the allowlist instead of
    # asserting the path string is absent from the worker source.
    assert "const OFFLINE_DATA = ['/api/boundaries']" in worker
    health = client.get("/api/health").get_json()
    assert health["publication_status"] == "release_candidate"
    assert health["data_scope"].startswith("Provisional terrain-only")
    assert health["boundary_source"].startswith("geoBoundaries India ADM1")
    assert client.get("/api/historical-landslides").status_code == 404
    assert client.get("/api/accident-statistics").status_code == 404


def test_candidate_pairwise_weights_are_new_consistent_and_not_reused_eight_factor_weights():
    from scripts.build_geoboundaries_ahp import FACTORS, PAIRWISE

    weights = np.exp(np.mean(np.log(PAIRWISE), axis=1))
    weights /= weights.sum()
    assert len(FACTORS) == 3
    assert [factor["name"] for factor in FACTORS] == ["Slope", "Elevation", "Slope aspect"]
    assert np.allclose(PAIRWISE @ weights, 3 * weights)
    assert weights == pytest.approx([2 / 3, 2 / 9, 1 / 9])


def test_candidate_aspect_classing_preserves_flat_pixels_as_a_real_evidence_class():
    from scripts.build_geoboundaries_ahp import FACTORS, _factor_indices, _evidence

    aspect = next(item for item in FACTORS if item.get("aspect"))
    indices = _factor_indices(np.asarray([-1.0, 0.0, 23.0, 359.0], dtype=np.float32), aspect)
    assert indices.tolist() == [0, 1, 2, 9]
    assert len(_evidence()[2]) == 10


def test_generated_candidate_raster_has_thirteen_districts_and_excludes_research_comparison(monkeypatch):
    root = Path(__file__).resolve().parents[1] / "data/external/public-exposure-geoboundaries"
    manifest = root / "data_sources/terrain_only_ahp_manifest.json"
    classes = root / "data/processed/uttarakhand_ahp_terrain_only_classes_30m.tif"
    if not manifest.is_file() or not classes.is_file():
        pytest.skip("Run scripts/build_public_exposure_candidate.py to generate the release candidate.")
    import rasterio

    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert len(data["district_class_distributions"]) == 13
    assert data["research_model_comparison"]["included"] is False
    assert "Restricted research rasters" in data["research_model_comparison"]["reason"]
    assert data["factor_weights"]["Slope"] == pytest.approx(2 / 3)
    with rasterio.open(classes) as raster:
        assert raster.crs.to_epsg() == 32644
        assert raster.res == (30.0, 30.0)
        present = set(np.unique(raster.read(1))) - {0}
        assert present == {1, 2, 3, 4, 5}
    # The candidate API only exposes candidate distributions; the local
    # comparison with the restricted research raster remains private.
    monkeypatch.setenv("SAFETYATRA_PROFILE", "public-exposure")
    monkeypatch.chdir(root.parent)
    client = create_app(root.name, secret_key="candidate-allowlist-test").test_client()
    notices = client.get("/data-notices")
    assert notices.status_code == 200
    assert all(name in notices.data for name in (b"Copernicus", b"geoBoundaries", b"ODbL"))
    manifest = client.get("/download/exposure/boundary-manifest")
    assert manifest.status_code == 200
    info = client.get("/api/ahp").get_json()
    assert len(info["district_statistics"]) == 13
    tile = client.get("/tiles/ahp/9/368/210.png")
    assert tile.status_code == 200
    assert tile.mimetype == "image/png"
    assert tile.data.startswith(b"\x89PNG\r\n\x1a\n")
    assert all(not any(key.startswith("old_") for key in row) for row in info["district_statistics"])
    road_summary = client.get("/api/road-exposure-districts").get_json()
    assert road_summary["available"] is True
    assert len(road_summary["districts"]) == 13
    assert client.get("/api/historical-landslides").status_code == 404
    assert client.get("/api/accident-statistics").status_code == 404


def test_candidate_route_api_uses_recomputed_terrain_exposure(monkeypatch):
    root = Path(__file__).resolve().parents[1] / "data/external/public-exposure-geoboundaries"
    required = [
        root / "data/processed/uttarakhand_osm_route_graph.npz",
        root / "data/processed/uttarakhand_osm_route_nodes.npz",
        root / "data/processed/uttarakhand_route_edge_terrain_only_classes.npy",
    ]
    if not all(path.is_file() for path in required):
        pytest.skip("Run scripts/build_public_exposure_candidate.py to build release route exposure assets.")
    monkeypatch.setenv("SAFETYATRA_PROFILE", "public-exposure")
    client = create_app(root, secret_key="candidate-route-test").test_client()
    response = client.post("/api/route", json={
        "start": {"lon": 79.2899889, "lat": 30.0546199},
        "end": {"lon": 79.2170691, "lat": 30.2596470},
        "exposure_preference": 3,
    })
    assert response.status_code == 200
    result = response.get_json()
    assert result["routes"][0]["id"] == "shortest"
    assert result["routes"][0]["distance_m"] > 0
    assert result["exposure_method"]
    assert result["exposure_comparison"]["status"] in {"comparable_and_lower", "inconclusive", "no_distinct_candidate"}
    for route in result["routes"]:
        assert route["mapped_coverage_pct"] is None or 0 <= route["mapped_coverage_pct"] <= 100
        assert route["unknown_distance_m"] is None or route["unknown_distance_m"] >= 0
