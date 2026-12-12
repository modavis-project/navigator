"""Collection-level provenance for Navigator's public data and map views."""

import json
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from .instrument_history import INSTRUMENT_REPORTS

from flask import jsonify, request


@lru_cache(maxsize=3)
def source_catalogue(filename):
    return json.loads(Path(__file__).with_name(filename).read_text(encoding="utf-8"))


_HISTORY_TOPICS = {
    "destruction": ("destruction", "Zerstörung"),
    "loss": ("loss", "Verlust"),
    "partial_loss": ("loss of components", "Verlust von Bauteilen"),
    "relocation": ("relocation", "Versetzung"),
    "replacement": ("replacement", "Ersatz"),
    "dismantling": ("dismantling", "Abbau"),
    "restoration": ("restoration", "Restaurierung"),
    "reconstruction": ("reconstruction", "Rekonstruktion"),
}


def _history_sources():
    """Credit each publisher once. Individual citations belong on instrument pages."""
    publishers = {}
    for reports in INSTRUMENT_REPORTS.values():
        for report in reports:
            key = (report["publisher"], urlsplit(report["url"]).hostname)
            publishers.setdefault(key, set()).add(report["kind"])
    sources = []
    for (name, host), topics in sorted(publishers.items()):
        labels = [_HISTORY_TOPICS[key] for key in sorted(topics)]
        sources.append({
            "id": f"instrument-history-{host}",
            "name": {"en": name, "de": name},
            "url": "https://www.glasgowlife.org.uk/" if host == "www.yumpu.com" else f"https://{host}/",
            "purpose": {
                "en": "Supplementary evidence of " + ", ".join(en for en, _ in labels) + " for individual organs.",
                "de": "Ergänzende Belege zur Geschichte einzelner Orgeln (" + ", ".join(de for _, de in labels) + ").",
            },
        })
    return {
        "id": "instrument-history",
        "label": {"en": "Historical instrument status", "de": "Instrumentengeschichte"},
        "sources": sources,
    }


def sources_document(catalog):
    release = catalog.repo.policy.release_version
    descriptions = source_catalogue("navigator_pod_sources.json")
    organ_sources = []
    for collection in catalog.source_collections():
        key = collection["source_key"]
        details = descriptions.get(key, {})
        name = details.get("name", key.replace("_", " "))
        purpose = details.get("purpose", {
            "en": "Contributes organ records and their provenance to the published Pipe Organ Dataset.",
            "de": "Liefert Orgeldatensätze und ihre Herkunftsnachweise für das veröffentlichte Pipe Organ Dataset.",
        })
        organ_sources.append({
            "id": f"pod-{key}",
            "name": {"en": name, "de": name},
            "purpose": purpose,
            "recordCount": collection["source_record_count"],
            **({"url": details["url"]} if "url" in details else {}),
        })
    categories = []
    if organ_sources:
        categories.append({
            "id": "organ-catalogues",
            "label": {"en": "Organ catalogues", "de": "Orgelkataloge"},
            "sources": sorted(organ_sources, key=lambda source: source["name"]["en"].casefold()),
        })
    if getattr(catalog.repo, "source_release_version", release) == "1.6.0":
        categories.append(_history_sources())
    categories.extend(source_catalogue("navigator_reference_sources.json"))
    categories.extend(source_catalogue("navigator_map_sources.json"))
    return {"releaseVersion": release, "categories": categories}


def register_sources_guide(app, catalog):
    @app.get("/api/about/sources")
    def public_sources_guide():
        if request.args:
            return jsonify({"error": "This endpoint accepts no query parameters"}), 400
        response = jsonify(sources_document(catalog))
        response.headers["Cache-Control"] = "public, max-age=300"
        response.add_etag()
        return response.make_conditional(request)
