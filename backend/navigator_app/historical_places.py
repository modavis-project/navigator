"""Read-only, separately versioned historical place and area evidence."""

from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
import hashlib
import json
import os
from pathlib import Path
import re
import unicodedata
from urllib.parse import unquote, urlencode, urlsplit

from flask import jsonify, request

from .public_areas import _identifier_from_route


CATALOGUE = json.loads(Path(__file__).with_name("historical_places_2026-12-05.json").read_text(encoding="utf-8"))
EDITION = CATALOGUE["edition"]
SOURCES = CATALOGUE["sources"]
PLACES = {item["id"]: item for item in CATALOGUE["places"]}
AREAS = {item["id"]: item for item in CATALOGUE["areas"]}
REGIONS = {
    "southern-transylvania": ("Southern Transylvania", "Südliches Siebenbürgen"),
    "saxony": ("Saxony, Germany", "Sachsen, Deutschland"),
    "germany": ("Germany", "Deutschland"),
}
KINDS = {"place": PLACES, "area": AREAS}
GERMAN_EXPANSIONS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue"})
CATALOGUE_CONTRACT = "modavis.historical-gazetteer-editions/v1"


@dataclass(frozen=True)
class HistoricalCatalogue:
    edition: str
    sources: dict
    places: dict
    areas: dict

    @classmethod
    def load(cls, data):
        return cls(data["edition"], data["sources"], {item["id"]: item for item in data["places"]},
                   {item["id"]: item for item in data["areas"]})

    @cached_property
    def kinds(self):
        return {"place": self.places, "area": self.areas}

    @cached_property
    def search_index(self):
        return tuple(_search_index(self))

    @cached_property
    def area_features(self):
        return {(area["region"], str(boundary["year"]), boundary["sourceFeatureId"]): (area, boundary["version"])
                for area in self.areas.values() for boundary in area["boundaries"]}

    @cached_property
    def modern_links(self):
        return _related_index(self)

    @cached_property
    def regions(self):
        return {item["region"] for records in self.kinds.values() for item in records.values()}


BUILTIN_CATALOGUE = HistoricalCatalogue(EDITION, SOURCES, PLACES, AREAS)


