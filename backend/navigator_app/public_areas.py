"""Administrative context derived from the published place evidence."""

from base64 import urlsafe_b64decode, urlsafe_b64encode
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property, lru_cache
from heapq import nsmallest
from itertools import product
import json
import math
import re
from threading import Lock
from time import monotonic
import unicodedata
from urllib.parse import quote

from .venue_evidence import venue_report
from .db import connect, query_deadline, transient_read_connections
from .map_tiles import WEB_MERCATOR_HALF_WORLD, web_mercator_xy
from .public_query_cache import BoundedQueryCache
from .public_query_identity import MAX_SEARCH_TEXT_LENGTH, normalize_search_text


SCHEMA = "release_1_5_public"
ROLES = ("country", "region", "county", "municipality", "town", "district", "locality")
AREA_ID = re.compile(r"locadmin:[a-z0-9]+(?::[a-z0-9_-]+)*")
AREA_DIGEST = re.compile(r"locadmin:([0-9a-f]{48})")
AREA_SLUG = re.compile(r"[\w-]{1,64}~([A-Za-z0-9_-]{32})")
CHILD_PAGE_SIZE = 12
ORGAN_PAGE_SIZE = 12
LOOKUP_LIMIT = 6
MAX_OFFSET = 1_000_000
INLINE_MAP_SITES = 160
AREA_SITE_EXPANSION_LIMIT = 24
AREA_MAP_CONTRACT = "modavis.navigator.public-area-map/v1"
# Startup builds the shared index once, including on a cold database reader.
# Public requests retain their own shorter query budgets.
AREA_INDEX_WARMUP_SECONDS = 30

# Names for these retained administrative nodes are display/search aliases.
AREA_ALIASES = {
    ("locadmin:aa4b70296a6bc8fee0a50762b274af415814793426b7a6f4", "country", "Deutschland"): ("Germany",),
    ("locadmin:9d965de0a07e98b6c7dd88ef208fd5ff029df1a1cf30ab98", "country", "Россия"): (
        "Russia", "Russian Federation", "Russland",
    ),
    ("locadmin:aac146629766d3997eff80ae98c58306a3c459768e81ab68", "country", "Maroc ⵍⵎⵖⵔⵉⴱ المغرب"): (
        "Morocco", "Marokko", "Marocco",
    ),
    ("locadmin:32c8f883e8661cbb35a1eed48bd864ee3f75bbf41f6157bb", "country", "مصر"): ("Egypt", "Ägypten"),
    ("locadmin:af6ea5248938f9a55f481a48264a7f1886e56e8ce391b67c", "region", "Freie Hansestadt Bremen"): (
        "Bremen", "State of Bremen", "Land Bremen",
    ),
    ("locadmin:6d7c300a7d6c613086981f120595002474fa100ae6a77df8", "region", "Niedersachsen"): ("Lower Saxony",),
}


def _name_key(text):
    return " ".join(normalize_search_text(text).replace(",", " ").casefold().split())


@lru_cache(maxsize=4096)
def _panel_search_key(text):
    key = _name_key(text)
    if key.isascii():
        return key
    return "".join(character for character in unicodedata.normalize("NFD", key)
                   if not unicodedata.combining(character))


def _matches_panel_terms(item, terms):
    aliases = AREA_ALIASES.get((item["id"], item.get("type"), item["title"]), ())
    names = _panel_search_key(" ".join((item["title"] or "", item["id"], *aliases)))
    return all(term in names for term in terms)


def _area_panel_page(items, panel, offset, query="", *, version=None):
    terms = _panel_search_key(query).split()
    if terms:
        items = [item for item in items if _matches_panel_terms(item, terms)]
    limit = CHILD_PAGE_SIZE if panel == "children" else ORGAN_PAGE_SIZE
    page = items[offset:offset + limit]
    return {
        "items": page if panel == "children" else [_organ_link(organ, version) for organ in page],
        "total": len(items), "offset": offset, "limit": limit,
    }


def _organ_page(row, offset, version=None):
    return {
        "items": [_organ_link(organ, version) for organ in row["organs"]],
        "total": row["organ_total"], "offset": offset, "limit": ORGAN_PAGE_SIZE,
    }


@lru_cache(maxsize=4096)
def _parent_name_keys(alternatives_by_level):
    parents = tuple(tuple(_name_key(name) for name in alternatives) for alternatives in alternatives_by_level)
    keys = {name for alternatives in parents for name in alternatives}
    keys.update(
        " ".join(names) for count in range(2, len(parents) + 1) for names in product(*parents[:count])
    )
    return frozenset(keys)


def _valid_area_id(identifier):
    return isinstance(identifier, str) and len(identifier) <= 120 and AREA_ID.fullmatch(identifier) is not None


