import copy
from hashlib import sha256
import json

import pytest

from navigator_app import stop_readings as readings
from navigator_app.public_aggregate_quality import qualify_public_fact
from navigator_app.public_specifications import attach_facts


def observation():
    return {
        "organ_mdvs_id": "organ-one", "fact_id": "total", "family": "stop_total",
        "source_record_id": "catalogue", "source_path": "specifications.stops",
        "normalized_number": 18, "display_value": "18", "captured_component_count": 19,
        "conflict_state": "material_technical_disagreement", "support_state": "source_recorded",
        "row_sha256": "a" * 64, "evidence_sha256": "b" * 64,
    }


def response():
    return {"id": "total", "family": "stop_total", "sourceRecordId": "catalogue",
            "normalizedNumber": 18, "displayValue": "18"}


def test_reading_matches_exact_source_and_account(monkeypatch):
    row = observation()
    before = copy.deepcopy(row)
    key = readings.fingerprint(row, "edition")
    index = {key: ["reviewed-recount", "account", 18, False, True]}
    monkeypatch.setattr(readings, "_load", lambda: (index, []))
    fact = response()
    readings.annotate([fact], [row], {"catalogue": "edition"})
    assert fact["normalizedNumber"] == 18
    assert fact["stopReading"] == {
        "status": "reviewed-recount", "sourceRecordId": "catalogue", "account": "account",
        "captured": 19, "reported": 18, "reviewed": 18, "multiple": False,
        "priorConflict": True, "headlineEligible": False,
    }
    main = {"kind": "main", "id": "account", "source": {"id": "catalogue"},
            "stopCount": 19, "componentCount": 21}
    accounts = attach_facts([main, {**main, "id": "other"}, {**main, "kind": "historical"}], [fact])
    assert accounts[0]["technicalFacts"][0]["stopReading"] == fact["stopReading"]
    assert "stopReading" not in accounts[1]["technicalFacts"][0]
    assert accounts[2]["technicalFacts"] == []
    assert row == before
    for field in before:
        changed = {**row, field: None}
        result = response()
        readings.annotate([result], [changed], {"catalogue": "edition"})
        assert result == response()
    for editions in ({}, {"catalogue": "different"}, {"other": "edition"}):
        result = response()
        readings.annotate([result], [row], editions)
        assert result == response()


@pytest.mark.parametrize("status", sorted(readings.RESTRICTED))
def test_held_figures_stay_traceable_and_out_of_summaries(status, monkeypatch):
    row = observation()
    key = readings.fingerprint(row, "edition")
    index = {key: [status, None, 18, False, True]}
    monkeypatch.setattr(readings, "_load", lambda: (index, [row["row_sha256"]]))
    q = {"normalizedNumber": 18, "headlineEligible": True}
    fact = {**response(), "aggregateQualification": q}
    readings.annotate([fact], [row], {"catalogue": "edition"})
    assert fact["normalizedNumber"] is None
    assert fact["displayValue"] == "18" and fact["stopReading"]["reported"] == 18
    assert not fact["aggregateQualification"]["headlineEligible"]
    assert q == {"normalizedNumber": 18, "headlineEligible": True}
    assert row["row_sha256"] in readings.stop_headline("max(normalized_number)")


def test_reject_changed_bytes_and_invalid_predicate():
    data = {"contract": readings.CONTRACT,
            "readings": {"c" * 64: ["historical-disagreement", None, 45, True, True]},
            "restrictedRows": ["a" * 64]}
    payload = json.dumps(data).encode()
    digest = sha256(payload).hexdigest()
    assert readings._validate(payload, digest)[1] == data["restrictedRows"]
    with pytest.raises(ValueError):
        readings._validate(payload + b" ", digest)
    for guards in ([], ["?"], ["a" * 64, "a" * 64]):
        changed = json.dumps({**data, "restrictedRows": guards}).encode()
        with pytest.raises(ValueError):
            readings._validate(changed, sha256(changed).hexdigest())


