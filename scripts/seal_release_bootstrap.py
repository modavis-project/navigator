"""Embed the paired public reader's verified context in built Navigator HTML."""

import argparse
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
from stat import S_IMODE
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


BOOTSTRAP_ID = "navigator-release-bootstrap"
BOOTSTRAP_VERSION = 1
SHA256 = re.compile(r"[0-9a-f]{64}")
MAX_CONTEXT_BYTES = 32 * 1024
READER_TIMEOUT_SECONDS = 15
CONTEXT_TEXT_FIELDS = (
    "releaseVersion", "publicationLabel", "guideUrl", "documentationUrl",
    "documentationPolicy", "title", "summary", "changeFocus",
)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _BootstrapMarker(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found = False

    def handle_starttag(self, _tag, attrs):
        self.found |= ("id", BOOTSTRAP_ID) in attrs


def _valid_digest(value):
    return isinstance(value, str) and SHA256.fullmatch(value) is not None


def _read_context(origin, release, read_snapshot):
    source = urlsplit(origin)
    if (not source.hostname or source.username is not None or source.password is not None
            or source.query or source.fragment or source.path not in {"", "/"}
            or (source.scheme != "https" and not (
                source.scheme == "http" and source.hostname in {"127.0.0.1", "::1"}
            ))):
        raise ValueError("Use an HTTPS origin or a loopback HTTP reader")
    if not _valid_digest(read_snapshot):
        raise ValueError("Supply the paired reader's exact readSnapshot SHA-256")

    request = Request(origin.rstrip("/") + "/api/release-context", headers={
        "Accept": "application/json",
        "Cache-Control": "no-cache",
    })
    with build_opener(_NoRedirect()).open(request, timeout=READER_TIMEOUT_SECONDS) as response:
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            raise ValueError("The paired reader did not return release context JSON")
        content = response.read(MAX_CONTEXT_BYTES + 1)
    if len(content) > MAX_CONTEXT_BYTES:
        raise ValueError("The release context exceeds the size limit")
    context = json.loads(content)
    if (not isinstance(context, dict)
            or context.get("dataProfile") != "pod-1.5-public"
            or context.get("releaseState") != "public_release_active"
            or context.get("publicationAuthorized") is not True
            or context.get("readOnly") is not True
            or "fixture" in context
            or context.get("releaseVersion") != release
            or context.get("readSnapshot") != read_snapshot
            or ("catalogueSnapshot" in context and not _valid_digest(context["catalogueSnapshot"]))):
        raise ValueError("The reader does not serve the paired active read-only public release")
    capabilities = context.get("capabilities")
    limitations = context.get("limitations")
    definitions = context.get("countDefinitions")
    if (not all(isinstance(context.get(field), str) for field in CONTEXT_TEXT_FIELDS)
            or not release.strip()
            or not isinstance(capabilities, list) or not all(isinstance(item, str) for item in capabilities)
            or "authentication" in capabilities
            or not isinstance(limitations, list) or not all(isinstance(item, str) for item in limitations)
            or not isinstance(definitions, list) or not all(
                isinstance(item, dict) and isinstance(item.get("label"), str) and isinstance(item.get("definition"), str)
                for item in definitions
            )):
        raise ValueError("The paired reader returned incomplete release metadata")
    return context


def _inject(html, payload):
    marker = _BootstrapMarker()
    marker.feed(html)
    marker.close()
    if marker.found or html.count("</head>") != 1:
        raise ValueError("Expected one head and no existing release bootstrap in built index.html")
    return html.replace(
        "</head>",
        f'<script type="application/json" id="{BOOTSTRAP_ID}">{payload}</script>\n</head>',
        1,
    )


def _replace(path, html):
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            output.write(html)
            os.fchmod(output.fileno(), S_IMODE(path.stat().st_mode))
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def seal(origin, release, read_snapshot, distributions):
    paths = [Path(directory) / "index.html" for directory in distributions]
    if (not paths or len(set(path.resolve() for path in paths)) != len(paths)
            or any(not path.is_file() or path.is_symlink() for path in paths)):
        raise ValueError("Supply distinct built frontend directories with regular index.html files")

    context = _read_context(origin, release, read_snapshot)
    payload = json.dumps(
        {"version": BOOTSTRAP_VERSION, "context": context},
        ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).replace("<", r"\u003c")
    # Validate every target before writing. One verified payload also keeps
    # independent builds reproducible after sealing.
    sealed = [(path, _inject(path.read_bytes().decode("utf-8"), payload)) for path in paths]
    for path, html in sealed:
        _replace(path, html)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", required=True, help="Origin of the paired candidate reader")
    parser.add_argument("--release", required=True, help="Expected public release version")
    parser.add_argument("--read-snapshot", required=True, help="Verified readSnapshot of that candidate")
    parser.add_argument("--dist", type=Path, action="append", required=True, help="Built frontend directory to seal")
    args = parser.parse_args()
    seal(args.origin, args.release, args.read_snapshot, args.dist)


if __name__ == "__main__":
    main()