def _identifier_from_route(value):
    if _valid_area_id(value):
        return value
    match = AREA_SLUG.fullmatch(value) if isinstance(value, str) else None
    if match:
        return "locadmin:" + urlsafe_b64decode(match[1]).hex()
    return None


def _area_url(identifier, title):
    match = AREA_DIGEST.fullmatch(identifier)
    if not match:
        return "/areas/" + quote(identifier, safe="")
    normalized = unicodedata.normalize("NFKC", title).casefold()
    slug = re.sub(r"[\W_]+", "-", normalized).strip("-")[:64].rstrip("-") or "area"
    token = urlsafe_b64encode(bytes.fromhex(match[1])).decode("ascii")
    return "/areas/" + quote(f"{slug}~{token}", safe="-~")


def _organ_link(organ, version=None):
    return {
        **venue_report(organ["id"], version),
        "id": organ["id"],
        "title": organ["title"],
        "url": "/organs/" + quote(organ["id"].removeprefix("MDVS:ENTY:"), safe="-._~"),
    }


def map_position_accuracy(precision, fallback=False):
    unspecified = "locality" if fallback else ("other-recorded" if precision else "unknown")
    accuracy = {
        "venue": "venue", "exact_venue": "venue", "source_grid_cell": "source-grid", "locality": "locality",
    }.get(precision, unspecified)
    return {
        "positionAccuracy": accuracy,
        "coordinateFallback": bool(fallback),
        "coordinateApproximate": {"venue": False, "source-grid": True, "locality": True}.get(accuracy),
    }


@dataclass(frozen=True)
class Area:
    identifier: str
    title: str
    role: str
    parents: tuple[str, ...]
    support: int

    def link(self):
        return {
            "id": self.identifier,
            "title": self.title,
            "type": self.role,
            "context": ", ".join(self.parents),
            "url": _area_url(self.identifier, self.title),
        }


class AreaIndex:
    def __init__(self, rows):
        self.by_id = {}
        self.by_name = defaultdict(list)
        self._parent_aliases = {}
        candidate_places = defaultdict(set)
        place_ids = {}
        for row in rows:
            identifier, role, title = row["identifier"], row["role"], row["title"]
            if not _valid_area_id(identifier):
                continue
            for place_id in row.get("place_ids", ()):
                candidate_places[identifier].add(place_ids.setdefault(place_id, place_id))
            if not title or role not in ROLES or identifier in self.by_id:
                continue
            hierarchy = row["hierarchy"] or {}
            parents = tuple(dict.fromkeys(
                hierarchy[parent_role] for parent_role in reversed(ROLES[:ROLES.index(role)])
                if hierarchy.get(parent_role) and hierarchy[parent_role] != title
            ))
            area = Area(identifier, title, role, parents, row["support"])
            self.by_id[identifier] = area
            aliases = AREA_ALIASES.get((identifier, role, title), ())
            if aliases:
                self._parent_aliases[title] = aliases
            for name in (title, *aliases):
                self.by_name[_name_key(name)].append(area)
        self.candidate_places = {identifier: list(places) for identifier, places in candidate_places.items()}

    @cached_property
    def name_keys(self):
        return sorted(self.by_name)

    def _matches_parent(self, area, context):
        alternatives = tuple((parent, *self._parent_aliases.get(parent, ())) for parent in area.parents)
        return context in _parent_name_keys(alternatives)

    @staticmethod
    def sort_key(area):
        return (ROLES.index(area.role), _name_key(area.title), area.parents, area.identifier)

    @classmethod
    def search_key(cls, area):
        return (-area.support, *cls.sort_key(area))

    def matches(self, query, limit):
        identifier = _identifier_from_route(query)
        if identifier:
            area = self.by_id.get(identifier)
            return [(area, "identifier")] if area else []
        needle = _name_key(query)
        if not needle:
            return []
        exact = sorted(self.by_name.get(needle, ()), key=self.search_key)
        if exact:
            return [(area, "name") for area in exact[:limit]]
        words = needle.split()
        qualified = {}
        for split in range(1, len(words)):
            left, right = " ".join(words[:split]), " ".join(words[split:])
            for name, parent in ((left, right), (right, left)):
                for area in self.by_name.get(name, ()):
                    if self._matches_parent(area, parent):
                        qualified[area.identifier] = area
        return [(area, "context") for area in sorted(qualified.values(), key=self.search_key)[:limit]]

    def suggest(self, query, limit):
        exact = self.matches(query, limit)
        if exact:
            return exact
        needle = _name_key(query)
        if len(needle) < 2:
            return []
        names = self._prefix(needle)
        matches = {area.identifier: area for area in names}
        words = needle.split()
        for split in range(1, len(words)):
            left, right = " ".join(words[:split]), " ".join(words[split:])
            for prefix, parent in ((left, right), (right, left)):
                if len(prefix) < 2:
                    continue
                for area in self._prefix(prefix):
                    if self._matches_parent(area, parent):
                        matches[area.identifier] = area
        return [(area, "prefix") for area in nsmallest(limit, matches.values(), key=self.search_key)]

    def _prefix(self, prefix):
        keys = self.name_keys
        for position in range(bisect_left(keys, prefix), len(keys)):
            name = keys[position]
            if not name.startswith(prefix):
                break
            yield from self.by_name[name]

    def linked(self, identifiers):
        return [self.by_id[identifier] for identifier in identifiers if identifier in self.by_id]


