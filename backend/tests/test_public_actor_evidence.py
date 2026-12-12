"""Cases where an association, a date or an alias could overstate the evidence."""
from contextlib import nullcontext
import json
from types import SimpleNamespace

from navigator_app import actor_label_evidence, public_actor_pages, public_actor_relations, public_event_page, public_repository
from navigator_app.public_actor_pages import actor_date
from navigator_app.public_query_cache import BoundedQueryCache
from navigator_app.public_repository import PublicReleaseRepository


ACTOR = "MDVS:ENTY:F4A2-9CQ6-6"
ORGAN = "MDVS:ENTY:DVEC-3TCS-S"


def reader():
    repo = object.__new__(PublicReleaseRepository)
    repo.policy = SimpleNamespace(release_version="1.6.0")
    repo.settings = None
    repo._resolve_actor_mdvs_id = lambda value: (value, None)
    repo._has_entity_exports = lambda: True
    repo._has_catalog_context = lambda: True
    repo.actor_vital_bounds = {}
    return repo


def result(*rows):
    return SimpleNamespace(fetchall=lambda: list(rows), fetchone=lambda: rows[0])


def test_actor_dates_only_personal_vital_anchors_define_life_dates():
    row = {"temporality_mdvs_id": "time:1", "anchor_code": "anchetype:birth",
           "raw_expression": "circa 1790", "start_year": 1788, "end_year": 1792}
    assert actor_date(row, "person")["criticality"] == "vital"
    assert actor_date(row, "person")["display"] == "circa 1790"
    assert actor_date(row, "organization")["criticality"] == "context"
    row.update(anchor_code="anchetype:first_mention", raw_expression=None)
    assert actor_date(row, "person")["criticality"] == "context"
    assert actor_date(row, "person")["display"] == "1788–1792"
    row.update(anchor_code="anchetype:death", start_date="1791-11-08", end_date="1791-11-08")
    assert actor_date(row, "person")["display"] == "1791-11-08"
    assert actor_date(row, "person")["criticality"] == "vital"


def test_public_summary_preserves_unranked_names_and_omits_unknown_alias_count(monkeypatch):
    def execute(sql, params):
        assert params["id"] == ACTOR
        if ".actor where" in sql:
            return result({"actor_type": "person", "actor_pk": 1, "label": "Z", "canonical_uri": "uri"})
        if ".actor_name " in sql:
            return result(*[{"display_name": n, "name_mdvs_id": f"MDVS:NAME:{n}", "canonical_uri": n}
                            for n in ("A", "Z")])
        if ".actor_alias " in sql:
            return result({"alias_mdvs_id": "alias", "alias_label": "Label", "projection_id": "projection"})
        assert ".actor_temporal_assertion" in sql or ".actor_external_identifier" in sql
        return result()

    monkeypatch.setattr(public_repository, "connect", lambda _: nullcontext(SimpleNamespace(execute=execute)))
    monkeypatch.setattr(actor_label_evidence, "read_public", lambda *_: {})
    repo = reader()
    repo.entity_export_manifest = lambda *_: None
    repo._actor_event_evidence = lambda _: None
    repo._actor_collection_summary = lambda _: {
        "relationshipCount": 0, "sourceRecordCount": 0, "evidenceCount": 0, "sourceCollections": [],
    }
    actor = repo.get_actor(ACTOR, summary=True)
    assert [name["value"] for name in actor["profile"]["names"]] == ["A", "Z"]
    assert actor["profile"]["preferredNames"] == actor["profile"]["variantNames"] == []
    assert actor["identityAliases"] == [{"mdvsId": "alias", "label": "Label"}]
    assert "hasConflictingIdentity" not in actor


