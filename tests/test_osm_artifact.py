import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from scripts.osm_artifact import ArtifactError, fetch_osm_artifact


def _archive(tmp_path: Path, payload: bytes = b"state") -> tuple[bytes, str]:
    path = tmp_path / "bundle.tar.gz"
    with tarfile.open(path, "w:gz") as bundle:
        info = tarfile.TarInfo("data/processed/uttarakhand_state.geojson")
        info.size = len(payload)
        bundle.addfile(info, io.BytesIO(payload))
    content = path.read_bytes()
    return content, hashlib.sha256(content).hexdigest()


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_artifact_download_and_atomic_install(tmp_path, monkeypatch):
    content, digest = _archive(tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: _Response(content))
    destination = tmp_path / "public-osm"
    result = fetch_osm_artifact(destination, "https://assets.example/osm.tar.gz", digest)
    assert result["sha256"] == digest
    assert (destination / "data/processed/uttarakhand_state.geojson").read_bytes() == b"state"
    assert not list(tmp_path.glob("*.staging-*"))


def test_checksum_mismatch_does_not_replace_existing_assets(tmp_path, monkeypatch):
    content, _ = _archive(tmp_path)
    destination = tmp_path / "public-osm"
    (destination / "data/processed").mkdir(parents=True)
    marker = destination / "data/processed/uttarakhand_state.geojson"
    marker.write_bytes(b"old")
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: _Response(content))
    with pytest.raises(ArtifactError, match="checksum mismatch"):
        fetch_osm_artifact(destination, "https://assets.example/osm.tar.gz", "0" * 64)
    assert marker.read_bytes() == b"old"


def test_temporary_network_failure_retries(tmp_path, monkeypatch):
    content, digest = _archive(tmp_path)
    attempts = {"count": 0}

    def open_url(*args, **kwargs):
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise OSError("temporary failure")
        return _Response(content)

    monkeypatch.setattr("urllib.request.urlopen", open_url)
    monkeypatch.setattr("scripts.osm_artifact.time.sleep", lambda _: None)
    fetch_osm_artifact(tmp_path / "public-osm", "https://assets.example/osm.tar.gz", digest)
    assert attempts["count"] == 3


def test_missing_configuration_is_actionable(tmp_path, monkeypatch):
    monkeypatch.delenv("OSM_ARTIFACT_URL", raising=False)
    monkeypatch.delenv("OSM_ARTIFACT_SHA256", raising=False)
    with pytest.raises(ArtifactError, match="OSM_ARTIFACT_URL and OSM_ARTIFACT_SHA256"):
        fetch_osm_artifact(tmp_path / "public-osm")


def test_corrupt_archive_is_rejected_atomically(tmp_path, monkeypatch):
    content = b"not a tar archive"
    digest = hashlib.sha256(content).hexdigest()
    destination = tmp_path / "public-osm"
    with pytest.raises(ArtifactError, match="extract OSM artifact"):
        monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: _Response(content))
        fetch_osm_artifact(destination, "https://assets.example/osm.tar.gz", digest)
    assert not destination.exists()
