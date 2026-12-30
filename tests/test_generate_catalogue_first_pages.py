import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from scripts.generate_catalogue_first_pages import catalogue_snapshot, generate


BINDING = {
    "sourceReleaseVersion": "1.6.0",
    "publicCoreSha256": "a" * 64,
    "publicManifestSha256": "b" * 64,
    "identifierLedgerSha256": "c" * 64,
    "uriPolicyVersion": "2",
}
SNAPSHOT = catalogue_snapshot(BINDING)
BUILDERS = [{"builder": "Example workshop", "count": 27}]
CONTEXT = {
    "dataProfile": "pod-1.5-public",
    "readOnly": True,
    "releaseVersion": "1.6.0",
    "sourceReleaseVersion": "1.6.0",
    "readSnapshot": "d" * 64,
    "catalogueSnapshot": SNAPSHOT,
}
FIRST_PAGES = {
    "organs": ("/api/organs?limit=50&offset=0&sort=stops&include_facets=0", 50),
    "people": ("/api/persons?limit=18&offset=0", 18),
    "events": ("/api/events?limit=12&offset=0", 12),
    "scores": ("/api/scores?mode=surface&limit=36&evidence_strength=strong&sort=analyzed", 36),
    "literature": ("/api/literature?mode=surface&limit=20&sort=newest", 20),
    "temperaments": ("/api/temperaments?mode=surface&limit=6", 6),
    "virtual-instruments": ("/api/virtual-instruments?limit=12&offset=0&independently_distributed=yes", 12),
    "stop-wordings": ("/api/vocab/usage/stops", 30),
}
FACETS = {
    "scores": ("collections", "formats", "evidence", "analysis"),
    "literature": ("collections", "publicationTypes", "containerTypes", "confidences", "authors", "venues"),
    "temperaments": ("groups", "precision", "commentary"),
    "virtual-instruments": ("producers", "platforms", "accessCategories", "countries", "granularities", "sortOptions"),
}
DEFAULT_ROWS = {
    "scores": {"scoreId": "score", "collection": {"key": "fixture"}, "formats": ["pdf"], "evidenceStrength": "strong"},
    "literature": {"literatureId": "work", "source": {"key": "fixture"}, "authors": []},
    "temperaments": {"id": "temperament", "precision": {}, "commentary": {}, "toneOrder": [], "centValues": []},
    "virtual-instruments": {
        "id": "instrument", "relationships": {"organDecision": {"targets": []}}, "platforms": {"all": []},
        "availability": {}, "physicalInstrument": {}, "localAvailability": {"state": "not_in_public_dataset"},
    },
    "stop-wordings": {"key": "principal", "label": "Principal", "occurrences": 12, "href": "/vocab/usage/stops?term=Principal"},
}


@pytest.fixture
def reader():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            if self.path == "/api/release-context":
                payload = CONTEXT.copy()
                if server.changes_snapshot and requests.count(self.path) > 1:
                    payload["readSnapshot"] = "e" * 64
            else:
                payload = payloads.get(self.path)
            if payload is None:
                self.send_error(404)
                return
            content = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *_):
            pass

    requests = []
    payloads = {
        "/api/discovery/context": {"snapshot": BINDING},
        "/api/organs/facets": {"facets": {"builders": [
            {"builder": "Builder unknown", "count": 100}, *BUILDERS,
            {"builder": "Invalid", "count": False},
        ]}},
    }
    for page, (uri, limit) in FIRST_PAGES.items():
        row = {"title": "Köln", **DEFAULT_ROWS.get(page, {"id": page})}
        payload = {"items": [row], "total": 1, "limit": limit, "offset": 0}
        if page in FACETS:
            payload["facets"] = dict.fromkeys(FACETS[page], [])
        if page in {"scores", "literature", "temperaments"}:
            payload["mode"] = "surface"
        if page in {"scores", "literature"}:
            payload["sort"] = "analyzed" if page == "scores" else "newest"
        if page == "virtual-instruments":
            payload.update(counts={"canonicalVmiInstruments": 1}, reviewQueues=[])
        if page == "stop-wordings":
            payload.update(family="stops", query="", sort="frequency", hasMore=False,
                           title="Stops", description="Recorded wording", group="designations",
                           publicCoreSha256=BINDING["publicCoreSha256"])
        payloads[uri] = payload

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.origin = f"http://127.0.0.1:{server.server_port}"
        server.requests = requests
        server.payloads = payloads
        server.changes_snapshot = False
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(timeout=2)


