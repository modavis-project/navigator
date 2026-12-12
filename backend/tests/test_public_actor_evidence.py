"""Cases where an association, a date or an alias could overstate the evidence."""
from contextlib import nullcontext
import json
from types import SimpleNamespace

from navigator_app import actor_label_evidence, public_actor_pages, public_repository
from navigator_app.public_actor_pages import actor_date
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
