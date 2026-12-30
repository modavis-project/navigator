from contextlib import closing, contextmanager
import sqlite3
from types import SimpleNamespace

import pytest
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCTERMS, RDF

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
EVENT = "TEST-0010-K"
RETIRED_EVENT = "TEST-0011-M"
PREPARED_EVENT = "TEST-0012-N"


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
        "actor": [row(token) for token in (*generic_tokens, EVENT, RETIRED_EVENT, PREPARED_EVENT)],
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
        ledger.executemany("""
            UPDATE identifier
            SET canonical_route_kind = 'event', canonical_route = '/events/' || identifier_token,
                publication_state = ?
            WHERE identifier_value = ?
        """, [("prepared", mdvs(EVENT)), ("retired", mdvs(RETIRED_EVENT)), ("prepared", mdvs(PREPARED_EVENT))])
        ledger.execute("""
            INSERT INTO representation VALUES ('prepared-event', ?, 'modavis', ?,
                'application/ld+json', ?, ?, 'prepared')
        """, (mdvs(PREPARED_EVENT), "https://w3id.org/modavis/ontology/0.1.0/",
              f"https://data.test/dataset/pod/version/{RELEASE}/entity/{PREPARED_EVENT}.modavis.jsonld", RELEASE))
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

    def client(*, historical=False, active=False):
        settings = Settings(
            identifier_ledger_path=str(ledger_path), identifier_ledger_sha256=sha256(ledger_path),
            uri_release_version=RELEASE, uri_policy_version="2", uri_publication_state="active" if active else "prepared",
            public_base_url=AUTHORITY, canonical_id_base=AUTHORITY, resolver_base_url=AUTHORITY,
            linked_data_base_url="https://data.test" if active else AUTHORITY, historical_release_mode=historical,
        )
        repo = PublicReleaseRepository(settings)
        monkeypatch.setattr(repo, "assert_ready", lambda: {})
        monkeypatch.setattr(repo, "complete_entity_export_record", lambda *_args: None)
        monkeypatch.setattr(repo, "get_actor", lambda _identifier: None)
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


@pytest.mark.parametrize("profile", ["modavis", "cidoc", "pon", "edm"])
def test_active_register_entity_exports_its_advertised_identity(resolver, profile):
    client_factory, _queries = resolver
    client, policy = client_factory(active=True)
    identity = mdvs(REGISTER_ONLY)
    uri = policy.representation_uri(identity, profile=profile)
    if profile == "modavis":
        redirect = client.get(f"/resolve/entity/{REGISTER_ONLY}", headers={"Accept": "application/ld+json"})
        assert redirect.status_code == 303
        assert redirect.location == uri
    response = client.get(uri)
    assert response.status_code == 200
    assert response.headers["Content-Location"] == uri
    assert response.json["@id"] == policy.identity_uri(identity)
    assert response.json["@type"] == "schema:Thing"
    assert response.json["identifier"] == identity
    assert response.json["name"] == REGISTER_ONLY


def test_register_export_does_not_replace_missing_domain_records_or_historical_responses(resolver):
    client_factory, _queries = resolver
    client, policy = client_factory(active=True)
    for token in (PERSON, TYPED_ORGAN, WITHDRAWN, UNKNOWN):
        assert client.get(policy.representation_uri(mdvs(token))).status_code == 404
    assert client.get(policy.representation_uri(mdvs(REGISTER_ONLY), media_extension="ttl")).status_code == 404

    client, policy = client_factory(active=True, historical=True)
    assert client.get(policy.representation_uri(mdvs(REGISTER_ONLY))).status_code == 404


@pytest.mark.parametrize("profile", ["modavis", "cidoc", "pon", "edm"])
def test_active_register_event_serves_each_advertised_identity_description(resolver, profile):
    client_factory, queries = resolver
    client, policy = client_factory(active=True)
    identifier = mdvs(EVENT)
    target = policy.representation_uri(identifier, profile=profile)
    profile_uri = policy.profile_uri(profile)
    redirect = client.get(f"/resolve/entity/{EVENT}", headers={"Accept": "application/ld+json", "Accept-Profile": profile_uri})
    assert redirect.status_code == 303
    assert redirect.location == target
    assert any(value.startswith(f"<{target}>; rel=\"alternate\"") for value in redirect.headers.getlist("Link"))
    assert client.get(f"/resolve/entity/{EVENT}").location == policy.human_base + f"/events/{EVENT}"

    response = client.get(target)
    assert response.status_code == 200
    head = client.head(target)
    assert head.status_code == 200
    assert not head.data
    assert head.content_length == response.content_length == len(response.data)
    for reply in (response, head):
        assert reply.headers["Content-Type"] == f'application/ld+json; profile="{profile_uri}"'
        assert reply.headers["Content-Location"] == target
        assert reply.headers["Vary"] == "Accept, Accept-Profile"
        assert reply.headers["X-MODAVIS-Publication-State"] == "active"
        assert f'<{policy.identity_uri(identifier)}>; rel="canonical"' in reply.headers.getlist("Link")

    schema = Namespace("https://schema.org/")
    event = URIRef(policy.identity_uri(identifier))
    graph = Graph().parse(data=response.data, format="json-ld")
    assert (event, RDF.type, schema.Event) in graph
    assert (event, schema.identifier, Literal(identifier)) in graph
    assert (event, schema.name, Literal(EVENT)) in graph
    assert (event, schema.url, URIRef(policy.human_base + f"/events/{EVENT}")) in graph
    assert (event, DCTERMS.isPartOf, URIRef(policy.dataset_version_uri)) in graph
    assert (event, DCTERMS.conformsTo, URIRef(profile_uri)) in graph
    assert set(graph.predicates(event)) == {
        RDF.type, schema.identifier, schema.name, schema.url, DCTERMS.isPartOf,
        DCTERMS.conformsTo, schema.additionalProperty,
    }
    assert queries == []


def test_event_identity_export_observes_publication_and_representation_scope(resolver):
    client_factory, queries = resolver
    client, policy = client_factory(active=True)
    assert client.get(f"/resolve/entity/{RETIRED_EVENT}").status_code == 410
    for token in (RETIRED_EVENT, PREPARED_EVENT, UNKNOWN):
        assert client.get(policy.representation_uri(mdvs(token))).status_code == 404
    assert client.get(policy.representation_uri(mdvs(EVENT), media_extension="ttl")).status_code == 404
    assert client.get(policy.representation_uri(mdvs(PREPARED_EVENT), profile="cidoc")).status_code == 404
    for options in ({"active": True, "historical": True}, {"active": False}):
        client, policy = client_factory(**options)
        assert client.get(policy.representation_uri(mdvs(EVENT))).status_code == 404
    assert queries == []
