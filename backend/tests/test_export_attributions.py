"""Semantic exports distinguish source associations from established attributions."""
from copy import deepcopy
import json

import pytest
from rdflib import Literal, RDF, URIRef
from rdflib.namespace import DCTERMS, PROV

from navigator_app.entity_exports import (
    ARCO, ASSERTION, CRM, EVENT, INST, profile_graphs,
)
from navigator_app.lod import cidoc_jsonld, edm_jsonld, modavis_jsonld, pon_jsonld
from navigator_app.uri_policy import UriPolicy


POLICY = UriPolicy.for_release("1.6.0")
ORGAN = "MDVS:ENTY:FHR7-6355-5"
ACTOR = "MDVS:ENTY:HP7R-VT8E-E"
OTHER = "MDVS:ENTY:2HMY-0VA0-0"


def uri(identifier):
    return URIRef(POLICY.identity_uri(identifier))


@pytest.mark.parametrize("review", [
    {"issue": "outside_person_lifetime", "year": 1933, "boundary": "death",
     "basis": "external_reference", "url": "https://example.org/history"},
    {"issue": "conflicting_canonical_targets", "basis": "source_identifier"},
])
def test_reviewed_participation_is_reified_without_asserting_the_triple(review):
    participant = {"mdvsId": ACTOR, "role": "builder", "sourceWording": "Werkstatt",
                   "attributionReview": review}
    if review["issue"] == "conflicting_canonical_targets":
        participant.update(resolutionState="linked", sourceNativeEvidence={
            "identityCorrespondence": "conflicting_canonical_targets"})
    record = {"mdvsId": ORGAN, "activities": [
        {"id": "e1", "eventType": "construction", "participants": [
            participant, {"mdvsId": OTHER, "role": "builder"}]},
    ]}
    before = deepcopy(record)
    predicates = {"modavis": EVENT.hasParticipant, "pon": EVENT.hasParticipant,
                  "cidoc": CRM.P14_carried_out_by, "edm": DCTERMS.contributor}
    for profile, graph in profile_graphs("organ", record, POLICY).items():
        predicate = predicates[profile]
        statement, = graph.subjects(RDF.predicate, predicate)
        event = graph.value(statement, RDF.subject)
        assert (statement, RDF.type, RDF.Statement) in graph
        assert (statement, RDF.object, uri(ACTOR)) in graph
        assert (statement, RDF.value, Literal("Werkstatt")) in graph
        assert (statement, DCTERMS.type, Literal("builder")) in graph
        assert (statement, DCTERMS.description, Literal(review["issue"])) in graph
        values = [json.loads(str(value)) for value in graph.objects(statement, PROV.value)]
        assert {"attributionReview": review} in values
        if "sourceNativeEvidence" in participant:
            assert {"sourceNativeEvidence": participant["sourceNativeEvidence"]} in values
        assert (event, predicate, uri(ACTOR)) not in graph
        assert (event, predicate, uri(OTHER)) in graph
    assert record == before


@pytest.mark.parametrize("kind", ["person", "organization"])
def test_actor_association_survives_without_manufacturing_a_production(kind):
    record = {
        "mdvsId": ACTOR,
        "relationships": [
            {"id": "r1", "mdvsId": ORGAN, "relationType": "builder_association"},
            {"id": "r2", "mdvsId": OTHER, "relationType": "builder"},
        ],
        "builderAssertions": [{"id": "a1", "organMdvsId": ORGAN, "sourceLabel": "Werkstatt"}],
        "organRelations": [{"id": "l1", "organMdvsId": ORGAN}],
    }
    graphs = profile_graphs(kind, record, POLICY)
    native, cidoc = graphs["modavis"], graphs["cidoc"]
    assert (uri(ORGAN), DCTERMS.relation, uri(ACTOR)) in native
    assert (uri(ORGAN), INST.hasBuilder, uri(ACTOR)) not in native
    assert (uri(OTHER), INST.hasBuilder, uri(ACTOR)) in native
    assertion, = native.subjects(ASSERTION.assertsPredicate, INST.hasBuilder)
    assert (assertion, ASSERTION.assertsSubject, uri(ORGAN)) in native
    assert (assertion, ASSERTION.assertsObject, uri(ACTOR)) in native
    assert (assertion, ASSERTION.rawValue, Literal("Werkstatt")) in native
    assert (uri(ORGAN), DCTERMS.relation, uri(ACTOR)) in cidoc
    assert (uri(ORGAN), CRM.P108i_was_produced_by, None) not in cidoc
    production, = cidoc.subjects(CRM.P14_carried_out_by, uri(ACTOR))
    assert (uri(OTHER), CRM.P108i_was_produced_by, production) in cidoc


@pytest.mark.parametrize("basis", ["first_documented_association", "most_documented_association"])
def test_summary_builder_and_related_association_are_not_makers(basis):
    related = [{"relationship": "Builder", "mdvsId": ACTOR, "label": "Workshop"},
               {"relationship": "Builder association", "mdvsId": OTHER, "label": "Other"}]
    record = {"mdvsId": ORGAN, "builder": "Workshop", "builderMdvsId": ACTOR,
              "builderSummary": {"selectionBasis": basis},
              "related": related, "relatedEntities": related}
    graphs = profile_graphs("organ", record, POLICY)
    for name in ("modavis", "pon"):
        graph = graphs[name]
        assert set(graph.objects(uri(ORGAN), DCTERMS.relation)) == {uri(ACTOR), uri(OTHER)}
        assert (uri(ORGAN), INST.hasBuilder, None) not in graph
        assert (None, ARCO.hasAgent, None) not in graph
    legacy = UriPolicy()
    assert "modavis:builder" not in modavis_jsonld(record, policy=legacy)
    assert "crm:P108i_was_produced_by" not in cidoc_jsonld(record, policy=legacy)["@graph"][0]
    assert "dc:creator" not in edm_jsonld(record, policy=legacy)["@graph"][0]
    assert all("arco:hasAgent" not in item for item in pon_jsonld(record, policy=legacy)["@graph"])
    del record["builderSummary"]
    assert "crm:P108i_was_produced_by" in cidoc_jsonld(record, policy=legacy)["@graph"][0]
    native = profile_graphs("organ", record, POLICY)["modavis"]
    assert set(native.objects(uri(ORGAN), INST.hasBuilder)) == {uri(ACTOR)}


def test_association_duplicated_in_unqualified_header_stays_an_association():
    record = {"mdvsId": ORGAN, "builder": "Workshop", "builderMdvsId": ACTOR,
              "related": [{"relationType": "builder_association", "mdvsId": ACTOR}]}
    native = profile_graphs("organ", record, POLICY)["modavis"]
    assert (uri(ORGAN), INST.hasBuilder, uri(ACTOR)) not in native
    assert (uri(ORGAN), DCTERMS.relation, uri(ACTOR)) in native
    assert "modavis:builder" not in modavis_jsonld(record, policy=UriPolicy())


@pytest.mark.parametrize(("readiness", "current"), [
    ({"presence": "unverified", "state": "coordinates"}, False),
    ({"presence": "historical"}, False),
    ({"state": "historical_coordinates"}, False),
    ({"state": "coordinates"}, True),
])
def test_legacy_location_uses_a_current_claim_only_when_unqualified(readiness, current):
    record = {"mdvsId": ORGAN, "location": "Town", "locationReadiness": readiness}
    node = cidoc_jsonld(record, policy=UriPolicy())["@graph"][0]
    assert ("crm:P55_has_current_location" in node) is current
    assert ("crm:P53_has_former_or_current_location" in node) is not current
