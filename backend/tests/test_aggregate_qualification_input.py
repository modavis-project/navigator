from copy import deepcopy

import pytest

from navigator_app.public_aggregate_quality import qualify_public_fact


def observation(**fields):
    qualification = {
        "contract": "modavis.aggregate-quality/v1",
        "status": "source_reported",
        "normalizedNumber": 18,
        **fields,
    }
    return {
        "displayValue": "18",
        "normalizedNumber": 18,
        "summaryEvidence": {"aggregateQualification": qualification},
    }


@pytest.mark.parametrize("status", [[], {}, ["source_reported"], {"name": "source_reported"}])
def test_non_string_status_keeps_the_original_evidence(status):
    fact = observation(status=status, headlineEligible=True)
    before = deepcopy(fact)
    visible = qualify_public_fact(fact)
    assert visible["normalizedNumber"] is None
    assert visible["aggregateQualification"]["headlineEligible"] is False
    assert visible["summaryEvidence"] == before["summaryEvidence"]
    assert visible["displayValue"] == "18 (qualified source value)"
    assert qualify_public_fact(visible) == visible
    assert fact == before


@pytest.mark.parametrize("flag", [None, False, 0, 1, "true", [], {}])
def test_headline_requires_a_json_boolean(flag):
    fact = observation(headlineEligible=flag)
    before = deepcopy(fact)
    visible = qualify_public_fact(fact)
    assert visible["normalizedNumber"] is None
    assert visible["aggregateQualification"]["headlineEligible"] is False
    assert visible["summaryEvidence"] == before["summaryEvidence"]
    assert fact == before


def test_absent_permission_differs_from_an_explicit_permission():
    assert qualify_public_fact(observation())["normalizedNumber"] is None
    assert qualify_public_fact(observation(headlineEligible=True))["normalizedNumber"] == 18
