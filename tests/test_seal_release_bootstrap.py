import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError

import pytest

from scripts.seal_release_bootstrap import BOOTSTRAP_ID, MAX_CONTEXT_BYTES, seal


HTML = "<!doctype html><html><head><title>Navigator</title></head><body>Startup</body></html>"
CONTEXT = {
    "dataProfile": "pod-1.5-public",
    "releaseVersion": "1.6.0",
    "releaseState": "public_release_active",
    "publicationAuthorized": True,
    "publicationLabel": "Public dataset",
    "readOnly": True,
    "readSnapshot": "1" * 64,
    "catalogueSnapshot": "2" * 64,
    "guideUrl": "/about/release",
    "documentationUrl": "",
    "documentationPolicy": "See the dataset record.",
    "title": "A </script> source <script> description",
    "summary": "Find records.",
    "changeFocus": "Browse the catalogue.",
    "capabilities": ["map"],
    "limitations": [],
    "countDefinitions": [],
}


@pytest.fixture
def reader():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("Accept"), self.headers.get("Authorization")))
            if self.server.redirect:
                self.send_response(302)
                self.send_header("Location", "/unexpected")
                self.end_headers()
                return
            payload = json.dumps(self.server.context).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_):
            pass

    seen = []
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.redirect = False
        server.context = CONTEXT.copy()
        server.seen = seen
        server.origin = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(timeout=2)


def build(tmp_path, name):
    dist = tmp_path / name
    dist.mkdir()
    (dist / "index.html").write_text(HTML, encoding="utf-8")
    return dist


def test_seals_independent_shells_with_one_verified_script_safe_payload(tmp_path, reader):
    first, second = (build(tmp_path, name) for name in ("a", "b"))
    seal(reader.origin, CONTEXT["releaseVersion"], CONTEXT["readSnapshot"], [first, second])
    assert reader.seen == [("/api/release-context", "application/json", None)]

    html = (first / "index.html").read_bytes()
    assert html == (second / "index.html").read_bytes()
    assert html.count(b"</script>") == 1
    start = f'<script type="application/json" id="{BOOTSTRAP_ID}">'.encode()
    payload = html.split(start, 1)[1].split(b"</script>", 1)[0]
    assert json.loads(payload) == {"version": 1, "context": CONTEXT}
    assert b"<" not in payload
    assert html.replace(start + payload + b"</script>\n", b"").decode() == HTML


@pytest.mark.parametrize("change", [
    {"dataProfile": "internal"},
    {"releaseState": "public_reproducibility_projection"},
    {"publicationAuthorized": False},
    {"readOnly": False},
    {"releaseVersion": "1.5.5"},
    {"readSnapshot": "3" * 64},
    {"catalogueSnapshot": "malformed"},
    {"fixture": {"synthetic": True}},
    {"capabilities": ["map", "authentication"]},
    {"capabilities": None},
    {"limitations": [None]},
    {"countDefinitions": [{"label": "Organ records"}]},
    {"title": "x" * MAX_CONTEXT_BYTES},
])
def test_rejects_unpaired_or_invalid_context_and_leaves_build_intact(tmp_path, reader, change):
    dist = build(tmp_path, "dist")
    reader.context.update(change)

    with pytest.raises(ValueError):
        seal(reader.origin, CONTEXT["releaseVersion"], CONTEXT["readSnapshot"], [dist])

    assert (dist / "index.html").read_text(encoding="utf-8") == HTML


def test_does_not_follow_redirect_or_overwrite_a_previously_sealed_shell(tmp_path, reader):
    first, second = (build(tmp_path, name) for name in ("a", "b"))
    reader.redirect = True
    with pytest.raises(HTTPError, match="302"):
        seal(reader.origin, CONTEXT["releaseVersion"], CONTEXT["readSnapshot"], [first])
    assert reader.seen == [("/api/release-context", "application/json", None)]

    reader.redirect = False
    seal(reader.origin, CONTEXT["releaseVersion"], CONTEXT["readSnapshot"], [second])
    sealed = (second / "index.html").read_bytes()
    with pytest.raises(ValueError, match="no existing release bootstrap"):
        seal(reader.origin, CONTEXT["releaseVersion"], CONTEXT["readSnapshot"], [first, second])
    assert (first / "index.html").read_text(encoding="utf-8") == HTML
    assert (second / "index.html").read_bytes() == sealed