def test_organ_roles_keep_event_and_aggregate_evidence_separate(monkeypatch):
    calls = []

    def execute(sql, params):
        calls.append(sql)
        assert params == {"id": ACTOR, "organs": [ORGAN, "other"]}
        if "organ_builder_assertion" in sql:
            return result({"assertion_id": "b1", "organ_mdvs_id": ORGAN, "source_key": "src:orgbase",
                           "source_record_id": "sr:1", "relation_role": "builder"})
        assert "organ_mdvs_id=ANY" in sql and "p.value->>'targetId'=%(id)s" in sql
        event = {"event_id": "event:1", "organ_mdvs_id": ORGAN, "source_key": "orgbase",
                 "source_record_id": "sr:2", "date_values_json": [
                     {"kind": "exact", "startYear": 2008, "endYear": 2008}],
                 "participant": {"targetId": ACTOR, "role": "restorer", "sourceNativeEvidence": {
                     "identityCorrespondence": "conflicting_canonical_targets",
                     "nativeBuilder": {"nativeId": "1232"}}}}
        return result(event, {**event, "event_id": "event:2", "date_values_json": []})

    monkeypatch.setattr(public_actor_pages, "connect", lambda _: nullcontext(SimpleNamespace(execute=execute)))
    links = reader()._actor_relationships(ACTOR, [
        {"mdvs_id": ORGAN, "label": "Concert hall", "assertion_count": 1},
        {"mdvs_id": "other", "label": "Organ with a relation only", "assertion_count": 0},
    ])
    assert len(calls) == 2
    assert links[0]["relationType"] == "builder_association"
    assert links[0]["assertionCount"] == 1
    dated, undated, builder = links[0]["attributions"]
    assert (dated["date"], dated["role"], dated["eventUrl"]) == ("2008", "restorer", "/events/event%3A1")
    assert dated["status"] == "outside_person_lifetime"
    assert undated["status"] == "conflicting_canonical_targets" and "date" not in undated
    assert builder == {"source": "orgbase", "sourceRecordId": "sr:1", "sourceUrl": "/source/sr%3A1",
                       "assertionId": "b1", "role": "builder"}
    assert links[1]["attributions"] == []


def test_reverse_organs_keep_each_builders_own_role_and_date(monkeypatch):
    peer = "MDVS:ENTY:SADS-Y14M-M"
    first = {"mdvsId": ACTOR, "kind": "Builder"}
    second = {"mdvsId": peer, "kind": "Builder"}
    mention = {"mdvsId": None, "kind": "Source-mentioned actor"}
    repo = reader()
    repo._resolve_organ_mdvs_id = lambda _: (ORGAN, None)
    repo._organ_builders = lambda _: [first, second, mention]
    repo._organ_places = lambda _: []
    repo._organ_virtual_instruments = lambda _: {}
    repo._related_summary = lambda _: {}
    calls = []

    def execute(sql, params):
        assert params["organs"] == [ORGAN]
        calls.append(sql)
        if "organ_builder_assertion" in sql:
            return result({"assertion_id": "a1", "organ_mdvs_id": ORGAN, "actor_mdvs_id": peer,
                           "source_key": "src:orgbase", "source_record_id": "sr:1", "relation_role": "builder"})
        return result({"event_id": "event:1", "organ_mdvs_id": ORGAN, "source_key": "orgbase",
                       "source_record_id": "sr:2", "date_values_json": [
                           {"kind": "exact", "startYear": 1771, "endYear": 1771}],
                       "participant": {"targetId": ACTOR, "role": "enlargement"}})

    monkeypatch.setattr(public_actor_pages, "connect", lambda _: nullcontext(SimpleNamespace(execute=execute)))
    repo.get_organ_related_bundle(ORGAN)
    assert not calls
    records = repo.get_organ_related_bundle(ORGAN, attributions=True)["relatedEntities"]
    assert len(calls) == 2
    assert records[0]["attributions"][0]["date"] == "1771"
    assert records[0]["attributions"][0]["role"] == "enlargement"
    link, = records[1]["attributions"]
    assert "date" not in link and link["participationRole"]["labels"]["en"] == "Builder"
    assert "attributions" not in records[2]


def test_musixplora_uses_directional_terms_and_keeps_source_only_neighbours(monkeypatch):
    source = {"node": ACTOR, "edge_id": "mxp:edge:1", "source_mxp_id": "s1", "target_mxp_id": "s2",
              "mdvs_id": ACTOR, "peer": "s1", "label": "Parent", "actor_type": "person",
              "direction": "in", "role_key": "1~-1", "role_label": "Herkunftsfamilie",
              "generation_label": "Kinder", "decision_state": "source_exact_semantics", "total": 12}

    def execute(sql, params):
        assert "count(distinct e.actor_mdvs_id)=1" in sql
        assert "LIMIT %(limit)s OFFSET %(offset)s" in sql
        if params["offset"] >= 12:
            return result({"total": 12, "node": None})
        if params["q"]:
            assert "1~-1" in params["roles"]
            return result({**source, "total": 1})
        return result(source, {**source, "edge_id": "mxp:edge:2", "role_key": "8~0"},
                      {**source, "node": "mxp:s3", "peer": "s3", "mdvs_id": None, "label": None,
                       "actor_type": None, "source_mxp_id": "s2", "target_mxp_id": "s3",
                       "direction": "out", "role_key": "1~1"})

    monkeypatch.setattr(public_actor_relations, "connect", lambda _: nullcontext(SimpleNamespace(execute=execute)))
    repo = reader()
    page = repo.actor_collection_page("subject", "musixplora", limit=2)
    assert page["total"] == 12 and page["hasMore"]
    parent, other = page["items"]
    assert parent["url"].startswith("/people/") and len(parent["connections"]) == 2
    assert parent["connections"][0]["labels"] == {"en": "parents", "de": "Eltern"}
    assert parent["connections"][0]["wording"] == "Kinder"
    assert other["url"] is None and other["connections"][0]["labels"]["en"] == "children"
    assert repo.actor_collection_page("subject", "musixplora", query="Parents")["total"] == 1
    beyond = repo.actor_collection_page("subject", "musixplora", offset=12)
    assert not beyond["items"] and beyond["total"] == 12 and not beyond["hasMore"]


