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


PERSON = "TEST-0001-A"
ORGANIZATION = "TEST-0002-B"
ORGAN = "TEST-0003-C"
REGISTER_ONLY = "TEST-0004-D"
AMBIGUOUS = "TEST-0005-E"
ALIAS = "TEST-0006-F"
WITHDRAWN = "TEST-0007-G"
TYPED_ORGAN = "TEST-0008-H"
UNKNOWN = "TEST-0009-J"


def mdvs(token):
    return f"MDVS:ENTY:{token}"


@pytest.fixture
def resolver(tmp_path, monkeypatch):
    ledger_path = tmp_path / "identifier-ledger.sqlite"

    def row(token):
        return {"mdvs_id": mdvs(token), "canonical_uri": f"{AUTHORITY}/entity/{token}", "label": token}

    generic_tokens = (PERSON, ORGANIZATION, ORGAN, REGISTER_ONLY, AMBIGUOUS, ALIAS, WITHDRAWN)
    build_ledger(ledger_path, {
        "organ": [row(TYPED_ORGAN)],
        "actor": [row(token) for token in generic_tokens],
        "place": [],
    })
    with closing(sqlite3.connect(ledger_path)) as ledger, ledger:
        ledger.execute("""
            UPDATE identifier
            SET canonical_route_kind = 'entity', canonical_route = '/entities/' || identifier_token
            WHERE canonical_route_kind = 'person'
        """)
        ledger.execute(
            "UPDATE identifier SET publication_state = 'tombstoned' WHERE identifier_value = ?",
            (mdvs(WITHDRAWN),),
        )
        ledger.execute("""
            INSERT INTO relation (
                relation_key, source_identifier_value, target_identifier_value, relation_type,
                relation_state, release_version, relation_json
            ) VALUES ('fixture-alias', ?, ?, 'alias_of', 'prepared', ?, '{}')
        """, (mdvs(ALIAS), mdvs(PERSON), RELEASE))

    profiles = {
        mdvs(PERSON): ["person"],
        mdvs(ORGANIZATION): ["organization"],
        mdvs(ORGAN): ["organ"],
        mdvs(AMBIGUOUS): ["person", "organ"],
        mdvs(WITHDRAWN): ["person"],
        mdvs(UNKNOWN): ["person"],
    }
    queries = []

    class Catalogue:
        def execute(self, sql, parameters):
            assert ".actor WHERE mdvs_id = %s" in sql
            assert ".organ WHERE mdvs_id = %s" in sql
            actor_id, organ_id = parameters
            assert actor_id == organ_id
            queries.append(actor_id)
            return SimpleNamespace(fetchall=lambda: [{"kind": kind} for kind in profiles.get(actor_id, ())])

    @contextmanager
    def connect(_settings):
        yield Catalogue()

    monkeypatch.setattr(public_repository, "connect", connect)

    def client(*, historical=False):
        settings = Settings(
            identifier_ledger_path=str(ledger_path), identifier_ledger_sha256=sha256(ledger_path),
            uri_release_version=RELEASE, uri_policy_version="2", uri_publication_state="prepared",
            public_base_url=AUTHORITY, canonical_id_base=AUTHORITY, resolver_base_url=AUTHORITY,
            linked_data_base_url=AUTHORITY, historical_release_mode=historical,
        )
        repo = PublicReleaseRepository(settings)
        monkeypatch.setattr(repo, "assert_ready", lambda: {})
        return create_public_app(settings, repository=repo).test_client(), repo.policy

    return client, queries