class PublicAreas:
    def __init__(self, settings):
        self.settings = settings
        self.version = getattr(settings, "public_source_release_version", None) or getattr(settings, "uri_release_version", None)
        self._index = None
        self._index_lock = Lock()
        self._projections = BoundedQueryCache(max_entries=64, max_bytes=24 * 1024 * 1024, ttl=3600)
        self._map_data = BoundedQueryCache(max_entries=48, max_bytes=4 * 1024 * 1024, ttl=3600)
        self._projection_locks = tuple(Lock() for _ in range(8))

    def warm_index(self):
        deadline = min(monotonic() + AREA_INDEX_WARMUP_SECONDS, query_deadline.get() or float("inf"))
        token = query_deadline.set(deadline)
        try:
            with transient_read_connections():
                self.index()
        finally:
            query_deadline.reset(token)

    def index(self):
        # The repository serves one immutable public snapshot. Load the compact
        # label index once, so frequent search requests never rescan place JSON.
        if self._index is not None:
            return self._index
        with self._index_lock:
            if self._index is None:
                with connect(self.settings) as conn:
                    available = conn.execute(
                        "select to_regclass(%s) is not null as available", (f"{SCHEMA}.place_detail",)
                    ).fetchone()["available"]
                    rows = conn.execute(AREA_INDEX_SQL).fetchall() if available else []
                self._index = AreaIndex(rows)
            return self._index

    def ready_index(self):
        """Return the public name index if it was already loaded."""
        return self._index

    def search(self, query, limit):
        if not query:
            return []
        return self.index().matches(query, limit)

    def suggest(self, query, limit):
        return self.index().suggest(query, limit) if query else []

    def resolve(self, identifier):
        identifier = _identifier_from_route(identifier)
        if identifier is None:
            return None
        return self.index().by_id.get(identifier)

    def detail(self, identifier, *, child_offset, organ_offset, include_map=True):
        area = self.resolve(identifier)
        if not area:
            return None
        row = self._projection(area, organ_offset=organ_offset, include_map=include_map)
        result = self._detail_response(area, row, child_offset=child_offset, organ_offset=organ_offset)
        if include_map:
            map_data = self.map_data(area)
            result["statistics"]["mappedSites"] = map_data["group_count"]
            result["mapCoordinates"] = {"exact": map_data["exact_group_count"], "fallback": map_data["fallback_group_count"]}
        return result

    def _detail_response(self, area, row, *, child_offset, organ_offset):
        return {
            **area.link(),
            "parents": row["parents"],
            "statistics": {"organs": row["organ_count"], "places": row["place_count"]},
            "children": _area_panel_page(row["children"], "children", child_offset),
            "organs": _organ_page(row, organ_offset, self.version),
        }

    def snapshot_area(self, area):
        row = self._projection(area, organ_offset=0, include_map=True)
        return {
            "overview": self._detail_response(area, row, child_offset=0, organ_offset=0),
            "map": self.map_data(area),
        }

    def snapshot_sites(self, area):
        with connect(self.settings) as conn:
            yield from conn.execute(AREA_MAP_SITES_SQL, {
                "identifier": area.identifier,
                "place_ids": self.index().candidate_places.get(area.identifier, []),
            })

    def panel(self, area, panel, *, query, offset):
        if panel == "children":
            row = self._projection(area, organ_offset=0, include_map=False)
            return _area_panel_page(row["children"], panel, offset, query)
        if not _panel_search_key(query):
            row = self._projection(area, organ_offset=offset, include_map=False)
            return _organ_page(row, offset, self.version)
        # Preserve Python's Unicode search normalization without making an
        # ordinary page load read every title in a large area.
        key = f"{area.identifier}/organ-search"

        def read_members():
            with connect(self.settings) as conn:
                rows = conn.execute(AREA_ORGAN_SEARCH_SQL, {
                    "identifier": area.identifier,
                    "place_ids": self.index().candidate_places.get(area.identifier, []),
                }).fetchall()
            return json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()

        members, _ = self._projections.get_or_create(key, read_members)
        return _area_panel_page(json.loads(members), panel, offset, query, version=self.version)

    def _projection_lock(self, identifier):
        return self._projection_locks[hash(identifier) % len(self._projection_locks)]

    def _projection(self, area, *, organ_offset, include_map):
        # Alternate URLs and child offsets share each cached organ page.
        identifier = area.identifier
        key = f"{identifier}/organs/{organ_offset}"
        cached = self._projections.get(key)
        if cached is not None:
            return json.loads(cached)
        with self._projection_lock(identifier):
            cached = self._projections.get(key)
            if cached is not None:
                return json.loads(cached)
            map_data = self._map_data.get(identifier) if include_map else None
            sql = AREA_DETAIL_SQL if include_map and map_data is None else AREA_DETAIL_WITHOUT_MAP_SQL
            with connect(self.settings) as conn:
                row = conn.execute(sql, {
                    "identifier": identifier, "inline_limit": INLINE_MAP_SITES,
                    "organ_limit": ORGAN_PAGE_SIZE, "organ_offset": organ_offset,
                    "place_ids": self.index().candidate_places.get(identifier, []),
                }).fetchone()
            if "map_data" in row:
                self._remember_map_data(identifier, row.pop("map_data"))
            index = self.index()
            parents = sorted(index.linked(row["parents"]), key=index.sort_key)
            children = sorted(index.linked(row["children"]), key=lambda child: (_name_key(child.title), child.identifier))
            row["parents"] = [parent.link() for parent in parents]
            row["children"] = [child.link() for child in children]
            self._projections.put(key, json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode())
            return row

    def map_data(self, area):
        identifier = area.identifier
        cached = self._map_data.get(identifier)
        if cached is not None:
            return json.loads(cached)
        with self._projection_lock(identifier):
            cached = self._map_data.get(identifier)
            if cached is not None:
                return json.loads(cached)
            with connect(self.settings) as conn:
                value = conn.execute(AREA_MAP_SQL, {
                    "identifier": identifier, "inline_limit": INLINE_MAP_SITES,
                    "place_ids": self.index().candidate_places.get(identifier, []),
                }).fetchone()
            self._remember_map_data(identifier, value)
            return value

    def filtered_map_counts(self, area, organ_clauses, params):
        # The map catalogue and region summary use the same organ predicates.
        # Begin with recorded area members rather than testing each world site.
        where = " and ".join(organ_clauses)
        with connect(self.settings) as conn:
            return conn.execute(f"""
                with {_AREA_PLACES}, {_AREA_CURRENT_LINKS}, {_AREA_SITE_MEMBERS},
                mapped_members as materialized (
                    select m.site_group_id, m.organ_mdvs_id, g.coordinate_fallback
                    from area_site_members m
                    join {SCHEMA}.map_site_group g on g.site_group_id = m.site_group_id
                    join {SCHEMA}.organ o on o.mdvs_id = m.organ_mdvs_id
                    where {where}
                )
                select count(distinct site_group_id) filter(where coordinate_fallback = 0) as exact_group_count,
                       count(distinct site_group_id) filter(where coordinate_fallback = 1) as fallback_group_count,
                       {_MAPPED_ORGAN_COUNTS}
                from mapped_members
                """, {**params, "identifier": area.identifier,
                      "place_ids": self.index().candidate_places.get(area.identifier, [])}).fetchone()

    def _remember_map_data(self, identifier, value):
        self._map_data.put(identifier, json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())

    def selection_export_records(self, area, *, limit, partition=False, after=None):
        """Return a bounded page of documented area members with optional public sites."""
        with connect(self.settings) as conn:
            rows = conn.execute(AREA_SELECTION_EXPORT_SQL, {
                "identifier": area.identifier,
                "place_ids": self.index().candidate_places.get(area.identifier, []),
                "limit": limit,
                "lookahead": limit + 1,
                "partition": partition,
                "after": after,
            }).fetchall()
        if after and not rows:
            raise ValueError("The area cursor does not identify a preceding member of this selection.")
        has_more = len(rows) > limit
        items = [{
            **_organ_link(row, self.version),
            "site": {
                "id": row["site_group_id"], "title": row["site_title"],
                "approximate": bool(row["coordinate_fallback"]), "precision": row["coordinate_precision"],
                **map_position_accuracy(row["coordinate_precision"], row["coordinate_fallback"]),
                "longitude": row["longitude"], "latitude": row["latitude"],
                "coordinateSource": row["coordinate_source"],
            } if row["site_group_id"] else None,
        } for row in rows[:limit]] if partition or not has_more else []
        return {
            "area": area.link(), "items": items,
            "complete": not has_more and after is None,
            "next": items[-1]["id"] if partition and has_more else None,
        }

    def map_site(self, area, site_group_id):
        with connect(self.settings) as conn:
            rows = conn.execute(AREA_SITE_SQL, {
                "identifier": area.identifier, "site_group_id": site_group_id,
                "limit": ORGAN_PAGE_SIZE,
            }).fetchall()
        if not rows:
            return None
        return {
            "items": [_organ_link(organ, self.version) for organ in rows],
            "total": rows[0]["total"],
        }


