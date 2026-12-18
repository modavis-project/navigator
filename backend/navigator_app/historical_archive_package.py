"""Verify historical geography archives before offering their immutable editions."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZipFile


MANIFEST_SCHEMA = "modavis.navigator.historical-archives/v1"
DEFAULT_MANIFEST = Path("/resources/historical-geography/manifest.json")
EDITION_KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,95}")
SHA256 = re.compile(r"[a-f0-9]{64}")
COLLECTIONS = frozenset({
    "germany", "southern-transylvania", "europe", "european-states",
    "spain", "spain-municipal", "low-countries",
})
OPTIONAL_COLLECTIONS = frozenset({"transylvania-analysis", "colonial-territories", "historical-analysis"})


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def package_edition(archives: list[dict], active: dict) -> str:
    payload = json.dumps({"archives": archives, "active": active}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


@dataclass(frozen=True)
class HistoricalArchivePackage:
    manifest_path: Path
    edition: str
    pod_version: str
    manifest: dict
    archives: dict[tuple[str, str], Path]

    @property
    def paths(self):
        return (self.manifest_path, *self.archives.values())

    def archive_path(self, collection: str, edition: str | None = None):
        return self.archives.get((collection, edition or self.manifest["active"].get(collection)))

    def editions(self, collection: str) -> tuple[str, ...]:
        return tuple(edition for key, edition in self.archives if key == collection)


def read_historical_archive_package(path: Path, pod_version: str) -> HistoricalArchivePackage:
    path = path.resolve(strict=True)
    if path.stat().st_size > 256 * 1024:
        raise ValueError("Historical archive manifest is too large")
    document = json.loads(path.read_bytes())
    if document.get("schema") != MANIFEST_SCHEMA or document.get("podVersion") != pod_version:
        raise ValueError("Historical archive manifest has the wrong schema or POD binding")
    records, active = document.get("archives"), document.get("active")
    if (not isinstance(records, list) or not isinstance(active, dict)
            or not COLLECTIONS <= set(active) <= COLLECTIONS | OPTIONAL_COLLECTIONS):
        raise ValueError("Historical archive manifest must identify every active collection")
    edition = package_edition(records, active)
    if document.get("edition") != edition:
        raise ValueError("Historical archive manifest edition does not match its inventory")
    archives = {}
    for record in records:
        collection, key, name, size, sha = (record[k] for k in ("collection", "edition", "file", "bytes", "sha256"))
        if (collection not in COLLECTIONS | OPTIONAL_COLLECTIONS or not EDITION_KEY.fullmatch(key)
                or not SHA256.fullmatch(sha) or not isinstance(size, int) or not 0 < size < 128 * 1024 * 1024
                or not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.zip", name)
                or (collection, key) in archives):
            raise ValueError("Invalid or repeated historical archive entry")
        member = path.parent / name
        if member.resolve(strict=True).parent != path.parent or member.stat().st_size != size or _digest(member) != sha:
            raise ValueError(f"Historical archive bytes differ: {name}")
        with ZipFile(member) as archive:
            source = archive.getinfo(f"{key}/source.json")
            if not 0 < source.file_size < 256 * 1024:
                raise ValueError(f"Historical source metadata is outside the expected size: {name}")
            metadata = json.loads(archive.read(source))
            sources = historical_archive_credits(metadata)
            if metadata.get("version") != key or sources != record.get("credits"):
                raise ValueError(f"Historical archive edition or attribution differs: {name}")
        archives[collection, key] = member
    if any((collection, key) not in archives for collection, key in active.items()):
        raise ValueError("Historical archive manifest points to an absent active edition")
    return HistoricalArchivePackage(path, edition, pod_version, document, archives)


def historical_archive_credits(metadata: dict) -> list[dict]:
    sources = ([metadata["credit"]] if "credit" in metadata else
               [{"slice": key, **value["credit"]} for key, value in sorted(metadata.items())
                if isinstance(value, dict) and "credit" in value])
    supplements = metadata.get("supplementalCredits", [])
    if not sources or not isinstance(supplements, list) or any(
        not isinstance(source, dict) or not all(source.get(key) for key in ("name", "url", "license", "licenseUrl"))
        for source in [*sources, *supplements]
    ):
        raise ValueError("Each historical archive source needs an explicit attribution and licence")
    return [*sources, *supplements]