@pytest.mark.parametrize(("token", "path"), [
    (PERSON, f"/people/{PERSON}"),
    (ORGANIZATION, f"/organizations/{ORGANIZATION}"),
    (ORGAN, f"/organs/{ORGAN}"),
])
def test_generic_identity_opens_its_exact_typed_profile(resolver, token, path):
    client_factory, queries = resolver
    client, policy = client_factory()
    canonical = policy.identity_uri(mdvs(token))

    response = client.get(f"/resolve/entity/{token}", headers={"Accept": "text/html"})
    assert response.status_code == 303
    assert response.location == policy.human_base + path
    assert response.headers["Vary"] == "Accept, Accept-Profile"
    assert f'<{canonical}>; rel="canonical"' in response.headers.getlist("Link")
    assert any('rel="alternate";' in value for value in response.headers.getlist("Link"))

    response = client.get(f"/api/id/{mdvs(token.lower())}")
    assert response.status_code == 200
    assert response.json["pageUrl"] == path
    assert response.json["canonicalUri"] == canonical
    assert response.json["canonicalRoute"] == f"/entities/{token}"
    assert response.json["canonicalRouteKind"] == "entity"
    assert queries == [mdvs(token), mdvs(token)]


@pytest.mark.parametrize("token", [REGISTER_ONLY, AMBIGUOUS])
def test_generic_page_remains_when_a_unique_profile_is_unavailable(resolver, token):
    client_factory, queries = resolver
    client, policy = client_factory()
    path = f"/entities/{token}"

    response = client.head(f"/resolve/entity/{token}")
    assert response.status_code == 303
    assert response.location == policy.human_base + path
    assert not response.data
    assert client.get(f"/api/id/{mdvs(token)}").json["pageUrl"] == path
    assert queries == [mdvs(token), mdvs(token)]


def test_identifier_alias_keeps_its_permanent_redirect_and_uses_terminal_profile(resolver):
    client_factory, queries = resolver
    client, policy = client_factory()
    response = client.get(f"/resolve/entity/{ALIAS}")
    assert response.status_code == 308
    assert response.location == policy.identity_uri(mdvs(PERSON))
    assert queries == []

    response = client.get(f"/api/id/{mdvs(ALIAS)}")
    assert response.json["redirectStatus"] == 308
    assert response.json["redirectTo"] == mdvs(PERSON)
    assert response.json["pageUrl"] == f"/people/{PERSON}"
    assert queries == [mdvs(PERSON)]


@pytest.mark.parametrize(("token", "status"), [(WITHDRAWN, 410), (UNKNOWN, 404)])
def test_catalogue_cannot_override_the_ledger(resolver, token, status):
    client_factory, queries = resolver
    client, _policy = client_factory()
    assert client.get(f"/resolve/entity/{token}").status_code == status
    response = client.get(f"/api/id/{mdvs(token)}")
    if status == 410:
        assert response.json["httpStatus"] == 410
        assert response.json["pageUrl"] == f"/entities/{token}"
    else:
        assert response.status_code == 404
    assert queries == []


@pytest.mark.parametrize(("headers", "profile"), [
    ({"Accept": "application/ld+json"}, "modavis"),
    ({"Accept-Profile": "https://cidoc-crm.org/get-last-official-release"}, "cidoc"),
])
def test_linked_data_skips_profile_lookup(resolver, headers, profile):
    client_factory, queries = resolver
    client, policy = client_factory()
    response = client.get(f"/resolve/entity/{PERSON}", headers=headers)
    assert response.status_code == 303
    assert response.location == policy.representation_uri(mdvs(PERSON), profile=profile)
    assert response.headers["Vary"] == "Accept, Accept-Profile"
    assert queries == []


@pytest.mark.parametrize(("token", "historical", "path"), [
    (TYPED_ORGAN, False, f"/organs/{TYPED_ORGAN}"),
    (PERSON, True, f"/entities/{PERSON}"),
])
def test_existing_typed_routes_and_historical_ledger_routes_skip_lookup(resolver, token, historical, path):
    client_factory, queries = resolver
    client, policy = client_factory(historical=historical)
    response = client.get(f"/resolve/entity/{token}")
    assert response.status_code == 303
    assert response.location == policy.human_base + path
    assert client.get(f"/api/id/{mdvs(token)}").json["pageUrl"] == path
    assert queries == []