def area_map_view(bounds):
    west, south, east, north = bounds
    _, min_y = web_mercator_xy(west, south)
    _, max_y = web_mercator_xy(east, north)
    # Fit a narrow embedded viewport, including its controls. The same view
    # remains comfortably framed when the embed has more room.
    longitude_fraction = (east - west) / 360
    latitude_fraction = (max_y - min_y) / (2 * WEB_MERCATOR_HALF_WORLD)
    zoom = math.log2(250 / (512 * max(longitude_fraction, latitude_fraction, 1e-10)))
    return {
        "center": [(west + east) / 2, (south + north) / 2],
        "zoom": round(max(1.5, min(14, zoom)), 2),
        "bearing": 0,
        "pitch": 0,
    }


def validate_lookup(args):
    if set(args) - {"q"} or len(args.getlist("q")) > 1:
        raise ValueError("Use a single area search query.")
    query = normalize_search_text(args.get("q"))
    if len(query) > MAX_SEARCH_TEXT_LENGTH:
        raise ValueError(f"Area search is limited to {MAX_SEARCH_TEXT_LENGTH} characters.")
    return query


def _area_offset(args, key):
    values = args.getlist(key)
    if not values:
        return 0
    value = values[0]
    if (len(values) != 1 or not value.isascii() or not value.isdecimal()
            or len(value) > len(str(MAX_OFFSET)) or int(value) > MAX_OFFSET):
        raise ValueError("Invalid area page offset.")
    return int(value)


