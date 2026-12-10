from urllib.parse import quote

import pytest

from navigator_app.config import Settings
from navigator_app.public_app import create_public_app
from navigator_app.public_catalog_context import PublicCatalogContext
from navigator_app.release_resource_reader import ReleaseResourceReader
from navigator_app.uri_policy import UriPolicy


SOURCE_KEY = "virtual_pipe_organ_catalog_2026_08_17"
CATALOGUE_SOURCES = {
    "G7T3-YP55-5": ("https://www.pipeloops.com/sampleset_downloads.php", "c2f56f902786109d49015044a3a11f1ec4242b893e9bbab38777a88c7df1a76b"),
    "R0AZ-RB4S-S": ("https://www.hauptwerk.com/instruments/", "89a39b0c026fc7c002fbf98440452adc5334ef94a4ef5acc84b4ee9380e32cd5"),
    "CT9X-8CFT-T": ("https://paramountorganworks.com/scripts/downloads.html", "b8ceff57dcc0a36b4814fe064f99797c306a5a67c9152c323c08a6ca7e54d1a2"),
}


class VirtualInstrumentSourceFixture(PublicCatalogContext):
    policy = UriPolicy.for_release("1.6.0")

    def assert_ready(self):
        return {}

    def _has_entity_exports(self):
        return True

    def get_virtual_instrument(self, identifier):
        token = identifier.removeprefix("MDVS:VMIN:")
        if token not in CATALOGUE_SOURCES:
            return None
        source_url, row_sha = CATALOGUE_SOURCES[token]
        return {"id": f"MDVS:VMIN:{token}", "evidence": {
            "sourceKey": SOURCE_KEY, "sourceUrl": source_url, "sourceUrls": [source_url],
            "researchDate": "2026-08-16", "rowSha256": row_sha,
        }, "sourcePayload": {"excluded": "source payload"}}

    def release_resource_lookup(self, operation, key):
        def rows(query, params):
            if "from virtual_instrument_detail" in query:
                record = self.get_virtual_instrument(params[0])
                return [{"payload_json": {"evidence": record["evidence"]}}] if record else []
            return []

        return ReleaseResourceReader(rows).lookup(operation, key)


@pytest.fixture
def client():
    return create_public_app(Settings(uri_release_version="1.6.0"), repository=VirtualInstrumentSourceFixture()).test_client()


@pytest.mark.parametrize("token", CATALOGUE_SOURCES)
def test_virtual_instrument_source_index_links_the_retained_catalogue_source(client, token):
    identifier = "MDVS:VMIN:" + token
    source_url, row_sha = CATALOGUE_SOURCES[token]
    response = client.get(f"/api/exports/virtual_instrument/{quote(identifier, safe='')}/sources")
    assert response.status_code == 200
    index = response.get_json()
    assert index["mdvsId"] == identifier
    assert index["total"] == 1
    assert index["rightsBoundary"] == {"rawPayloadIncluded": False, "sourceProseIncluded": False}
    [item] = index["items"]
    assert item["sourceRecordId"] == f"vmi-source:{SOURCE_KEY}:{identifier}"
    assert item["sourceUrl"] == source_url
    assert item["sourceRowSha256"] == row_sha
    assert "excluded" not in response.get_data(as_text=True)
    projection = client.get(item["structuredJsonUrl"])
    assert projection.status_code == 200
    assert item["sourceRecordId"] in projection.get_json()["identifiers"]
    assert source_url in projection.get_data(as_text=True)


def test_unknown_virtual_instrument_source_index_returns_not_found(client):
    response = client.get("/api/exports/virtual_instrument/DOES-NOTX-T/sources")
    assert response.status_code == 404
    assert response.get_json() == {"error": "entity_not_found"}
