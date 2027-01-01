"""Package only the reviewed public-exposure runtime and pinned ADM1 input."""
import argparse
import gzip
import hashlib
import tarfile
from pathlib import Path

from osm_artifact import sha256

ADM1 = "sources/geoBoundaries-IND-ADM1.geojson"
ADM1_SHA256 = "dd6318049544f0d13df2c66a53698e98be4f8b08c13916cce31933cf08dd4c40"
RUNTIME_FILES = (
    "data/processed/uttarakhand_state.geojson",
    "data/processed/uttarakhand_districts.geojson",
    "data/processed/uttarakhand_ahp_terrain_only_classes_30m.tif",
    "data/processed/uttarakhand_route_edge_terrain_only_classes.npy",
    "data/processed/uttarakhand_road_exposure_terrain_only.sqlite",
    "data_sources/geoboundaries_boundary_manifest.json",
    "data_sources/copdem_tiles_manifest.json",
    "data_sources/terrain_geoboundaries_manifest.json",
    "data_sources/terrain_only_ahp_manifest.json",
    "data_sources/ahp_class_rating_evidence.csv",
    "data_sources/uttarakhand_road_exposure_terrain_only_manifest.json",
    "reports/district_terrain_only_classes.csv",
    "ODBL-NOTICE.txt",
    "PUBLIC-DATA-NOTICES.txt",
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("adm1", type=Path)
    parser.add_argument("osm_archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if sha256(args.adm1) != ADM1_SHA256:
        parser.error("ADM1 does not match the reviewed input.")
    with tarfile.open(args.osm_archive, "r:gz") as osm:
        for name in ("uttarakhand_osm_route_graph.npz", "uttarakhand_osm_route_nodes.npz",
                     "uttarakhand_osm_road_ways.geojson"):
            relative = f"data/processed/{name}"
            with osm.extractfile(relative) as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != sha256(args.profile / relative):
                    parser.error(f"Public exposure input graph differs from pinned OSM: {name}")

    with args.output.open("xb") as output, gzip.GzipFile(filename="", mode="wb", fileobj=output, mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w|") as archive:
            files = [(args.profile / name, name) for name in RUNTIME_FILES] + [(args.adm1, ADM1)]
            for path, name in sorted(files, key=lambda pair: pair[1]):
                if not path.is_file() or path.is_symlink():
                    parser.error(f"Missing regular input: {path}")
                info = tarfile.TarInfo(name)
                info.size = path.stat().st_size
                info.mode = 0o644
                with path.open("rb") as source:
                    archive.addfile(info, source)
    print(sha256(args.output), args.output.stat().st_size)


if __name__ == "__main__":
    main()