def area_evidence_offset(args):
    if set(args) - {"offset"}:
        raise ValueError("Unsupported area evidence filter.")
    return _area_offset(args, "offset")


def area_panel_options(args):
    if set(args) - {"q", "offset"} or len(args.getlist("q")) > 1:
        raise ValueError("Use one query and offset for the area panel.")
    query = normalize_search_text(args.get("q"))
    if len(query) > MAX_SEARCH_TEXT_LENGTH:
        raise ValueError(f"Area search is limited to {MAX_SEARCH_TEXT_LENGTH} characters.")
    return {"query": query, "offset": _area_offset(args, "offset")}


def area_detail_options(args):
    if set(args) - {"child_offset", "organ_offset", "include_map"}:
        raise ValueError("Unsupported area filter.")
    map_options = args.getlist("include_map")
    if map_options not in ([], ["0"], ["1"]):
        raise ValueError("include_map must be 0 or 1.")
    offsets = {key: _area_offset(args, key) for key in ("child_offset", "organ_offset")}
    return {**offsets, "include_map": map_options != ["0"]}


AREA_INDEX_SQL = f"""
    select node->>'nodeId' as identifier, node->>'preferredName' as title,
           node->>'role' as role, node->'hierarchy' as hierarchy, count(*) as support,
           array_agg(d.mdvs_id) as place_ids
    from {SCHEMA}.place_detail d
    cross join lateral jsonb_array_elements(d.administrative_nodes_json::jsonb) entries(node)
    where d.administrative_nodes_json <> '[]'
    group by identifier, title, role, hierarchy
    order by identifier, support desc, title, role, hierarchy
"""


_AREA_CONTAINMENT = """
    position(%(identifier)s in d.administrative_nodes_json) > 0
    and exists (
        select from jsonb_array_elements(d.containment_relations_json::jsonb) as entries(relation)
        where relation->>'relationKind' = 'place_administrative_containment'
          and relation->>'parentNodeId' = %(identifier)s
    )
"""

# Containment links name nodes from the same place's published node list.
# Use that reverse index to read only candidate places, then verify their
# actual containment links as before.
_AREA_PLACE_SOURCE = f"""
    from {SCHEMA}.place_detail d
    where d.mdvs_id = any(%(place_ids)s::text[])
"""

_AREA_CONTAINMENT_CANDIDATES = f"""
    place_candidates as materialized (
        select d.mdvs_id, d.containment_relations_json::jsonb as containment
        {_AREA_PLACE_SOURCE}
    ),
    area_places as materialized (
        select {{columns}} from place_candidates d
        where d.containment @> jsonb_build_array(jsonb_build_object(
            'relationKind', 'place_administrative_containment', 'parentNodeId', %(identifier)s::text
        ))
    )
"""

