"""Cross-view contracts for read-time attribution and venue evidence."""
import csv
from contextlib import nullcontext
import io
import json
from types import SimpleNamespace

import pytest

from navigator_app import public_repository as public
from navigator_app.attribution_quality import attribution_review, vital_bounds
from navigator_app.bulk_lod import PublicCoreOrganReader
from navigator_app.area_selection_export import _area_records, _csv, _geojson
from navigator_app.public_areas import _area_panel_page
from navigator_app.public_event_page import participant_page
from navigator_app.venue_evidence import reported_organ_ids, venue_report

PERSON = "MDVS:ENTY:F4A2-9CQ6-6"
OLD = "MDVS:ENTY:FTJR-30J3-3"
NEW = "MDVS:ENTY:P12H-EKZC-C"


def repository():
    r = object.__new__(public.PublicReleaseRepository)
    r.settings = None
    r.policy = SimpleNamespace(release_version="1.6.0")
    r.actor_vital_bounds = {}
    return r


def years(*values):
    return [{"kind": "exact", "startYear": year, "endYear": year} for year in values]


def test_biography_requires_person_and_catalogue_key_and_exact_event_dates():
    p = {"targetId": PERSON, "sourceNativeEvidence": {"nativeBuilder": {"nativeId": "1232"}}}
    assert attribution_review(p, years(1934))["year"] == 1933
    assert attribution_review(p, years(1933)) is None
    assert attribution_review(p, years(1925, 1940)) is None
    assert attribution_review(p, years(1989), use_references=False) is None
    assert attribution_review(dict(p, targetId="workshop"), years(2026)) is None
    assert attribution_review({"targetId": PERSON}, years(2026)) is None
    for date in ({"approximate": True}, {"kind": "range"}, {"endYear": None}, {"endYear": 1980}):
        assert attribution_review(p, [{**years(1977)[0], **date}]) is None
    p["sourceNativeEvidence"]["identityCorrespondence"] = "conflicting_canonical_targets"
    assert attribution_review(p, [])["issue"] == "conflicting_canonical_targets"
    assert attribution_review(p, years(1977))["issue"] == "outside_person_lifetime"


def test_vital_dates_do_not_promote_occupational_dates_or_disagreements():
    birth = dict(actor_mdvs_id="a", anchor_code="anchetype:birth", raw_expression="1870",
                 start_year=1870, end_year=1870)
    mention = dict(birth, anchor_code="anchetype:last_mention")
    assert vital_bounds([mention]) == {}
    assert vital_bounds([birth, dict(birth, raw_expression="c. 1870")]) == {}
    assert vital_bounds([birth, dict(birth, start_year=1860, end_year=1860, raw_expression="1860")]) == {}
    bounds = vital_bounds([birth, birth, mention])["a"]
    assert attribution_review({"targetId": "a"}, years(1860), bounds)["boundary"] == "birth"
    assert attribution_review({"targetId": "a"}, years(1999), bounds) is None


def test_overview_counts_events_once_and_preserves_a_source_with_two_attributions(monkeypatch):
    participant = {"targetId": PERSON, "sourceNativeEvidence": {"nativeBuilder": {"nativeId": "1232"}}}
    row = dict(event_id="one", date_values_json=json.dumps(years(1934)), source_key="source",
               review_participants=json.dumps([participant, participant]))
    def select(sql, values):
        assert "where c.event_id=documented_event.event_id" in sql and values["id"] == OLD
        return SimpleNamespace(fetchall=lambda: [row])
    monkeypatch.setattr(public, "connect", lambda _: nullcontext(SimpleNamespace(execute=select)))
    r = repository()
    r._has_catalog_context = lambda: True
    r.get_organ_specification_descriptions = lambda _: []
    overview = r._organ_history(OLD, overview=True)
    assert overview["documentedStateSummary"]["attributionReviewCount"] == 1
    assert overview["timeline"] == []


def test_duplicate_venue_does_not_transfer_an_instrument_specific_report():
    r = repository()
    def card(identifier, **kwargs):
        return r._organ_card(dict(mdvs_id=identifier, longitude=13, latitude=51, **kwargs))["locationReadiness"]
    old = card(OLD, marker_layer="current_exact", precision="venue")
    assert old["label"] == "Documented venue" and old["presence"] == "unverified"
    assert old["venueReport"]["kind"] == "destruction"
    assert "venueReport" not in card(NEW, marker_layer="current_exact", precision="venue")
    assert card(NEW, marker_layer="historical")["presence"] == "historical"
    assert card(NEW, marker_layer="current_exact", precision="source_grid_cell")["label"] == "Source-grid position"
    area = _area_panel_page([{"id": OLD, "title": "Original"}, {"id": NEW, "title": "Later"}],
                            "organs", 0, version="1.6.0")
    assert area["items"][0]["venueReport"] == old["venueReport"]
    assert "venueReport" not in area["items"][1]
    assert not venue_report(OLD, "1.5.6")
    assert not reported_organ_ids("1.7.0")
    reader = object.__new__(PublicCoreOrganReader)
    assert not reader._record_qualifications(OLD, {}, [])
    reader.quality_bounds = {}
    record = reader._record_qualifications(OLD, {}, [{"actor_mdvs_id": PERSON}] * 2)
    assert record["locationReadiness"]["venueReport"] == old["venueReport"]
    assert record["builderSummary"]["documentedActorCount"] == 1


@pytest.mark.parametrize("exclude", [True, False])
def test_report_filter_applies_to_the_same_organ_as_other_map_criteria(exclude):
    r = repository()
    key = "without_venue_report" if exclude else "venue_report"
    sql, params = r._organ_filter_sql(**r._public_map_organ_filters({"location_state": key, "builder": PERSON}))
    assert OLD in params["report_ids"] and NEW not in params["report_ids"]
    assert params["builder_id"] == PERSON
    assert ("not " if exclude else "") + "(o.mdvs_id=any(%(report_ids)s))" in sql


def test_venue_csv_and_geojson_retain_evidence_and_unmapped_rows():
    receipt = {"kind": "area", "replayUrl": "https://example.test/replay", "selectionSha256": "a" * 64, "selection": {}, "complete": True,
               "dataset": {"version": "1.6.0", "versionDoi": "", "readSnapshot": "b" * 64},
               "records": _area_records([{"id": k, "url": "/organs/" + k, "title": "Dresden", "site": None}
                                         for k in (OLD, NEW)], "https://example.test"),
               "venueReports": {OLD: venue_report(OLD, "1.6.0")["venueReport"]}}
    rows = list(csv.DictReader(io.StringIO(_csv(receipt))))
    assert rows[0]["report_year"] == "1945" and rows[1]["report_year"] == ""
    assert _geojson(receipt)["features"][0]["properties"]["venueReport"]["year"] == 1945


def test_participant_page_excludes_counts_and_empty_page_sentinel():
    def execute(query, params):
        assert "as materialized" in query and "strpos(" in query
        assert query.count("participants_json::jsonb") == 1
        assert json.loads(params["participant_match"]) == [{"targetId": PERSON}]
        return SimpleNamespace(fetchall=lambda: [{"_matched_event_count": 3, "event_id": None}])
    total, rows = participant_page(SimpleNamespace(execute=execute), "public", PERSON, False, "", "", "type",
                                   {"offset": 3, "limit": 1})
    assert total == 3 and not rows
