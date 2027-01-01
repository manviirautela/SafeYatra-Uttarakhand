"""Package the audited navigation refresh as ordinary, checksummed Git parts."""
import argparse
import gzip
import json
from pathlib import Path
import re
import tarfile
import tempfile

from osm_artifact import sha256

STEM = "uttarakhand-navigation.tar.gz"
NAVIGATION_FILES = (
    "data/processed/uttarakhand_osm_gazetteer.sqlite",
    "data/processed/uttarakhand_osm_route_graph.npz",
    "data/processed/uttarakhand_osm_route_nodes.npz",
    "data/processed/uttarakhand_route_edge_terrain_only_classes.npy",
    "data_sources/uttarakhand_osm_gazetteer.json",
    "data_sources/uttarakhand_routing_graph_manifest.json",
    "data_sources/uttarakhand_road_exposure_terrain_only_manifest.json",
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output) as temporary:
        path = Path(temporary) / STEM
        with path.open("wb") as output, gzip.GzipFile(filename="", mode="wb", fileobj=output, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w|") as archive:
                for name in sorted(NAVIGATION_FILES):
                    source = args.profile / name
                    if not source.is_file() or source.is_symlink():
                        parser.error(f"Missing regular input: {source}")
                    info = tarfile.TarInfo(name)
                    info.size = source.stat().st_size
                    info.mode = 0o644
                    with source.open("rb") as stream:
                        archive.addfile(info, stream)
        parts = []
        with path.open("rb") as stream:
            for index, block in enumerate(iter(lambda: stream.read(19_000_000), b"")):
                suffix = chr(97 + index // 26) + chr(97 + index % 26)
                part = f"{STEM}.part-{suffix}"
                with (args.output / part).open("xb") as output:
                    output.write(block)
                parts.append(part)
        package = {"sha256": sha256(path), "bytes": path.stat().st_size, "parts": parts}
    args.manifest.write_text(json.dumps(package, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(package))


def load_manifest(path: Path):
    manifest = json.loads(path.read_text(encoding="utf-8"))
    parts = manifest["parts"]
    if (not parts or sorted(set(parts)) != parts
            or not all(re.fullmatch(r"uttarakhand-navigation\.tar\.gz\.part-[a-z]{2}", name) for name in parts)
            or not re.fullmatch(r"[0-9a-f]{64}", manifest["sha256"])):
        raise ValueError("Invalid navigation snapshot manifest.")
    return parts, manifest["sha256"]


if __name__ == "__main__":
    main()