_AREA_PLACES = _AREA_CONTAINMENT_CANDIDATES.format(columns="d.mdvs_id")
_AREA_PLACES_WITH_CONTAINMENT = _AREA_CONTAINMENT_CANDIDATES.format(columns="d.mdvs_id, d.containment")

_AREA_CURRENT_LINKS = f"""
    matched_assertions as (
        select place.mdvs_id, p.assertion_id
        from area_places place
        join {SCHEMA}.place_assertion p on p.place_mdvs_id = place.mdvs_id
        union
        select place.mdvs_id, r.assertion_id
        from area_places place
        join {SCHEMA}.place_route r on r.source_location_mdvs_id = place.mdvs_id
        union
        select place.mdvs_id, r.assertion_id
        from area_places place
        join {SCHEMA}.place_route r on r.canonical_target_mdvs_id = place.mdvs_id
    ),
    current_links as materialized (
        select distinct match.mdvs_id, p.organ_mdvs_id, r.route_id
        from matched_assertions match
        join {SCHEMA}.place_assertion p on p.assertion_id = match.assertion_id
        left join {SCHEMA}.place_route r on r.assertion_id = match.assertion_id
        where p.temporal_scope = 'current' and p.organ_mdvs_id is not null
    )
"""

_AREA_SITE_MEMBERS = f"""
    area_site_members as (
        select distinct m.site_group_id, m.organ_mdvs_id, m.source_organ_mdvs_id, m.title
        from (select distinct organ_mdvs_id, route_id from current_links where route_id is not null) links
        join {SCHEMA}.coordinate_assertion c on c.organ_mdvs_id = links.organ_mdvs_id
            and c.place_route_id = links.route_id and c.marker_layer in ('current_exact', 'current_fallback')
        join {SCHEMA}.map_site_member m on m.source_organ_mdvs_id = c.source_organ_mdvs_id
            and m.organ_mdvs_id = c.organ_mdvs_id and m.marker_layer = c.marker_layer
    )
"""

AREA_MAP_MEMBERS_CTES = f"{_AREA_PLACES}, {_AREA_CURRENT_LINKS}, {_AREA_SITE_MEMBERS}"

# Area membership must use the recorded place assertion and route for this
# coordinate, including original and reconciled location identities.
AREA_MAP_MEMBER_MATCH = f"""
    select 1 from {SCHEMA}.coordinate_assertion c
    join {SCHEMA}.place_assertion p on p.organ_mdvs_id = c.organ_mdvs_id and p.temporal_scope = 'current'
    join {SCHEMA}.place_route r on r.assertion_id = p.assertion_id and r.route_id = c.place_route_id
    where c.source_organ_mdvs_id = m.source_organ_mdvs_id and c.organ_mdvs_id = m.organ_mdvs_id
      and c.marker_layer = m.marker_layer and c.marker_layer in ('current_exact', 'current_fallback')
      and exists (
          select from {SCHEMA}.place_detail d
          where d.mdvs_id in (p.place_mdvs_id, r.source_location_mdvs_id, r.canonical_target_mdvs_id)
            and {_AREA_CONTAINMENT}
      )
"""
AREA_MAP_MEMBER_EXISTS = f"exists ({AREA_MAP_MEMBER_MATCH})"

# Match country codes to exact current source routes ahead of map tile requests.
# Split the place identities so each route search can use its existing index.
MAP_COUNTRY_ASSERTIONS_SQL = f"""
    with country_places as materialized (
        select d.mdvs_id from {SCHEMA}.place_detail d
        where d.provider_hierarchy_json::jsonb @> %(country_match)s::jsonb
           or d.source_hierarchy_json::jsonb @> %(country_match)s::jsonb
    ), country_routes as materialized (
        select p.organ_mdvs_id, r.route_id
        from country_places d
        join {SCHEMA}.place_assertion p on p.place_mdvs_id = d.mdvs_id
        join {SCHEMA}.place_route r on r.assertion_id = p.assertion_id
        where p.temporal_scope = 'current'
        union
        select p.organ_mdvs_id, r.route_id
        from country_places d
        join {SCHEMA}.place_route r on r.source_location_mdvs_id = d.mdvs_id
        join {SCHEMA}.place_assertion p on p.assertion_id = r.assertion_id
        where p.temporal_scope = 'current'
        union
        select p.organ_mdvs_id, r.route_id
        from country_places d
        join {SCHEMA}.place_route r on r.canonical_target_mdvs_id = d.mdvs_id
        join {SCHEMA}.place_assertion p on p.assertion_id = r.assertion_id
        where p.temporal_scope = 'current'
    )
    select c.source_organ_mdvs_id
    from country_routes r
    join {SCHEMA}.coordinate_assertion c
      on c.organ_mdvs_id = r.organ_mdvs_id and c.place_route_id = r.route_id
    where c.marker_layer in ('current_exact', 'current_fallback')
"""

