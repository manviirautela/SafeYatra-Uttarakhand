"""Install the repository-pinned public exposure snapshot without downloads."""
import tempfile
from pathlib import Path

from osm_artifact import ArtifactError, install_archive_parts, install_osm_parts, publish_directory, sha256
from package_exposure_snapshot import ADM1, ADM1_SHA256, RUNTIME_FILES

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
        publish_directory(runtime, destination)