class HistoricalCatalogues:
    def __init__(self, path=None):
        self.active = BUILTIN_CATALOGUE
        self._catalogues = {BUILTIN_CATALOGUE.edition: BUILTIN_CATALOGUE}
        if not path:
            return
        path = Path(path).resolve()
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if manifest.get("contract") != CATALOGUE_CONTRACT:
            raise ValueError("Invalid historical catalogue manifest")
        for item in manifest["files"]:
            source = (path.parent / item["path"]).resolve()
            if not source.is_relative_to(path.parent) or source.stat().st_size > 8 * 1024 * 1024:
                raise ValueError("Invalid historical catalogue file")
            data = source.read_bytes()
            if hashlib.sha256(data).hexdigest() != item["sha256"]:
                raise ValueError("Historical catalogue checksum mismatch")
            catalogue = HistoricalCatalogue.load(json.loads(data))
            if (catalogue.edition != item["edition"] or catalogue.edition in self._catalogues
                    or not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{1,79}", catalogue.edition)):
                raise ValueError("Invalid or conflicting historical catalogue edition")
            self._catalogues[catalogue.edition] = catalogue
        self.active = self._catalogues[manifest["active"]]

    def resolve(self, edition=None):
        return self._catalogues.get(edition) if edition is not None else self.active


def _entity_url(kind, identifier):
    return f"/api/historical-{kind}s/{identifier}"


def _reference(item, catalogue):
    return {
        **item,
        "sourceTitle": catalogue.sources[item["source"]]["title"],
    }


def _map_url(region, boundary, coordinates, *, area=False, place=None, catalogue=None, pod=None):
    query = {
        "mode": "historical",
        "region": region,
        "date": boundary["year"],
        "edition": boundary["version"],
    }
    if catalogue:
        query["catalogue"] = catalogue
    if pod:
        query["pod"] = pod
    if area:
        query["unit"] = boundary["sourceFeatureId"]
    if place:
        query["place"] = place
    longitude, latitude = coordinates
    zoom = 10 if boundary.get("kind") != "county" else 8
    return f"/map?{urlencode(query)}#map={zoom}/{latitude}/{longitude}/0/0/mercator"


def _summary(kind, item):
    region = item["region"]
    context, context_de = _region_titles(region)
    result = {
        "id": item["id"],
        "kind": item["kind"],
        "title": item["title"],
        "entityType": f"historical-{kind}",
        "url": _entity_url(kind, item["id"]),
        "context": item.get("context", context),
        "contextDe": item.get("contextDe", context_de),
    }
    if item.get("titleDe"):
        result["titleDe"] = item["titleDe"]
    if kind == "area" and len(item["boundaries"]) == 1:
        result["dateLabel"] = item["boundaries"][0]["dateLabel"]
    return result


def _region_titles(region):
    default = region.replace("-", " ").capitalize()
    return REGIONS.get(region, (default, default))


def _boundary_record(area, boundary, catalogue, pod):
    source = catalogue.sources[boundary["source"]]
    return {
        **boundary,
        "region": area["region"],
        "kind": area["kind"],
        "sourceTitle": source["title"],
        "sourceUrl": source["url"],
        "sourceEdition": source["edition"],
        "license": source["license"],
        "licenseUrl": source["licenseUrl"],
        "simplified": source["simplified"],
        "mapUrl": _map_url(area["region"], {**boundary, "kind": area["kind"]}, boundary["coordinates"], area=True,
                           catalogue=catalogue.edition, pod=pod),
    }


def _jurisdiction_record(area, catalogue):
    boundary = area["boundaries"][0]
    parent = catalogue.areas.get(area.get("parentId"))
    title = area["title"]
    title_de = area["titleDe"]
    if parent:
        title = f"{title}, {parent['title']}"
        title_de = f"{title_de}, {parent['titleDe']}"
    return {
        "historicalAreaId": area["id"],
        "title": title,
        "titleDe": title_de,
        "year": boundary["year"],
        "dateLabel": boundary["dateLabel"],
        "precision": boundary["precision"],
        "basis": "point-in-source-boundary",
        "url": _entity_url("area", area["id"]),
        "sourceUrl": catalogue.sources[boundary["source"]]["url"],
    }


def _place_record(place, catalogue, pod=None):
    jurisdiction_areas = [catalogue.areas[identifier] for identifier in place.get("jurisdictionIds", [])]
    result = {
        **_summary("place", place),
        "edition": catalogue.edition,
        "names": [_reference(name, catalogue) for name in place["names"]],
        "links": place["links"],
        "jurisdictions": [_jurisdiction_record(area, catalogue) for area in jurisdiction_areas],
        "related": [{**_summary("area", area), "relationKind": "jurisdiction"} for area in jurisdiction_areas],
    }
    if place.get("events"):
        result["events"] = [_reference(event, catalogue) for event in place["events"]]
    if place.get("coordinates"):
        result.update(
            coordinates=place["coordinates"],
            coordinateBasis=place["coordinateBasis"],
            coordinateSource=place["coordinateSource"],
        )
    if jurisdiction_areas:
        boundary = jurisdiction_areas[0]["boundaries"][0]
        result["mapUrl"] = _map_url(place["region"], boundary, place["coordinates"], place=place["id"],
                                    catalogue=catalogue.edition, pod=pod)
    return result


def _place_dossier(place, catalogue, pod=None):
    result = _place_record(place, catalogue, pod)
    for name in result["names"]:
        if source_edition := catalogue.sources[name["source"]].get("edition"):
            name["sourceEdition"] = source_edition
    for jurisdiction in result["jurisdictions"]:
        boundary = catalogue.areas[jurisdiction["historicalAreaId"]]["boundaries"][0]
        jurisdiction["mapUrl"] = _map_url(place["region"], boundary, place["coordinates"], place=place["id"],
                                           catalogue=catalogue.edition, pod=pod)
    return result


def _map_place(place, catalogue):
    return {
        "id": place["id"],
        "title": place["title"],
        "url": _entity_url("place", place["id"]),
        "names": [name for name in place["names"] if name.get("language") in {"ro", "de", "hu"}],
        "coordinates": place["coordinates"],
        "coordinateBasis": place["coordinateBasis"],
        "coordinateSource": place["coordinateSource"],
        "jurisdictions": [_jurisdiction_record(catalogue.areas[identifier], catalogue) for identifier in place.get("jurisdictionIds", ())],
        "links": place["links"],
    }


def _area_record(area, catalogue, pod=None):
    boundaries = [_boundary_record(area, boundary, catalogue, pod) for boundary in area["boundaries"]]
    related = []
    parent = catalogue.areas.get(area.get("parentId"))
    if parent:
        related.append({**_summary("area", parent), "relationKind": "parent"})
    related.extend(
        {**_summary("area", child), "relationKind": "child"}
        for child in catalogue.areas.values() if child.get("parentId") == area["id"]
    )
    related.extend(
        {**_summary("place", place), "relationKind": "settlement"}
        for place in catalogue.places.values() if area["id"] in place.get("jurisdictionIds", ())
    )
    return {
        **_summary("area", area),
        "edition": catalogue.edition,
        "names": [
            {
                "text": boundary["sourceName"],
                "kind": "boundary-label",
                "snapshotYear": boundary["year"],
                "date": boundary["date"],
                "dateLabel": boundary["dateLabel"],
                "precision": boundary["precision"],
                "source": boundary["source"],
                "sourceKey": boundary["sourceCode"],
                "sourceTitle": boundary["sourceTitle"],
                "sourceUrl": boundary["sourceUrl"],
            }
            for boundary in boundaries
        ],
        "links": area.get("links", []),
        "boundary": boundaries[0],
        "boundaries": boundaries,
        "related": related,
        "mapUrl": boundaries[0]["mapUrl"],
    }


def _name_key(value):
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(character for character in decomposed if not unicodedata.combining(character))
    return " ".join(re.findall(r"[^\W_]+", plain))


def _search_index(catalogue):
    for kind, records in catalogue.kinds.items():
        for item in records.values():
            names = [item["title"]]
            if item.get("titleDe"):
                names.append(item["titleDe"])
            names.extend(name["text"] for name in item.get("names", ()))
            names.extend(boundary["sourceName"] for boundary in item.get("boundaries", ()))
            keys = [
                (name, {_name_key(name), _name_key(name.casefold().translate(GERMAN_EXPANSIONS))})
                for name in dict.fromkeys(names)
            ]
            scopes = [*item.get("names", ()), *item.get("boundaries", ()), *item.get("events", ())]
            if kind == "place":
                scopes.extend(boundary for identifier in item.get("jurisdictionIds", ())
                              for boundary in catalogue.areas[identifier]["boundaries"])
            intervals = set()
            for scope in scopes:
                year = scope.get("attestedYear") or scope.get("snapshotYear") or scope.get("year")
                date = scope.get("date", "")
                if year is None and re.match(r"^[0-9]{4}(?:-|$)", date):
                    year = int(date[:4])
                if type(year) is int:
                    intervals.add((year, scope.get("endYear") or year))
            yield kind, item, keys, intervals


def _historical_matches(query, kind, catalogue, *, region=None, entity_type=None, year=None):
    key = _name_key(query)
    matches = []
    if query.strip() and len(key) < 2:
        return matches
    for record_kind, item, names, intervals in catalogue.search_index:
        if ((kind is not None and kind != record_kind)
                or (region is not None and region != item["region"])
                or (entity_type is not None and entity_type != item["kind"])
                or (year is not None and not any(first <= year <= last for first, last in intervals))):
            continue
        result = _summary(record_kind, item)
        if key:
            candidates = [
                (0 if key in keys else 1, index, name)
                for index, (name, keys) in enumerate(names)
                if any(value.startswith(key) for value in keys)
            ]
            if not candidates:
                continue
            score, _, matched = min(candidates)
            if matched != item["title"]:
                result["matchedName"] = matched
        else:
            score = 0
        matches.append((score, _name_key(item["title"]), record_kind, item["id"], result))
    return [match[-1] for match in sorted(matches)]


def search_historical_entities(query, *, kind=None, limit=8, catalogue=BUILTIN_CATALOGUE):
    """Match curated names independently from the POD discovery index."""
    return _historical_matches(query, kind, catalogue)[:limit]


def _modern_key(kind, identifier):
    if not isinstance(identifier, str):
        return None
    if kind == "area":
        return _identifier_from_route(unquote(identifier))
    prefix = "MDVS:LOCN:" if kind == "place" else "MDVS:ENTY:"
    return identifier.upper().removeprefix(prefix)


def _related_index(catalogue):
    index = defaultdict(list)
    for record_kind, records in catalogue.kinds.items():
        for item in records.values():
            for link in item.get("links", ()):
                if link["kind"] not in {"place", "area", "organ"}:
                    continue
                route_id = urlsplit(link["url"]).path.rsplit("/", 1)[-1]
                identifier = _modern_key(link["kind"], route_id)
                index[link["kind"], identifier].append((record_kind, item))
    return index


def related_historical_entities(kind, identifier, *, catalogue=BUILTIN_CATALOGUE):
    """Return only curated matches, using the same stable identifiers as the public routes."""
    key = _modern_key(kind, identifier)
    if not key:
        return []
    return [_summary(record_kind, item) for record_kind, item in catalogue.modern_links.get((kind, key), ())]


def _public_json(value):
    response = jsonify(value)
    response.cache_control.public = True
    response.cache_control.max_age = 300
    response.add_etag()
    return response.make_conditional(request)


def _valid_arguments(allowed):
    return not set(request.args).difference(allowed) and all(
        len(request.args.getlist(key)) == 1 for key in request.args
    )


def register_historical_places(app, *, pod_version=None, catalogue_manifest_path=None):
    catalogues = HistoricalCatalogues(catalogue_manifest_path or os.environ.get("NAVIGATOR_HISTORICAL_CATALOGUE_MANIFEST"))
    app.extensions["historical_catalogues"] = catalogues
    app.extensions["historical_pod_version"] = pod_version

    def catalogue_missing():
        return jsonify({"error": "historical_geography_edition_not_found"}), 404

    @app.get("/api/map/historical-places")
    def public_historical_places():
        if not _valid_arguments({"region", "edition"}) or "region" not in request.args:
            return jsonify({"error": "invalid_historical_place_region"}), 400
        region = request.args["region"]
        catalogue = catalogues.resolve(request.args.get("edition"))
        if catalogue is None:
            return catalogue_missing()
        if region not in REGIONS and region not in catalogue.regions:
            return jsonify({"error": "historical_region_not_found"}), 404
        return _public_json({
            "edition": catalogue.edition,
            "region": region,
            "coverage": "selected-localities",
            "items": [_map_place(item, catalogue) for item in catalogue.places.values()
                      if item["region"] == region and item.get("coordinates")],
        })

    def entity_detail(identifier, kind, resource, project):
        if not _valid_arguments({"edition"}):
            return jsonify({"error": "invalid_historical_geography_query"}), 400
        catalogue = catalogues.resolve(request.args.get("edition"))
        if catalogue is None:
            return catalogue_missing()
        item = catalogue.kinds[kind].get(identifier)
        return (_public_json(project(item, catalogue, pod_version)) if item
                else (jsonify({"error": f"historical_{resource}_not_found"}), 404))

    @app.get("/api/historical-places/<identifier>")
    def historical_place_detail(identifier):
        return entity_detail(identifier, "place", "place", _place_dossier)

    @app.get("/api/historical-areas/<identifier>")
    def historical_area_detail(identifier):
        return entity_detail(identifier, "area", "area", _area_record)

    @app.get("/api/historical-geography/search")
    def historical_entity_search():
        args = request.args
        query = args.get("q", "")
        kind, region, entity_type, date = (args.get(key) for key in ("kind", "region", "type", "date"))
        if (not _valid_arguments({"q", "kind", "edition", "region", "type", "date", "limit", "offset"})
                or len(query) > 96 or kind not in {None, *KINDS}
                or any(value is not None and not re.fullmatch(r"[a-z0-9-]{1,60}", value) for value in (region, entity_type))
                or (date is not None and not re.fullmatch(r"[1-9][0-9]{0,3}", date))):
            return jsonify({"error": "invalid_historical_geography_query"}), 400
        try:
            offset, limit = int(args.get("offset", 0)), int(args.get("limit", 50))
        except ValueError:
            offset, limit = -1, 0
        if not 0 <= offset <= 100000 or not 1 <= limit <= 50:
            return jsonify({"error": "invalid_historical_geography_query"}), 400
        catalogue = catalogues.resolve(args.get("edition"))
        if catalogue is None:
            return catalogue_missing()
        matches = _historical_matches(query, kind, catalogue, region=region, entity_type=entity_type, year=int(date) if date else None)
        regions = [{"id": key, "title": titles[0], "titleDe": titles[1]}
                   for key in sorted(catalogue.regions) if (titles := _region_titles(key))]
        kinds = sorted({item["kind"] for records in catalogue.kinds.values() for item in records.values()})
        return _public_json({"edition": catalogue.edition, "items": matches[offset:offset + limit],
                             "total": len(matches), "offset": offset, "limit": limit,
                             "facets": {"regions": regions, "types": kinds}})

    @app.get("/api/historical-geography/related")
    def historical_entity_related():
        kind = request.args.get("kind", "")
        identifier = request.args.get("id", "")
        if not _valid_arguments({"kind", "id"}) or kind not in {"place", "area", "organ"} or not 1 <= len(identifier) <= 160:
            return jsonify({"error": "invalid_historical_geography_query"}), 400
        catalogue = catalogues.active
        return _public_json({"edition": catalogue.edition, "items": related_historical_entities(kind, identifier, catalogue=catalogue)})

    @app.get("/api/historical-geography/area")
    def historical_area_from_feature():
        region = request.args.get("region", "")
        date = request.args.get("date", "")
        feature = request.args.get("feature", "")
        version = request.args.get("version")
        if (not _valid_arguments({"region", "date", "feature", "version", "catalogue"})
                or not re.fullmatch(r"[a-z0-9-]{1,60}", region) or not re.fullmatch(r"[0-9]{4}", date)
                or not 1 <= len(feature) <= 160
                or (version is not None and not re.fullmatch(r"[a-z0-9_.-]{1,80}", version))):
            return jsonify({"error": "invalid_historical_geography_query"}), 400
        catalogue = catalogues.resolve(request.args.get("catalogue"))
        if catalogue is None:
            return catalogue_missing()
        match = catalogue.area_features.get((region, date, feature))
        items = [_summary("area", match[0])] if match and (version is None or version == match[1]) else []
        return _public_json({"edition": catalogue.edition, "items": items})

    return catalogues