_MAPPED_ORGAN_COUNTS = """
    count(distinct organ_mdvs_id) as mapped_organ_count,
    count(distinct organ_mdvs_id) filter(where coordinate_fallback = 0) as exact_mapped_organ_count,
    count(distinct organ_mdvs_id) filter(where coordinate_fallback = 1) as fallback_mapped_organ_count
"""

_AREA_GROUPED_SITES = f"""
    grouped_sites as materialized (
        select g.site_group_id, g.latitude, g.longitude, g.coordinate_fallback, g.coordinate_precision,
               min(m.title) as title, min(m.organ_mdvs_id) as representative_organ_mdvs_id,
               count(distinct m.organ_mdvs_id) as entity_count, count(*) as location_count
        from area_site_members m
        join {SCHEMA}.map_site_group g on g.site_group_id = m.site_group_id
        group by g.site_group_id
    )
"""

_AREA_MAP_DATA = f"""
    {_AREA_GROUPED_SITES},
    map_data as materialized (
        select count(*) as group_count,
               count(*) filter(where g.coordinate_fallback = 0) as exact_group_count,
               count(*) filter(where g.coordinate_fallback = 1) as fallback_group_count,
               coalesce(sum(g.entity_count) filter(where g.coordinate_fallback = 0), 0)::bigint as exact_entity_count,
               coalesce(sum(g.entity_count) filter(where g.coordinate_fallback = 1), 0)::bigint as fallback_entity_count,
               (select to_jsonb(counts) from (
                   select {_MAPPED_ORGAN_COUNTS}
                   from area_site_members m
                   join {SCHEMA}.map_site_group sites on sites.site_group_id = m.site_group_id
               ) counts) as mapped_organ_counts,
               array[min(g.longitude) filter(where g.coordinate_fallback = 0),
                     min(g.latitude) filter(where g.coordinate_fallback = 0),
                     max(g.longitude) filter(where g.coordinate_fallback = 0),
                     max(g.latitude) filter(where g.coordinate_fallback = 0)] as exact_bounds,
               array[min(g.longitude) filter(where g.coordinate_fallback = 1),
                     min(g.latitude) filter(where g.coordinate_fallback = 1),
                     max(g.longitude) filter(where g.coordinate_fallback = 1),
                     max(g.latitude) filter(where g.coordinate_fallback = 1)] as fallback_bounds,
               case when count(*) <= %(inline_limit)s then (
                   select coalesce(jsonb_agg(to_jsonb(m) order by m.site_group_id), '[]'::jsonb)
                   from grouped_sites m
               ) else null end as inline_groups
        from grouped_sites g
    )
"""

_AREA_ORGAN_MEMBERS = f"""
    organ_members as materialized (
        select o.mdvs_id, o.label from {SCHEMA}.organ o
        join (select distinct organ_mdvs_id from current_links) links on links.organ_mdvs_id = o.mdvs_id
    )
"""

_AREA_DETAIL_SQL = f"""
    with recursive {_AREA_PLACES_WITH_CONTAINMENT},
    administrative_edges as materialized (
        select distinct relation->>'childRef' as child_id, relation->>'parentNodeId' as parent_id
        from area_places
        cross join lateral jsonb_array_elements(containment) as entries(relation)
        where relation->>'relationKind' = 'administrative_parent'
          and relation->>'childRef' <> relation->>'parentNodeId'
    ),
    ancestors(identifier) as (
        select parent_id from administrative_edges where child_id = %(identifier)s
        union
        select edge.parent_id from administrative_edges edge
        join ancestors on edge.child_id = ancestors.identifier
        where edge.parent_id <> %(identifier)s
    ),
    {_AREA_CURRENT_LINKS},
    {_AREA_ORGAN_MEMBERS}
    {{map_ctes}}
    select
        (select count(distinct organ_mdvs_id) from current_links) as organ_count,
        (select count(distinct mdvs_id) from current_links) as place_count,
        (select count(*) from organ_members) as organ_total,
        {{map_column}}
        array(select identifier from ancestors where identifier <> %(identifier)s) as parents,
        array(select child_id from administrative_edges where parent_id = %(identifier)s) as children,
        coalesce((
          select jsonb_agg(jsonb_build_object('id', mdvs_id, 'title', label) order by lower(label), mdvs_id)
          from (
              select mdvs_id, label from organ_members
              order by lower(label), mdvs_id
              limit %(organ_limit)s offset %(organ_offset)s
          ) page
        ), '[]'::jsonb) as organs
"""

