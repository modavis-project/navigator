from contextlib import closing, contextmanager
import sqlite3
from types import SimpleNamespace

import pytest

from navigator_app import public_repository
from navigator_app.config import Settings
from navigator_app.fixture_contract import AUTHORITY, RELEASE
from navigator_app.public_app import create_public_app
from navigator_app.public_repository import PublicReleaseRepository
from tools.fixture_support import build_ledger, sha256


IDENTITY = "TEST-0001-A"
SOURCE_ACTIVITY = "TEST-0002-B"
MISSING = "TEST-0003-C"
AMBIGUOUS = "TEST-0004-D"
WITHDRAWN = "TEST-0005-E"
UNKNOWN = "TEST-0006-F"
ALIAS = "TEST-0007-G"
REPRESENTED = "TEST-0008-H"
REPRESENTATION = "TEST-0009-J"
WRONG_KIND = "TEST-0010-K"


def enty(token):
    return f"MDVS:ENTY:{token}"


def acti(token):
    return f"MDVS:ACTI:{token}"


@pytest.fixture
def event_client(tmp_path, monkeypatch):
    ledger_path = tmp_path / "ledger.sqlite"
    build_ledger(ledger_path, {
        "organ": [], "place": [], "actor": [
            {"mdvs_id": enty(token), "canonical_uri": f"{AUTHORITY}/entity/{token}", "label": token}
            for token in (IDENTITY, MISSING, AMBIGUOUS, WITHDRAWN, ALIAS, REPRESENTED, WRONG_KIND)
        ],
    })
    with closing(sqlite3.connect(ledger_path)) as ledger, ledger:
        ledger.execute("""
            UPDATE identifier
            SET canonical_route_kind = 'event', canonical_route = '/events/' || identifier_token
            WHERE identifier_token <> ?
        """, (WRONG_KIND,))
        ledger.execute("UPDATE identifier SET publication_state = 'retired' WHERE identifier_token = ?", (WITHDRAWN,))
        ledger.execute("INSERT INTO relation VALUES ('alias', ?, ?, 'merged_into', 'active', ?, NULL, NULL, '{}')",
                       (enty(ALIAS), enty(IDENTITY), RELEASE))
        for index, (identity, activity, state) in enumerate([
            (IDENTITY, SOURCE_ACTIVITY, "active"), (IDENTITY, UNKNOWN, "inactive"),
            (AMBIGUOUS, SOURCE_ACTIVITY, "active"), (AMBIGUOUS, UNKNOWN, "active"),
            (WITHDRAWN, SOURCE_ACTIVITY, "active"), (WRONG_KIND, SOURCE_ACTIVITY, "active"),
            (REPRESENTED, REPRESENTATION, "active"),
        ]):
            ledger.execute("INSERT INTO binding VALUES (?, ?, 'fixture', 'activity', ?, ?, 'domain_specialization', 'event', ?, NULL, NULL, ?)",
                           (f"activity-{index}", enty(identity), str(index), acti(activity), RELEASE, state))

    def event(activity):
        return {"event_id": activity, "organ_mdvs_id": "MDVS:ENTY:TEST-F10W-1", "source_key": "fixture", "source_record_id": "source:record",
                "controlled_event_type": "transfer", "when": "2001", "participants": [{"name": "Documented workshop", "role": "participant"}]}

    events = {acti(token): event(acti(token)) for token in (SOURCE_ACTIVITY, IDENTITY, MISSING, UNKNOWN, WRONG_KIND)}
    retained = event("event:retained")
    calls = []

    @contextmanager
    def connect(_settings):
        def execute(query, params):
            value = params["id"]
            calls.append(value)
            if ".documented_event_representation" in query:
                row = retained if value == acti(REPRESENTATION) else None
            elif ".documented_event" in query:
                row = events.get(value)
            else:
                assert ".organ" in query
                row = {"label": "Documented organ"}
            return SimpleNamespace(fetchone=lambda: row)

        yield SimpleNamespace(execute=execute)

    settings = Settings(identifier_ledger_path=str(ledger_path), identifier_ledger_sha256=sha256(ledger_path),
                        uri_release_version=RELEASE, uri_policy_version="2", public_base_url=AUTHORITY,
                        canonical_id_base=AUTHORITY, resolver_base_url=AUTHORITY)
    repo = PublicReleaseRepository(settings)
    monkeypatch.setattr(public_repository, "connect", connect)
    monkeypatch.setattr(repo, "assert_ready", lambda: {})
    monkeypatch.setattr(repo, "_metadata", lambda: {"history_configuration_evidence_contract": "modavis.history-configuration-evidence/v1"})
    monkeypatch.setattr(repo, "_event_context", lambda rows: rows)
    return create_public_app(settings, repository=repo).test_client(), calls


def test_stable_event_resolves_to_its_documented_activity(event_client):
    client, _calls = event_client
    assert client.get(f"/api/id/{acti(SOURCE_ACTIVITY)}").json["pageUrl"] == f"/events/{IDENTITY}"
    source = client.get(f"/api/events/{acti(SOURCE_ACTIVITY)}").json["event"]
    for identifier in (IDENTITY, enty(IDENTITY).lower(), enty(ALIAS)):
        response = client.get(f"/api/events/{identifier}")
        assert response.status_code == 200
        event = response.json["event"]
        assert event["id"] == event["mdvsId"] == enty(IDENTITY)
        assert event["pageUrl"] == event["urls"]["page"] == f"/events/{IDENTITY}"
        assert event["sourceActivity"] == {"id": acti(SOURCE_ACTIVITY), "pageUrl": source["pageUrl"]}
        for field in ("type", "temporalClaims", "subjects", "participants", "locations", "sources"):
            assert event[field] == source[field]

    explicit = client.get(f"/api/events/{acti(IDENTITY)}").json["event"]
    assert explicit["mdvsId"] == acti(IDENTITY)
    assert "sourceActivity" not in explicit


def test_register_only_ambiguous_and_retired_do_not_pick_an_activity(event_client):
    client, calls = event_client
    for token in (MISSING, AMBIGUOUS, WITHDRAWN):
        assert client.get(f"/api/events/{token}").status_code == 404
        assert client.get(f"/api/events/{enty(token)}").status_code == 404
    assert calls == []


def test_an_event_binding_can_use_a_retained_representation(event_client):
    client, _calls = event_client
    source = client.get(f"/api/events/{acti(REPRESENTATION)}").json["event"]
    result = client.get(f"/api/events/{REPRESENTED}").json["event"]
    assert result["mdvsId"] == enty(REPRESENTED)
    assert result["sourceActivity"]["id"] == result["requestedRepresentationId"] == acti(REPRESENTATION)
    assert result["participants"] == source["participants"]


def test_compact_legacy_activity_still_resolves_without_an_event_identity(event_client):
    client, _calls = event_client
    for token in (UNKNOWN, WRONG_KIND):
        payload = client.get(f"/api/events/{token.lower()}").json["event"]
        assert payload["mdvsId"] == acti(token)
        assert client.get(f"/api/events/{enty(token)}").status_code == 404
