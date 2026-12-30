"""Capture the default catalogue pages from a verified public POD reader."""

import argparse
from collections.abc import Sequence
import json
from pathlib import Path
import re
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from navigator_app.catalogue_first_page import CATALOGUE_PAGE_VERSION, catalogue_snapshot


PAGES = {
    "organs": ("/api/organs?limit=50&offset=0&sort=stops&include_facets=0", 50),
    "people": ("/api/persons?limit=18&offset=0", 18),
    "events": ("/api/events?limit=12&offset=0", 12),
    "scores": ("/api/scores?mode=surface&limit=36&evidence_strength=strong&sort=analyzed", 36),
    "literature": ("/api/literature?mode=surface&limit=20&sort=newest", 20),
    "temperaments": ("/api/temperaments?mode=surface&limit=6", 6),
    "virtual-instruments": ("/api/virtual-instruments?limit=12&offset=0&independently_distributed=yes", 12),
    "stop-wordings": ("/api/vocab/usage/stops", 30),
}
PUBLIC_LIST_FACETS = {
    "scores": ("collections", "formats", "evidence", "analysis"),
    "literature": ("collections", "publicationTypes", "containerTypes", "confidences", "authors", "venues"),
    "temperaments": ("groups", "precision", "commentary"),
    "virtual-instruments": ("producers", "platforms", "accessCategories", "countries", "granularities", "sortOptions"),
}
PUBLIC_LIST_DEFAULTS = {
    "scores": {"mode": "surface", "sort": "analyzed"},
    "literature": {"mode": "surface", "sort": "newest"},
    "temperaments": {"mode": "surface"},
    "stop-wordings": {"family": "stops", "query": "", "sort": "frequency"},
}
PUBLIC_LIST_ROW_FIELDS = {
    "scores": {"scoreId": str, "collection": dict, "formats": list},
    "literature": {"literatureId": str, "source": dict, "authors": list},
    "temperaments": {"id": str, "precision": dict, "commentary": dict, "toneOrder": list, "centValues": list},
    "virtual-instruments": {
        "id": str, "relationships": dict, "platforms": dict,
        "localAvailability": dict, "availability": dict, "physicalInstrument": dict,
    },
}
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def generate(origin: str, release: str, output: Path, *, pages: Sequence[str] | None = None) -> None:
    source = urlsplit(origin)
    if (not source.hostname or source.username or source.password or source.query or source.fragment
            or source.path not in {"", "/"}
            or (source.scheme != "https" and not (source.scheme == "http" and source.hostname in {"127.0.0.1", "::1"}))):
        raise ValueError("Use an HTTPS origin or a loopback HTTP reader")
    selected = PAGES if pages is None else dict.fromkeys(pages)
    if not selected or any(page not in PAGES for page in selected):
        raise ValueError("Choose supported catalogue pages")
    base = origin.rstrip("/")
    opener = build_opener(_NoRedirect())

    def read(path, *, timeout=45):
        request = Request(base + path, headers={"Accept": "application/json", "Cache-Control": "no-cache"})
        with opener.open(request, timeout=timeout) as response:
            content = response.read(MAX_RESPONSE_BYTES + 1)
            if len(content) > MAX_RESPONSE_BYTES:
                raise ValueError(f"Catalogue response exceeds the size limit at {path}")
        return json.loads(content)

    before = read("/api/release-context")
    if (before.get("dataProfile") != "pod-1.5-public" or before.get("readOnly") is not True
            or before.get("releaseVersion") != release or not before.get("readSnapshot")):
        raise ValueError("The reader does not serve the expected verified public release")
    binding = read("/api/discovery/context").get("snapshot", {})
    digest = catalogue_snapshot(binding, reader=before["readSnapshot"])
    # Older readers advertise a dataset-only page key. Verify it explicitly.
    legacy = catalogue_snapshot(binding)
    if before.get("catalogueSnapshot", legacy) == legacy:
        digest = legacy
    if (not digest or binding.get("sourceReleaseVersion") != before.get("sourceReleaseVersion")
            or before.get("catalogueSnapshot", digest) != digest):
        raise ValueError("The catalogue reader has an inconsistent snapshot binding")

    packets = {}
    for page in selected:
        path, limit = PAGES[page]
        try:
            result = read(path)
        except HTTPError as error:
            if page == "stop-wordings" and pages is None and error.code in {404, 503}:
                # The research workbench may be unavailable on this deployment.
                continue
            raise
        if not isinstance(result, dict):
            raise ValueError(f"The {page} response is incomplete")
        total, items = result.get("total"), result.get("items")
        if (type(total) is not int or not 0 <= total <= 2**53 - 1
                or type(result.get("limit")) is not int or result["limit"] != limit
                or type(result.get("offset")) is not int or result["offset"] != 0
                or not isinstance(items, list) or len(items) != min(limit, total)
                or any(not isinstance(item, dict) for item in items)):
            raise ValueError(f"The {page} response is incomplete")
        if page in PUBLIC_LIST_FACETS:
            facets = result.get("facets")
            if not isinstance(facets, dict) or any(not isinstance(facets.get(key), list) for key in PUBLIC_LIST_FACETS[page]):
                raise ValueError(f"The {page} response is missing catalogue facets")
        if page == "virtual-instruments" and (not isinstance(result.get("counts"), dict)
                or not isinstance(result.get("reviewQueues"), list)):
            raise ValueError(f"The {page} response is missing catalogue counts or queues")
        if any(result.get(key) != expected for key, expected in PUBLIC_LIST_DEFAULTS.get(page, {}).items()):
            raise ValueError(f"The {page} response does not use the default catalogue selection")
        fields = PUBLIC_LIST_ROW_FIELDS.get(page, {})
        if any(not isinstance(item.get(key), expected) for item in items for key, expected in fields.items()):
            raise ValueError(f"The {page} response is missing catalogue row fields")
        if page == "virtual-instruments" and any(not isinstance(item["relationships"].get("organDecision"), dict) for item in items):
            raise ValueError(f"The {page} response is missing catalogue row fields")
        if page == "scores" and any(item.get("evidenceStrength") != "strong" for item in items):
            raise ValueError("The scores response includes editions outside the default evidence filter")
        if page == "stop-wordings" and (
            not re.fullmatch(r"[a-f0-9]{64}", before["readSnapshot"])
            or result.get("publicCoreSha256") != binding["publicCoreSha256"]
            or result.get("hasMore") is not (total > limit)
            or any(not isinstance(result.get(key), str) for key in ("title", "group", "description"))
            or any(not isinstance(item.get("key"), str) or not isinstance(item.get("label"), str)
                   or type(item.get("occurrences")) is not int or item["occurrences"] <= 0
                   or not isinstance(item.get("href"), str) or not item["href"].startswith("/vocab/usage/stops?")
                   for item in items)
        ):
            raise ValueError("The stop wording page has invalid rows or snapshot binding")
        packets[page] = {
            "version": CATALOGUE_PAGE_VERSION, "catalogueSnapshot": digest,
            "page": page, "response": result,
        }
        if page == "stop-wordings":
            packets[page]["readSnapshot"] = before["readSnapshot"]
    if "organs" in packets:
        try:
            facet_response = read("/api/organs/facets", timeout=5)
        except (OSError, ValueError):
            facet_response = None
        facets = facet_response.get("facets") if isinstance(facet_response, dict) else None
        builders = facets.get("builders") if isinstance(facets, dict) else None
        if isinstance(builders, list):
            packets["organs"]["exploreBuilders"] = [
                {"builder": row["builder"], "count": row["count"]}
                for row in builders if isinstance(row, dict) and isinstance(row.get("builder"), str)
                and row["builder"].strip() and row["builder"] != "Builder unknown"
                and type(row.get("count")) is int and 0 < row["count"] <= 2**53 - 1
            ][:4]
    after = read("/api/release-context")
    if (after.get("readSnapshot") != before["readSnapshot"]
            or after.get("catalogueSnapshot") != before.get("catalogueSnapshot")):
        raise ValueError("The active release changed during catalogue generation")

    output.mkdir(parents=True)
    for page, payload in packets.items():
        (output / f"{page}.json").write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n",
            encoding="utf-8",
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--release", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--page", action="append", choices=PAGES, help="Capture only this page. Repeat to select multiple pages.")
    args = parser.parse_args()
    generate(args.origin, args.release, args.output, pages=args.page)


if __name__ == "__main__":
    main()