def test_event_search_uses_indexable_subject_match_for_explicit_organ_ids(monkeypatch):
    repo = reader()
    repo._public_event_facets = lambda: []

    def execute(sql, params):
        if params["subject"] == ORGAN:
            assert "e.organ_mdvs_id=%(subject)s" in sql
            assert "subject_label" not in sql
        else:
            assert "subject_label" in sql
        return result({"count": 0}) if "count(*)" in sql else result()

    monkeypatch.setattr(public_repository, "connect", lambda _: nullcontext(SimpleNamespace(execute=execute)))
    assert not repo.list_events(subject=ORGAN)["items"]
    assert not repo.list_events(subject="Basel")["items"]


def test_unindexed_events_share_only_exact_ids_across_pages_and_filters(monkeypatch):
    calls = []

    def execute(sql, params):
        assert "strpos" in sql and "LIMIT 10001" in sql
        assert json.loads(params["participant_match"]) == [{"targetId": params["actor_id"]}]
        calls.append(params["actor_id"])
        if params["actor_id"] == "large":
            return result(*([{"event_id": "id"}] * 10001))
        return result({"event_id": "event:1"}, {"event_id": "event:2"})

    monkeypatch.setattr(public_event_page, "connect", lambda _: nullcontext(SimpleNamespace(execute=execute)))
    cache = BoundedQueryCache()
    ids = public_event_page.participant_ids(None, cache, "public", ACTOR)
    assert ids == ["event:1", "event:2"]
    assert public_event_page.participant_ids(None, cache, "public", ACTOR) == ids
    assert public_event_page.participant_ids(None, cache, "public", "large") is None
    assert calls == [ACTOR, "large"]

    def page(sql, params):
        assert "participants_json" not in sql and "unnest(" in sql
        assert params["participant_ids"] == ids and params["offset"] == 1
        return result({"_matched_event_count": 2, "event_id": "event:2"})

    assert public_event_page.participant_page(
        SimpleNamespace(execute=page), "public", ACTOR, False, "", "", "type",
        {"offset": 1, "limit": 1}, ids=ids,
    ) == (2, [{"event_id": "event:2"}])


def test_unindexed_profile_checks_only_bounded_organ_links_without_claiming_completeness(monkeypatch):
    def execute(sql, params):
        assert "LIMIT 32" in sql and "LIMIT 128" in sql and "WHERE event_id=s.event_id" in sql
        assert json.loads(params["conflict"]) == [{
            "targetId": ACTOR, "sourceNativeEvidence": {"identityCorrespondence": "conflicting_canonical_targets"},
        }]
        return result({"found": found})

    monkeypatch.setattr(public_actor_pages, "connect", lambda _: nullcontext(SimpleNamespace(execute=execute)))
    repo = reader()
    found = False
    assert repo._actor_identity_context(ACTOR, "person", None, [], {"relationshipCount": 800}) == {}
    found = True
    context = repo._actor_identity_context(ACTOR, "person", None, [], {"relationshipCount": 800})
    assert context["hasConflictingIdentity"] and context["referenceBoundary"]["year"] == 1933
    assert "referenceBoundary" not in repo._actor_identity_context(
        ACTOR, "organization", {"conflictingIdentityCount": 1}, [], {})
    repo.policy.release_version = "1.5.5"
    assert repo._actor_identity_context(ACTOR, "person", {"conflictingIdentityCount": 1}, [], {}) == {
        "hasConflictingIdentity": True,
    }
