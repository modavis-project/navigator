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
