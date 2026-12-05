"""Collection-level provenance for Navigator's public data and map views."""

import json
from functools import lru_cache
from pathlib import Path

from flask import jsonify, request


@lru_cache(maxsize=3)
def source_catalogue(filename):
    return json.loads(Path(__file__).with_name(filename).read_text(encoding="utf-8"))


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