def test_capture_keeps_exact_default_queries_and_snapshot_envelopes(tmp_path, reader):
    output = tmp_path / "pages"
    generate(reader.origin, "1.6.0", output)

    assert reader.requests == [
        "/api/release-context", "/api/discovery/context",
        *(uri for uri, _ in FIRST_PAGES.values()), "/api/organs/facets", "/api/release-context",
    ]
    for page, (uri, _) in FIRST_PAGES.items():
        assert json.loads((output / f"{page}.json").read_bytes()) == {
            "version": 1, "page": page, "catalogueSnapshot": SNAPSHOT, "response": reader.payloads[uri],
            **({"exploreBuilders": BUILDERS} if page == "organs" else {}),
            **({"readSnapshot": CONTEXT["readSnapshot"]} if page == "stop-wordings" else {}),
        }


def test_capture_subset_skips_other_catalogue_requests(tmp_path, reader):
    output = tmp_path / "pages"
    generate(reader.origin, "1.6.0", output, pages=["scores", "scores", "literature"])

    assert set(reader.requests) == {
        "/api/release-context", "/api/discovery/context", FIRST_PAGES["scores"][0], FIRST_PAGES["literature"][0],
    }
    assert sorted(path.name for path in output.iterdir()) == ["literature.json", "scores.json"]


def test_missing_shortcuts_do_not_block_explore_examples(tmp_path, reader):
    del reader.payloads["/api/organs/facets"]
    output = tmp_path / "pages"
    generate(reader.origin, "1.6.0", output, pages=["organs"])
    packet = json.loads((output / "organs.json").read_bytes())
    assert "exploreBuilders" not in packet
    assert packet["response"] == reader.payloads[FIRST_PAGES["organs"][0]]


def test_missing_workbench_keeps_other_startup_pages(tmp_path, reader):
    del reader.payloads[FIRST_PAGES["stop-wordings"][0]]
    output = tmp_path / "pages"
    generate(reader.origin, "1.6.0", output)
    assert sorted(path.stem for path in output.iterdir()) == sorted(FIRST_PAGES.keys() - {"stop-wordings"})


def test_capture_rejects_missing_facets_before_writing_any_pages(tmp_path, reader):
    output = tmp_path / "pages"
    del reader.payloads[FIRST_PAGES["scores"][0]]["facets"]["evidence"]

    with pytest.raises(ValueError, match="scores response is missing catalogue facets"):
        generate(reader.origin, "1.6.0", output)
    assert not output.exists()


@pytest.mark.parametrize(("page", "path", "value", "error"), [
    ("scores", ("sort",), "title", "default catalogue selection"),
    ("scores", ("items", 0, "evidenceStrength"), "candidate", "default evidence filter"),
    ("literature", ("items", 0, "authors"), None, "missing catalogue row fields"),
    ("temperaments", ("items", 0, "precision"), [], "missing catalogue row fields"),
    ("virtual-instruments", ("items", 0, "relationships"), None, "missing catalogue row fields"),
    ("stop-wordings", ("publicCoreSha256",), "9" * 64, "invalid rows or snapshot binding"),
    ("stop-wordings", ("sort",), "alphabetical", "default catalogue selection"),
    ("virtual-instruments", ("items", 0, "relationships", "organDecision"), None, "missing catalogue row fields"),
])
def test_capture_rejects_incompatible_page_before_writing(tmp_path, reader, page, path, value, error):
    output = tmp_path / "pages"
    node = reader.payloads[FIRST_PAGES[page][0]]
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value

    with pytest.raises(ValueError, match=error):
        generate(reader.origin, "1.6.0", output, pages=[page])
    assert not output.exists()


def test_capture_writes_nothing_when_reader_switches_snapshot(tmp_path, reader):
    output = tmp_path / "pages"
    reader.changes_snapshot = True

    with pytest.raises(ValueError, match="active release changed"):
        generate(reader.origin, "1.6.0", output, pages=["scores"])
    assert not output.exists()


def test_reader_bound_organs_and_stale_catalogue_snapshot(tmp_path, monkeypatch):
    from io import BytesIO
    from scripts import generate_catalogue_first_pages as pages

    context = {**CONTEXT, "catalogueSnapshot": catalogue_snapshot(BINDING, reader=CONTEXT["readSnapshot"])}
    assert context["catalogueSnapshot"] != SNAPSHOT
    packets = {
        "/api/release-context": context,
        "/api/discovery/context": {"snapshot": BINDING},
        FIRST_PAGES["organs"][0]: {"items": [], "offset": 0, "total": 0, "limit": 50},
        "/api/organs/facets": {},
    }

    class Reader:
        def open(self, request, timeout):
            return BytesIO(json.dumps(packets[request.selector]).encode())

    monkeypatch.setattr(pages, "build_opener", lambda *_: Reader())
    output = tmp_path / "catalogue"
    generate("https://reader.test", "1.6.0", output, pages=["organs"])
    packet = json.loads((output / "organs.json").read_text())
    assert packet["catalogueSnapshot"] == context["catalogueSnapshot"]
    context["readSnapshot"] = "e" * 64
    with pytest.raises(ValueError, match="inconsistent snapshot binding"):
        generate("https://reader.test", "1.6.0", tmp_path / "stale", pages=["organs"])
