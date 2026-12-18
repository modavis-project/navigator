import hashlib
import json
from zipfile import ZipFile

import pytest
from flask import Flask

from navigator_app.historical_archive_package import (
    COLLECTIONS,
    MANIFEST_SCHEMA,
    package_edition,
    read_historical_archive_package,
)
from navigator_app.capability_health import CapabilityHealth


CREDIT = {
    "name": "Archive example", "url": "https://example.test/edition",
    "license": "CC BY 4.0", "licenseUrl": "https://creativecommons.org/licenses/by/4.0/",
}


def make_archive(folder, collection, edition):
    path = folder / f"{collection}-{edition}.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr(f"{edition}/source.json", json.dumps({"version": edition, "credit": CREDIT}))
    return {"file": path.name, "collection": collection, "edition": edition, "credits": [CREDIT],
            "bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def make_inventory(folder):
    entries = [make_archive(folder, collection, "initial") for collection in sorted(COLLECTIONS)]
    entries.append(make_archive(folder, "germany", "current"))
    active = {record["collection"]: record["edition"] for record in entries}
    path = folder / "manifest.json"
    path.write_text(json.dumps({"schema": MANIFEST_SCHEMA, "podVersion": "1.6.0", "active": active,
                                "archives": entries, "edition": package_edition(entries, active)}))
    return path


def test_active_and_retained_archives_stay_addressable(tmp_path):
    package = read_historical_archive_package(make_inventory(tmp_path), "1.6.0")
    assert package.editions("germany") == ("initial", "current")
    assert package.archive_path("germany").name == "germany-current.zip"
    assert package.archive_path("germany", "initial").name == "germany-initial.zip"
    assert package.archive_path("germany", "missing") is None


def test_runtime_readiness_tracks_verified_bytes_and_fails_on_changed_artifact(tmp_path):
    manifest = make_inventory(tmp_path)
    package = read_historical_archive_package(manifest, "1.6.0")
    app = Flask(__name__)
    app.extensions["historical_archive_package"] = package
    health = CapabilityHealth(app, None, None, {})
    assert health.resource_state("historicalGeography")["available"] is True
    file = package.archive_path("germany")
    moved = file.rename(file.with_suffix(".offline"))
    assert health.resource_state("historicalGeography")["reason"] == "resource_missing"
    moved.rename(file)
    assert health.resource_state("historicalGeography")["available"] is True
    file.write_bytes(b"corrupt")
    assert health.resource_state("historicalGeography")["reason"] == "resource_changed"
    with pytest.raises(ValueError, match="archive bytes differ"):
        read_historical_archive_package(manifest, "1.6.0")
