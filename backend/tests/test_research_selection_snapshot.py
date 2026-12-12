from dataclasses import replace

import pytest

from navigator_app.config import Settings
from navigator_app.research_selection_snapshot import AreaSelectionSnapshots, MapSnapshotUnavailable


_POD_160_BINDING = {
    "sourceReleaseVersion": "1.6.0",
    "uriPolicyVersion": "2",
    "publicCoreSha256": "fba89816c5a02c268b559d2b356c712b01e0fd890a11973b8f8e39989506c67e",
    "publicManifestSha256": "375c4afc1f98d6f2d5a9a235225f3794dd75f22173e0271ed7c10b2f7699654d",
    "identifierLedgerSha256": "8be027fddeb9597141ac87b28be028afdced18b1f5423cf9f629673dd8167192",
}
_PREVIOUS_READ_SNAPSHOT = "eff820a85950d7587b6fc12d888d7bfc1bcecef59ef51b4f3ade51e510a76aeb"
_LATEST_READ_SNAPSHOT = "fe8104598a97d85f2060e3ad528fc2018b28bfaa196c610fd86de405c71ad481"
_AREA_MARKERS_READ_SNAPSHOT = "002a47c518387a98f82c800913e0bd26e350f175bd0125ea4b7811bf15229f1e"
_RECORD_QUALITY_READ_SNAPSHOT = "dd73bad3c8a110982ebdefaae51f8cde5369daf7274ce90520cb0a46e9b8dceb"
_AREA_COUNTS_READ_SNAPSHOT = "1dc0979048c2a96eb8916a16ec20e6100922196ec5638ced1e273b30b99e6778"
_PUBLIC_READER = Settings(uri_release_version="1.6.0", uri_publication_state="active")


def test_area_snapshot_survives_reader_build_and_origin_changes():
    before = AreaSelectionSnapshots.from_binding(_POD_160_BINDING, _PUBLIC_READER, _PREVIOUS_READ_SNAPSHOT)
    after = AreaSelectionSnapshots.from_binding(
        _POD_160_BINDING,
        replace(_PUBLIC_READER, public_base_url="https://preview.example"),
        _LATEST_READ_SNAPSHOT,
    )

    assert before.current == after.current
    assert after.current not in {None, _PREVIOUS_READ_SNAPSHOT, _LATEST_READ_SNAPSHOT}
    assert after.resolve(None) == after.current
    assert after.resolve(before.current) == after.current
    assert after.resolve(_PREVIOUS_READ_SNAPSHOT) == after.current
    assert after.resolve(_LATEST_READ_SNAPSHOT) == after.current
    assert after.resolve(_AREA_MARKERS_READ_SNAPSHOT) == after.current
    assert after.resolve(_RECORD_QUALITY_READ_SNAPSHOT) == after.current
    assert after.resolve(_AREA_COUNTS_READ_SNAPSHOT) == after.current
    with pytest.raises(MapSnapshotUnavailable):
        after.resolve("0" * 64)


@pytest.mark.parametrize("field, changed", [
    ("sourceReleaseVersion", "1.5.6"),
    ("publicCoreSha256", "0" * 64),
    ("publicManifestSha256", "0" * 64),
    ("identifierLedgerSha256", "0" * 64),
])
def test_area_snapshot_rejects_legacy_pins_for_a_different_binding(field, changed):
    current = AreaSelectionSnapshots.from_binding(_POD_160_BINDING, _PUBLIC_READER, "1" * 64)
    other = AreaSelectionSnapshots.from_binding(
        {**_POD_160_BINDING, field: changed}, _PUBLIC_READER, "2" * 64,
    )

    assert current.current != other.current
    for pin in (_PREVIOUS_READ_SNAPSHOT, _LATEST_READ_SNAPSHOT, _AREA_MARKERS_READ_SNAPSHOT, _RECORD_QUALITY_READ_SNAPSHOT,
                _AREA_COUNTS_READ_SNAPSHOT, current.current):
        with pytest.raises(MapSnapshotUnavailable):
            other.resolve(pin)


def test_legacy_area_aliases_require_the_reviewed_contract_and_publication(monkeypatch):
    current = AreaSelectionSnapshots.from_binding(_POD_160_BINDING, _PUBLIC_READER, "1" * 64)
    for settings in (
        replace(_PUBLIC_READER, uri_publication_state="prepared"),
        replace(_PUBLIC_READER, historical_release_mode=True),
        replace(_PUBLIC_READER, data_profile="private"),
    ):
        other = AreaSelectionSnapshots.from_binding(_POD_160_BINDING, settings, "1" * 64)
        with pytest.raises(MapSnapshotUnavailable):
            other.resolve(_PREVIOUS_READ_SNAPSHOT)

    monkeypatch.setattr("navigator_app.research_selection_snapshot.AREA_SELECTION_CONTRACT", "future")
    updated = AreaSelectionSnapshots.from_binding(_POD_160_BINDING, _PUBLIC_READER, "2" * 64)
    assert current.current != updated.current
    with pytest.raises(MapSnapshotUnavailable):
        updated.resolve(_PREVIOUS_READ_SNAPSHOT)


def test_unbound_area_reader_keeps_existing_deployment_pin_rules():
    current = AreaSelectionSnapshots.from_binding({}, _PUBLIC_READER, _LATEST_READ_SNAPSHOT)
    assert current.resolve(None) == current.resolve(_LATEST_READ_SNAPSHOT) == _LATEST_READ_SNAPSHOT
    with pytest.raises(MapSnapshotUnavailable):
        current.resolve(_PREVIOUS_READ_SNAPSHOT)
