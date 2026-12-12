"""Only supported, instrument-specific evidence belongs in a historical selection."""
from datetime import date
import json
import re
from types import SimpleNamespace
from urllib.parse import urlsplit

from rdflib import URIRef
from rdflib.namespace import DCTERMS, PROV

from navigator_app.entity_exports import profile_graphs
from navigator_app.instrument_history import INSTRUMENT_REPORTS, VERIFIED_ON
from navigator_app.public_repository import PublicReleaseRepository
from navigator_app.sources_guide import sources_document
from navigator_app.uri_policy import UriPolicy
from navigator_app.venue_evidence import (
    HISTORICAL_STATUSES, HISTORY_DIGEST, historical_status_ids, reported_organ_ids, venue_report,
)

VERSION = "1.6.0"
PREFIX = "MDVS:ENTY:"
SCHNITGER = PREFIX + "MF06-JGKW-W"
RECONSTRUCTION = PREFIX + "WCJG-ESPJ-J"
ENGLER = PREFIX + "MM6K-16R2-2"


def test_register_anchors_are_stable_qualified_and_bilingual():
    assert re.fullmatch("[a-f0-9]{64}", HISTORY_DIGEST)
    assert date.fromisoformat(VERIFIED_ON)
    ids = set()
    for token, rows in INSTRUMENT_REPORTS.items():
        assert re.fullmatch("[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]", token)
        assert rows and rows[0]["scope"] != "predecessor"
        for row in rows:
            assert row["id"].startswith(token + "/") and row["id"] not in ids
            ids.add(row["id"])
            assert row["kind"] in HISTORICAL_STATUSES[2:]
            assert row["scope"] in {"instrument", "predecessor", "component"}
            assert (row["kind"] == "partial_loss") == (row["scope"] == "component")
            link = urlsplit(row["url"])
            assert link.scheme == "https" and link.hostname and not link.username and row["publisher"]
            assert row["note"]["en"] and row["note"]["de"] and row["note"]["en"] != row["note"]["de"]
            if row["year"] is not None:
                assert 0 < row["year"] <= row.get("endYear", row["year"]) <= date.fromisoformat(VERIFIED_ON).year
            else:
                assert "endYear" not in row
            if row.get("relatedOrganId"):
                assert row["relatedOrganId"].startswith(PREFIX) and row["relatedOrganId"] != PREFIX + token
            for event in row.get("contextEventIds", []) + ([row["eventId"]] if "eventId" in row else []):
                assert event.startswith("event:")
                assert row["id"] in {r["id"] for r in venue_report(token, VERSION, event_id=event)["venueReport"]["reports"]}
    for kind in HISTORICAL_STATUSES:
        assert historical_status_ids(VERSION, kind), kind
        assert not historical_status_ids("1.7.0", kind)


def test_scope_and_coverage_are_independent_of_location_and_saved_legacy_queries():
    assert SCHNITGER in historical_status_ids(VERSION, "partial_loss")
    assert SCHNITGER in historical_status_ids(VERSION, "restoration")
    assert SCHNITGER not in historical_status_ids(VERSION, "destruction")
    assert RECONSTRUCTION in historical_status_ids(VERSION, "reconstruction")
    assert RECONSTRUCTION not in historical_status_ids(VERSION, "destruction")
    assert ENGLER in historical_status_ids(VERSION, "destruction")
    assert ENGLER not in historical_status_ids(VERSION, "reconstruction")
    assert not venue_report(PREFIX + "P12H-EKZC-C", VERSION)
    assert not venue_report(PREFIX + "FN08-HH88-8", VERSION)
    assert not venue_report(PREFIX + "86TN-8EZV-V", VERSION)
    legacy = reported_organ_ids(VERSION)
    assert len(legacy) == 6 and set(legacy) < set(historical_status_ids(VERSION, "reported"))
    data = venue_report(SCHNITGER, VERSION)["venueReport"]["reports"]
    data[0]["note"]["de"] = ""
    assert venue_report(SCHNITGER, VERSION)["venueReport"]["reports"][0]["note"]["de"]


def test_event_reviews_require_both_instrument_and_assertion_identity():
    repo = object.__new__(PublicReleaseRepository)
    repo.policy = UriPolicy.for_release(VERSION)
    row = dict(event_id="event:r13:764fae722dbe52f14f97b00f", organ_mdvs_id=RECONSTRUCTION,
               source_record_id="sr", source_key="source", controlled_event_type="destruction")
    event = repo._event_summary(row)
    assert event["eventType"] == "destruction"
    report, = event["venueReport"]["reports"]
    assert report["scope"] == "predecessor" and report["relatedOrganId"] == ENGLER
    assert "venueReport" not in repo._event_summary({**row, "organ_mdvs_id": ENGLER})
    assert "venueReport" not in repo._event_summary({**row, "event_id": "unrelated"})
    repo.policy = UriPolicy.for_release("1.5.6")
    assert "venueReport" not in repo._event_summary(row)


def test_each_graph_preserves_the_citations_without_creating_new_events():
    policy = UriPolicy.for_release(VERSION)
    subject = URIRef(policy.identity_uri(SCHNITGER))
    record = {"mdvsId": SCHNITGER, "locationReadiness": venue_report(SCHNITGER, VERSION)}
    reports = record["locationReadiness"]["venueReport"]["reports"]
    for profile, graph in profile_graphs("organ", record, policy).items():
        nodes = list(graph.objects(subject, DCTERMS.isReferencedBy))
        assert len(nodes) == len(reports) == 3, profile
        for node in nodes:
            report = json.loads(graph.value(node, PROV.value))
            assert report in reports and report["confidence"] == "verified"
            assert graph.value(node, DCTERMS.source) == URIRef(report["url"])
            assert {s.language for s in graph.objects(node, DCTERMS.description)} == {"de", "en"}


def test_sources_credit_publishers_once_without_item_level_urls():
    repo = SimpleNamespace(policy=UriPolicy.for_release(VERSION))
    catalog = SimpleNamespace(repo=repo, source_collections=lambda: [])
    categories = {c["id"]: c for c in sources_document(catalog)["categories"]}
    sources = categories["instrument-history"]["sources"]
    assert {s["name"]["en"] for s in sources} == {r["publisher"] for group in INSTRUMENT_REPORTS.values() for r in group}
    assert len({s["id"] for s in sources}) == len(sources)
    assert all(urlsplit(s["url"]).path == "/" and s["purpose"]["de"] for s in sources)
    repo.source_release_version = "1.5.6"
    assert all(c["id"] != "instrument-history" for c in sources_document(catalog)["categories"])
