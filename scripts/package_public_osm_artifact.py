"""Package the permitted prebuilt OSM runtime asset root for Render."""
from __future__ import annotations

import argparse
import hashlib
import json
import tarfile
from datetime import datetime, timezone
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--asset-root", type=Path, default=Path("data/external/public-osm"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-url", required=True)
    args = parser.parse_args()
    root = args.asset_root.resolve()
    if not (root / "data/processed/uttarakhand_state.geojson").is_file():
        raise FileNotFoundError(f"Missing OSM asset root: {root}")
    files = sorted(path for path in root.rglob("*") if path.is_file())
    if any("restricted" in path.name.lower() for path in files):
        raise RuntimeError("Refusing to package a file marked restricted.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(args.output, "w:gz") as bundle:
        for path in files:
            bundle.add(path, arcname=path.relative_to(root))
    manifest = {
        "source_url": args.source_url,
        "acquired_utc": datetime.now(timezone.utc).isoformat(),
        "artifact": str(args.output),
        "sha256": sha256(args.output),
        "bytes": args.output.stat().st_size,
        "file_count": len(files),
        "files": [{"path": str(path.relative_to(root)), "bytes": path.stat().st_size} for path in files],
        "license": "OpenStreetMap contributors, ODbL 1.0",
        "notice": "Keep ODBL-NOTICE.txt and source/version manifests with the runtime assets.",
    }
    manifest_path = args.output.with_suffix(args.output.suffix + ".manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2), flush=True)


if __name__ == "__main__":
    main()
