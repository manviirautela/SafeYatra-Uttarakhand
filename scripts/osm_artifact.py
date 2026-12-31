"""Download and atomically install a prebuilt OSM runtime asset archive."""
from __future__ import annotations

import hashlib
import os
import shutil
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


class ArtifactError(RuntimeError):
    """Raised when a configured OSM artifact cannot be verified or installed."""


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_member(root: Path, member: tarfile.TarInfo) -> Path:
    target = (root / member.name).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError as exc:
        raise ArtifactError(f"Artifact contains an unsafe path: {member.name}") from exc
    if member.issym() or member.islnk():
        raise ArtifactError(f"Artifact contains an unsupported link: {member.name}")
    return target


def _extract_atomically(archive: Path, destination: Path) -> None:
    parent = destination.parent
    staging = Path(tempfile.mkdtemp(prefix=f"{destination.name}.staging-", dir=parent))
    try:
        with tarfile.open(archive, mode="r:gz") as bundle:
            members = bundle.getmembers()
            for member in members:
                _safe_member(staging, member)
            try:
                bundle.extractall(staging, filter="data")
            except TypeError:  # Python < 3.12
                bundle.extractall(staging)
        if not (staging / "data/processed/uttarakhand_state.geojson").is_file():
            raise ArtifactError("Artifact is missing data/processed/uttarakhand_state.geojson")
        if destination.exists():
            backup = destination.with_name(f"{destination.name}.previous")
            if backup.exists():
                shutil.rmtree(backup)
            destination.replace(backup)
        staging.replace(destination)
    except (tarfile.TarError, OSError) as error:
        shutil.rmtree(staging, ignore_errors=True)
        raise ArtifactError(f"Unable to extract OSM artifact: {error}") from error
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def fetch_osm_artifact(destination: Path, url: str | None = None, expected_sha256: str | None = None, *, retries: int = 4) -> dict:
    """Fetch a tar.gz artifact, verify it, then replace ``destination`` atomically."""
    url = (url or os.environ.get("OSM_ARTIFACT_URL", "")).strip()
    expected = (expected_sha256 or os.environ.get("OSM_ARTIFACT_SHA256", "")).strip().lower()
    if not url or not expected:
        raise ArtifactError("OSM_ARTIFACT_URL and OSM_ARTIFACT_SHA256 are required for the Render artifact build.")
    if not url.lower().startswith("https://"):
        raise ArtifactError("OSM_ARTIFACT_URL must use HTTPS.")
    if len(expected) != 64 or any(char not in "0123456789abcdef" for char in expected):
        raise ArtifactError("OSM_ARTIFACT_SHA256 must be a 64-character hexadecimal SHA-256 digest.")

    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="safeyatra-osm-artifact-", dir=destination.parent) as temp_dir:
        archive = Path(temp_dir) / "osm-assets.tar.gz.part"
        request = urllib.request.Request(url, headers={"User-Agent": "SafeYatra-Uttarakhand artifact builder/1.0"})
        last_error: Exception | None = None
        for attempt in range(retries):
            try:
                with urllib.request.urlopen(request, timeout=120) as response, archive.open("wb") as output:
                    shutil.copyfileobj(response, output, length=1024 * 1024)
                break
            except (OSError, urllib.error.URLError) as error:
                last_error = error
                archive.unlink(missing_ok=True)
                if attempt + 1 == retries:
                    raise ArtifactError(f"Unable to download OSM artifact after {retries} attempts: {error}") from error
                time.sleep(2**attempt)
        if last_error and not archive.is_file():
            raise ArtifactError(f"Unable to download OSM artifact: {last_error}") from last_error
        actual = sha256(archive)
        if actual != expected:
            raise ArtifactError(f"OSM artifact checksum mismatch. Expected {expected}, received {actual}.")
        _extract_atomically(archive, destination)
        return {"url": url, "sha256": actual, "destination": str(destination)}