def test_unrecognized_review_keeps_evidence_and_withholds_number():
    original = {"contract": "modavis.aggregate-quality/v1", "status": "open_difference",
                "normalizedNumber": 18, "headlineEligible": True}
    fact = {**response(), "summaryEvidence": {"aggregateQualification": original}}
    visible = qualify_public_fact(fact)
    assert visible["normalizedNumber"] is None
    assert not visible["aggregateQualification"]["headlineEligible"]
    assert visible["summaryEvidence"]["aggregateQualification"] == original
    assert visible["displayValue"] == "18 (qualified source value)"
    assert qualify_public_fact(visible) == visible
    assert fact["normalizedNumber"] == 18


@pytest.fixture
def reviewed_index(tmp_path, monkeypatch):
    monkeypatch.setattr(readings, "INDEX", tmp_path / "readings.json")
    readings._load.cache_clear()
    yield readings.INDEX
    readings._load.cache_clear()


def snapshots():
    from navigator_app.catalogue_first_page import catalogue_snapshot
    from navigator_app.config import Settings
    from navigator_app.public_read_cache import public_read_snapshot

    binding = {"sourceReleaseVersion": "1.6.0", "publicCoreSha256": "1" * 64, "publicManifestSha256": "2" * 64}
    reader = public_read_snapshot(binding, Settings(uri_release_version="1.6.0"))
    return reader, catalogue_snapshot(binding, reader=reader)


def test_no_pin_ignores_local_files(reviewed_index, monkeypatch):
    monkeypatch.setattr(readings, "EXPECTED", None)
    unconfigured = snapshots()
    reviewed_index.write_bytes(b"not an index")
    monkeypatch.setattr(readings, "EXPECTED", "")
    readings._load.cache_clear()
    assert snapshots() == unconfigured
    assert readings.metadata()["technicalReadings"] == 0
    assert all(unconfigured)


@pytest.mark.parametrize("pin", [" ", "false", "a" * 63, "A" * 64, "0" * 65])
def test_bad_pin_cannot_issue_a_browser_snapshot(reviewed_index, monkeypatch, pin):
    monkeypatch.setattr(readings, "EXPECTED", pin)
    with pytest.raises(ValueError, match="digest configuration"):
        snapshots()


def test_enabled_snapshot_requires_the_reviewed_file(reviewed_index, monkeypatch):
    monkeypatch.setattr(readings, "EXPECTED", "1" * 64)
    with pytest.raises(FileNotFoundError):
        snapshots()
    reviewed_index.write_bytes(b"{}")
    with pytest.raises(ValueError, match="Unexpected stop reading digest"):
        snapshots()


def test_restarted_reader_invalidates_stale_headers_and_catalogue_pages(reviewed_index, monkeypatch):
    from flask import Flask, jsonify
    from navigator_app.public_read_cache import SNAPSHOT_HEADER, register_public_read_cache

    def start(count):
        data = {"contract": readings.CONTRACT, "restrictedRows": [],
                "readings": {"c" * 64: ["reviewed-count", "account", count, False, False]}}
        payload = json.dumps(data).encode()
        reviewed_index.write_bytes(payload)
        monkeypatch.setattr(readings, "EXPECTED", sha256(payload).hexdigest())
        readings._load.cache_clear()
        return snapshots()

    monkeypatch.setattr(readings, "EXPECTED", None)
    off = snapshots()
    first = start(18)
    assert start(18) == first
    second = start(19)
    for values in zip(off, first, second, strict=True):
        assert len(set(values)) == 3

    app = Flask(__name__)
    register_public_read_cache(app, second[0])
    app.add_url_rule("/api/organs", "organ_list", lambda: jsonify(count=19))
    client = app.test_client()
    stale = client.get("/api/organs", headers={SNAPSHOT_HEADER: first[0]})
    assert stale.cache_control.no_cache and not stale.cache_control.immutable
    fresh = client.get("/api/organs", headers={SNAPSHOT_HEADER: second[0]})
    assert fresh.cache_control.immutable
    assert SNAPSHOT_HEADER in fresh.vary
    monkeypatch.setattr(readings, "EXPECTED", None)
    readings._load.cache_clear()
    assert snapshots() == off
