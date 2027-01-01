"""Install the repository-pinned public exposure snapshot without downloads."""
import tempfile
from pathlib import Path

from osm_artifact import ArtifactError, install_archive_parts, install_osm_parts, publish_directory, sha256
from package_exposure_snapshot import ADM1, ADM1_SHA256, RUNTIME_FILES
from package_navigation_snapshot import NAVIGATION_FILES, load_manifest

EXPOSURE_SHA256 = "f038537e34d62998e052c002ad78c51b7ec6af5a8efecab76f95fbe07c14010f"
OSM_FILES = (
    "data/processed/uttarakhand_osm_road_ways.geojson",
    "data/processed/uttarakhand_osm_route_graph.npz",
    "data/processed/uttarakhand_osm_route_nodes.npz",
    "data_sources/osm_public_boundaries_manifest.json",
    "data_sources/osm_roads_manifest.json",
    "data_sources/uttarakhand_routing_graph_manifest.json",
)


def install_public_exposure(parts_dir: Path, destination: Path) -> None:
    parts = [parts_dir / f"uttarakhand-public-exposure.tar.gz.part-a{suffix}" for suffix in "abc"]
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="public-exposure-", dir=destination.parent) as temporary:
        staging = Path(temporary)
        osm = staging / "osm"
        runtime = staging / "runtime"
        install_osm_parts(parts_dir, osm)
        install_archive_parts(parts, runtime, EXPOSURE_SHA256, "public exposure")
        missing = [name for name in (*RUNTIME_FILES, ADM1) if not (runtime / name).is_file()]
        missing += [name for name in OSM_FILES if not (osm / name).is_file()]
        if missing:
            raise ArtifactError(f"Missing pinned runtime files: {', '.join(missing)}")
        if sha256(runtime / ADM1) != ADM1_SHA256:
            raise ArtifactError("Packaged geoBoundaries ADM1 does not match its original pinned SHA-256.")
        for name in OSM_FILES:
            (osm / name).replace(runtime / name)
        manifest = parts_dir.parent / "data_sources/uttarakhand_navigation_snapshot.json"
        nav_parts, nav_digest = load_manifest(manifest)
        navigation = staging / "navigation"
        install_archive_parts([parts_dir / name for name in nav_parts], navigation,
                              nav_digest, "navigation", required=NAVIGATION_FILES)
        for name in NAVIGATION_FILES:
            (navigation / name).replace(runtime / name)
        with (runtime / "PUBLIC-DATA-NOTICES.txt").open("a", encoding="utf-8") as notice:
            notice.write(
                "\nSearch locations and the refreshed directed graph are derived from © OpenStreetMap contributors, "
                "distributed under ODbL 1.0. Download the gazetteer, graph and provenance from /api/osm-assets.\n"
            )
        publish_directory(runtime, destination)