AREA_DETAIL_SQL = _AREA_DETAIL_SQL.format(
    map_ctes=f", {_AREA_SITE_MEMBERS}, {_AREA_MAP_DATA}",
    map_column="(select to_jsonb(scope) from map_data scope) as map_data,",
)
AREA_DETAIL_WITHOUT_MAP_SQL = _AREA_DETAIL_SQL.format(map_ctes="", map_column="")

AREA_ORGAN_SEARCH_SQL = f"""
    with {_AREA_PLACES}, {_AREA_CURRENT_LINKS}, {_AREA_ORGAN_MEMBERS}
    select mdvs_id as id, label as title from organ_members order by lower(label), mdvs_id
"""

AREA_MAP_SQL = f"""
    with {_AREA_PLACES}, {_AREA_CURRENT_LINKS}, {_AREA_SITE_MEMBERS}, {_AREA_MAP_DATA}
    select * from map_data
"""

AREA_MAP_SITES_SQL = f"""
    with {AREA_MAP_MEMBERS_CTES}, {_AREA_GROUPED_SITES}
    select * from grouped_sites order by site_group_id
"""

_AREA_EXPORT_SITE_MEMBERS_SQL = f"""
    area_site_members as (
        select distinct m.site_group_id, m.organ_mdvs_id, m.source_organ_mdvs_id, m.title, m.coordinate_source,
                        m.marker_layer, m.coordinate_precision, m.coordinate_state
        from ({{current_links}}) links
        join {SCHEMA}.coordinate_assertion c on c.organ_mdvs_id = links.organ_mdvs_id
            and c.place_route_id = links.route_id and c.marker_layer in ('current_exact', 'current_fallback')
        join {SCHEMA}.map_site_member m on m.source_organ_mdvs_id = c.source_organ_mdvs_id
            and m.organ_mdvs_id = c.organ_mdvs_id and m.marker_layer = c.marker_layer
    )
"""

_AREA_EXPORT_SITE_MEMBERS = _AREA_EXPORT_SITE_MEMBERS_SQL.format(current_links="""
    select distinct links.organ_mdvs_id, links.route_id
    from current_links links
    join export_page page on page.id = links.organ_mdvs_id
    where links.route_id is not null
""")

AREA_SELECTION_EXPORT_SQL = f"""
    with {_AREA_PLACES}, {_AREA_CURRENT_LINKS},
    export_members as materialized (
        select o.mdvs_id as id, o.label as title,
               case when not %(partition)s then lower(o.label) end as sort_title,
               case when %(partition)s then o.mdvs_id collate "C" end as sort_id
        from (select distinct organ_mdvs_id from current_links) links
        join {SCHEMA}.organ o on o.mdvs_id = links.organ_mdvs_id
        where %(after)s::text is null
           or (o.mdvs_id collate "C" > %(after)s::text collate "C"
               and exists (select from current_links link where link.organ_mdvs_id = %(after)s))
        order by sort_title, sort_id, o.mdvs_id
        limit %(lookahead)s
    ),
    export_page as materialized (
        select id from export_members
        where %(partition)s or (select count(*) <= %(limit)s from export_members)
        order by sort_title, sort_id, id
        limit %(limit)s
    ),
    {_AREA_EXPORT_SITE_MEMBERS},
    export_sites as (
        select distinct on (m.organ_mdvs_id)
               m.organ_mdvs_id, g.site_group_id, g.title as site_title, g.coordinate_fallback,
               coalesce(m.coordinate_precision, g.coordinate_precision) as coordinate_precision,
               g.longitude, g.latitude, m.coordinate_source
        from area_site_members m
        join {SCHEMA}.map_site_group g on g.site_group_id = m.site_group_id
        order by m.organ_mdvs_id, g.coordinate_fallback,
                 (m.coordinate_precision = 'source_grid_cell') desc nulls last,
                 g.site_group_id, m.source_organ_mdvs_id
    )
    select o.id, o.title, site.*
    from export_members o
    left join export_sites site on site.organ_mdvs_id = o.id
    order by o.sort_title, o.sort_id, o.id
"""

AREA_SITE_SQL = f"""
    select members.id, members.title, count(*) over() as total
    from (
        select distinct o.mdvs_id as id, o.label as title
        from {SCHEMA}.map_site_member m
        join {SCHEMA}.organ o on o.mdvs_id = m.organ_mdvs_id
        where m.site_group_id = %(site_group_id)s and {AREA_MAP_MEMBER_EXISTS}
    ) members
    order by lower(members.title), members.id
    limit %(limit)s
"""
