"""Durable identifiers for geographic selections from published records."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import re

from .uri_policy import UriPolicy, canonical_resource_digest


# Advance this version when area membership, record projection, or continuation order changes.
AREA_SELECTION_CONTRACT = "modavis.navigator.public-area-selection/v1"
_CORPUS_DIGESTS = ("publicCoreSha256", "publicManifestSha256", "identifierLedgerSha256")
_SHA256 = re.compile(r"[0-9a-f]{64}")

# These public readers used identical area export queries and record projections.
# Bind these old read keys to the reviewed corpus and contract explicitly.
_REVIEWED_AREA_BINDING = {
    "contract": "modavis.navigator.public-area-selection/v1",
    "profile": "pod-1.5-public",
    "navigatorReleaseVersion": "1.6.0",
    "sourceReleaseVersion": "1.6.0",
    "uriPolicyVersion": "2",
    "publicCoreSha256": "fba89816c5a02c268b559d2b356c712b01e0fd890a11973b8f8e39989506c67e",
    "publicManifestSha256": "375c4afc1f98d6f2d5a9a235225f3794dd75f22173e0271ed7c10b2f7699654d",
    "identifierLedgerSha256": "8be027fddeb9597141ac87b28be028afdced18b1f5423cf9f629673dd8167192",
}
_NETWORK_READER = "78aad5c5258d89bc625553a1d1d06d1d6d5236acc798ab4143f1cd6ca26e001a"
_REVIEWED_AREA_READ_KEYS = frozenset({
    _NETWORK_READER,
    "1dc0979048c2a96eb8916a16ec20e6100922196ec5638ced1e273b30b99e6778",
    "e5693c282df45aac5e645d27760685ef9002dca0c99c652e64442a5560729fe2",
    "002a47c518387a98f82c800913e0bd26e350f175bd0125ea4b7811bf15229f1e",
    "dd73bad3c8a110982ebdefaae51f8cde5369daf7274ce90520cb0a46e9b8dceb",
    "eff820a85950d7587b6fc12d888d7bfc1bcecef59ef51b4f3ade51e510a76aeb",
    "fe8104598a97d85f2060e3ad528fc2018b28bfaa196c610fd86de405c71ad481",
})


def reviewed_pod_160(binding: Mapping) -> bool:
    """Match the exact published projection before using release-specific shortcuts."""
    return all(binding.get(key) == _REVIEWED_AREA_BINDING[key]
               for key in (*_CORPUS_DIGESTS, "sourceReleaseVersion", "uriPolicyVersion"))


def accepts_historical_reader(requested: str, binding: Mapping, settings) -> bool:
    """Only the reviewed reader may replay a historical geography receipt."""
    policy = UriPolicy.from_settings(settings)
    return (requested == _NETWORK_READER and reviewed_pod_160(binding)
            and settings.data_profile == _REVIEWED_AREA_BINDING["profile"]
            and policy.release_version == _REVIEWED_AREA_BINDING["navigatorReleaseVersion"]
            and policy.policy_version == _REVIEWED_AREA_BINDING["uriPolicyVersion"]
            and policy.publication_state == "active" and not settings.historical_release_mode)


class MapSnapshotUnavailable(LookupError):
    """The reader cannot faithfully replay this pinned selection."""


@dataclass(frozen=True, slots=True)
class AreaSelectionSnapshots:
    current: str | None
    _read_snapshot: str | None
    _legacy_aliases: frozenset[str] = frozenset()

    @classmethod
    def from_binding(cls, binding: Mapping, settings, read_snapshot: str | None) -> AreaSelectionSnapshots:
        """Bind the area query contract to the POD, independently of the reader build."""
        if not all(isinstance(binding.get(key), str) and _SHA256.fullmatch(binding[key]) for key in _CORPUS_DIGESTS):
            return cls(read_snapshot, read_snapshot)
        source_release = binding.get("sourceReleaseVersion")
        policy = UriPolicy.from_settings(settings)
        if (not isinstance(source_release, str) or not source_release
                or binding.get("uriPolicyVersion") != policy.policy_version):
            return cls(read_snapshot, read_snapshot)

        identity = {
            "contract": AREA_SELECTION_CONTRACT,
            "profile": settings.data_profile,
            "navigatorReleaseVersion": policy.release_version,
            "sourceReleaseVersion": source_release,
            "uriPolicyVersion": policy.policy_version,
            **{key: binding[key] for key in _CORPUS_DIGESTS},
        }
        reviewed = (identity == _REVIEWED_AREA_BINDING and policy.publication_state == "active"
                    and not settings.historical_release_mode)
        return cls(canonical_resource_digest(identity), read_snapshot,
                   _REVIEWED_AREA_READ_KEYS if reviewed else frozenset())

    def resolve(self, requested: str | None) -> str | None:
        """Resolve a pin only when its documented area selection can be replayed."""
        if (requested is None or requested in (self.current, self._read_snapshot)
                or requested in self._legacy_aliases):
            return self.current
        raise MapSnapshotUnavailable()
