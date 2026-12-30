"""Read-only Navigator adapter for the publication-safe POD 1.5 database.

This module intentionally knows only ``release_1_5_public``.  Keeping the
public profile separate from the full repository makes an accidental query of
restricted source prose, media, review state, or operational tables impossible
when Navigator is booted from the Zenodo database artifact.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from pathlib import Path
from functools import cached_property, lru_cache
from itertools import islice
from sys import getsizeof
from threading import Lock
from typing import Any
from urllib.parse import quote

from .area_startup import AreaStartup
from .temperament_evidence import merge_temperament_rows, summarize_temperament_assertions, temperament_assertion_kind
from .temperament_lookup import TemperamentSearch, search_temperaments, temperament_wording_tokens
from .temperament_occurrences import EXACT, FAMILY, OCCURRENCE_SCOPE_KINDS, TemperamentOccurrenceMatcher
from . import printed_readings, public_specifications
from .public_specification_comparisons import assertion_status, compare_technical_facts, coverage_summary
from .public_catalog_context import PublicCatalogContext, catalogue_path
from .public_relocations import EVENT_ROUTE_FILTERS, MAP_FILTERS, matches_endpoint_filter
from .config import Settings
from .public_source_actors import PublicSourceActorsMixin
from .attribution_quality import identity_issue
from .venue_evidence import (
    HISTORICAL_STATUSES, HISTORY_DIGEST, historical_status_ids, precision_label, reported_organ_ids, venue_report,
)
from .public_event_page import participant_ids, participant_page
from .public_actor_pages import PublicActorPagesMixin, actor_date, add_role_links
from .public_actor_directory import PublicActorDirectoryMixin
from .public_areas import (
    AREA_MAP_MEMBERS_CTES, AREA_MAP_MEMBER_EXISTS, AREA_MAP_MEMBER_MATCH, AREA_SITE_EXPANSION_LIMIT,
    MAP_COUNTRY_ASSERTIONS_SQL, PublicAreas, map_position_accuracy,
)
from .public_discovery import EventSearchTerms, IDENTIFIER_TOKEN
from .db import connect
from .identity_ledger import IdentityLedgerError, cached_ledger_resolver
from .map_projection import COMPACT_EXACT_SELECTION_TOLERANCE
from .map_tiles import (
    WEB_MERCATOR_RADIUS,
    public_map_tile_bounds,
    public_map_tile_grid_size,
)
from .pipework import (
    apply_register_pipe_quantities,
    build_pipework_read_model,
    merge_pipework_read_models,
)
from .uri_policy import UriPolicy
from .fixture_contract import RELEASE as FIXTURE_RELEASE, validate_fixture
from .public_query_cache import BoundedQueryCache, snapshot_cached
from .public_query_identity import (
    MAX_SEARCH_TEXT_LENGTH, SnapshotBindingChanged, literal_match_sql, literal_pattern,
    literal_search_patterns, normalize_search_text, semantic_query_identity,
)


SCHEMA = "release_1_5_public"
PROFILE = "pod-1.5-public"
CONTRACT = "modavis.release-1.5-public-postgresql/v4"
STOP_ORDER = "sc.stop_count desc nulls last, lower(o.label), o.mdvs_id"
MAP_RECORD_SEARCH_PROBE = 4_096
MAP_RECORD_AREA_PROBE_MIN_PLACES = 1_000
STOP_ORDER_MAX_ROWS = 250_000
STOP_ORDER_MAX_BYTES = 24 * 1024 * 1024
RELEASE_CONTRACTS = {
    "1.5.0": ("1.5", CONTRACT),
    "1.5.1": ("1.5.1", "modavis.release-1.5-public-postgresql/v5"),
    "1.5.2": ("1.5.2", "modavis.release-1.5-public-postgresql/v6"),
    "1.5.3": ("1.5.3", "modavis.release-1.5-public-postgresql/v7"),
    "1.5.4": ("1.5.4", "modavis.release-1.5-public-postgresql/v8"),
    "1.5.5": ("1.5.5", "modavis.release-1.5-public-postgresql/v8"),
    "1.6.0": ("1.6.0", "modavis.release-1.5-public-postgresql/v8"),
    FIXTURE_RELEASE: (FIXTURE_RELEASE, "modavis.release-1.5-public-postgresql/v8"),
}
# POD 1.6 changes source assertions without minting or merging identities.
# Its independently versioned identity input is the exact accepted public ledger.
INHERITED_IDENTITY_LEDGER = {
    "1.6.0": ("1.5.5", "8be027fddeb9597141ac87b28be028afdced18b1f5423cf9f629673dd8167192"),
}
GDO_LITERATURE_CATALOG_URL = "https://www.gdo.de/recherchen/literaturdatenbank"
# The University of Vienna endpoint requires authentication. The GdO's
# instrument working group identifies the exact edition in its bibliography.
LITERATURE_ACCESS_WITHDRAWAL = {
    "withdrawn_literature_id": "gdo-lit-0f3d5a8e234ecbe4",
    "withdrawn_file_url": "https://utheses-gateway.univie.ac.at/api/document/get/file/22808",
}
LITERATURE_EXACT_CATALOGUE_URL = "https://harmonium.gdo.de/recherchen/buecher/das-harmonium-in-deutschland"
LITERATURE_ACCESS_AVAILABLE = """(link.literature_id, link.url)
    is distinct from (%(withdrawn_literature_id)s, %(withdrawn_file_url)s)"""
LITERATURE_DIGITIZED = f"""(publication.iiif_manifest_url is not null or exists(
    select 1 from {SCHEMA}.literature_access_link link
    where link.literature_id=publication.literature_id and {LITERATURE_ACCESS_AVAILABLE}
))"""
COMPONENT_GROUP_IDS = {
    "division": "divisions",
    "stop": "stops",
    "coupler": "couplers",
    "accessory": "accessories",
    "source_note": "source_notes",
    "keyboard": "keyboards",
    "compound_stop": "compound_stops",
}
COMPONENT_GROUP_LABELS = {
    "divisions": "Divisions / works",
    "stops": "Stops / registers",
    "couplers": "Couplers",
    "accessories": "Accessories",
    "source_notes": "Source notes · segmentation unresolved",
    "keyboards": "Keyboards",
    "compound_stops": "Compound-stop compositions",
}
COMPONENT_GROUP_ORDER = (
    "divisions", "keyboards", "stops", "compound_stops", "couplers", "accessories"
)


def _organ_page_route(mdvs_id: Any) -> str:
    token = str(mdvs_id or "").removeprefix("MDVS:ENTY:")
    return f"/organs/{quote(token, safe='-._~')}"


def _organ_place_page_route(place_mdvs_id: Any, assertion_id: Any, release_version: str) -> str | None:
    if place_mdvs_id:
        token = str(place_mdvs_id).removeprefix("MDVS:LOCN:")
        return f"/places/{quote(token, safe='-._~')}"
    if assertion_id and release_version not in {"1.5", "1.5.1"}:
        return f"/places/{quote(str(assertion_id), safe='')}"
    return None


def _json(value: Any, fallback: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value) if value not in (None, "") else fallback
    except (TypeError, ValueError):
        return fallback


def _bounded(value: Any, default: int, maximum: int = 100) -> int:
    try:
        return max(1, min(int(value), maximum))
    except (TypeError, ValueError):
        return default


def _first_text(*values: Any, fallback: str = "") -> str:
    for value in values:
        if value is not None and str(value).strip():
            return str(value).strip()
    return fallback


def _public_literature_source_url(value: Any) -> str | None:
    url = _first_text(value)
    if not url:
        return None
    if url.rstrip("/").casefold() == "https://literaturdb.gdo.de/bib.php":
        return GDO_LITERATURE_CATALOG_URL
    return url


def _temperament_match_key(value: Any) -> str:
    return " ".join(word for word, _ in temperament_wording_tokens(value, normalize=False))


def _date_claims(value: Any) -> list[dict[str, Any]]:
    """Normalize the exported structured date JSON for Navigator display."""
    parsed = _json(value, [])
    if not isinstance(parsed, list):
        return []
    claims: list[dict[str, Any]] = []
    for item in parsed:
        if isinstance(item, Mapping):
            expression = str(item.get("expression") or "").strip()
            start_year = item.get("startYear")
            end_year = item.get("endYear")
            if not expression:
                if start_year is not None and end_year is not None and start_year != end_year:
                    expression = f"{start_year}–{end_year}"
                elif start_year is not None:
                    expression = str(start_year)
                elif end_year is not None:
                    expression = str(end_year)
            if not expression:
                continue
            approximate = bool(item.get("approximate"))
            display = f"≈ {expression}" if approximate else expression
            claims.append(
                {
                    "display": display,
                    "expression": expression,
                    "startYear": start_year,
                    "endYear": end_year,
                    "approximate": approximate,
                    "kind": str(item.get("kind") or "source_date"),
                    "startDate": item.get("startDate"), "endDate": item.get("endDate"),
                }
            )
            continue
        expression = str(item).strip()
        if expression:
            claims.append(
                {
                    "display": expression,
                    "expression": expression,
                    "startYear": None,
                    "endYear": None,
                    "approximate": False,
                    "kind": "source_date",
                }
            )
    return claims


def _year_values(value: Any) -> list[int]:
    years: list[int] = []
    for claim in _date_claims(value):
        for candidate in (claim.get("startYear"), claim.get("endYear")):
            try:
                year = int(candidate)
            except (TypeError, ValueError):
                continue
            if 500 <= year <= 2200 and year not in years:
                years.append(year)
    return years


class PublicReleaseRepository(PublicActorDirectoryMixin, PublicActorPagesMixin, PublicSourceActorsMixin, PublicCatalogContext):
    """Fail-closed query layer for the Zenodo-reproducible public profile."""

    area_startup: AreaStartup | None = None

    def __init__(self, settings: Settings):
        self.settings = settings
        self.policy = UriPolicy.from_settings(settings)
        self._metadata_cache: dict[str, str] | None = None
        self._capability_cache: tuple[str, ...] | None = None
        self._organ_facets_cache: dict[str, Any] | None = None
        self._organ_facets_cache_lock = Lock()
        self._organ_stop_order: tuple[str, ...] | None = None
        self._organ_stop_order_too_large = False
        self._organ_stop_order_lock = Lock()
        self._literature_facets_cache: dict[str, Any] | None = None
        self._literature_facets_cache_lock = Lock()
        self._tuning_system_cache: list[dict[str, Any]] | None = None
        self._tuning_system_cache_lock = Lock()
        self._tuning_occurrence_cache: dict[str, dict[str, list[dict[str, Any]]]] | None = None
        self._tuning_occurrence_cache_lock = Lock()
        self._score_facets_cache: dict[str, Any] | None = None
        self._score_facets_cache_lock = Lock()
        self._public_query_cache = BoundedQueryCache()
        self._map_country_cache = BoundedQueryCache(max_entries=32, max_bytes=8 * 1024 * 1024, ttl=3600)
        # One repository belongs to one immutable release projection.
        self._participant_cache = BoundedQueryCache(max_entries=64, max_bytes=2 * 1024 * 1024, ttl=600)
        self.public_areas = PublicAreas(settings)
        self._event_search_terms = EventSearchTerms()
        self._snapshot_manifest_signature = None
        self._snapshot_binding_cache = None
        self._snapshot_table_counts: dict[str, int] = {}

    def snapshot_binding(self) -> dict[str, Any]:
        """Public identities only; a manifest change requires a fresh runtime."""
        path = getattr(self.settings, "public_database_manifest_path", None)
        manifest = {}
        manifest_sha = None
        if path:
            file = Path(path)
            try:
                stat = file.stat()
                signature = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
            except OSError as exc:
                raise SnapshotBindingChanged("The selected public manifest is unavailable") from exc
            previous = getattr(self, "_snapshot_manifest_signature", None)
            if previous is not None and previous != signature:
                raise SnapshotBindingChanged("The selected public manifest changed; restart against verified inputs")
            cached = getattr(self, "_snapshot_binding_cache", None)
            if cached is not None:
                return dict(cached)
            encoded = file.read_bytes()
            manifest = json.loads(encoded)
            manifest_sha = hashlib.sha256(encoded).hexdigest()
            self._snapshot_manifest_signature = signature
        metadata = getattr(self, "_metadata_cache", None) or {}
        core_sha = (manifest.get("sourcePublicCore") or {}).get("sha256")
        imported_core_sha = metadata.get("public_core_sqlite_sha256")
        if core_sha and imported_core_sha and core_sha != imported_core_sha:
            raise SnapshotBindingChanged("The public manifest differs from the imported database snapshot")
        binding = {"sourceReleaseVersion": self.source_release_version,
                   "publicCoreSha256": core_sha or metadata.get("public_core_sqlite_sha256"),
                   "publicManifestSha256": manifest_sha,
                   "identifierLedgerSha256": getattr(self.settings, "identifier_ledger_sha256", None),
                   "uriPolicyVersion": self.policy.policy_version}
        if path:
            counts = manifest.get("tableCounts")
            if core_sha and core_sha == imported_core_sha and isinstance(counts, dict):
                self._snapshot_table_counts = {name: count for name, count in counts.items()
                                               if type(count) is int and 0 <= count <= (2**53 - 1)}
            self._snapshot_binding_cache = dict(binding)
        return binding

    def public_manifest_table_counts(self) -> dict[str, int]:
        """Return exact export row counts only for the verified imported core."""
        self.snapshot_binding()
        return dict(getattr(self, "_snapshot_table_counts", {}))

    @property
    def source_release_version(self) -> str:
        settings = getattr(self, "settings", None)
        return getattr(settings, "public_source_release_version", None) or self.policy.release_version

    def _metadata(self, *, refresh: bool = False) -> dict[str, str]:
        if self._metadata_cache is None or refresh:
            with connect(self.settings) as conn:
                rows = conn.execute(
                    f"select key, value from {SCHEMA}.metadata order by key"
                ).fetchall()
            self._metadata_cache = {str(row["key"]): str(row["value"]) for row in rows}
        return dict(self._metadata_cache)

    def capabilities(self, *, refresh: bool = False) -> list[str]:
        if self._capability_cache is None or refresh:
            with connect(self.settings) as conn:
                rows = conn.execute(
                    f"select capability_key from {SCHEMA}.capability where enabled=1 order by capability_key"
                ).fetchall()
            self._capability_cache = tuple(str(row["capability_key"]) for row in rows)
        return list(self._capability_cache)

    def _ledger(self):
        path = self.settings.identifier_ledger_path
        if not path:
            raise IdentityLedgerError("the public identifier ledger is required")
        ledger_release = self.source_release_version
        inherited = INHERITED_IDENTITY_LEDGER.get(ledger_release)
        if inherited:
            if (self.settings.identifier_ledger_sha256 or "").lower() != inherited[1]:
                raise IdentityLedgerError("POD 1.6.0 requires its exact retained 1.5.5 identity ledger")
            ledger_release = inherited[0]
        return cached_ledger_resolver(
            str(Path(path).expanduser().resolve()),
            self.policy,
            self.settings.identifier_ledger_sha256,
            ledger_release,
            self.settings.identifier_lookup_path,
        )

    def assert_ready(self) -> dict[str, Any]:
        metadata = self._metadata(refresh=True)
        required = {
            "artifact_profile": "public_structured_dataset",
            "raw_source_prose_included": "false",
            "raw_source_media_included": "false",
        }
        failures = [
            f"{key}={metadata.get(key)!r} (expected {expected!r})"
            for key, expected in required.items()
            if metadata.get(key) != expected
        ]
        contract = metadata.get("public_postgresql_contract")
        description_contract = metadata.get("specification_description_contract")
        if description_contract and description_contract != public_specifications.CONTRACT:
            failures.append("unsupported specification description contract")
        if metadata.get("public_catalog_context_contract") not in {None, "", "modavis.public-catalog-context/v1"}:
            failures.append("unsupported public catalogue context contract")
        if metadata.get("release_version") == "1.5.2" and not self._has_catalog_context():
            failures.append("Release 1.5.2 catalogue context is missing")
        if metadata.get("release_version") in {"1.5.3", "1.5.4", "1.5.5", "1.6.0"} and not self._has_entity_exports():
            failures.append("Entity export tables are missing")
        expected = RELEASE_CONTRACTS.get(metadata.get("release_version"))
        if self.source_release_version != self.policy.release_version and self.policy.policy_version != "2":
            failures.append("a separate source release requires URI policy v2")
        if expected != (self.source_release_version, contract):
            failures.append("database release, URI release, and PostgreSQL contract differ")
        if self.source_release_version == FIXTURE_RELEASE:
            try:
                validate_fixture(self.settings, self.policy, metadata)
                if not self._has_entity_exports():
                    failures.append("Synthetic fixture requires existing entity export tables")
            except (ValueError, KeyError, OSError) as exc:
                failures.append(str(exc))
        expected_ledger = (self.settings.identifier_ledger_sha256 or "").lower()
        imported_ledger = (metadata.get("uri_ledger_sha256") or "").lower()
        if not expected_ledger or imported_ledger != expected_ledger:
            failures.append("database and configured public identity-ledger SHA-256 differ")
        try:
            ledger_metadata = self._ledger().metadata()
        except IdentityLedgerError as exc:
            failures.append(str(exc))
            ledger_metadata = {}
        manifest_path = self.settings.public_database_manifest_path
        if manifest_path:
            path = Path(manifest_path).expanduser().resolve()
            if not path.is_file():
                failures.append(f"public database manifest is missing: {path}")
            else:
                manifest = json.loads(path.read_text(encoding="utf-8"))
                manifest_profile = manifest.get("dataProfile") or manifest.get("profile")
                if manifest_profile not in {PROFILE, "public_structured_dataset"}:
                    failures.append("public database manifest profile is unsupported")
                if manifest.get("releaseVersion") != metadata.get("release_version"):
                    failures.append("public database manifest release differs")
                manifest_ledger = str(
                    manifest.get("identifierLedgerSha256")
                    or (manifest.get("identifierLedger") or {}).get("sha256")
                    or ""
                ).lower()
                if manifest_ledger and manifest_ledger != expected_ledger:
                    failures.append("public database manifest ledger hash differs")
        if failures:
            raise RuntimeError("public release profile is not ready: " + "; ".join(failures))
        if self.source_release_version in {"1.5.1", "1.5.2", "1.5.3", "1.5.4", "1.5.5", "1.6.0", FIXTURE_RELEASE}:
            self.organ_facets()
        return {
            "ok": True,
            "profile": PROFILE,
            "release": metadata["release_version"],
            "capabilities": self.capabilities(refresh=True),
            "ledgerContract": ledger_metadata.get("contract"),
        }

    def database_status(self) -> dict[str, Any]:
        metadata = self._metadata()
        with connect(self.settings) as conn:
            counts = conn.execute(
                f"""
                select 'organs' as key, count(*)::int as count from {SCHEMA}.organ
                union all select 'actors', count(*)::int from {SCHEMA}.actor
                union all select 'events', count(*)::int from {SCHEMA}.documented_event
                union all select 'places', count(*)::int from {SCHEMA}.place
                union all select 'virtualInstruments', count(*)::int from {SCHEMA}.virtual_instrument
                union all select 'literature', count(*)::int from {SCHEMA}.literature_publication
                union all select 'tuningSystems', count(*)::int from {SCHEMA}.tuning_system
                union all select 'digitalScores', count(*)::int from {SCHEMA}.digital_score
                union all select 'scoreAnalyses', count(*)::int from {SCHEMA}.digital_score_analysis
                order by key
                """
            ).fetchall()
        return {
            "ok": True,
            "dataProfile": PROFILE,
            "release": metadata.get("release_version"),
            "rightsProfile": metadata.get("rights_profile_id"),
            "counts": {row["key"]: row["count"] for row in counts},
            "capabilities": self.capabilities(),
            "readOnly": True,
        }

    def ping(self) -> None:
        with connect(self.settings) as conn:
            conn.execute("select 1").fetchone()

    def release_context(self) -> dict[str, Any]:
        from .area_selection_export import POD_CITATIONS

        active = self.policy.publication_state == "active"
        fixture = (validate_fixture(self.settings, self.policy, self._metadata())
                   if self.source_release_version == FIXTURE_RELEASE else None)
        citation = POD_CITATIONS.get(self.policy.release_version) if active and fixture is None else None
        return {
            **({"fixture": fixture, "contentSha256": fixture["inputSha256"]} if fixture else {}),
            "releaseVersion": self.policy.release_version,
            "sourceReleaseVersion": self.source_release_version,
            "identityLedgerReleaseVersion": INHERITED_IDENTITY_LEDGER.get(
                self.source_release_version, (self.source_release_version, None))[0],
            "releaseState": (
                "public_release_active"
                if active
                else "public_reproducibility_projection"
            ),
            "publicationAuthorized": active,
            "publicationLabel": "Synthetic demonstration fixture" if fixture else ("Public dataset" if active else "Prepared dataset"),
            "usageScope": "Structured public pipe-organ records",
            "readOnly": True,
            "guideUrl": "/about/release",
            "documentationUrl": f"https://doi.org/{citation['doi']}" if citation else "",
            "documentationPolicy": "Citation and download information is distributed with the dataset record.",
            "title": "About the MODAVIS Pipe Organ Dataset",
            "summary": (
                "Navigator makes documented pipe organs and their connected people, "
                "places, events, specifications, and virtual instruments easier to explore."
            ),
            "changeFocus": (
                "Search the catalog, follow relationships between records, compare documented "
                "histories and specifications, and explore coordinate-backed places on the map."
            ),
            "dataProfile": PROFILE,
            "capabilities": self.capabilities(),
            "publicHighlights": [
                "Pipe-organ records with stable MODAVIS identifiers and links between related records.",
                "Documented builders, people, organizations, places, events, and structured specifications.",
                "Source citations, map locations with stated precision, and evidence-aware data stories.",
                "Source-backed digital score editions with linked formats and a bounded set of precomputed musical ranges.",
            ],
            "excludedFromPublicView": [
                "Restricted source prose and source media that are not licensed for public redistribution.",
                "Reviewer decisions, processing outcomes, internal provenance, and operational diagnostics.",
                "Accounts, contributions, moderation tools, and all write workflows.",
            ],
            "limitations": [
                "Coverage reflects the sources represented in this dataset; it is not a complete census of pipe organs.",
                "Historical dates, events, names, and specifications report documented evidence and may be incomplete or uncertain.",
                "Map markers use the best published coordinate evidence; the stated precision should be considered before interpretation.",
            ],
            "countDefinitions": [],
        }

    def resolve_mdvs_id(self, identifier: str) -> dict[str, Any] | None:
        return self._ledger().resolve(identifier)

    def registered_mdvs_target(self, identifier: str) -> tuple[str, bool] | None:
        if not getattr(self.settings, "identifier_ledger_path", None):
            return None
        return self._ledger().registered_target(identifier)

    def identifier_profile_path(self, resolution: Mapping[str, Any]) -> str | None:
        """Find a dedicated page for an exact, resolved generic entity."""
        identifier = str(resolution.get("identityMdvsId") or "")
        if (
            self.settings.historical_release_mode
            or resolution.get("canonicalRouteKind") != "entity"
            or resolution.get("httpStatus") == 410
            or not identifier.startswith("MDVS:ENTY:")
        ):
            return None

        # A profile is a presentation of this identity, so use the terminal
        # ledger ID verbatim and leave catalogue aliases out of the lookup.
        with connect(self.settings) as conn:
            matches = conn.execute(
                f"""SELECT actor_type AS kind FROM {SCHEMA}.actor WHERE mdvs_id = %s
                    UNION ALL
                    SELECT 'organ' AS kind FROM {SCHEMA}.organ WHERE mdvs_id = %s""",
                (identifier, identifier),
            ).fetchall()
        if len(matches) == 1 and matches[0]["kind"] in {"organ", "person", "organization"}:
            return self.policy.human_route(matches[0]["kind"], identifier)
        return None

    def resolve_route_alias(self, kind: str, slug: str) -> dict[str, Any] | None:
        return self._ledger().resolve_alias(kind, slug)

    def publication_status(self, identifier: str) -> dict[str, Any] | None:
        resolved = self.resolve_mdvs_id(identifier)
        if not resolved:
            return None
        return {
            "ok": True,
            "mdvsId": resolved.get("identityMdvsId") or resolved.get("mdvsId"),
            "status": "synthetic_fixture" if self.source_release_version == FIXTURE_RELEASE else "published",
            "publicationState": resolved.get("publicationState") or self.policy.publication_state,
            "publicationAuthorized": self.policy.publication_state == "active",
            "canonicalUri": resolved.get("canonicalUri"),
            "release": self.policy.release_version,
            "readOnly": True,
        }

    def _organ_card(self, row: Mapping[str, Any]) -> dict[str, Any]:
        coordinate = (
            {"lat": float(row["latitude"]), "lon": float(row["longitude"])}
            if row.get("latitude") is not None and row.get("longitude") is not None
            else None
        )
        place = row.get("place_label")
        builder = row.get("builder_label")
        mdvs_id = str(row["mdvs_id"])
        precision = row.get("precision")
        layer = row.get("marker_layer") if coordinate else None
        location_state, location_label = {
            "current_exact": ("coordinates", precision_label(precision)),
            "current_fallback": ("fallback_coordinates", precision_label(precision, True)),
            "historical": ("historical_coordinates", "Historical location only"),
        }.get(layer, ("missing", "Location not available"))
        return {
            "id": mdvs_id,
            "mdvsId": mdvs_id,
            "targetMdvsId": mdvs_id,
            "pageUrl": _organ_page_route(mdvs_id),
            "catalogReference": mdvs_id,
            "catalogState": "linked",
            "canonicalProjectionAllowed": True,
            "publicationAllowed": self.source_release_version != FIXTURE_RELEASE,
            "title": row.get("label") or mdvs_id,
            "summary": (f"Documented in {row['source_collection_count']} source collection(s)."
                        if row.get("source_collection_count") is not None else "Public organ record with retained source evidence."),
            "sourceSummary": {"sourceRecords": row.get("source_record_count"), "collections": row.get("source_collection_count")},
            "builderSummary": {
                "label": builder, "actorId": row.get("builder_mdvs_id"),
                "documentedActorCount": row.get("builder_count"), "assertionCount": row.get("builder_assertion_count"),
                "selectionBasis": "most_documented_association", "role": None, "period": None,
                "qualification": "Documented builder association; frequency does not establish the original or current builder.",
                "claimsUrl": "/use-cases/research-workbench?view=claims&organ=" + quote(mdvs_id, safe=""),
            },
            "location": place,
            "coordinates": coordinate,
            "locationReadiness": {
                "state": location_state,
                "label": location_label,
                "presence": "historical" if layer == "historical" else "unverified",
                **venue_report(mdvs_id, self.source_release_version),
                "georeferenceStatus": str(row.get("coordinate_state") or location_state),
                "hasTextLocation": bool(place),
                "hasStructuredLocation": bool(row.get("place_mdvs_id")),
                "hasCoordinates": bool(coordinate),
                "coordinatePrecision": precision,
                "coordinateFallback": layer == "current_fallback",
                "coordinateSource": row.get("coordinate_source"),
            },
            "builder": builder,
            "builderMdvsId": row.get("builder_mdvs_id"),
            "builderUrl": row.get("builder_url"),
            "placeMdvsId": row.get("place_mdvs_id"),
            "placeUrl": row.get("place_url"),
            "placePageUrl": _organ_place_page_route(
                row.get("place_mdvs_id"), row.get("place_assertion_id"), self.policy.release_version
            ),
            "dateLabel": row.get("date_label"),
            "status": "Synthetic demonstration record" if self.source_release_version == FIXTURE_RELEASE else "Published structured record",
            "certainty": "Invented test evidence" if self.source_release_version == FIXTURE_RELEASE else "Source-supported",
            "sourceCount": int(row.get("source_count") or 0),
            "sourceLabel": row.get("source_text"),
            "mediaCount": int(row.get("media_count") or 0),
            "documentCount": int(row.get("document_count") or 0),
            "heroImage": None,
            "specification": {"stops": row.get("stop_count")},
        }

    def _stop_total_expression(self):
        from .public_aggregate_quality import stop_total_expression
        from .stop_readings import stop_headline
        return stop_headline(stop_total_expression(self._metadata().get("aggregate_quality_contract") == "modavis.aggregate-quality/v1"))

    def _organ_select(self, candidate_sql: str | None = None) -> str:
        organ_source = (
            f"({candidate_sql}) o"
            if candidate_sql
            else f"{SCHEMA}.organ o"
        )
        media_columns = "coalesce(m.media_count,0)::int as media_count, coalesce(m.document_count,0)::int as document_count," if self._has_entity_exports() else "0::int as media_count, 0::int as document_count,"
        media_join = (f"""left join lateral (
                select count(*)::int as media_count,
                       count(*) filter(where media_kind='document')::int as document_count
                from {SCHEMA}.public_media_reference where organ_mdvs_id=o.mdvs_id
            ) m on true""" if self._has_entity_exports() else "")
        return f"""
            select o.*,
                   p.preferred_label as place_label,
                   p.place_mdvs_id, p.place_uri as place_url, p.assertion_id as place_assertion_id,
                   c.latitude, c.longitude, c.precision, c.coordinate_state,
                   c.marker_layer, c.coordinate_source,
                   b.actor_mdvs_id as builder_mdvs_id,
                   a.label as builder_label, a.canonical_uri as builder_uri,
                   b.builder_count, b.builder_assertion_count,
                   sources.source_record_count, sources.source_collection_count,
                   case when a.actor_type='organization'
                        then '/organizations/' || replace(a.mdvs_id, 'MDVS:ENTY:', '')
                        else '/people/' || replace(a.mdvs_id, 'MDVS:ENTY:', '') end as builder_url,
                   sd.source_text,
                   {media_columns}
                   tf.stop_count, tf.stop_assertion_count,
                   null::text as date_label
            from {organ_source}
            left join lateral (
                select preferred_label, place_mdvs_id, place_uri, assertion_id
                from {SCHEMA}.place_assertion
                where organ_mdvs_id=o.mdvs_id and temporal_scope='current'
                order by (place_mdvs_id is not null) desc, assertion_id limit 1
            ) p on true
            left join lateral (
                select latitude, longitude, precision, coordinate_state, marker_layer, coordinate_source
                from {SCHEMA}.coordinate_assertion
                where organ_mdvs_id=o.mdvs_id and latitude is not null and longitude is not null
                order by case marker_layer when 'current_exact' then 0
                         when 'current_fallback' then 1 when 'historical' then 2 else 3 end,
                         source_organ_mdvs_id limit 1
            ) c on true
            left join lateral (
                select actor_mdvs_id, count(*) over()::int as builder_count,
                       sum(assertion_count) over()::int as builder_assertion_count from {SCHEMA}.organ_builder
                where organ_mdvs_id=o.mdvs_id order by assertion_count desc, actor_mdvs_id limit 1
            ) b on true
            left join {SCHEMA}.actor a on a.mdvs_id=b.actor_mdvs_id
            left join {SCHEMA}.organ_search_document sd on sd.organ_mdvs_id=o.mdvs_id
            left join lateral (
                select count(*)::int as source_record_count, count(distinct source_key)::int as source_collection_count
                from {SCHEMA}.source_membership where organ_mdvs_id=o.mdvs_id
            ) sources on true
            {media_join}
            left join lateral (
                select {self._stop_total_expression()} as stop_count, count(*) as stop_assertion_count from {SCHEMA}.technical_fact
                where organ_mdvs_id=o.mdvs_id and family='stop_total'
            ) tf on true
        """

    @staticmethod
    def _organ_filter_sql(
        *, query: str | None = None, source: str | None = None,
        builder: str | None = None, location_state: str | None = None,
        media_state: str | None = None, conflict_scope: str | None = None,
        specification_state: str | None = None, event_type: str | None = None,
        virtual_instrument: str | None = None,
        organ_ids: tuple[str, ...] | None = None,
        report_ids: tuple[str, ...] = (),
        historical_status: str | None = None,
        status_version: str | None = None,
    ) -> tuple[list[str], dict[str, Any]]:
        """Apply every catalogue constraint to the same canonical organ."""
        clauses: list[str] = []
        params: dict[str, Any] = {}
        if historical_status is not None:
            if status_version != "1.6.0" or historical_status not in HISTORICAL_STATUSES:
                raise ValueError("Unsupported historical status for this release.")
            exclude = "not " if historical_status == "unreported" else ""
            clauses.append(f"{exclude}(o.mdvs_id=any(%(historical_status_ids)s))")
            params["historical_status_ids"] = list(historical_status_ids(status_version, historical_status))
        if organ_ids is not None:
            clauses.append("o.mdvs_id=any(%(organ_ids)s)")
            params["organ_ids"] = list(organ_ids)
        search_clauses = []
        for key, value, column in (
            ("query", query, "search_text"), ("builder", builder, "builder_text")
        ):
            if value and value.strip():
                if key == "builder" and value.strip().startswith("MDVS:ENTY:"):
                    clauses.append(
                        f"exists(select 1 from {SCHEMA}.organ_builder b "
                        "where b.organ_mdvs_id=o.mdvs_id and b.actor_mdvs_id=%(builder_id)s)"
                    )
                    params["builder_id"] = value.strip()
                    continue
                patterns = literal_search_patterns(value, key) if key == "query" else {key: literal_pattern(value)}
                search_clauses.append(literal_match_sql(f"sd.{column}", patterns))
                params.update(patterns)
        if search_clauses:
            clauses.append(
                f"exists(select 1 from {SCHEMA}.organ_search_document sd "
                "where sd.organ_mdvs_id=o.mdvs_id and " + " and ".join(search_clauses) + ")"
            )
        if source:
            clauses.append(
                f"exists(select 1 from {SCHEMA}.source_membership sm "
                "where sm.organ_mdvs_id=o.mdvs_id and sm.source_key=%(source)s)"
            )
            params["source"] = source.strip()
        coordinate = (
            f"select 1 from {SCHEMA}.coordinate_assertion c "
            "where c.organ_mdvs_id=o.mdvs_id and c.latitude is not null and c.longitude is not null"
        )
        if location_state in {"venue_report", "without_venue_report"}:
            # This is a filter on cited supplementary reports, never a
            # presumption of survival for the remaining catalogue.
            exclude = "not " if location_state == "without_venue_report" else ""
            clauses.append(f"{exclude}(o.mdvs_id=any(%(report_ids)s))")
            params["report_ids"] = list(report_ids)
        elif location_state == "coordinates":
            clauses.append(f"exists({coordinate} and c.marker_layer='current_exact')")
        elif location_state == "fallback_coordinates":
            clauses.extend([
                f"exists({coordinate} and c.marker_layer='current_fallback')",
                f"not exists({coordinate} and c.marker_layer='current_exact')",
            ])
        elif location_state == "historical_coordinates":
            clauses.extend([
                f"exists({coordinate} and c.marker_layer='historical')",
                f"not exists({coordinate} and c.marker_layer in ('current_exact','current_fallback'))",
            ])
        elif location_state in {"missing", "needs_georeferencing"}:
            clauses.append(f"not exists({coordinate})")
        if media_state in {"with_media", "available"}:
            clauses.append(f"exists(select 1 from {SCHEMA}.public_media_reference media where media.organ_mdvs_id=o.mdvs_id)")
        if conflict_scope in {"material", "material_technical_disagreement"}:
            clauses.append(f"exists(select 1 from {SCHEMA}.technical_conflict x where x.organ_mdvs_id=o.mdvs_id)")
        if specification_state in {"structured", "available"}:
            clauses.append(
                f"(exists(select 1 from {SCHEMA}.specification_component x where x.organ_mdvs_id=o.mdvs_id) "
                f"or exists(select 1 from {SCHEMA}.technical_fact x where x.organ_mdvs_id=o.mdvs_id))"
            )
        elif specification_state == "stops":
            clauses.append(f"exists(select 1 from {SCHEMA}.specification_component x where x.organ_mdvs_id=o.mdvs_id and x.component_type='stop')")
        if event_type:
            clauses.append(f"exists(select 1 from {SCHEMA}.documented_event x where x.organ_mdvs_id=o.mdvs_id and coalesce(x.controlled_event_type,x.source_event_type,'unspecified')=%(event_type)s)")
            params["event_type"] = event_type
        if virtual_instrument in {"yes", "no"}:
            exists = f"exists(select 1 from {SCHEMA}.organ_virtual_instrument vi where vi.organ_mdvs_id=o.mdvs_id and vi.resolution_state='accepted_canonical_organ_relation')"
            clauses.append(exists if virtual_instrument == "yes" else f"not {exists}")
        return clauses, params

    def _organ_stop_counts_cte(self) -> str:
        return f"""
            with stop_counts as materialized (
                select organ_mdvs_id, {self._stop_total_expression()} as stop_count
                from {SCHEMA}.technical_fact
                where family='stop_total'
                group by organ_mdvs_id
            )
        """

    def _snapshot_stop_order(self, conn) -> tuple[str, ...] | None:
        # The repository is pinned to one public snapshot. Keep only the
        # ordered IDs and let PostgreSQL choose the collation for ties.
        with self._organ_stop_order_lock:
            if self._organ_stop_order is not None or self._organ_stop_order_too_large:
                return self._organ_stop_order
            rows = conn.execute(
                f"""{self._organ_stop_counts_cte()}
                    select o.mdvs_id from {SCHEMA}.organ o
                    left join stop_counts sc on sc.organ_mdvs_id=o.mdvs_id
                    order by {STOP_ORDER}
                    limit %(rank_limit)s
                """, {"rank_limit": STOP_ORDER_MAX_ROWS + 1},
            )
            ordered_ids = tuple(row["mdvs_id"] for row in rows)
            if (len(ordered_ids) > STOP_ORDER_MAX_ROWS
                    or getsizeof(ordered_ids) + sum(map(getsizeof, ordered_ids)) > STOP_ORDER_MAX_BYTES):
                self._organ_stop_order_too_large = True
                return None
            self._organ_stop_order = ordered_ids
            return ordered_ids

    def _read_ranked_organ_page(self, conn, ordered_ids, where, params):
        start = params["offset"]
        end = start + params["limit"]
        if where:
            matches = {
                row["mdvs_id"] for row in conn.execute(
                    f"select o.mdvs_id from {SCHEMA}.organ o {where}", params,
                )
            }
            total = len(matches)
            if start >= total:
                return total, []
            page_ids = list(islice((identifier for identifier in ordered_ids if identifier in matches), start, end))
        else:
            total = len(ordered_ids)
            page_ids = list(ordered_ids[start:end])
        if not page_ids:
            return total, []
        page_sql = self._organ_select(f"""
            select o.*, page.ordinality as catalogue_position
            from unnest(%(page_ids)s::text[]) with ordinality as page(organ_id, ordinality)
            join {SCHEMA}.organ o on o.mdvs_id=page.organ_id
        """) + " order by o.catalogue_position"
        return total, conn.execute(page_sql, {"page_ids": page_ids}).fetchall()

    def _organ_list_page_sql(self, where: str, sort_key: str, *, targeted_stop_sort: bool) -> str:
        if targeted_stop_sort:
            # Carry narrow keys through filtering and ranking. Fetch full organ
            # records only for the page selected by the qualified stop totals.
            candidate_sql = f"""
                with matched_organs as materialized (
                    select o.mdvs_id, o.label from {SCHEMA}.organ o {where}
                ), stop_counts as (
                    select f.organ_mdvs_id, {self._stop_total_expression()} as stop_count
                    from {SCHEMA}.technical_fact f
                    join matched_organs matched on matched.mdvs_id=f.organ_mdvs_id
                    where f.family='stop_total'
                    group by f.organ_mdvs_id
                ), page as (
                    select matched.mdvs_id, sc.stop_count, lower(matched.label) as sort_label
                    from matched_organs matched
                    left join stop_counts sc on sc.organ_mdvs_id=matched.mdvs_id
                    order by sc.stop_count desc nulls last, sort_label, matched.mdvs_id
                    limit %(limit)s offset %(offset)s
                )
                select o.* from page
                join {SCHEMA}.organ o on o.mdvs_id=page.mdvs_id
            """
            return self._organ_select(candidate_sql) + " order by tf.stop_count desc nulls last, lower(o.label), o.mdvs_id"

        candidate_prefix = ""
        stop_count_join = ""
        if sort_key == "stops":
            candidate_prefix = self._organ_stop_counts_cte()
            stop_count_join = "left join stop_counts sc on sc.organ_mdvs_id=o.mdvs_id"
            order = STOP_ORDER
        elif sort_key == "sources":
            order = "o.source_count desc, lower(o.label), o.mdvs_id"
        elif sort_key == "media":
            order = f"(select count(*) from {SCHEMA}.public_media_reference media where media.organ_mdvs_id=o.mdvs_id) desc, lower(o.label), o.mdvs_id"
        else:
            order = "lower(o.label), o.mdvs_id"
        return self._organ_select(f"""{candidate_prefix}
            select o.*
            from {SCHEMA}.organ o
            {stop_count_join}
            {where}
            order by {order}
            limit %(limit)s offset %(offset)s
        """)

    def _list_organ_page(self, conn, where, params, sort_key):
        order = self._organ_stop_order if sort_key == "stops" else None
        if sort_key == "stops" and not where and order is None:
            order = self._snapshot_stop_order(conn)
        if order is not None:
            return self._read_ranked_organ_page(conn, order, where, params)

        total = conn.execute(
            f"select count(*)::int as count from {SCHEMA}.organ o {where}", params,
        ).fetchone()["count"]
        if params["offset"] >= total:
            return total, []

        targeted_stop_sort = sort_key == "stops" and bool(where) and total <= 5_000
        if sort_key == "stops" and where and not targeted_stop_sort:
            order = self._snapshot_stop_order(conn)
            if order is not None:
                return self._read_ranked_organ_page(conn, order, where, params)
        page_sql = self._organ_list_page_sql(where, sort_key, targeted_stop_sort=targeted_stop_sort)
        return total, conn.execute(page_sql, params).fetchall()

    @snapshot_cached
    def list_organs(
        self,
        *,
        query: str | None = None,
        source: str | None = None,
        builder: str | None = None,
        location_state: str | None = None,
        historical_status: str | None = None,
        media_state: str | None = None,
        conflict_scope: str | None = None,
        specification_state: str | None = None,
        event_type: str | None = None,
        virtual_instrument: str | None = None,
        sort: str | None = None,
        limit: int = 30,
        offset: int = 0,
        include_facets: bool = False,
        **_: Any,
    ) -> dict[str, Any]:
        # Public release databases are frozen. Keep bounded pages keyed by this
        # repository and every query argument, including pagination and filters.
        limit = _bounded(limit, 30)
        offset = max(0, int(offset or 0))
        clauses, params = self._organ_filter_sql(
            query=query, source=source, builder=builder, location_state=location_state,
            report_ids=reported_organ_ids(self.source_release_version) if location_state else (),
            historical_status=historical_status, status_version=self.source_release_version if historical_status else None,
            media_state=media_state, conflict_scope=conflict_scope,
            specification_state=specification_state, event_type=event_type, virtual_instrument=virtual_instrument,
        )
        params.update(limit=limit, offset=offset)
        where = "where " + " and ".join(clauses) if clauses else ""
        sort_key = str(sort or "stops").strip().lower()
        status_filter = {"historical_status": historical_status, "history_sha256": HISTORY_DIGEST} if historical_status else {}
        with connect(self.settings) as conn:
            total, rows = self._list_organ_page(conn, where, params, sort_key)
        result = {
            "items": [self._organ_card(row) for row in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
            "filters": {"query": query or "", "source": source or "", "builder": builder or "", **status_filter},
            "source": "release_1_5_public",
            "countsScope": "matching_organ_records",
            "queryIdentity": semantic_query_identity("/api/organs", {
                "q": normalize_search_text(query), "source": (source or "").strip(),
                "builder": normalize_search_text(builder), "location_state": location_state or "", **status_filter,
                "media_state": media_state or "", "conflict_scope": conflict_scope or "",
                "specification_state": specification_state or "", "event_type": event_type or "",
                "virtual_instrument": virtual_instrument or "",
            }, bindings=self.snapshot_binding(), method="modavis.literal-organ-selection/v3"),
        }
        if include_facets:
            result["facets"] = self.organ_facets()
        return result

    def organ_facets(self, **_: Any) -> dict[str, Any]:
        with self._organ_facets_cache_lock:
            if self._organ_facets_cache is not None:
                return dict(self._organ_facets_cache)
            with connect(self.settings) as conn:
                sources = conn.execute(
                    f"select source_key as value, count(distinct organ_mdvs_id)::int as count from {SCHEMA}.source_membership group by source_key order by source_key"
                ).fetchall()
                builders = conn.execute(
                    f"""select a.label as value, count(distinct b.organ_mdvs_id)::int as count
                        from {SCHEMA}.organ_builder b join {SCHEMA}.actor a on a.mdvs_id=b.actor_mdvs_id
                        group by a.label order by count desc, a.label limit 250"""
                ).fetchall()
                events = conn.execute(
                    f"""select coalesce(controlled_event_type, source_event_type, 'unspecified') as value,
                               count(distinct organ_mdvs_id)::int as count
                        from {SCHEMA}.documented_event group by 1 order by count desc, value"""
                ).fetchall()
                periods = conn.execute(
                    f"""select bucket.value, count(*)::int as count
                        from {SCHEMA}.organ o
                        cross join lateral jsonb_array_elements_text(
                            coalesce(nullif(o.period_buckets_json, ''), '[]')::jsonb
                        ) bucket(value)
                        group by bucket.value order by bucket.value"""
                ).fetchall()
                conflicts = conn.execute(
                    f"select count(distinct organ_mdvs_id)::int as count from {SCHEMA}.technical_conflict"
                ).fetchone()["count"]
                structured = conn.execute(
                    f"""select count(*)::int as count from (
                            select organ_mdvs_id from {SCHEMA}.specification_component
                            union
                            select organ_mdvs_id from {SCHEMA}.technical_fact
                        ) specification_coverage"""
                ).fetchone()["count"]
                locations = conn.execute(
                    f"""select coalesce(c.priority, 3) as priority, count(*)::int as count
                        from {SCHEMA}.organ o
                        left join (
                            select organ_mdvs_id, min(case marker_layer
                                when 'current_exact' then 0 when 'current_fallback' then 1
                                when 'historical' then 2 else 3 end) as priority
                            from {SCHEMA}.coordinate_assertion
                            where latitude is not null and longitude is not null
                            group by organ_mdvs_id
                        ) c on c.organ_mdvs_id=o.mdvs_id
                        group by coalesce(c.priority, 3) order by priority"""
                ).fetchall()
                organ_count = conn.execute(
                    f"select count(*)::int as count from {SCHEMA}.organ"
                ).fetchone()["count"]
                media = conn.execute(
                    f"""select count(distinct organ_mdvs_id)::int as organs,count(*)::int as items
                        from {SCHEMA}.public_media_reference"""
                ).fetchone() if self._has_entity_exports() else {"organs": 0, "items": 0}

            def facet(rows: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
                return [
                    {
                        key: str(row["value"]),
                        "label": str(row["value"]),
                        "count": int(row["count"]),
                    }
                    for row in rows
                ]

            statuses = []
            if self.source_release_version == "1.6.0":
                for state in HISTORICAL_STATUSES:
                    count = len(historical_status_ids(self.source_release_version, state))
                    statuses.append({"state": state, "count": organ_count - count if state == "unreported" else count})

            self._organ_facets_cache = {
                **({"historicalStatuses": statuses, "historySha256": HISTORY_DIGEST} if statuses else {}),
                "sources": facet(sources, "source"),
                "builders": facet(builders, "builder"),
                "countries": [],
                "institutions": [],
                "hasVenueReports": bool(reported_organ_ids(self.source_release_version)),
                "locationStates": [
                    {
                        "state": ("coordinates", "fallback_coordinates", "historical_coordinates", "missing")[row["priority"]],
                        "label": ("Recorded position", "Approximate position", "Historical location only", "No coordinates")[row["priority"]],
                        "count": int(row["count"]),
                    }
                    for row in locations
                ],
                "mediaStates": ([{"state": "with_media", "label": "With source media references", "count": int(media["organs"])}]
                                if int(media["organs"]) else []),
                "periodBuckets": [
                    {"bucket": str(row["value"]), "label": str(row["value"]), "count": int(row["count"])}
                    for row in periods
                ],
                "reviewStates": [],
                "statuses": [{"status": "published_structured_record", "label": "Published structured record", "count": int(organ_count)}],
                "sourceCountBuckets": [],
                "evidenceStates": [],
                "conflictScopes": [{"scope": "material", "label": "Material technical disagreement", "count": conflicts}],
                "specificationStates": [{"state": "structured", "label": "Specification or technical facts", "count": structured}],
                "stopCountBuckets": [],
                "eventTypes": facet(events, "code"),
                "historyStates": [],
                "mediaKinds": ([{"kind": "all", "label": "Source media references", "count": int(media["items"])}]
                               if int(media["items"]) else []),
            }
            return dict(self._organ_facets_cache)

    @snapshot_cached
    def global_counts(self) -> dict[str, int]:
        media_count = (f"(SELECT count(distinct organ_mdvs_id) FROM {SCHEMA}.public_media_reference)"
                       if self._has_entity_exports() else "0")
        with connect(self.settings) as conn:
            counts = conn.execute(
                f"SELECT (SELECT count(*) FROM {SCHEMA}.organ) AS organs, "
                f"(SELECT count(*) FROM {SCHEMA}.source_membership) AS source_records, "
                f"{media_count} AS with_media, "
                f"(SELECT count(distinct c.organ_mdvs_id) FROM {SCHEMA}.coordinate_assertion c "
                f"JOIN {SCHEMA}.organ o ON o.mdvs_id=c.organ_mdvs_id "
                "WHERE c.marker_layer IN ('current_exact','current_fallback') "
                "AND c.latitude IS NOT NULL AND c.longitude IS NOT NULL) AS mapped"
            ).fetchone()
        return {"organs": int(counts["organs"]), "sourceEvidence": int(counts["source_records"]),
                "withMedia": int(counts["with_media"]), "mapped": int(counts["mapped"])}

    def discovery_context(self) -> dict[str, Any]:
        from .public_discovery import KINDS, METHOD
        return {"globalCounts": self.global_counts(), "globalCountsScope": "whole_dataset",
                "countDefinitions": {"organs": "Canonical organ records", "sourceEvidence": "Source membership records; independence unestablished",
                                     "withMedia": "Organ records with at least one public media reference",
                                     "mapped": "Organ records with exact or approximate current coordinates"},
                "snapshot": self.snapshot_binding(),
                "search": {"method": METHOD, "kinds": list(KINDS), "literalText": True,
                           "maxQueryLength": MAX_SEARCH_TEXT_LENGTH, "maxLimit": 50}}

    @snapshot_cached
    def explore(self, *, query: str = "", limit: int = 8, **_: Any) -> dict[str, Any]:
        organs = self.list_organs(query=query or None, limit=limit, include_facets=False)
        map_limit = min(limit, 12)
        mapped = [item for item in organs["items"] if item["locationReadiness"]["state"] == "coordinates"][:map_limit]
        if len(mapped) < map_limit and len(organs["items"]) < organs["total"]:
            mapped = self.list_organs(
                query=query or None, location_state="coordinates", limit=map_limit, include_facets=False,
            )["items"]
        context = self.discovery_context()
        return {
            "query": query,
            "counts": {
                "organs": organs["total"],
                "sourceEvidence": context["globalCounts"]["sourceEvidence"],
                "unreviewedContributions": 0,
                "georeferencingBacklog": 0,
            },
            **context,
            "countsScope": "matching_organ_records",
            "countScopes": {"organs": "matching_organ_records", "sourceEvidence": "whole_dataset_source_membership_records",
                            "unreviewedContributions": "not_applicable_public_profile", "georeferencingBacklog": "not_applicable_public_profile"},
            "featuredOrgans": organs["items"][:6],
            "recentOrgans": organs["items"],
            "mapItems": [
                {key: item.get(key) for key in ("id", "mdvsId", "title", "location", "coordinates", "certainty")}
                for item in mapped
            ],
            "georeferencingItems": [],
            "georeferencingQueue": {"limit": 0, "offset": 0, "visible": 0, "total": 0, "hasMore": False},
            "filters": [
                {"id": "place", "label": "Place", "available": True},
                {"id": "period", "label": "Period", "available": True},
                {"id": "builder", "label": "Builder", "available": True},
                {"id": "status", "label": "Status", "available": True},
                {"id": "media", "label": "Media", "available": self._has_entity_exports()},
            ],
        }

    @snapshot_cached
    def entity_search(self, *, query: str, limit: int = 12, kinds=None) -> dict[str, Any]:
        from .public_discovery import KINDS, search_entities
        return search_entities(self, query=query, limit=limit, kinds=KINDS if kinds is None else kinds)

    @snapshot_cached
    def get_public_area(self, identifier: str, *, child_offset: int = 0, organ_offset: int = 0, include_map: bool = True):
        return self.public_areas.detail(
            identifier, child_offset=child_offset, organ_offset=organ_offset, include_map=include_map,
        )

    def _resolve_organ_mdvs_id(self, organ_id: str) -> tuple[str, str | None] | None:
        return self._resolve_entity_mdvs_id("organ", organ_id)

    def _resolve_entity_mdvs_id(self, table: str, identifier: str) -> tuple[str, str | None] | None:
        value = str(identifier or "").strip()
        if not value:
            return None
        # Tokens and full IDs can both use the unique indexes on entity IDs.
        candidates = [value] if value.startswith("MDVS:ENTY:") else [value, f"MDVS:ENTY:{value}"]
        with connect(self.settings) as conn:
            row = conn.execute(
                f"select mdvs_id from {SCHEMA}.{table} where mdvs_id=any(%s) order by mdvs_id=%s desc limit 1",
                (candidates, value),
            ).fetchone()
            if row:
                return str(row["mdvs_id"]), None
            alias = conn.execute(
                f"""select canonical_mdvs_id from {SCHEMA}.{table}_alias where alias_mdvs_id=any(%s)
                    order by alias_mdvs_id=%s desc limit 1""",
                (candidates, value),
            ).fetchone()
        return (str(alias["canonical_mdvs_id"]), value) if alias else None

    def _organ_sources(self, mdvs_id: str) -> list[dict[str, Any]]:
        with connect(self.settings) as conn:
            rows = conn.execute(
                f"""select source_record_id, source_key, native_identifier, source_url,
                           source_revision_sha256, source_record_row_hash
                    from {SCHEMA}.source_membership where organ_mdvs_id=%(id)s
                    order by source_key, source_record_id""",
                {"id": mdvs_id},
            ).fetchall()
        return [
            {
                "id": row["source_record_id"],
                "title": row["source_key"],
                "source": row["source_key"],
                "status": "Structured source membership",
                "statusDetail": "Consult the original page for its description and documentation.",
                "payloadHash": row.get("source_record_row_hash") or row.get("source_revision_sha256"),
                "url": row.get("source_url"),
            }
            for row in rows
        ]

    @staticmethod
    def _source_stub(source_record_id: str, source_key: str, source_url: str | None = None) -> dict[str, Any]:
        return {
            "id": source_record_id,
            "title": source_key,
            "source": source_key,
            "status": "Structured source membership",
            "url": source_url,
        }

    def _organ_builders(self, mdvs_id: str) -> list[dict[str, Any]]:
        with connect(self.settings) as conn:
            rows = conn.execute(
                f"""select b.actor_mdvs_id, b.assertion_count, b.relation_count,
                           a.label, a.actor_type, a.canonical_uri
                    from {SCHEMA}.organ_builder b join {SCHEMA}.actor a on a.mdvs_id=b.actor_mdvs_id
                    where b.organ_mdvs_id=%(id)s
                    order by b.assertion_count desc, a.label, a.mdvs_id""",
                {"id": mdvs_id},
            ).fetchall()
        return [self._related_actor(row, relationship="Builder") for row in rows] + self._organ_source_builders(mdvs_id)

    @staticmethod
    def _actor_route(mdvs_id: str, actor_type: str) -> str:
        token = mdvs_id.removeprefix("MDVS:ENTY:")
        return f"/{'organizations' if actor_type == 'organization' else 'people'}/{quote(token, safe='-._~')}"

    @classmethod
    def _related_actor(cls, row: Mapping[str, Any], *, relationship: str) -> dict[str, Any]:
        mdvs_id = str(row["actor_mdvs_id"])
        actor_type = str(row.get("actor_type") or "person")
        return {
            "id": mdvs_id,
            "mdvsId": mdvs_id,
            "label": row.get("label") or mdvs_id,
            "kind": "Builder" if relationship == "Builder" else actor_type.title(),
            "relationship": relationship,
            "entityCategory": "organizations" if actor_type == "organization" else "people",
            "entityPageUrl": cls._actor_route(mdvs_id, actor_type),
            "entityPageState": "canonical",
            "entityPageLabel": "Open canonical actor",
            "publicationState": "canonical",
            "confidence": row.get("confidence"),
            "summary": f"{int(row.get('assertion_count') or 0)} source assertion(s).",
        }

    def _organ_places(self, mdvs_id: str) -> list[dict[str, Any]]:
        with connect(self.settings) as conn:
            rows = conn.execute(
                f"""select distinct on (coalesce(place_mdvs_id, assertion_id))
                           assertion_id, place_mdvs_id, place_uri, preferred_label,
                           place_kind, temporal_scope, relation_role
                    from {SCHEMA}.place_assertion where organ_mdvs_id=%(id)s
                    order by coalesce(place_mdvs_id, assertion_id),
                             (temporal_scope='current') desc, assertion_id""",
                {"id": mdvs_id},
            ).fetchall()
        return [
            {
                "id": row.get("place_mdvs_id") or row["assertion_id"],
                "mdvsId": row.get("place_mdvs_id"),
                "label": row.get("preferred_label") or row.get("place_mdvs_id") or "Documented place",
                "kind": "Place",
                "temporalScope": row.get("temporal_scope"),
                "relationship": row.get("relation_role") or row.get("temporal_scope") or "Documented place",
                "entityCategory": "places",
                "entityPageUrl": _organ_place_page_route(
                    row.get("place_mdvs_id"), row["assertion_id"], self.policy.release_version
                ),
                "publicationState": "canonical" if row.get("place_mdvs_id") else "structured_assertion",
            }
            for row in rows
        ]

    def get_organ_surface(self, organ_id: str, *, overview: bool = False) -> dict[str, Any] | None:
        resolved = self._resolve_organ_mdvs_id(organ_id)
        if not resolved:
            return None
        mdvs_id, resolved_from = resolved
        base = self._organ_select()
        with connect(self.settings) as conn:
            row = conn.execute(f"{base} where o.mdvs_id=%(id)s", {"id": mdvs_id}).fetchone()
        if not row:
            return None
        card = self._organ_card(row)
        sources = self._organ_sources(mdvs_id)
        builders = self._organ_builders(mdvs_id)
        places = self._organ_places(mdvs_id)
        history = self._organ_history(mdvs_id, overview=overview)
        citation = self.get_organ_citation(mdvs_id)
        related = [*builders, *places]
        primary_builder = builders[0] if builders else None
        selected_place_id = row.get("place_mdvs_id") or row.get("place_assertion_id")
        primary_place = next((item for item in places if item["id"] == selected_place_id), None)
        if primary_place is None:
            primary_place = next((item for item in places if item.get("relationship") == "current"), places[0] if places else None)
        if primary_builder:
            card.update(
                builder=primary_builder["label"],
                builderMdvsId=primary_builder["mdvsId"],
                builderUrl=primary_builder["entityPageUrl"],
            )
        if primary_place:
            card.update(
                location=(primary_place["label"] if self.policy.release_version == "1.5"
                          else row.get("place_label") or primary_place["label"]),
                placeMdvsId=primary_place.get("mdvsId"),
                placeUrl=primary_place.get("entityPageUrl"),
                placePageUrl=primary_place.get("entityPageUrl"),
            )
        return {
            **card,
            "resolvedFromMdvsId": resolved_from,
            "entityType": "organ",
            "canonicalUrl": _organ_page_route(mdvs_id),
            "apiUrl": f"/api/organs/{quote(mdvs_id, safe='')}",
            "loadMode": "surface",
            "candidateContext": ({"label": "Organ descriptions · Review version", "parentRelease": metadata_release}
                                 if (metadata_release := self._metadata().get("release_version"))
                                 and self._metadata().get("candidate_status") == "review_candidate" else None),
            "specificationDescriptions": history.get("specificationDescriptions", []),
            "deferredSections": {
                "specification": f"/api/organs/{quote(mdvs_id, safe='')}/specification",
                "history": f"/api/organs/{quote(mdvs_id, safe='')}/history",
                "activities": f"/api/organs/{quote(mdvs_id, safe='')}/history",
                "media": f"/api/organs/{quote(mdvs_id, safe='')}/media",
                "related": f"/api/organs/{quote(mdvs_id, safe='')}/related",
                "contributions": f"/api/organs/{quote(mdvs_id, safe='')}/contributions",
            },
            "loadedSections": {"specification": False, "history": not overview, "media": False, "related": True, "contributions": True},
            "publicProfile": {
                "summary": "",
                "sections": [
                    {"key": "overview", "title": "The instrument", "items": [
                        {"label": "Location", "value": card.get("location"), "relatedUrl": card.get("placeUrl")},
                        {"label": "Builder association", "value": card.get("builder"), "relatedUrl": card.get("builderUrl")},
                        {"label": "Source-reported stops", "value": str(row["stop_count"]) if row.get("stop_count") is not None else ("No single usable total · inspect source evidence" if row.get("stop_assertion_count") else None),
                         "relatedUrl": _organ_page_route(mdvs_id) + "?tab=specification"},
                        {"label": "Map precision", "value": card["locationReadiness"]["label"]},
                    ]},
                    {"key": "coverage", "title": "Source coverage", "items": [
                        {"label": "Source collections", "value": str(card["sourceCount"]), "relatedUrl": _organ_page_route(mdvs_id) + "?tab=identifiers"},
                        {"label": "Source records", "value": str(len(sources))},
                    ]},
                    {"key": "identity_summary", "title": "Stable identity", "items": [
                        {"label": "MODAVIS identifier", "value": mdvs_id, "relatedUrl": row["canonical_uri"]},
                    ]},
                ],
            },
            "facts": [],
            "quickFacts": [],
            "identifiers": [
                {
                    "scheme": "MODAVIS",
                    "value": mdvs_id,
                    "primary": True,
                    "url": row["canonical_uri"],
                    "linkLabel": "Open stable identity",
                }
            ],
            "specification": self._empty_specification(),
            "componentHierarchy": [],
            "sourceSpecifications": [],
            "technicalEvidence": None,
            "pipework": None,
            "timeline": history.get("timeline", []),
            "activities": history.get("activities", []),
            "documentedStateSummary": history.get("documentedStateSummary"),
            "relatedEntities": related,
            "relatedSummary": self._related_summary(related),
            "virtualInstruments": self._organ_virtual_instruments(mdvs_id),
            "media": [],
            "derivativeAssets": [],
            "sources": sources,
            "contributions": [],
            "researchSummary": {},
            "citation": citation,
            "export": self.entity_export_manifest("organ", mdvs_id),
        }

    def get_organ(self, organ_id: str) -> dict[str, Any] | None:
        return self.get_organ_surface(organ_id)

    @staticmethod
    def _empty_specification() -> dict[str, Any]:
        return {
            "summary": {}, "rows": [], "divisions": [], "stops": [],
            "keyboards": [], "couplers": [], "accessories": [], "rawAvailable": False,
        }

    @staticmethod
    def _related_summary(items: list[dict[str, Any]]) -> dict[str, Any]:
        kinds = Counter(str(item.get("kind") or "Related") for item in items)
        relations = Counter(str(item.get("relationship") or "Related") for item in items)
        return {
            "total": len(items),
            "sourceBacked": len(items),
            "normalizerCandidates": 0,
            "relationCount": len(items),
            "kinds": [{"state": key, "count": count} for key, count in sorted(kinds.items())],
            "relationTypes": [{"state": key, "count": count} for key, count in sorted(relations.items())],
        }

    def get_organ_citation(self, organ_id: str) -> dict[str, Any] | None:
        resolved = self._resolve_organ_mdvs_id(organ_id)
        if not resolved:
            return None
        mdvs_id = resolved[0]
        with connect(self.settings) as conn:
            row = conn.execute(
                f"select label, canonical_uri from {SCHEMA}.organ where mdvs_id=%(id)s",
                {"id": mdvs_id},
            ).fetchone()
            hashes = conn.execute(
                f"select row_sha256 from {SCHEMA}.source_membership where organ_mdvs_id=%(id)s order by source_record_id",
                {"id": mdvs_id},
            ).fetchall()
        if not row:
            return None
        source_hashes = [str(item["row_sha256"]) for item in hashes]
        digest = hashlib.sha256("\n".join(source_hashes).encode()).hexdigest()
        metadata = self._metadata() if self.source_release_version in {"1.5.1", "1.5.2", "1.5.3", "1.5.4", "1.5.5", "1.6.0", FIXTURE_RELEASE} else {}
        citation_version = self.source_release_version if metadata else "1.5"
        dataset_label = ("MODAVIS Navigator synthetic demonstration fixture"
                         if self.source_release_version == FIXTURE_RELEASE
                         else "MODAVIS Pipe Organ Dataset (POD)")
        from datetime import date
        access_date = date.today().isoformat()
        def bib(value):
            escapes = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "&": r"\&", "%": r"\%", "_": r"\_", "#": r"\#", "$": r"\$", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
            return "".join(escapes.get(char, char) for char in str(value))
        bibtex = (
            "@misc{modavis_" + mdvs_id.rsplit(":", 1)[-1].replace("-", "") + "_" + citation_version.replace(".", "") + ",\n"
            "  author = {Ukolov, Dominik and {MODAVIS}},\n"
            "  title = {" + bib(row["label"]) + "},\n"
            "  year = {2026},\n"
            "  publisher = {MODAVIS},\n"
            "  howpublished = {" + dataset_label + "},\n"
            "  version = {" + citation_version + "},\n"
            "  note = {Organ record " + bib(mdvs_id) + "; dataset version " + citation_version + "},\n"
            "  url = {" + str(row["canonical_uri"]) + "},\n"
            "  urldate = {" + access_date + "}\n}"
        )
        return {
            "entityType": "organ",
            "mdvsId": mdvs_id,
            "title": row["label"],
            "canonicalUrl": row["canonical_uri"],
            "apiUrl": f"/api/organs/{quote(mdvs_id, safe='')}/citation",
            "accessDate": access_date,
            "authors": [{"given": "Dominik", "family": "Ukolov"}, {"literal": "MODAVIS"}],
            "dataset": {"title": dataset_label, "version": citation_version, "url": self.policy.dataset_version_uri},
            "bibtex": bibtex,
            "sourceHashes": source_hashes,
            "schemaVersions": [{"schemaKey": metadata.get("public_postgresql_contract", CONTRACT), "schemaVersion": metadata.get("initiator_schema_version", "2")}],
            "provenanceContext": {"dataProfile": PROFILE, "release": metadata.get("release_version", "1.5.0"), "rowSetSha256": digest},
            "versioning": {"status": "release_versioned", "currentProjectionStable": True, "versionedSnapshotsAvailable": True},
            "recommendedCitation": f"Ukolov, Dominik; MODAVIS (2026). {row['label']}. In {dataset_label}, version {citation_version}. {row['canonical_uri']} (accessed {access_date}).",
        }

    def get_organ_sources_bundle(self, organ_id: str) -> dict[str, Any] | None:
        resolved = self._resolve_organ_mdvs_id(organ_id)
        if not resolved:
            return None
        items = self._organ_sources(resolved[0])
        return {"sources": items, "items": items, "total": len(items)}

    def get_organ_specification_descriptions(self, organ_id: str) -> list[dict[str, Any]]:
        if self._metadata().get("specification_description_contract") != public_specifications.CONTRACT:
            return []
        resolved = self._resolve_organ_mdvs_id(organ_id)
        if not resolved:
            return []
        with connect(self.settings) as conn:
            return public_specifications.index(conn, resolved[0], history=self._metadata().get("history_configuration_evidence_contract") == "modavis.history-configuration-evidence/v1", quality=self._metadata().get("aggregate_quality_contract") == "modavis.aggregate-quality/v1")

    def get_organ_specification_description(self, organ_id: str, description_id: str) -> dict[str, Any] | None:
        if self._metadata().get("specification_description_contract") != public_specifications.CONTRACT:
            return None
        resolved = self._resolve_organ_mdvs_id(organ_id)
        if not resolved:
            return None
        selected = printed_readings.candidates(self, resolved[0])
        with connect(self.settings) as conn:
            return public_specifications.detail(
                conn, resolved[0], description_id, selected=selected,
                quality=self._metadata().get("aggregate_quality_contract") == "modavis.aggregate-quality/v1",
                history=self._metadata().get("history_configuration_evidence_contract") == "modavis.history-configuration-evidence/v1",
            )

    def get_organ_specification_bundle(self, organ_id: str) -> dict[str, Any] | None:
        resolved = self._resolve_organ_mdvs_id(organ_id)
        if not resolved:
            return None
        mdvs_id = resolved[0]
        with connect(self.settings) as conn:
            components = conn.execute(
                f"""select * from {SCHEMA}.specification_component
                    where organ_mdvs_id=%(id)s
                      and label_disclosure_state not like 'excluded_%%'
                    order by component_type, coalesce(division_label,''), label, component_id""",
                {"id": mdvs_id},
            ).fetchall()
            facts = conn.execute(
                f"""select * from {SCHEMA}.technical_fact where organ_mdvs_id=%(id)s
                    order by family, label, fact_id""",
                {"id": mdvs_id},
            ).fetchall()
            fact_evidence = {}
            if self._metadata().get("specification_summary_evidence_contract") == "modavis.specification-summary-evidence/v1":
                fact_evidence = {r["fact_id"]: _json(r["evidence_json"], {}) for r in conn.execute(
                    f"select e.* from {SCHEMA}.technical_fact_evidence e join {SCHEMA}.technical_fact f using(fact_id) where f.organ_mdvs_id=%(id)s",
                    {"id": mdvs_id}).fetchall()}
            memberships = conn.execute(
                f"""select source_record_id, source_key, source_url, source_revision_sha256
                    from {SCHEMA}.source_membership where organ_mdvs_id=%(id)s
                    order by source_key, source_record_id""",
                {"id": mdvs_id},
            ).fetchall()
            temperament_rows = conn.execute(
                f"""select * from {SCHEMA}.organ_temperament_assertion
                    where organ_mdvs_id=%(id)s order by source_key, source_record_id""",
                {"id": mdvs_id},
            ).fetchall()
        source_by_record = {
            str(row["source_record_id"]): self._source_stub(
                str(row["source_record_id"]),
                str(row["source_key"]),
                row.get("source_url"),
            )
            for row in memberships
        }

        def source_for(row: Mapping[str, Any]) -> dict[str, Any]:
            source_record_id = str(row["source_record_id"])
            known = source_by_record.get(source_record_id)
            if known:
                return known
            return self._source_stub(
                source_record_id,
                str(row.get("source_key") or source_record_id),
                row.get("source_url"),
            )

        selected = printed_readings.candidates(self, mdvs_id)

        def component_item(row: Mapping[str, Any]) -> dict[str, Any]:
            source = source_for(row)
            parsed_detail = _json(row.get("detail_json"), {})
            detail = dict(parsed_detail) if isinstance(parsed_detail, Mapping) else {}
            if row.get("division_label") and not detail.get("division"):
                detail["division"] = row.get("division_label")
            if row.get("pitch_label") and not detail.get("pitch"):
                detail["pitch"] = row.get("pitch_label")
            occurrence_count = int(row.get("occurrence_count") or 1)
            if occurrence_count > 1:
                detail["occurrenceCount"] = occurrence_count
            item = {
                "id": row["component_id"],
                "kind": row["component_type"],
                "label": row["label"],
                "detail": detail,
                "sourcePath": row.get("source_path") or f"specifications.components.{row['component_type']}",
                "sourceEntityId": row.get("source_entity_ref"),
                "source": source,
                "sources": [source],
                "sourceCount": 1,
                "trustState": "source_recorded",
                "certainty": "Source-recorded",
                "canContribute": False,
                "canDispute": False,
            }
            return printed_readings.component(item, selected)

        def hierarchy_for(rows: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
            grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for row in rows:
                group_id = COMPONENT_GROUP_IDS.get(
                    str(row["component_type"]),
                    f"{row['component_type']}s",
                )
                grouped[group_id].append(component_item(row))
            ordered_ids = [key for key in COMPONENT_GROUP_ORDER if key in grouped]
            ordered_ids.extend(sorted(set(grouped) - set(ordered_ids)))
            return [
                {
                    "id": key,
                    "label": COMPONENT_GROUP_LABELS.get(key, key.replace("_", " ").title()),
                    "count": len(grouped[key]),
                    "items": grouped[key],
                }
                for key in ordered_ids
            ]

        def manual_value(rows: list[Mapping[str, Any]]) -> str | None:
            manual_facts = [row for row in rows if str(row["family"]) == "manual_total"]
            if len(manual_facts) != 1:
                return None
            row = manual_facts[0]
            if row.get("normalized_number") is None and self._metadata().get("aggregate_quality_contract"):return None
            return _first_text(row.get("display_value"), row.get("normalized_number")) or None

        def specification_for(
            component_rows: list[Mapping[str, Any]],
            fact_rows: list[Mapping[str, Any]],
            *,
            source_set_count: int,
        ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
            hierarchy = hierarchy_for(component_rows)
            groups = {group["id"]: group["items"] for group in hierarchy}
            if component_rows and fact_rows:
                coverage_state = "components_and_technical_facts"
            elif component_rows:
                coverage_state = "structured_components"
            elif fact_rows:
                coverage_state = "technical_facts"
            else:
                coverage_state = "not_documented_in_current_public_sources"
            summary: dict[str, Any] = {
                "coverageState": coverage_state,
                "componentCount": len(component_rows),
                "technicalFactCount": len(fact_rows),
                "stopRowCount": len(groups.get("stops", [])),
                "sourceSpecificationCount": source_set_count,
            }
            manuals = manual_value(fact_rows)
            if manuals:
                summary["manuals"] = manuals
            specification = self._empty_specification()
            specification.update(
                summary=summary,
                divisions=groups.get("divisions", []),
                stops=groups.get("stops", []),
                keyboards=groups.get("keyboards", []),
                couplers=groups.get("couplers", []),
                accessories=groups.get("accessories", []),
                rawAvailable=False,
            )
            return specification, hierarchy

        technical_facts = []
        for row in facts:
            normalized_number = row.get("normalized_number")
            display_value = _first_text(
                row.get("display_value"),
                normalized_number if normalized_number is not None else None,
            )
            source = source_for(row)
            family = str(row["family"])
            # Stored evidence flags and source-list capture discrepancies remain
            # distinct from the computed comparison of independent assertions.
            material_conflict = row.get("conflict_state") == "material_technical_disagreement"
            captured_count = (
                row.get("captured_component_count")
                if family in {"manual_total", "stop_total"} else None
            )
            from .public_capture_comparison import restored_capture_comparison
            capture_evidence = restored_capture_comparison(row, components)
            if capture_evidence:
                captured_count = capture_evidence["capturedRows"]
                material_conflict = material_conflict or capture_evidence["disagrees"]
            comparison = None
            if (material_conflict and captured_count is not None and captured_count > 0
                    and normalized_number is not None
                    and normalized_number != captured_count):
                comparison = (
                    f"The source summary reports {display_value}; the captured structured list "
                    f"contains {int(captured_count):,} component row{'s' if captured_count != 1 else ''}. Both are retained."
                )
            technical_facts.append(
                {
                    "id": row["fact_id"],
                    "family": row["family"],
                    "label": row["label"],
                    "displayValue": display_value,
                    "normalizedNumber": normalized_number,
                    "sourceWording": "\n".join(e["wording"] for e in fact_evidence.get(row["fact_id"], {}).get("evidence", [])) or row.get("display_value") or row["label"],
                    "summaryEvidence": fact_evidence.get(row["fact_id"]),
                    "source": source["source"],
                    "sourceRecordId": row["source_record_id"],
                    "sourceUrl": row.get("source_url") or source.get("url"),
                    "sourcePath": row.get("source_path") or f"specifications.{row['family']}",
                    "evidenceSha256": row["evidence_sha256"],
                    "supportState": row["support_state"],
                    "sourceConflictState": row["conflict_state"],
                    "conflictState": (
                        "material_technical_disagreement"
                        if material_conflict else row["conflict_state"]
                    ),
                    "comparison": comparison,
                    "comparisonKind": "source_summary_vs_captured_rows" if comparison else None,
                    "capturedComponentCount": captured_count,
                    "captureComparison": capture_evidence,
                    "evidenceKind": "source_assertion",
                    "functionalPositionStatement": row["family"] == "functional_pipe_position",
                }
            )

        from .public_aggregate_quality import qualify_public_fact
        technical_facts = [qualify_public_fact(f) for f in technical_facts]
        from .stop_readings import annotate
        annotate(technical_facts, facts, {
            row["source_record_id"]: row.get("source_revision_sha256") for row in memberships
        })
        for fact in technical_facts:
            if fact.get('normalizedNumber') is None:
                # A withheld/qualified quantity cannot support a numeric
                # discrepancy against captured component occurrences.
                fact['comparison'] = None
                fact['comparisonKind'] = None
        technical_facts, comparison_groups = compare_technical_facts(technical_facts, source_by_record)
        for fact in technical_facts:
            if fact["family"] == "temperament":
                fact["catalogUrl"] = self._tuning_occurrence_matcher.catalog_url(
                    fact["displayValue"], fact["source"], fact["sourceRecordId"],
                )

        def pipework_for(fact_rows: list[Mapping[str, Any]]) -> dict[str, Any] | None:
            models = []
            for row in fact_rows:
                if row["family"] != "pipe_total" or row.get("normalized_number") is None:
                    continue
                value = int(row["normalized_number"])
                if value < 0:
                    continue
                models.append(
                    build_pipework_read_model(
                        {
                            "specifications": {
                                "pipe_count": value,
                                "pipe_count_state": "Source-described organ configuration",
                            }
                        },
                        source_for(row),
                    )
                )
            return merge_pipework_read_models(*models)

        component_rows_by_source: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        fact_rows_by_source: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for row in components:
            component_rows_by_source[str(row["source_record_id"])].append(row)
        for row in facts:
            fact_rows_by_source[str(row["source_record_id"])].append(row)
        specification_source_ids = sorted(
            set(component_rows_by_source) | set(fact_rows_by_source),
            key=lambda source_id: (
                -len(component_rows_by_source[source_id]),
                -len(fact_rows_by_source[source_id]),
                str(source_by_record.get(source_id, {}).get("source") or source_id),
                source_id,
            ),
        )
        default_source_id = specification_source_ids[0] if specification_source_ids else None
        if default_source_id:
            active_component_rows = component_rows_by_source[default_source_id]
            active_fact_rows = fact_rows_by_source[default_source_id]
        else:
            active_component_rows = list(components)
            active_fact_rows = list(facts)
        spec, hierarchy = specification_for(
            active_component_rows,
            active_fact_rows,
            source_set_count=len(specification_source_ids),
        )
        active_pipework, hierarchy = apply_register_pipe_quantities(
            pipework_for(active_fact_rows), hierarchy
        )

        source_specifications = []
        if specification_source_ids:
            for source_id in specification_source_ids:
                source_components = component_rows_by_source[source_id]
                source_facts = fact_rows_by_source.get(source_id, [])
                source_spec, source_hierarchy = specification_for(
                    source_components,
                    source_facts,
                    source_set_count=1,
                )
                source_pipework, source_hierarchy = apply_register_pipe_quantities(
                    pipework_for(source_facts), source_hierarchy
                )
                qualified_source_facts = [f for f in technical_facts if f['sourceRecordId'] == source_id]
                stop_totals = [f for f in qualified_source_facts if f['family'] == 'stop_total']
                source_stop_count = (
                    int(stop_totals[0]["normalizedNumber"])
                    if len(stop_totals) == 1 and stop_totals[0].get('normalizedNumber') is not None
                    else None
                )
                parsed_stop_count = sum(
                    row["component_type"] == "stop" for row in source_components
                )
                source_specifications.append(
                    {
                        "id": source_id,
                        "source": source_by_record.get(source_id)
                        or source_for((source_components or source_facts)[0]),
                        "preferred": source_id == default_source_id,
                        "displayPolicy": (
                            "default_complete_source_set"
                            if source_id == default_source_id
                            else "independently_attributed_source_alternative"
                        ),
                        "specification": source_spec,
                        "componentHierarchy": source_hierarchy,
                        "pipework": source_pipework,
                        "stopListAvailability": 'captured_stop_rows' if parsed_stop_count > 0 else 'no_captured_stop_rows',
                        "coverageSummary": coverage_summary(parsed_stop_count, len(source_components), qualified_source_facts),
                        "parser": {
                            "source": (source_by_record.get(source_id) or {}).get("source"),
                            "status": "structured_public_projection",
                            "resourceCount": len(source_components) + len(source_facts),
                            "sourceStopCount": source_stop_count,
                            "parsedStopCount": parsed_stop_count,
                            "technicalFactCount": len(source_facts),
                            "countDiscrepancy": bool(
                                source_stop_count is not None
                                and parsed_stop_count > 0
                                and source_stop_count != parsed_stop_count
                            ) or any(
                                row.get("conflictState") == "material_technical_disagreement"
                                for row in stop_totals
                            ),
                        },
                    }
                )

        pitch_rows = [row for row in facts if row["family"] == "pitch_standard"]
        pitch_assertions = [
            {
                "value": _first_text(row.get("display_value"), row.get("normalized_number")),
                "rawValue": row.get("display_value"),
                "text": row.get("display_value"),
                "source": source_for(row)["source"],
                "sourceRecordId": row["source_record_id"],
                "sourceUrl": row.get("source_url") or source_for(row).get("url"),
                "sourcePath": row.get('source_path') or "specifications.pitch_standard",
                "extraction": "structured_source_field",
            }
            for row in pitch_rows
        ]
        pitch_status = assertion_status(pitch_assertions)
        temperament_sources = merge_temperament_rows(
            temperament_rows,
            (
                {**row, "source_key": source["source"], "source_url": row.get("source_url") or source.get("url")}
                for row in facts if row["family"] == "temperament"
                for source in (source_for(row),)
            ),
        )
        temperament_evidence = self._organ_temperament_evidence(temperament_sources)
        return {
            "specification": spec,
            "componentHierarchy": hierarchy,
            "pipework": active_pipework,
            "sourceSpecifications": source_specifications,
            "specificationDescriptions": self.get_organ_specification_descriptions(organ_id),
            "technicalEvidence": {
                "descriptions": [],
                "descriptionSourceCount": 0,
                "pitch": {
                    "preferredValue": next((item['value'] for item in pitch_assertions if _first_text(item.get('value'))), None) if pitch_status != 'sources_differ' else None,
                    "status": pitch_status,
                    "assertions": pitch_assertions,
                },
                "temperament": temperament_evidence,
                "facts": technical_facts,
                "comparisonGroups": comparison_groups,
                "differingFieldCount": sum(g['status'] in {'different_values', 'different_wording'} for g in comparison_groups),
                "captureMismatchCount": sum(f.get('comparisonKind') == 'source_summary_vs_captured_rows' for f in technical_facts),
                "factCount": len(technical_facts),
                "materialConflictCount": sum(item["conflictState"] == "material_technical_disagreement" for item in technical_facts),
                "wordingVariantCount": sum(item["conflictState"] not in {"none", "material_technical_disagreement"} for item in technical_facts),
                "functionalPipePositionCount": sum(
                    item["family"] == "functional_pipe_position"
                    for item in technical_facts
                ),
            },
        }

    def get_organ_history_bundle(self, organ_id: str) -> dict[str, Any] | None:
        resolved = self._resolve_organ_mdvs_id(organ_id)
        if not resolved:
            return None
        return {**self._organ_history(resolved[0]), **venue_report(resolved[0], self.source_release_version)}

    def _organ_history(self, mdvs_id: str, *, overview: bool = False) -> dict[str, Any]:
        columns = "event_id, date_values_json, controlled_event_type, source_event_type, source_only, source_key" if overview else "*"
        if overview and self.source_release_version == "1.6.0" and self._has_catalog_context():
            # Only the selected organ's event IDs are probed. Do not fetch
            # full history, movements or source representations for a badge.
            columns += (f", (select participants_json from {SCHEMA}.documented_event_context c "
                        "where c.event_id=documented_event.event_id) as review_participants")
        with connect(self.settings) as conn:
            rows = conn.execute(
                f"""select {columns} from {SCHEMA}.documented_event where organ_mdvs_id=%(id)s
                    order by event_id""",
                {"id": mdvs_id},
            ).fetchall()
        timeline = []
        if not overview:
            rows.sort(key=lambda row: (min(_year_values(row["date_values_json"]), default=9999), row["event_id"]))
            timeline = [self._event_summary(row) for row in self._event_context(rows)]
        if overview:
            review_count = sum(
                any(identity_issue(p, row["date_values_json"], self.actor_vital_bounds.get(p.get("targetId")))
                    for p in _json(row.get("review_participants"), []) or [])
                for row in rows
            )
        else:
            review_count = sum(any(p.get("attributionReview") for p in item["participants"]) for item in timeline)
        years = [year for row in rows for year in _year_values(row["date_values_json"])]
        # Earlier versioned representations retain their published count semantics.
        legacy_counts = self.policy.release_version in {"1.5", "1.5.1"}
        controlled = sum(
            bool(row.get("controlled_event_type")) and (legacy_counts or not row.get("source_only"))
            for row in rows
        )
        sources = {str(row["source_key"]) for row in rows}
        summary = {
            "state": "documented_assertions_available" if rows else "not_documented_in_current_sources",
            "scope": "documented_source_assertions_not_present_condition",
            "label": "Documented historical assertions" if rows else "No documented state assertions",
            "assertionCount": len(rows),
            "controlledAssertionCount": controlled,
            "sourceOnlyAssertionCount": len(rows) - controlled,
            "datedAssertionCount": sum(bool(_year_values(row["date_values_json"])) for row in rows),
            "typeCount": len({row.get("controlled_event_type") or row.get("source_event_type") for row in rows}),
            "sourceCount": len(sources),
            "firstYear": min(years) if years else None,
            "lastYear": max(years) if years else None,
            "yearLabel": (f"{min(years)}–{max(years)}" if years and min(years) != max(years) else str(years[0]) if years else None),
            "historyAvailable": bool(rows),
            **({"attributionReviewCount": review_count} if review_count else {}),
            "guidance": "These are documented source assertions and do not imply an undocumented present condition.",
        }
        return {"timeline": timeline, "activities": timeline, "documentedStateSummary": summary,
                "specificationDescriptions": self.get_organ_specification_descriptions(mdvs_id)}

    def get_organ_related_bundle(self, organ_id: str, *, attributions: bool = False) -> dict[str, Any] | None:
        resolved = self._resolve_organ_mdvs_id(organ_id)
        if not resolved:
            return None
        mdvs_id = resolved[0]
        builders = self._organ_builders(mdvs_id)
        if attributions and builders:
            links = self._organ_attributions([mdvs_id])
            for builder in builders:
                if builder.get("mdvsId"):
                    builder["attributions"] = add_role_links(links[builder["mdvsId"], mdvs_id])
        related = [*builders, *self._organ_places(mdvs_id)]
        return {
            "relatedEntities": related,
            "relatedSummary": self._related_summary(related),
            "virtualInstruments": self._organ_virtual_instruments(mdvs_id),
        }

    @staticmethod
    def empty_media_bundle() -> dict[str, Any]:
        return {"media": [], "derivativeAssets": [], "items": [], "total": 0}

    @staticmethod
    def empty_contribution_bundle() -> dict[str, Any]:
        return {"contributions": [], "items": [], "total": 0, "readOnly": True}

    def literature_status(self) -> dict[str, Any]:
        with connect(self.settings) as conn:
            rows = conn.execute(
                f"select * from {SCHEMA}.literature_collection order by name, collection_key"
            ).fetchall()
        return {
            "status": "canonical",
            "schemaVersion": self._metadata()["initiator_schema_version"] if self.source_release_version in {"1.5.1", "1.5.2", "1.5.3", "1.5.4", "1.5.5", "1.6.0", FIXTURE_RELEASE} else "0.3.48",
            "publicProjection": True,
            "collections": [
                {
                    "key": row["collection_key"],
                    "name": row["name"],
                    "fullName": row.get("full_name"),
                    "description": row.get("description"),
                    "homepageUrl": row.get("homepage_url"),
                    "publicationCount": row["publication_count"],
                    "yearMin": row.get("year_min"),
                    "yearMax": row.get("year_max"),
                    "digitizedCount": row["digitized_count"],
                    "normalizationProfile": row.get("normalization_profile"),
                    "sourceArtifactSha256": row.get("source_artifact_sha256"),
                    "importedAt": row.get("imported_at"),
                }
                for row in rows
            ],
        }

    @staticmethod
    def _literature_summary(
        row: Mapping[str, Any],
        public_access_links: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        authors = _json(row.get("authors_json"), [])
        start_page = _first_text(row.get("iiif_start_page"))
        end_page = _first_text(row.get("iiif_end_page"))
        pages = _first_text(row.get("page_locator")) or (
            f"{start_page}-{end_page}"
            if start_page and end_page
            else start_page or end_page or None
        )
        return {
            "literatureId": row["literature_id"],
            "mdvsId": row["mdvs_id"],
            "canonicalUrl": catalogue_path(row["mdvs_id"], "literature"),
            "title": row["title"],
            "publicationYear": row.get("publication_year"),
            "publicationType": row.get("publication_type"),
            "language": None,
            "venue": row.get("venue"),
            "containerType": row.get("container_type"),
            "volume": row.get("volume"),
            "issue": row.get("issue"),
            "publisher": row.get("publisher_or_institution"),
            "place": row.get("place"),
            "pages": pages,
            "sourceUrl": LITERATURE_EXACT_CATALOGUE_URL
            if row["literature_id"] == LITERATURE_ACCESS_WITHDRAWAL["withdrawn_literature_id"]
            else _public_literature_source_url(row.get("source_url")),
            "authors": authors if isinstance(authors, list) else [],
            "externalIds": {"MODAVIS": row["mdvs_id"]},
            "reviewFlags": [],
            "parserStatus": "canonical",
            "sourceRecordId": row["source_record_id"],
            "source": {
                "key": row["collection_key"],
                "name": row.get("collection_full_name") or row["collection_name"],
            },
            "reviewStatus": "source_backed",
            "identifierSchemes": [row["collection_key"]],
            "url": None,
            "collection": {
                "key": row["collection_key"],
                "name": row["collection_name"],
                "fullName": row.get("collection_full_name"),
            },
            "classificationConfidence": row.get("classification_confidence"),
            "digitized": bool(row.get("iiif_manifest_url") or public_access_links),
            "iiifManifestUrl": row.get("iiif_manifest_url"),
            "publicAccessLinks": public_access_links or [],
            "publicProjection": True,
            "depthAvailable": False,
        }

    @staticmethod
    def _read_literature_access(connection, literature_ids):
        if not literature_ids:
            return {}
        rows = connection.execute(
            f"""select link.literature_id, link.url, link.link_kind, link.provider, link.verified_at
                from {SCHEMA}.literature_access_link link
                where link.literature_id=any(%(ids)s) and {LITERATURE_ACCESS_AVAILABLE}
                order by link.literature_id, case when link.link_kind='public_pdf' then 0 else 1 end, link.link_id""",
            {**LITERATURE_ACCESS_WITHDRAWAL, "ids": literature_ids},
        ).fetchall()
        links = defaultdict(list)
        for row in rows:
            links[row["literature_id"]].append({
                "url": row["url"],
                "label": "Open digitized page" if row["link_kind"] == "iiif_viewer" else "Read or download PDF",
                "kind": row["link_kind"], "provider": row.get("provider"),
                "verifiedAt": row["verified_at"], "access": "public",
            })
        return links

    def _literature_facets(self) -> dict[str, Any]:
        with self._literature_facets_cache_lock:
            if self._literature_facets_cache is not None:
                return dict(self._literature_facets_cache)
            with connect(self.settings) as conn:
                collections = conn.execute(
                    f"""select collection_key, min(collection_name) as name,
                               min(collection_full_name) as full_name, count(*)::int as count
                        from {SCHEMA}.literature_publication group by collection_key
                        order by name, collection_key"""
                ).fetchall()
                publication_types = conn.execute(
                    f"""select publication_type, count(*)::int as count
                        from {SCHEMA}.literature_publication
                        where publication_type is not null group by publication_type
                        order by count desc, publication_type"""
                ).fetchall()
                container_types = conn.execute(
                    f"""select container_type, count(*)::int as count
                        from {SCHEMA}.literature_publication
                        where container_type is not null group by container_type
                        order by count desc, container_type"""
                ).fetchall()
                confidences = conn.execute(
                    f"""select classification_confidence, count(*)::int as count
                        from {SCHEMA}.literature_publication
                        where classification_confidence is not null
                        group by classification_confidence order by count desc, classification_confidence"""
                ).fetchall()
                year_range = conn.execute(
                    f"select min(publication_year)::int as minimum, max(publication_year)::int as maximum from {SCHEMA}.literature_publication"
                ).fetchone()
                authors = conn.execute(
                    f"""select author.value as author, count(*)::int as count
                        from {SCHEMA}.literature_publication publication
                        cross join lateral jsonb_array_elements_text(publication.authors_json::jsonb) author(value)
                        group by author.value order by count desc, author.value limit 100"""
                ).fetchall()
                venues = conn.execute(
                    f"""select venue, count(*)::int as count
                        from {SCHEMA}.literature_publication where venue is not null
                        group by venue order by count desc, venue limit 100"""
                ).fetchall()
                digitized = conn.execute(
                    f"""select count(*) filter(where available)::int as available,
                               count(*) filter(where not available)::int as unavailable
                        from (select {LITERATURE_DIGITIZED} as available
                              from {SCHEMA}.literature_publication publication) classified""",
                    LITERATURE_ACCESS_WITHDRAWAL,
                ).fetchone()
            self._literature_facets_cache = {
                "collections": [
                    {"collection": row["collection_key"], "name": row["name"], "fullName": row["full_name"], "count": row["count"]}
                    for row in collections
                ],
                "publicationTypes": [
                    {"publicationType": row["publication_type"], "count": row["count"]}
                    for row in publication_types
                ],
                "containerTypes": [
                    {"containerType": row["container_type"], "count": row["count"]}
                    for row in container_types
                ],
                "confidences": [
                    {"confidence": row["classification_confidence"], "count": row["count"]}
                    for row in confidences
                ],
                "yearRange": dict(year_range),
                "authors": [dict(row) for row in authors],
                "venues": [dict(row) for row in venues],
                "digitized": dict(digitized),
                "years": [], "reviewFlags": [], "parserStatuses": [],
                "sources": [
                    {"source": row["collection_key"], "count": row["count"]}
                    for row in collections
                ],
                "identifierSchemes": [],
            }
            return dict(self._literature_facets_cache)

    def list_literature(
        self, *, mode: str = "surface", query: str = "",
        collection: str | None = None, year_from: int | None = None,
        year_to: int | None = None, publication_type: str | None = None,
        author: str | None = None, venue: str | None = None, volume: str | None = None,
        container_type: str | None = None, confidence: str | None = None,
        digitized: bool | None = None, sort: str = "newest",
        limit: int = 40, offset: int = 0,
    ) -> dict[str, Any]:
        limit = _bounded(limit, 40)
        offset = max(0, int(offset or 0))
        clauses: list[str] = []
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if query.strip():
            query_value = query.strip()
            if query_value.startswith(("MDVS:", "gdo-lit-", "sr:")):
                clauses.append("(literature_id=%(query_exact)s or mdvs_id=%(query_exact)s or source_record_id=%(query_exact)s)")
                params["query_exact"] = query_value
            else:
                clauses.append("to_tsvector('simple',search_text) @@ websearch_to_tsquery('simple',%(query)s)")
                params["query"] = query_value
        for key, value, expression in (
            ("collection", collection, "collection_key=%(collection)s"),
            ("year_from", year_from, "publication_year>=%(year_from)s"),
            ("year_to", year_to, "publication_year<=%(year_to)s"),
            ("publication_type", publication_type, "publication_type=%(publication_type)s"),
            ("author", author, "author_text ilike %(author)s"),
            ("venue", venue, "venue ilike %(venue)s"),
            ("volume", volume, "volume=%(volume)s"),
            ("container_type", container_type, "container_type=%(container_type)s"),
            ("confidence", confidence, "classification_confidence=%(confidence)s"),
        ):
            if value not in (None, ""):
                params[key] = literal_pattern(value) if key in {"author", "venue"} else value
                clauses.append(expression)
        if digitized is not None:
            clauses.append(LITERATURE_DIGITIZED if digitized else f"not {LITERATURE_DIGITIZED}")
            params.update(LITERATURE_ACCESS_WITHDRAWAL)
        where = "where " + " and ".join(clauses) if clauses else ""
        order = {
            "title": "lower(title), literature_id",
            "author": "lower(author_text), lower(title), literature_id",
            "venue": "lower(venue) nulls last, lower(title), literature_id",
            "oldest": "publication_year asc nulls last, lower(title), literature_id",
        }.get(sort, "publication_year desc nulls last, lower(title), literature_id")
        with connect(self.settings) as conn:
            total = conn.execute(
                f"select count(*)::int as count from {SCHEMA}.literature_publication publication {where}", params
            ).fetchone()["count"]
            rows = conn.execute(
                f"""select * from {SCHEMA}.literature_publication publication {where}
                    order by {order} limit %(limit)s offset %(offset)s""",
                params,
            ).fetchall()
            links_by_literature = self._read_literature_access(conn, [row["literature_id"] for row in rows])
        return {
            "mode": "surface", "items": [
                self._literature_summary(row, links_by_literature.get(row["literature_id"]))
                for row in rows
            ],
            "total": total, "limit": limit, "offset": offset, "sort": sort,
            "query": query, "filters": {
                "collection": collection or "", "yearFrom": year_from, "yearTo": year_to,
                "publicationType": publication_type or "", "author": author or "",
                "venue": venue or "", "volume": volume or "", "containerType": container_type or "",
                "confidence": confidence or "", "digitized": digitized,
            },
            "facets": self._literature_facets(),
            "source": {"module": "release_1_5_public", "schemaVersion": self._metadata()["initiator_schema_version"] if self.source_release_version in {"1.5.1", "1.5.2", "1.5.3", "1.5.4", "1.5.5", "1.6.0", FIXTURE_RELEASE} else "0.3.48", "publicProjection": True},
        }

    def get_literature(self, literature_id: str, *, mode: str = "surface") -> dict[str, Any] | None:
        value = str(literature_id or "").strip()
        with connect(self.settings) as conn:
            row = conn.execute(
                f"""select * from {SCHEMA}.literature_publication
                    where literature_id=%(value)s or mdvs_id=%(value)s or source_record_id=%(value)s or mdvs_id='MDVS:LITR:' || %(value)s
                    limit 1""",
                {"value": value},
            ).fetchone()
            if not row:
                return None
            identifier = row["literature_id"]
            links = self._read_literature_access(conn, [identifier]).get(identifier) if self._has_catalog_context() else None
        detail = self._literature_summary(row, links)
        identity = self.resolve_mdvs_id(row["mdvs_id"])
        detail.update({
            "identifierUri": identity.get("canonicalUri") if identity else None,
            "mode": "surface", "citationText": None, "publicationDetails": None,
            "notes": None, "classificationMethod": row.get("classification_method"),
            "container": {
                "type": row.get("container_type"), "title": row.get("venue"),
                "volume": row.get("volume"), "issue": row.get("issue"),
                "place": row.get("place"),
                "publisherOrInstitution": row.get("publisher_or_institution"),
                "editor": row.get("editor"), "citation": None,
            },
            "relatedContainers": _json(row.get("related_containers_json"), []),
            "locator": {
                "type": "iiif", "manifestUrl": row.get("iiif_manifest_url"),
                "startPage": row.get("iiif_start_page"), "endPage": row.get("iiif_end_page"),
                "canvasStart": row.get("iiif_canvas_start"), "canvasEnd": row.get("iiif_canvas_end"),
                "basis": row.get("iiif_locator_basis"),
                "exclusionReason": row.get("iiif_exclusion_reason"),
            },
            "normalizerLineage": {
                "literatureId": row["literature_id"],
                "sourceRecordId": row["source_record_id"],
                "canonicalWritesAllowed": False, "requiresReview": False,
                "publicProjection": True,
            },
        })
        return detail

    @staticmethod
    def _score_evidence(row: Mapping[str, Any]) -> dict[str, Any]:
        basis = str(row.get("evidence_basis") or "")
        if basis == "curated_organ_collection":
            return {
                "strength": "strong",
                "label": "Curated organ collection",
                "description": "The upstream collection explicitly identifies this edition as organ repertoire.",
            }
        if basis == "explicit_organ_metadata_and_track_19":
            return {
                "strength": "strong",
                "label": "Organ named in source metadata",
                "description": "PDMX metadata contains explicit organ wording and also includes track 19.",
            }
        if basis == "explicit_organ_metadata":
            return {
                "strength": "strong",
                "label": "Organ named in source metadata",
                "description": "PDMX metadata contains explicit organ wording.",
            }
        return {
            "strength": "candidate",
            "label": "PDMX organ candidate",
            "description": "Selected by PDMX's track-19 proxy; the public metadata does not independently assert organ instrumentation.",
        }

    @staticmethod
    def _score_ambitus(row: Mapping[str, Any], parts: list[Mapping[str, Any]] | None = None) -> dict[str, Any]:
        available = bool(row.get("analysis_id"))
        return {
            "status": row.get("analysis_result_status") if available else "not_analyzed",
            "analysisId": row.get("analysis_id"),
            "assetId": row.get("analysis_asset_id"),
            "assetFormat": row.get("analysis_asset_format"),
            "inputSha256": row.get("input_content_sha256"),
            "computedAt": row.get("computed_at"),
            "pitchBasis": row.get("pitch_basis") if available else None,
            "globalMinMidi": float(row["global_min_midi"]) if row.get("global_min_midi") is not None else None,
            "globalMaxMidi": float(row["global_max_midi"]) if row.get("global_max_midi") is not None else None,
            "globalMinPitch": row.get("global_min_pitch"),
            "globalMaxPitch": row.get("global_max_pitch"),
            "spanSemitones": float(row["span_semitones"]) if row.get("span_semitones") is not None else None,
            "noteCount": int(row.get("analysis_note_count") or 0),
            "parts": [
                {
                    "partKey": part["part_key"], "partName": part["part_name"],
                    "partIndex": int(part["part_index"]),
                    "soundingMinMidi": float(part["sounding_min_midi"]),
                    "soundingMaxMidi": float(part["sounding_max_midi"]),
                    "soundingMinPitch": part["sounding_min_pitch"],
                    "soundingMaxPitch": part["sounding_max_pitch"],
                    "writtenMinMidi": float(part["written_min_midi"]),
                    "writtenMaxMidi": float(part["written_max_midi"]),
                    "writtenMinPitch": part["written_min_pitch"],
                    "writtenMaxPitch": part["written_max_pitch"],
                    "noteCount": int(part["note_count"]),
                    "staffKeys": _json(part.get("staff_keys_json"), []),
                    "channels": _json(part.get("channels_json"), []),
                    "assignment": part["assignment"],
                    "assignmentConfidence": part.get("assignment_confidence"),
                    "metadata": {},
                }
                for part in (parts or [])
            ],
            "warnings": _json(row.get("warnings_json"), []) if available else [],
            "errors": [],
            "metadata": {
                "extractorName": row.get("extractor_name"),
                "extractorVersion": row.get("extractor_version"),
            } if available else {},
            "projectionReady": False,
        }

    @classmethod
    def _score_summary(cls, row: Mapping[str, Any]) -> dict[str, Any]:
        formats = _json(row.get("formats_json"), [])
        evidence = cls._score_evidence(row)
        ambitus = cls._score_ambitus(row)
        score_id = str(row["score_id"])
        return {
            "scoreId": score_id,
            "sourceRecordId": row["source_record_id"],
            "workKey": row["work_key"],
            "title": row["title"],
            "normalizedTitle": row["normalized_title"],
            "composer": row.get("composer"),
            "catalogNumber": row.get("catalog_number"),
            "instrumentation": row.get("instrumentation"),
            "collection": {"key": row["collection_key"], "displayName": row["collection_name"]},
            "license": {"name": row.get("license_name"), "url": row.get("license_url")},
            "sourceUrl": row["source_url"],
            "formats": formats if isinstance(formats, list) else [],
            "flags": {
                "hasMusicxml": bool(row["has_musicxml"]), "hasMidi": bool(row["has_midi"]),
                "hasPdf": bool(row["has_pdf"]), "hasLilypond": bool(row["has_lilypond"]),
                "hasArchive": any(value in {"compressed_musicxml", "archive"} for value in formats),
                "hasSymbolicScore": bool(row["has_musicxml"] or row["has_midi"] or row["has_lilypond"]),
            },
            "assetCounts": {"total": int(row.get("asset_count") or 0), "downloaded": 0, "failed": 0, "blocked": 0},
            "credentialRequired": False,
            "assetHealth": "source_available",
            "qualityWarnings": ["candidate_instrument_evidence"] if evidence["strength"] == "candidate" else [],
            "evidence": evidence,
            "evidenceStrength": evidence["strength"],
            "evidenceBasis": row["evidence_basis"],
            "ambitusStatus": "available" if row.get("analysis_id") else "not_analyzed",
            "ambitusProjectionReady": False,
            "ambitus": ambitus,
            "schema": {"key": "aggregator.digital_sheet_music_record", "version": "1.0.0", "artifactUri": None},
            "sourceRecordStatus": "source_backed",
            "urls": {"score": f"/scores/{quote(score_id, safe='')}", "api": f"/api/scores/{quote(score_id, safe='')}"},
            "depthAvailable": False,
        }

    def _score_facets(self) -> dict[str, Any]:
        with self._score_facets_cache_lock:
            if self._score_facets_cache is not None:
                return dict(self._score_facets_cache)
            with connect(self.settings) as conn:
                collections = conn.execute(
                    f"""select collection_key,min(collection_name) collection_display_name,count(*)::int count
                        from {SCHEMA}.digital_score group by collection_key order by count desc,collection_key"""
                ).fetchall()
                formats = conn.execute(
                    f"""select asset.format,count(distinct asset.score_id)::int count
                        from {SCHEMA}.digital_score_asset asset group by asset.format order by count desc,asset.format"""
                ).fetchall()
                evidence = conn.execute(
                    f"""select evidence_strength,count(*)::int count from {SCHEMA}.digital_score
                        group by evidence_strength order by evidence_strength desc"""
                ).fetchall()
                analyses = conn.execute(
                    f"""select analysis_status,count(*)::int count from {SCHEMA}.digital_score
                        group by analysis_status order by analysis_status"""
                ).fetchall()
                licenses = conn.execute(
                    f"""select coalesce(license_name,'Not stated') license_name,count(*)::int count
                        from {SCHEMA}.digital_score group by coalesce(license_name,'Not stated')
                        order by count desc,license_name"""
                ).fetchall()
            self._score_facets_cache = {
                "collections": [dict(row) for row in collections],
                "formats": [dict(row) for row in formats],
                "evidence": [dict(row) for row in evidence],
                "analysis": [dict(row) for row in analyses],
                "assetHealth": [{"asset_health": "source_available", "count": sum(row["count"] for row in collections)}],
                "ambitus": [
                    {"ambitus_status": "available" if row["analysis_status"] == "available" else "not_analyzed", "count": row["count"]}
                    for row in analyses
                ],
                "licenses": [dict(row) for row in licenses],
            }
            return dict(self._score_facets_cache)

    def list_digital_scores(
        self, *, mode: str = "surface", query: str = "", collection: str | None = None,
        format: str | None = None, evidence_strength: str | None = None,
        analysis_status: str | None = None, sort: str = "evidence",
        limit: int = 40, offset: int = 0, **_: Any,
    ) -> dict[str, Any]:
        limit = _bounded(limit, 40)
        offset = max(0, int(offset or 0))
        clauses: list[str] = []
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if query.strip():
            clauses.append("to_tsvector('simple',score.search_text) @@ websearch_to_tsquery('simple',%(query)s)")
            params["query"] = query.strip()
        if collection:
            clauses.append("score.collection_key=%(collection)s")
            params["collection"] = collection
        if format:
            clauses.append(f"exists(select 1 from {SCHEMA}.digital_score_asset filter_asset where filter_asset.score_id=score.score_id and filter_asset.format=%(format)s)")
            params["format"] = format
        if evidence_strength:
            clauses.append("score.evidence_strength=%(evidence_strength)s")
            params["evidence_strength"] = evidence_strength
        if analysis_status:
            clauses.append("score.analysis_status=%(analysis_status)s")
            params["analysis_status"] = analysis_status
        where = "where " + " and ".join(clauses) if clauses else ""
        order = {
            "composer": "lower(score.composer) nulls last,lower(score.title),score.score_id",
            "catalog": "lower(score.catalog_number) nulls last,lower(score.title),score.score_id",
            "collection": "lower(score.collection_name),lower(score.title),score.score_id",
            "analyzed": "case when score.analysis_status='available' then 0 else 1 end,lower(score.title),score.score_id",
            "evidence": "case when score.evidence_strength='strong' then 0 else 1 end,case when score.analysis_status='available' then 0 else 1 end,lower(score.title),score.score_id",
        }.get(sort, "lower(score.title),score.score_id")
        select = f"""select score.*,analysis.analysis_id,analysis.asset_id analysis_asset_id,
                            analysis.status analysis_result_status,analysis.extractor_name,analysis.extractor_version,
                            analysis.input_content_sha256,analysis.computed_at,analysis.pitch_basis,
                            analysis.global_min_midi,analysis.global_max_midi,analysis.global_min_pitch,
                            analysis.global_max_pitch,analysis.span_semitones,
                            analysis.note_count analysis_note_count,analysis.warnings_json,
                            analysis_asset.format analysis_asset_format,
                            (select count(*)::int from {SCHEMA}.digital_score_asset asset where asset.score_id=score.score_id) asset_count
                       from {SCHEMA}.digital_score score
                       left join {SCHEMA}.digital_score_analysis analysis using(score_id)
                       left join {SCHEMA}.digital_score_asset analysis_asset on analysis_asset.asset_id=analysis.asset_id"""
        with connect(self.settings) as conn:
            total = conn.execute(f"select count(*)::int count from {SCHEMA}.digital_score score {where}", params).fetchone()["count"]
            rows = conn.execute(f"{select} {where} order by {order} limit %(limit)s offset %(offset)s", params).fetchall()
        return {
            "mode": "surface", "items": [self._score_summary(row) for row in rows],
            "total": total, "limit": limit, "offset": offset, "sort": sort,
            "facets": self._score_facets(),
            "readModel": {"available": True, "rowCount": total, "publicProjection": True, "isFresh": True},
        }

    def get_digital_score(self, score_id: str, *, mode: str = "surface") -> dict[str, Any] | None:
        value = str(score_id or "").strip()
        select = f"""select score.*,analysis.analysis_id,analysis.asset_id analysis_asset_id,
                            analysis.status analysis_result_status,analysis.extractor_name,analysis.extractor_version,
                            analysis.input_content_sha256,analysis.computed_at,analysis.pitch_basis,
                            analysis.global_min_midi,analysis.global_max_midi,analysis.global_min_pitch,
                            analysis.global_max_pitch,analysis.span_semitones,
                            analysis.note_count analysis_note_count,analysis.warnings_json,
                            analysis_asset.format analysis_asset_format,
                            (select count(*)::int from {SCHEMA}.digital_score_asset asset where asset.score_id=score.score_id) asset_count
                       from {SCHEMA}.digital_score score
                       left join {SCHEMA}.digital_score_analysis analysis using(score_id)
                       left join {SCHEMA}.digital_score_asset analysis_asset on analysis_asset.asset_id=analysis.asset_id"""
        with connect(self.settings) as conn:
            row = conn.execute(f"{select} where score.score_id=%(value)s or score.source_record_id=%(value)s limit 1", {"value": value}).fetchone()
            if not row:
                return None
            assets = conn.execute(
                f"select * from {SCHEMA}.digital_score_asset where score_id=%(score_id)s order by position,asset_id",
                {"score_id": row["score_id"]},
            ).fetchall()
            parts = conn.execute(
                f"select * from {SCHEMA}.digital_score_part_range where analysis_id=%(analysis_id)s order by part_index,part_key",
                {"analysis_id": row.get("analysis_id") or ""},
            ).fetchall()
            related = conn.execute(
                f"""select score.*,null::text analysis_id,
                            (select count(*)::int from {SCHEMA}.digital_score_asset asset where asset.score_id=score.score_id) asset_count
                       from {SCHEMA}.digital_score score
                      where score.work_key=%(work_key)s and score.score_id<>%(score_id)s
                        and %(has_catalog)s and nullif(trim(score.catalog_number),'') is not null
                      order by lower(score.collection_name),lower(score.title),score.score_id limit 12""",
                {"work_key": row["work_key"], "score_id": row["score_id"],
                 "has_catalog": bool(str(row.get("catalog_number") or "").strip()) and not str(row["work_key"]).endswith(":unknown")},
            ).fetchall()
            collection = conn.execute(
                f"select * from {SCHEMA}.digital_score_collection where collection_key=%(key)s",
                {"key": row["collection_key"]},
            ).fetchone()
        summary = self._score_summary(row)
        summary["ambitus"] = self._score_ambitus(row, parts)
        summary["assets"] = [
            {
                "assetId": asset["asset_id"], "scoreId": asset["score_id"],
                "sourceRecordId": row["source_record_id"], "format": asset["format"],
                "role": asset["role"], "label": asset["label"], "fileName": asset["file_name"],
                "downloadStatus": asset["availability"], "contentSha256": asset.get("content_sha256"),
                "contentSizeBytes": asset.get("content_size_bytes"), "url": asset.get("access_url"),
                "resolvedUrl": asset.get("access_url"), "archiveUrl": asset.get("archive_url"),
                "archiveMemberPath": asset.get("archive_member_path"), "position": int(asset["position"]),
                "urls": {"asset": f"/scores/{quote(str(asset['score_id']), safe='')}/assets/{quote(str(asset['asset_id']), safe='')}", "api": f"/api/scores/{quote(str(asset['score_id']), safe='')}/assets/{quote(str(asset['asset_id']), safe='')}", "midi": None},
                "depthAvailable": False,
            }
            for asset in assets
        ]
        summary.update({
            "evidenceLabel": summary["evidence"]["label"],
            "collectionDetails": {
                "key": collection["collection_key"],
                "name": collection["name"],
                "description": collection["description"],
                "homepageUrl": collection["homepage_url"],
                "scoreCount": int(collection["score_count"]),
                "evidenceNote": collection["evidence_note"],
                "licenseNote": collection["license_note"],
            } if collection else None,
            "relatedEditions": [self._score_summary(item) for item in related],
            "sections": {
                "overview": {"sourceUrl": row["source_url"], "collection": summary["collection"], "license": summary["license"]},
                "projection": {"enabled": False, "status": "not_applicable", "ambitusProjectionReady": False, "message": "The musical range is a descriptive score summary and is not projected onto an organ."},
                "ambitus": summary["ambitus"],
                "midi": [asset for asset in summary["assets"] if asset["format"] == "midi"],
            },
        })
        return summary

    def get_digital_score_asset(self, score_id: str, asset_id: str, *, mode: str = "surface") -> dict[str, Any] | None:
        with connect(self.settings) as conn:
            row = conn.execute(
                f"""select asset.*,score.source_record_id,score.title score_title,score.composer,
                            score.collection_key,score.collection_name
                       from {SCHEMA}.digital_score_asset asset join {SCHEMA}.digital_score score using(score_id)
                      where asset.score_id=%(score_id)s and asset.asset_id=%(asset_id)s limit 1""",
                {"score_id": score_id, "asset_id": asset_id},
            ).fetchone()
        if not row:
            return None
        return {
            "assetId": row["asset_id"], "scoreId": row["score_id"], "sourceRecordId": row["source_record_id"],
            "format": row["format"], "role": row["role"], "label": row["label"], "fileName": row["file_name"],
            "downloadStatus": row["availability"], "contentSha256": row.get("content_sha256"),
            "contentSizeBytes": row.get("content_size_bytes"), "url": row.get("access_url"),
            "resolvedUrl": row.get("access_url"), "archiveUrl": row.get("archive_url"),
            "archiveMemberPath": row.get("archive_member_path"), "position": int(row["position"]),
            "parentScore": {"scoreId": row["score_id"], "title": row["score_title"], "composer": row.get("composer"), "collection": {"key": row["collection_key"], "displayName": row["collection_name"]}, "assetHealth": "source_available", "ambitusStatus": None, "url": f"/scores/{quote(str(row['score_id']), safe='')}"},
            "depthAvailable": False,
        }

    @staticmethod
    def _tuning_summary(row: Mapping[str, Any]) -> dict[str, Any]:
        memberships = _json(row.get("group_memberships_json"), [])
        tone_order = _json(row.get("tone_order_json"), [])
        cent_values = _json(row.get("cent_values_json"), [])
        group_memberships = [
            {
                "groupKey": item.get("group_key"), "groupTitle": item.get("group_title"),
                "label": " · ".join(value for value in (item.get("group_key", "").replace("_", " ").title(), item.get("group_title")) if value),
            }
            for item in memberships if isinstance(item, Mapping)
        ] if isinstance(memberships, list) else []
        tuning_id = str(row["tuning_id"])
        values = [float(value) for value in cent_values] if isinstance(cent_values, list) else []
        precise = bool(row.get("is_precise_variant"))
        return {
            "id": tuning_id, "tuningId": tuning_id, "entityId": None,
            "sourceRecordId": row["source_record_id"], "label": row["label"],
            "title": row["title"], "groupKey": row.get("group_key"),
            "groupTitle": row.get("group_title"),
            "groupLabel": " · ".join(value for value in (
                _first_text(row.get("group_key")).replace("_", " ").title(),
                _first_text(row.get("group_title")),
            ) if value) or "Ungrouped",
            "groupMemberships": group_memberships,
            "precision": {"isPreciseVariant": precise, "label": "Precise" if precise else "Rounded", "variant": "precise" if precise else "rounded"},
            "toneOrder": tone_order if isinstance(tone_order, list) else [],
            "centValues": values, "centstr": row.get("centstr"),
            "centVectorPreview": ",".join(f"{value:g}" for value in values[:6]) + (", ..." if len(values) > 6 else ""),
            "commentary": {"available": bool(row.get("commentary_available")), "url": row.get("commentary_url"), "literatureEntries": []},
            "literatureCount": int(row.get("literature_count") or 0),
            "source": {"key": "bdo_tuning_systems", "name": row["source_name"], "url": "https://bund-deutscher-orgelbaumeister.de/stimmungen/", "retrievedAt": row.get("last_seen_at")},
            "sourceUrl": row.get("source_url"), "commentaryUrl": row.get("commentary_url"),
            "status": "published", "schema": {"key": row["schema_key"], "version": row.get("schema_version"), "name": "MODAVIS Tuning System Record"},
            "counts": {"documents": 0, "entityRefs": 0, "events": 0, "literature": int(row.get("literature_count") or 0), "links": int(bool(row.get("source_url"))) + int(bool(row.get("commentary_url")))},
            "lastSeenAt": row.get("last_seen_at") or row.get("first_seen_at"),
            "urls": {"temperament": f"/temperaments/{quote(tuning_id, safe='')}", "api": f"/api/temperaments/{quote(tuning_id, safe='')}"},
            "depthAvailable": False, "publicProjection": True,
            "searchText": row.get("search_text") or "",
        }

    def _tuning_systems(self) -> list[dict[str, Any]]:
        with self._tuning_system_cache_lock:
            if self._tuning_system_cache is None:
                with connect(self.settings) as conn:
                    rows = conn.execute(
                        f"select * from {SCHEMA}.tuning_system order by group_key nulls last, title, tuning_id"
                    ).fetchall()
                self._tuning_system_cache = [self._tuning_summary(row) for row in rows]
            return [dict(item) for item in self._tuning_system_cache]

    @cached_property
    def _tuning_occurrence_matcher(self) -> TemperamentOccurrenceMatcher:
        return TemperamentOccurrenceMatcher(self._tuning_systems())

    def _organ_temperament_evidence(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        matcher = self._tuning_occurrence_matcher
        assertions = []
        for row in rows:
            value = row["source_value"]
            source = row["source_key"]
            source_id = row["source_record_id"]
            assertions.append({
                "value": value, "rawValue": value, "text": value,
                "source": source, "sourceRecordId": source_id, "sourceUrl": row.get("source_url"),
                "sourcePath": row.get("source_path") or "specifications.temperament",
                "extraction": "structured_source_field",
                "valueKind": temperament_assertion_kind(value, source, source_id),
                "catalogUrl": matcher.catalog_url(value, source, source_id),
            })
        status, preferred = summarize_temperament_assertions(assertions)
        matches = matcher.match(preferred)
        exact_id = next((record_id for record_id, kind in matches.items() if kind == EXACT), None)
        catalogue_url = "/temperaments"
        target_url = matcher.catalog_url(preferred) or catalogue_url
        if exact_id:
            state = "exact_record"
            guidance = "The source wording identifies this BDO tuning-system record. Its cent values come from the BDO catalogue."
        elif matches:
            state = "candidate_set"
            guidance = "These BDO catalogue entries are related to the source wording. The cited wording and any adaptations remain separate evidence."
        elif status == "source_code_only":
            state = "source_code_only"
            guidance = "The source supplies a code whose meaning is unresolved in this snapshot."
        else:
            state = "source_wording_only"
            guidance = "Consult the source assertions for the retained wording and any catalogue links."
        return {
            "preferredValue": preferred,
            "concept": ({
                "id": exact_id, "label": matcher.records[exact_id]["title"], "matchKind": "exact_catalog_record",
            } if exact_id else None),
            "status": status, "assertions": assertions,
            "catalogRelation": {
                "catalogSource": "BDO Lexikon der Stimmungen",
                "catalogSourceKey": "bdo_tuning_systems",
                "catalogRecordCount": len(matcher.records), "matchingRecordCount": len(matches),
                "browseUrl": target_url, "targetUrl": target_url, "exactRecordId": exact_id,
                "exactRecordUrl": target_url if exact_id else None,
                "exactRecordSourceUrl": matcher.records[exact_id].get("sourceUrl") if exact_id else None,
                "state": state, "guidance": guidance, "searchInterpretation": None,
            },
        }

    def _tuning_occurrences(self) -> dict[str, dict[str, list[dict[str, Any]]]]:
        """Index public assertions once for this immutable release snapshot."""
        with self._tuning_occurrence_cache_lock:
            if self._tuning_occurrence_cache is not None:
                return self._tuning_occurrence_cache
            matcher = self._tuning_occurrence_matcher
            with connect(self.settings) as conn:
                structured = conn.execute(
                    f"""select assertion.*, organ.label as title
                        from {SCHEMA}.organ_temperament_assertion assertion
                        join {SCHEMA}.organ organ on organ.mdvs_id=assertion.organ_mdvs_id
                        order by assertion.organ_mdvs_id, assertion.source_record_id, assertion.assertion_id"""
                ).fetchall()
                facts = conn.execute(
                    f"""select fact.*, organ.label as title, membership.source_key,
                               membership.source_url as membership_source_url
                        from {SCHEMA}.technical_fact fact
                        join {SCHEMA}.organ organ on organ.mdvs_id=fact.organ_mdvs_id
                        left join {SCHEMA}.source_membership membership
                          on membership.source_record_id=fact.source_record_id
                         and membership.organ_mdvs_id=fact.organ_mdvs_id
                        where fact.family='temperament'
                        order by fact.organ_mdvs_id, fact.source_record_id, fact.fact_id"""
                ).fetchall()
            rows = merge_temperament_rows(structured, facts)
            matches: dict[tuple[str, str], dict[str, str]] = {}
            by_tuning: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
            fact_only_places: set[str] = set()
            for row in rows:
                source_value = row["source_value"]
                source = row.get("source_key") or row["source_record_id"]
                source_id = row["source_record_id"]
                value_kind = temperament_assertion_kind(source_value, source, source_id)
                cache_key = (source_value, value_kind)
                if cache_key not in matches:
                    matches[cache_key] = matcher.match(source_value, source, source_id)
                for record_id, kind in matches[cache_key].items():
                    organ_id = row["organ_mdvs_id"]
                    organs = by_tuning[record_id]
                    if organ_id not in organs:
                        if row.get("family") == "temperament":
                            fact_only_places.add(organ_id)
                        organs[organ_id] = {
                            "mdvsId": organ_id,
                            "title": row["title"] or organ_id,
                            "url": _organ_page_route(organ_id),
                            "country": row.get("country") or "Country not recorded",
                            "location": ", ".join(dict.fromkeys(
                                value for value in (row.get("building"), row.get("town"), row.get("country")) if value
                            )),
                            "matchKind": kind,
                            "assertions": [],
                        }
                    organ = organs[organ_id]
                    if kind == EXACT:
                        organ["matchKind"] = EXACT
                    assertion = {
                        "source": source,
                        "sourceRecordId": source_id,
                        "sourceUrl": row.get("source_url") or row.get("membership_source_url"),
                        "sourcePath": row.get("source_path") or "specifications.temperament",
                        "sourceValue": source_value,
                        "matchKind": kind,
                    }
                    if assertion not in organ["assertions"]:
                        organ["assertions"].append(assertion)
            places = self._tuning_occurrence_places(fact_only_places)
            index: dict[str, dict[str, list[dict[str, Any]]]] = {}
            for record_id, organs in by_tuning.items():
                cohorts: dict[str, list[dict[str, Any]]] = {EXACT: [], FAMILY: []}
                for organ_id, organ in organs.items():
                    if not organ["location"] and organ_id in places:
                        organ.update(places[organ_id])
                for item in sorted(organs.values(), key=lambda item: (
                    item["country"].casefold(), item["title"].casefold(), item["mdvsId"],
                )):
                    cohorts[item["matchKind"]].append(item)
                index[record_id] = cohorts
            self._tuning_occurrence_cache = index
            return index

    def _tuning_occurrence_places(self, organ_ids: set[str]) -> dict[str, dict[str, str]]:
        if not organ_ids:
            return {}
        enriched = self._metadata().get("public_place_detail_contract") == "modavis.public-place-detail/v1"
        columns = ", detail.source_hierarchy_json, detail.provider_hierarchy_json" if enriched else ""
        join = f"left join {SCHEMA}.place_detail detail on detail.mdvs_id=place.place_mdvs_id" if enriched else ""
        with connect(self.settings) as conn:
            rows = conn.execute(
                f"""select distinct on (place.organ_mdvs_id) place.organ_mdvs_id, place.preferred_label {columns}
                    from {SCHEMA}.place_assertion place {join}
                    where place.organ_mdvs_id = any(%(ids)s) and place.temporal_scope='current'
                    order by place.organ_mdvs_id, (place.place_mdvs_id is not null) desc, place.assertion_id""",
                {"ids": sorted(organ_ids)},
            ).fetchall()
        locations = {}
        for row in rows:
            hierarchy = self._public_place_hierarchy(row.get("source_hierarchy_json"))
            hierarchy += self._public_place_hierarchy(row.get("provider_hierarchy_json"))
            country = next((item["value"] for item in hierarchy if item["role"] == "country"), None)
            locations[row["organ_mdvs_id"]] = {
                "country": country or "Country not recorded",
                "location": row["preferred_label"] or "",
            }
        return locations

    @staticmethod
    def _tuning_occurrence_counts(cohorts: Mapping[str, list[dict[str, Any]]]) -> dict[str, int]:
        exact = len(cohorts.get(EXACT, []))
        family = len(cohorts.get(FAMILY, []))
        return {"total": exact + family, "exactVariantCount": exact, "familyWordingCount": family}

    @staticmethod
    def _tuning_facets(items: list[Mapping[str, Any]]) -> dict[str, Any]:
        groups = Counter(_first_text(item.get("groupKey")) for item in items if _first_text(item.get("groupKey")))
        precise = sum(bool(item.get("precision", {}).get("isPreciseVariant")) for item in items)
        commentary = sum(bool(item.get("commentary", {}).get("available")) for item in items)
        return {
            "groups": [{"value": key, "groupKey": key, "label": key.replace("_", " ").title(), "count": count} for key, count in sorted(groups.items(), key=lambda pair: (-pair[1], pair[0]))],
            "precision": [{"value": "precise", "label": "Precise variants", "count": precise}, {"value": "rounded", "label": "Rounded values", "count": len(items) - precise}],
            "commentary": [{"value": "available", "label": "Commentary available", "count": commentary}, {"value": "missing", "label": "No commentary", "count": len(items) - commentary}],
        }

    def list_tuning_systems(
        self, *, mode: str = "surface", limit: int = 40, offset: int = 0,
        query: str | None = None, group_key: str | None = None,
        precise_variant: bool | None = None, commentary_available: bool | None = None,
        commentary_query: str | None = None, query_scope: str | None = None,
        sort: str = "catalogue", occurrence_scope: str = "all",
        min_occurrences: int | None = None, max_occurrences: int | None = None,
    ) -> dict[str, Any]:
        limit = _bounded(limit, 40)
        offset = max(0, int(offset or 0))
        items = self._tuning_systems()
        if query_scope == "evidence":
            lookup = TemperamentSearch(frozenset(self._tuning_occurrence_matcher.match(query)))
        else:
            lookup = search_temperaments(query, items, identity_only=query_scope == "identity")
        occurrences = self._tuning_occurrences()
        count_key = {"exact": "exactVariantCount", "family": "familyWordingCount"}.get(
            occurrence_scope, "total"
        )
        filtered = []
        for item in items:
            if str(item["id"]) not in lookup.ids:
                continue
            if group_key and item.get("groupKey") != group_key:
                continue
            if precise_variant is not None and bool(item["precision"]["isPreciseVariant"]) != precise_variant:
                continue
            if commentary_available is not None and bool(item["commentary"]["available"]) != commentary_available:
                continue
            if commentary_query and _temperament_match_key(commentary_query) not in _temperament_match_key(item.get("searchText")):
                continue
            counts = self._tuning_occurrence_counts(occurrences.get(str(item["id"]), {}))
            count = counts[count_key]
            if min_occurrences is not None and count < min_occurrences:
                continue
            if max_occurrences is not None and count > max_occurrences:
                continue
            filtered.append({**item, "occurrences": counts})
        if sort in {"occurrences_asc", "occurrences_desc"}:
            filtered.sort(key=lambda item: item["occurrences"][count_key], reverse=sort == "occurrences_desc")
        return {
            "mode": "surface", "items": filtered[offset:offset + limit],
            "total": len(filtered), "limit": limit, "offset": offset,
            "query": (query or "").strip(),
            "searchInterpretation": lookup.interpretation,
            "filters": {
                "query": query, "groupKey": group_key, "preciseVariant": precise_variant,
                "commentaryAvailable": commentary_available, "commentaryQuery": commentary_query,
                "queryScope": query_scope, "sort": sort, "occurrenceScope": occurrence_scope,
                "minOccurrences": min_occurrences, "maxOccurrences": max_occurrences,
            },
            "facets": self._tuning_facets(filtered),
            "source": {"schemaKey": "aggregator.tuning_system_record", "sourceKey": "bdo_tuning_systems", "rowCount": len(items), "publicProjection": True},
        }

    def get_tuning_system(self, tuning_id: str, *, mode: str = "surface") -> dict[str, Any] | None:
        value = str(tuning_id or "").strip()
        with connect(self.settings) as conn:
            row = conn.execute(
                f"""select * from {SCHEMA}.tuning_system
                    where tuning_id=%(value)s or source_record_id=%(value)s or label=%(value)s
                    limit 1""", {"value": value},
            ).fetchone()
            if not row:
                return None
            citations = conn.execute(
                f"select * from {SCHEMA}.tuning_system_literature where tuning_id=%(id)s order by citation_id",
                {"id": row["tuning_id"]},
            ).fetchall()
        detail = self._tuning_summary(row)
        derived = _json(row.get("derived_intervals_json"), {})
        reference = _json(row.get("cent_reference_json"), {})
        tones = detail["toneOrder"]
        cents = detail["centValues"]
        absolute = {item.get("tone"): item.get("cents") for item in derived.get("absolute_cents", []) if isinstance(item, Mapping)}
        relative = {item.get("tone"): item.get("cents") for item in derived.get("relative_to_a", []) if isinstance(item, Mapping)}
        detail.update({
            "evidenceLabel": "BDO tuning-system record",
            "centReference": reference if isinstance(reference, Mapping) else {},
            "toneRows": [{"index": index, "tone": tone, "cent": cents[index] if index < len(cents) else None, "absoluteCent": absolute.get(tone), "relativeToA": relative.get(tone)} for index, tone in enumerate(tones)],
            "derivedIntervals": {
                "calculationBasis": derived.get("calculation_basis"),
                "precisionVariant": derived.get("precision_variant"),
                "absoluteCents": derived.get("absolute_cents", []),
                "fifths": derived.get("fifths", []),
                "majorThirds": derived.get("major_thirds", []),
                "relativeToA": derived.get("relative_to_a", []),
            },
            "commentarySections": [],
            "literature": [{"entityId": item["citation_id"], "citationText": item["citation_text"], "sourceUrl": item.get("source_url"), "sourcePath": item.get("source_path"), "sourcePageIsProvenance": bool(item.get("source_page_is_provenance"))} for item in citations],
            "links": [item for item in (
                {"url": row.get("source_url"), "label": "BDO tuning visualization", "kind": "source_record"} if row.get("source_url") else None,
                {"url": row.get("commentary_url"), "label": "BDO commentary", "kind": "commentary"} if row.get("commentary_url") else None,
            ) if item],
            "provenance": {}, "quality": {}, "identifiers": [{"scheme": "BDO", "value": row["tuning_id"]}],
            "documents": [], "entityRefs": [], "literatureRefs": [], "linkRefs": [], "events": [],
            "sourceSnapshot": {}, "extensions": {},
        })
        return detail

    def list_organs_for_tuning_system(
        self, tuning_id: str, *, limit: int = 200, offset: int = 0, scope: str = "all",
    ) -> dict[str, Any] | None:
        temperament = self.get_tuning_system(tuning_id, mode="surface")
        if not temperament:
            return None
        cohorts = self._tuning_occurrences().get(str(temperament["id"]), {})
        counts = self._tuning_occurrence_counts(cohorts)
        selected_kind = OCCURRENCE_SCOPE_KINDS.get(scope)
        if selected_kind:
            items = cohorts.get(selected_kind, [])
        else:
            items = cohorts.get(EXACT, []) + cohorts.get(FAMILY, [])
        limit = _bounded(limit, 200, 1000)
        offset = max(0, offset)
        page = items[offset:offset + limit]
        groups = []
        for key, label, guidance in (
            (EXACT, "Exact variant assertions", "The cited source wording identifies this tuning-system record."),
            (FAMILY, "Related temperament wording", "The source wording points to a family, an adaptation, or an unspecified precision variant."),
        ):
            if (selected_kind and key != selected_kind) or not cohorts.get(key):
                continue
            countries: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for item in page:
                if item["matchKind"] == key:
                    countries[item["country"]].append(item)
            groups.append({
                "key": key, "label": label, "guidance": guidance, "total": len(cohorts[key]),
                "countries": [
                    {"country": country, "count": len(country_items), "items": country_items}
                    for country, country_items in countries.items()
                ],
            })
        return {
            "temperament": {"id": temperament["id"], "label": temperament["label"], "title": temperament["title"]},
            "items": page, "groups": groups, "total": len(items), "scope": scope,
            "exactVariantCount": counts["exactVariantCount"], "familyWordingCount": counts["familyWordingCount"],
            "limit": limit, "offset": offset, "hasMore": offset + limit < len(items),
            "evidenceBoundary": "Counts reflect documented source wording. Each organ is counted once per record, with exact wording taking precedence. The cent values come from the BDO catalogue.",
            "publicProjection": True,
        }

    def _organ_virtual_instruments(self, mdvs_id: str) -> dict[str, Any]:
        with connect(self.settings) as conn:
            rows = conn.execute(
                f"""select vi.*, rel.confidence, rel.resolution_state, rel.represented_organ_label
                    from {SCHEMA}.organ_virtual_instrument rel
                    join {SCHEMA}.virtual_instrument vi on vi.mdvs_id=rel.vmi_mdvs_id
                    where rel.organ_mdvs_id=%(id)s
                    order by vi.canonical_title, vi.mdvs_id""",
                {"id": mdvs_id},
            ).fetchall()
        items = [
            {
                "id": row["mdvs_id"],
                "title": row["canonical_title"],
                "canonicalUrl": catalogue_path(str(row["mdvs_id"]), "virtual-instruments"),
                "relationshipState": row["resolution_state"],
                "score": row.get("confidence"),
                "confidenceTier": self._confidence_tier(row.get("confidence")),
                "method": "release_1_5_reconciliation",
                "sourceLinks": [],
            }
            for row in rows
        ]
        linked = sum(item["relationshipState"] in {"accepted", "accepted_canonical_organ_relation"} for item in items)
        return {
            "available": bool(items), "organMdvsId": mdvs_id, "total": len(items),
            "linked": linked, "probableSuggestions": len(items) - linked,
            "inheritedSubordinateCount": 0,
            "guidance": f"Accepted and retained public virtual-instrument relationships from Release {self.policy.release_version}.",
            "items": items,
        }

    @staticmethod
    def _confidence_tier(value: Any) -> str:
        if value is None:
            return "unscored"
        score = float(value)
        return "high" if score >= 0.9 else "medium" if score >= 0.7 else "low"

    def list_persons(
        self,
        *,
        query: str | None = None,
        entity_class: str | None = None,
        sort: str | None = None,
        limit: int = 30,
        offset: int = 0,
        **_: Any,
    ) -> dict[str, Any]:
        if self._has_actor_directory():
            return self._list_actor_directory(query=query, entity_class=entity_class, sort=sort,
                limit=limit, offset=offset, source=_.get('source'),
                publication_state=_.get('publication_state'), role=_.get('role'))
        limit = _bounded(limit, 30)
        offset = max(0, int(offset or 0))
        clauses: list[str] = []
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if query:
            clauses.append("sd.search_text ilike %(query)s")
            params["query"] = literal_pattern(query)
        if entity_class in {"person", "organization"}:
            clauses.append("a.actor_type=%(entity_class)s")
            params["entity_class"] = entity_class
        where = "where " + " and ".join(clauses) if clauses else ""
        order = "organ_count desc, a.label, a.mdvs_id" if sort == "organs" else "a.label, a.mdvs_id"
        sql = f"""
            select a.*, sd.search_text,
                   count(distinct b.organ_mdvs_id)::int as organ_count,
                   coalesce(sum(b.assertion_count),0)::int as assertion_count
            from {SCHEMA}.actor a
            left join {SCHEMA}.actor_search_document sd on sd.actor_mdvs_id=a.mdvs_id
            left join {SCHEMA}.organ_builder b on b.actor_mdvs_id=a.mdvs_id
            {where}
            group by a.actor_pk, a.mdvs_id, a.canonical_uri, a.label, a.actor_type,
                     a.structured_name_count, sd.search_text
        """
        with connect(self.settings) as conn:
            total = conn.execute(
                f"select count(*)::int as count from {SCHEMA}.actor a left join {SCHEMA}.actor_search_document sd on sd.actor_mdvs_id=a.mdvs_id {where}",
                params,
            ).fetchone()["count"]
            rows = conn.execute(f"{sql} order by {order} limit %(limit)s offset %(offset)s", params).fetchall()
            class_rows = conn.execute(
                f"select actor_type as class, count(*)::int as count from {SCHEMA}.actor group by actor_type order by actor_type"
            ).fetchall()
        items = [self._person_summary(row) for row in rows]
        return {
            "query": query or "", "items": items, "total": total, "limit": limit, "offset": offset,
            "page": {"loaded": len(items), "hasMore": offset + len(items) < total,
                     "nextOffset": offset + len(items) if offset + len(items) < total else None,
                     "previousOffset": max(0, offset - limit) if offset else None},
            "filters": {"entityClass": entity_class or "", "sort": sort or ""},
            "facets": {
                "sources": [],
                "publicationStates": [{"state": "canonical", "label": "Canonical", "count": total}],
                "roles": [{"role": "builder", "label": "Builder", "count": total}],
                "entityClasses": [{"class": row["class"], "label": str(row["class"]).title(), "count": row["count"]} for row in class_rows],
                "sortOptions": [{"value": "label", "label": "Name"}, {"value": "organs", "label": "Associated organs"}],
            },
            "counts": {"canonical": total, "sourceMentioned": 0, "musixplora": 0},
            "source": "release_1_5_public",
        }

    def _person_summary(self, row: Mapping[str, Any]) -> dict[str, Any]:
        mdvs_id = str(row["mdvs_id"])
        actor_type = str(row["actor_type"])
        route = self._actor_route(mdvs_id, actor_type)
        organ_count = int(row.get("organ_count") or 0)
        return {
            "id": mdvs_id, "kind": "canonical_person", "publicationState": "canonical",
            "publicationStateLabel": "Canonical", "entityClass": actor_type,
            "entityClassLabel": actor_type.title(), "title": row["label"], "label": row["label"],
            "mdvsId": mdvs_id, "canonicalUrl": route, "detailUrl": route,
            "apiUrl": f"/api/entities/{'organizations' if actor_type == 'organization' else 'people'}/{quote(mdvs_id, safe='')}",
            "summary": f"Canonical {actor_type} linked to {organ_count} pipe organ(s).",
            "sourceKeys": [], "sourceLabels": [], "sourceRecordCount": int(row.get("assertion_count") or 0),
            "candidateCount": 0, "occurrenceCount": int(row.get("assertion_count") or 0),
            "associatedOrganCount": organ_count, "aliases": [], "roleTags": ["Builder"],
            "identifiers": [{"scheme": "MODAVIS", "value": mdvs_id, "url": row["canonical_uri"]}],
            "badges": [actor_type.title(), "Reconciled"],
        }

    def _resolve_actor_mdvs_id(self, actor_id: str) -> tuple[str, str | None] | None:
        return self._resolve_entity_mdvs_id("actor", actor_id)

    def get_actor(self, actor_id: str, *, summary: bool = False) -> dict[str, Any] | None:
        resolved = self._resolve_actor_mdvs_id(actor_id)
        if not resolved:
            return None
        mdvs_id, resolved_from = resolved
        with connect(self.settings) as conn:
            actor = conn.execute(
                f"select * from {SCHEMA}.actor where mdvs_id=%(id)s", {"id": mdvs_id}
            ).fetchone()
            names = conn.execute(
                f"""select n.* from {SCHEMA}.actor_name an
                    join {SCHEMA}.structured_name n on n.name_mdvs_id=an.name_mdvs_id
                    where an.actor_mdvs_id=%(id)s order by n.display_name, n.name_mdvs_id""",
                {"id": mdvs_id},
            ).fetchall()
            aliases = conn.execute(
                f"select * from {SCHEMA}.actor_alias where canonical_mdvs_id=%(id)s order by alias_mdvs_id",
                {"id": mdvs_id},
            ).fetchall()
            from .actor_label_evidence import read_public
            label_evidence = read_public(conn, [mdvs_id])
            organs = conn.execute(
                f"""select o.mdvs_id, o.label, b.assertion_count
                    from {SCHEMA}.organ_builder b join {SCHEMA}.organ o on o.mdvs_id=b.organ_mdvs_id
                    where b.actor_mdvs_id=%(id)s order by o.label, o.mdvs_id""",
                {"id": mdvs_id},
            ).fetchall() if not summary else []
            identifiers = conn.execute(
                f"SELECT * FROM {SCHEMA}.actor_external_identifier WHERE actor_mdvs_id=%(id)s ORDER BY scheme_code,identifier_value",
                {"id": mdvs_id},
            ).fetchall() if self._has_entity_exports() else []
            temporal = conn.execute(
                f"SELECT * FROM {SCHEMA}.actor_temporal_assertion WHERE actor_mdvs_id=%(id)s ORDER BY start_year NULLS LAST,temporality_mdvs_id",
                {"id": mdvs_id},
            ).fetchall() if self._has_entity_exports() else []
        if not actor:
            return None
        actor_type = str(actor["actor_type"])
        category = "organizations" if actor_type == "organization" else "people"
        route = self._actor_route(mdvs_id, actor_type)
        name_items = [
            {
                "mdvsId": row["name_mdvs_id"], "value": row["display_name"],
                "displayName": row["display_name"],
                "pageUrl": f"/names/{quote(str(row['name_mdvs_id']).removeprefix('MDVS:NAME:'), safe='-._~')}",
                "canonicalUri": row["canonical_uri"],
            }
            for row in names
        ]
        relationships = self._actor_relationships(mdvs_id, organs)
        mentions = [] if summary else self._actor_mentions(mdvs_id)
        counts = self._actor_collection_summary(mdvs_id) if summary else None
        event_evidence = self._actor_event_evidence(mdvs_id) if summary else None
        identifier_items = [{"scheme": "MODAVIS", "value": mdvs_id, "url": actor["canonical_uri"]}] + [
            {
                "id": item["identifier_mdvs_id"], "scheme": item["scheme_code"],
                "schemeLabel": item["scheme_label"], "value": item["identifier_value"],
                "url": item.get("identifier_url"),
            }
            for item in identifiers
        ]
        date_items = [actor_date(item, actor_type) for item in temporal]
        return {
            "id": mdvs_id, "mdvsId": mdvs_id, "resolvedFromMdvsId": resolved_from,
            "coreEntityId": int(actor["actor_pk"]), "kind": "canonical_actor", "category": category,
            "title": actor["label"], "label": actor["label"], "entityType": actor_type,
            "entityTypeCode": actor_type, "entityTypeLabel": actor_type.title(), "status": "canonical",
            "canonicalUrl": route,
            "apiUrl": f"/api/entities/{category}/{quote(mdvs_id, safe='')}",
            # The public actor_name link carries no preferred or variant status.
            "profile": {"names": name_items, "preferredNames": [], "variantNames": [],
                        "identifiers": identifier_items, "dates": date_items},
            "publicProfile": {
                "status": "canonical", "summary": f"Reconciled {actor_type} identity.",
                "factCount": len(name_items), "evidenceCount": counts["evidenceCount"] if counts else sum(int(row["assertion_count"]) for row in organs),
                "relationshipCount": counts["relationshipCount"] if counts else len(relationships),
                "sections": [{"key": "names", "title": "Structured names", "items": [{"label": item["value"], "value": item["mdvsId"], "url": item["pageUrl"]} for item in name_items]}],
            },
            "labelInterpretations": list(label_evidence.values()),
            "relationships": relationships,
            "candidateSupport": [], "candidateSupportCount": 0,
            "identityAliases": [{"mdvsId": row["alias_mdvs_id"], "label": row.get("alias_label") or row["alias_mdvs_id"]} for row in aliases],
            "identityProjection": {"releaseVersion": self.policy.release_version, "projectionId": aliases[0]["projection_id"] if aliases else None, "differentAuthorityIdentifiersRemainDistinct": True},
            "sourceRecords": [], "sourceRecordCount": counts["sourceRecordCount"] if counts else len(mentions),
            "sourceFamilyCount": len(counts["sourceCollections"]) if counts else len({m["sourceFamily"] for m in mentions}),
            "sourceMentions": mentions,
            **self._actor_identity_context(mdvs_id, actor_type, event_evidence, relationships, counts),
            **({"eventEvidence": event_evidence, "collectionDelivery": {
                "mode": "paginated", "pageSize": 100,
                "scope": "Builder assertions and their supporting source records",
                "mentionsUrl": f"/api/actors/{quote(mdvs_id, safe='')}/mentions",
                "relationshipsUrl": f"/api/actors/{quote(mdvs_id, safe='')}/relationships",
                "sourceCollections": counts["sourceCollections"],
            }} if summary else {}),
            "guidance": f"Documented in MODAVIS Pipe Organ Dataset {self.policy.release_version}.",
            "promotionState": "accepted_release_projection",
            "export": self.entity_export_manifest("organization" if actor_type == "organization" else "person", mdvs_id),
        }

    def get_structured_name(self, name_id: str) -> dict[str, Any] | None:
        value = str(name_id or "").strip()
        with connect(self.settings) as conn:
            row = conn.execute(
                f"select * from {SCHEMA}.structured_name where name_mdvs_id=%(value)s or replace(name_mdvs_id,'MDVS:NAME:','')=%(value)s",
                {"value": value},
            ).fetchone()
            if not row:
                return None
            entities = conn.execute(
                f"""select a.mdvs_id, a.label, a.actor_type from {SCHEMA}.actor_name an
                    join {SCHEMA}.actor a on a.mdvs_id=an.actor_mdvs_id
                    where an.name_mdvs_id=%(id)s order by a.label, a.mdvs_id""",
                {"id": row["name_mdvs_id"]},
            ).fetchall()
            from .actor_label_evidence import read_public
            label_evidence = read_public(conn, [item["mdvs_id"] for item in entities])
        components = [
            {"key": key, "label": key.replace("_", " ").title(), "value": str(row[key])}
            for key in ("given_name", "middle_names", "family_name", "particle", "prefix", "suffix")
            if row.get(key)
        ]
        mdvs_id = str(row["name_mdvs_id"])
        token = mdvs_id.removeprefix("MDVS:NAME:")
        return {
            "id": mdvs_id, "mdvsId": mdvs_id, "kind": "structured_name", "title": row["display_name"],
            "canonicalUrl": f"/names/{quote(token, safe='-._~')}",
            "apiUrl": f"/api/entities/names/{quote(mdvs_id, safe='')}",
            "type": {"mdvsId": "MDVS:TYPE:structured-name", "code": "structured_name", "name": "Structured name"},
            "forms": {key: row.get(column) for key, column in (("display", "display_name"), ("canonical", "display_name"), ("abbreviation", "abbreviation"), ("romanization", "romanization"), ("transliteration", "transliteration"))},
            "components": components, "verificationScore": row.get("verification_score"),
            "isNative": bool(row["is_native"]) if row.get("is_native") is not None else None,
            "labelInterpretations": list(label_evidence.values()),
            "variants": [],
            "relatedEntities": [
                {"mdvsId": item["mdvs_id"], "label": item["label"], "kind": item["actor_type"], "pageUrl": self._actor_route(str(item["mdvs_id"]), str(item["actor_type"]))}
                for item in entities
            ],
            "releaseVersion": self.policy.release_version, "guidance": "Structured public name form and its canonical entity links.",
            "export": self.entity_export_manifest("name", mdvs_id),
        }

    def _event_summary(self, row: Mapping[str, Any]) -> dict[str, Any]:
        event_id = str(row["event_id"])
        event_type = row.get("controlled_event_type") or row.get("source_event_type") or "documented_event"
        date_claims = _date_claims(row.get("date_values_json"))
        subject_id = str(row["organ_mdvs_id"])
        mapping_kind = row.get("mapping_kind") or ("source_only" if row.get("source_only") else "controlled")
        display_name = str(event_type).replace("_", " ").title()
        date_label = ", ".join(claim["display"] for claim in date_claims) if date_claims else "Undated"
        return {
            "id": event_id, "mdvsId": event_id,
            **venue_report(subject_id, self.source_release_version, event_id=event_id),
            "title": display_name,
            # Timeline aliases are retained because the standard Navigator
            # component consumes this stable public read-model vocabulary.
            "label": display_name,
            "date": date_label,
            "certainty": "Documented",
            "eventType": event_type,
            "sourceOnly": bool(row.get("source_only")),
            "sourceReported": True,
            "description": "Documented source event assertion.",
            "sourceEventType": row.get("source_event_type"),
            "retainedRepresentations": row.get("retainedRepresentations", []),
            "type": {"code": row.get("concept_code") or event_type, "name": event_type, "displayName": display_name, "mappingKind": mapping_kind},
            "mappingKind": mapping_kind,
            "temporalStatus": {"code": "historical" if date_claims else "undated", "label": "Dated" if date_claims else "Undated", "explanation": "Structured source date values."},
            "when": {
                "rawExpression": date_label if date_claims else None,
                "start": (date_claims[0].get("startDate") or (str(date_claims[0]["startYear"]) if date_claims[0]["startYear"] is not None else None)) if date_claims else None,
                "end": (date_claims[-1].get("endDate") or (str(date_claims[-1]["endYear"]) if date_claims[-1]["endYear"] is not None else None)) if date_claims else None,
            },
            "subject": {"id": subject_id, "mdvsId": subject_id, "title": row.get("organ_label") or subject_id, "pageUrl": _organ_page_route(subject_id)},
            "participants": row.get("participants", []), "places": row.get("places", []),
            "description": row.get("description"), "technicalFacts": row.get("technicalFacts", []),
            "unresolvedAttributions": row.get("unresolvedAttributions", []),
            "counts": {"participants": len(row.get("participants", [])), "locations": len(row.get("places", [])), "sources": 1},
            "completeness": {"state": "complete", "required": {"identity": True, "type": True, "subject": True, "source": True}, "missingOptional": [key for key, value in (("participants", row.get("participants")), ("locations", row.get("places"))) if not value]},
            "movement": row.get("movement") or {"status": "unresolved"},
            "transferEndpoints": row.get("transfer_endpoints"),
            "source": {"id": row["source_record_id"], "source": row["source_key"], "title": row["source_key"], "status": "Structured event assertion", "url": row.get("source_url")},
            "pageUrl": f"/events/{quote(event_id, safe='')}",
        }

    @lru_cache(maxsize=1)
    def _public_event_facets(self) -> list[dict[str, Any]]:
        with connect(self.settings) as conn:
            return conn.execute(
                f"""select coalesce(controlled_event_type,source_event_type,'unspecified') as value,
                           count(*)::int as count
                    from {SCHEMA}.documented_event group by 1 order by count desc, value"""
            ).fetchall()

    @lru_cache(maxsize=128)
    def list_events(
        self, *, query: str | None = None, subject: str | None = None,
        event_type: str | None = None, source: str | None = None, event_concept: str | None = None,
        participant: str | None = None,
        year_from: int | None = None, year_to: int | None = None,
        sort: str | None = None, limit: int = 30, offset: int = 0, route: str | None = None, **_: Any,
    ) -> dict[str, Any]:
        limit = _bounded(limit, 30)
        offset = max(0, int(offset or 0))
        clauses: list[str] = []
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        resolved = self._resolve_actor_mdvs_id(participant) if participant else None
        if participant and not resolved:
            clauses.append("false")
        if query:
            texts = ["e.event_id", "e.source_event_type", "e.controlled_event_type", "e.organ_mdvs_id"]
            matches = [f"{field} ilike %(query)s" for field in texts]
            matches.append(f"exists(select 1 from {SCHEMA}.organ o where o.mdvs_id=e.organ_mdvs_id and o.label ilike %(query)s)")
            term = normalize_search_text(query).casefold()
            if term and (event_type == "transfer" or route in EVENT_ROUTE_FILTERS):
                params["endpoint_name_ids"] = sorted(
                    event_id for event_id, endpoints in self._public_transfer_endpoints().items()
                    if any(term in normalize_search_text(endpoint["title"]).casefold()
                           for role in endpoints.values() for endpoint in role)
                )
                matches.append("e.event_id=ANY(%(endpoint_name_ids)s)")
            clauses.append("(" + " or ".join(matches) + ")")
            params["query"] = literal_pattern(query)
        if subject and subject.startswith("MDVS:ENTY:") and re.fullmatch(r"MDVS:ENTY:[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]", subject):
            # A canonical organ selection has a dedicated event index. Searching
            # every organ label would also admit unrelated label coincidences.
            clauses.append("e.organ_mdvs_id=%(subject)s")
            params["subject"] = subject
        elif subject:
            clauses.append(f"exists(select 1 from {SCHEMA}.organ o where o.mdvs_id=e.organ_mdvs_id and (o.mdvs_id=%(subject)s or replace(o.mdvs_id,'MDVS:ENTY:','')=%(subject)s or o.label ilike %(subject_label)s))")
            params.update(subject=subject, subject_label=literal_pattern(subject))
        if event_type:
            clauses.append("coalesce(e.controlled_event_type,e.source_event_type,'unspecified')=%(event_type)s")
            params["event_type"] = event_type
        concept = None
        if event_concept:
            concept = self.public_event_vocabulary_concept(event_concept)
            if concept is None:
                raise LookupError("Activity vocabulary concept is unavailable")
            # Match the exact governed identities counted by publicEventUsage.
            clauses.append("e.source_only=0 AND e.concept_code=ANY(%(concept_ids)s)")
            params["concept_ids"] = sorted({value for value in (concept["code"], concept.get("mdvsId")) if value})
        if source:
            clauses.append("e.source_key=%(source)s")
            params["source"] = source
        if route in EVENT_ROUTE_FILTERS:
            clauses.append("e.controlled_event_type='transfer'")
            if route in MAP_FILTERS:
                params["route_ids"] = sorted({item["eventMdvsId"] for item in self.public_relocation_movements()
                                              if item["status"] == "linked_complete_route"})
            else:
                params["route_ids"] = sorted(event_id for event_id, endpoints in self._public_transfer_endpoints().items()
                                             if matches_endpoint_filter(endpoints, route))
            clauses.append(("not " if route == "unresolved" else "") + "(e.event_id=ANY(%(route_ids)s))")
        date_join = """left join lateral (
            select min(coalesce((d->>'startYear')::int,(d->>'endYear')::int)) as year_start,
                   max(coalesce((d->>'endYear')::int,(d->>'startYear')::int)) as year_end
            from jsonb_array_elements(e.date_values_json::jsonb) d
        ) dates on true"""
        if year_from is not None:
            clauses.append("dates.year_end >= %(year_from)s")
            params["year_from"] = year_from
        if year_to is not None:
            clauses.append("dates.year_start <= %(year_to)s")
            params["year_to"] = year_to
        where = "where " + " and ".join(clauses) if clauses else ""
        order = {
            "oldest": "dates.year_start asc nulls last, e.event_id",
            "type": "coalesce(e.controlled_event_type,e.source_event_type), dates.year_end desc nulls last, e.event_id",
        }.get(sort, "dates.year_end desc nulls last, e.event_id")
        indexed = self._has_actor_event_lookup() if resolved else False
        ids = None
        if resolved and not indexed and getattr(self, "_participant_cache", None) is not None:
            ids = participant_ids(self.settings, self._participant_cache, SCHEMA, resolved[0])
        with connect(self.settings) as conn:
            if resolved:
                total, rows = participant_page(
                    conn, SCHEMA, resolved[0], indexed, date_join, where, sort, params, ids=ids,
                )
            else:
                total = conn.execute(
                    f"select count(*)::int as count from {SCHEMA}.documented_event e "
                    f"{date_join if year_from is not None or year_to is not None else ''} {where}", params,
                ).fetchone()["count"]
                rows = conn.execute(
                    f"select e.*, (select o.label from {SCHEMA}.organ o where o.mdvs_id=e.organ_mdvs_id) as organ_label "
                    f"from {SCHEMA}.documented_event e {date_join} {where} "
                    f"order by {order} limit %(limit)s offset %(offset)s", params,
                ).fetchall()
        facets = self._public_event_facets()
        return {
            "items": [self._event_summary(row) for row in self._event_context(rows)], "total": total, "limit": limit, "offset": offset,
            "filters": {"query": query or "", "subject": subject or "", "participant": participant or "", "type": event_type or "", "source": source or "", "yearFrom": year_from, "yearTo": year_to, "sort": sort or "newest", "route": route or "",
                        **({"concept": concept["code"], "conceptLabel": concept.get("preferredLabel") or concept["code"]} if concept else {})},
            "facets": {"eventTypes": [{"code": row["value"], "name": row["value"], "displayName": str(row["value"]).replace("_", " ").title(), "count": row["count"]} for row in facets]},
        }

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        requested_id = event_id
        canonical_identity = None
        normalized = event_id.upper() if event_id.isascii() else event_id
        token = normalized.removeprefix("MDVS:ENTY:")
        if IDENTIFIER_TOKEN.fullmatch(token):
            if getattr(self.settings, "identifier_ledger_path", None):
                binding = self._ledger().event_activity_binding(f"MDVS:ENTY:{token}")
                if binding is not None:
                    canonical_identity, event_id = binding
                    if event_id is None:
                        return None
            if canonical_identity is None and token == normalized:
                event_id = f"MDVS:ACTI:{token}"
        with connect(self.settings) as conn:
            row = conn.execute(
                f"select * from {SCHEMA}.documented_event where event_id=%(id)s", {"id": event_id}
            ).fetchone()
            if not row and self._metadata().get("history_configuration_evidence_contract") == "modavis.history-configuration-evidence/v1":
                row = conn.execute(f"select e.* from {SCHEMA}.documented_event_representation r join {SCHEMA}.documented_event e using(event_id) where representation_id=%(id)s", {"id":event_id}).fetchone()
            if not row and self._metadata().get("public_relocation_evidence_contract") == "modavis.public-relocation-evidence/v1":
                row = conn.execute(f"select e.* from {SCHEMA}.relocation_evidence r join {SCHEMA}.documented_event e using(event_id) where r.activity_id=%(id)s", {"id":event_id}).fetchone()
            if not row:
                return None
            organ = conn.execute(
                f"select label from {SCHEMA}.organ where mdvs_id=%(id)s", {"id": row["organ_mdvs_id"]}
            ).fetchone()
        result = self._event_summary(self._event_context([row])[0])
        result["entityType"] = "event"
        result["subject"]["title"] = organ["label"] if organ else row["organ_mdvs_id"]
        dates = _date_claims(row.get("date_values_json"))
        result["temporalClaims"] = [
            {
                "id": f"{event_id}:date:{index}",
                "rawExpression": value["expression"],
                "startDate": value.get("startDate") or (str(value["startYear"]) if value["startYear"] is not None else None),
                "endDate": value.get("endDate") or (str(value["endYear"]) if value["endYear"] is not None else None),
                "precisionName": str(value["kind"]).replace("_", " ").title(),
                "certaintyName": "Approximate" if value["approximate"] else "Documented",
            }
            for index, value in enumerate(dates)
        ]
        from .participation_vocabulary import participation_role_reference
        participants = []
        for index, participant in enumerate(result["participants"]):
            item = {**participant, "id": f"{event_id}:participant:{index}", "title": participant["name"],
                    "role": {"name": ", ".join(participant.get("activities") or [participant.get("role") or "Participant"])}}
            if reference := participation_role_reference(participant.get("role")):
                item["participationRole"] = reference
            participants.append(item)
        result["participants"] = participants
        result["locations"] = [{"id": f"{event_id}:place:{index}", "title": p["name"],
            "role": {"name": p.get("role") or "Documented place"}} for index, p in enumerate(result["places"])]
        movement = result.get("movement") or {}
        endpoints = result.get("transferEndpoints") or {}
        if any(endpoints.values()):
            locations = [item for item in result["locations"] if item["role"]["name"] not in endpoints]
            result["locations"] = [
                {"id": f"{event_id}:{role}:{index}", "title": endpoint["title"],
                 "pageUrl": endpoint.get("pageUrl"), "role": {"name": role.title()}}
                for role, values in endpoints.items() for index, endpoint in enumerate(values)
            ] + locations
        if movement.get("summary") and not result["description"]:
            result["description"] = movement["summary"]
        result["subjects"] = [result["subject"]]
        source = result.pop("source")
        source["originalSourceUrl"] = source.pop("url", None)
        source["captureAvailable"] = False
        result["sources"] = [source]
        result["evidenceReferences"] = [{"id":r["representationId"], "mdvsId":r["representationId"]} for r in result.get("retainedRepresentations", [])]
        result["requestedRepresentationId"] = event_id if event_id != row["event_id"] else None
        result["externalIdentifiers"] = []
        result["provenance"] = {"summary": "Publication-safe structured source assertion.", "activities": []}
        result["relatedEntities"] = []
        if canonical_identity:
            result["id"] = result["mdvsId"] = canonical_identity
            result["pageUrl"] = self.policy.human_route("event", canonical_identity)
            result["sourceActivity"] = {"id": event_id, "pageUrl": f"/events/{quote(event_id, safe='')}"}
        result["urls"] = {"page": result["pageUrl"], "api": f"/api/events/{quote(requested_id, safe='')}", "citation": "", "research": ""}
        return result

    @staticmethod
    def _vmi_summary(row: Mapping[str, Any]) -> dict[str, Any]:
        mdvs_id = str(row["mdvs_id"])
        relations = _json(row.get("organ_relations"), [])
        targets = [
            {
                "mdvsId": relation["targetOrganMdvsId"],
                "title": relation.get("targetOrganTitle") or relation["targetOrganMdvsId"],
                "canonicalUrl": _organ_page_route(relation["targetOrganMdvsId"]),
                "score": relation.get("confidence"),
                "confidenceTier": PublicReleaseRepository._confidence_tier(relation.get("confidence")),
            }
            for relation in relations
            if relation.get("targetOrganMdvsId") and relation.get("resolutionState") == "accepted_canonical_organ_relation"
        ]
        target = targets[0] if targets else None
        represented = "; ".join(dict.fromkeys(
            relation.get("targetOrganTitle") or relation.get("representedOrganLabel")
            for relation in relations if relation.get("targetOrganTitle") or relation.get("representedOrganLabel")
        )) or None
        result = {
            "id": mdvs_id, "canonicalUrl": catalogue_path(mdvs_id, "virtual-instruments"),
            "title": row["canonical_title"], "sampledInstrumentName": represented, "producer": None,
            "kind": {"catalogEntityType": "virtual_instrument", "recordingBasis": "pipe_organ" if row.get("is_pipe_organ_related") else None, "granularity": "instrument", "independentlyDistributed": None},
            "availability": {"catalogStatus": "documented", "accessModel": None, "licenseClass": None},
            "platforms": {"native": None, "all": []},
            "physicalInstrument": {"name": represented, "builder": None, "location": {"type": None}},
            "localAvailability": {"state": "not_in_public_dataset", "status": "Binary instrument data is not included", "integrityVerified": False, "fileCount": 0, "wavFileCount": 0, "byteSize": 0},
            "canonical": {"state": "canonical_vmi", "instrumentMdvsId": mdvs_id},
            "relationships": {
                "organDecision": {"outcome": "accepted" if targets else "unresolved", "reason": "Documented organ relationships in the public dataset", "target": target, "targets": targets},
                "placeDecision": {"outcome": "not_projected", "reason": "No independent public place decision."},
                "canonicalOrganRelations": relations, "linkState": "linked" if targets else "unlinked",
            },
            "evidence": {"confidence": PublicReleaseRepository._confidence_tier(row.get("confidence")), "rowSha256": row.get("row_hash")},
            "technical": {},
        }
        detail = _json(row.get("detail_json"), {})
        for key in ("sampledInstrumentName", "producer", "kind", "availability", "platforms", "physicalInstrument", "technical", "notes"):
            if detail.get(key) is not None:
                result[key] = detail[key]
        result["canonical"].update(detail.get("canonical") or {})
        result["evidence"].update(detail.get("evidence") or {})
        descriptions = {r["rowSha256"]: r for r in detail.get("relationDescriptions", [])}
        result["relationships"]["canonicalOrganRelations"] = [{**relation, **descriptions.get(relation.get("rowSha256"), {})} for relation in relations]
        result["identifierUri"] = row.get("canonical_uri")
        return result

    def list_virtual_instruments(self, *, query: str = "", limit: int = 30, offset: int = 0, **filters: Any) -> dict[str, Any]:
        return self._list_public_virtual_instruments(query=query, limit=_bounded(limit, 30), offset=max(0, int(offset or 0)), **filters)

    def get_virtual_instrument(self, entity_id: str) -> dict[str, Any] | None:
        mdvs_id = entity_id if entity_id.startswith("MDVS:VMIN:") else "MDVS:VMIN:" + entity_id
        entry = next((item for item in self._public_vmi_catalog() if item["id"] == mdvs_id), None)
        if not entry:
            return None
        identity = self.resolve_mdvs_id(mdvs_id)
        return {**entry, "entityType": "virtual_instrument", "apiUrl": f"/api/virtual-instruments/{quote(mdvs_id, safe='')}",
                "identifierUri": identity.get("canonicalUri") if identity else None,
                "releaseBoundary": {"targetRelease": self.policy.release_version, "dataProfile": PROFILE},
                "source": {"label": "MODAVIS Pipe Organ Dataset " + self.policy.release_version, "key": "modavis-pod", "catalogResearchDate": entry.get("evidence", {}).get("researchDate")},
                "parents": [], "children": [], "relatedEditions": [], "familyEdges": [],
                "export": self.entity_export_manifest("virtual_instrument", mdvs_id)}

    @lru_cache(maxsize=128)
    def _temperament_organ_ids(self, temperament_id: str, scope: str) -> tuple[str, ...]:
        temperament = self.get_tuning_system(temperament_id, mode="surface")
        if not temperament:
            return ()
        cohorts = self._tuning_occurrences().get(str(temperament["id"]), {})
        kind = OCCURRENCE_SCOPE_KINDS.get(scope, EXACT)
        return tuple(sorted(item["mdvsId"] for item in cohorts.get(kind, [])))

    def _public_map_organ_filters(self, filters: dict[str, Any]) -> dict[str, Any]:
        filters = dict(filters)
        if filters.get("historical_status") is not None:
            filters["status_version"] = self.source_release_version
        if filters.get("location_state") in {"venue_report", "without_venue_report"}:
            filters["report_ids"] = reported_organ_ids(self.source_release_version)
        temperament = filters.pop("temperament", None)
        scope = filters.pop("temperament_scope", None) or "exact"
        if temperament:
            filters["organ_ids"] = self._temperament_organ_ids(temperament, scope)
        return filters

    def _public_map_country_assertions(self, country):
        def load():
            match = json.dumps([{"role": "country_code", "value": country}])
            with connect(self.settings) as conn:
                rows = conn.execute(MAP_COUNTRY_ASSERTIONS_SQL, {"country_match": match}).fetchall()
            return json.dumps([row["source_organ_mdvs_id"] for row in rows], separators=(",", ":")).encode()

        payload, _ = self._map_country_cache.get_or_create(country, load)
        return json.loads(payload)

    def _public_map_relation(
        self, *, coordinate_scope: str = "all",
        bbox: tuple[float, float, float, float] | None = None,
        site_group_id: str | None = None, area_identifier: str | None = None, **filters: Any,
    ) -> tuple[str, str, dict[str, Any]]:
        clauses: list[str] = []
        params: dict[str, Any] = {}
        if coordinate_scope == "exact":
            clauses.append("g.coordinate_fallback=0")
        elif coordinate_scope == "fallback":
            clauses.append("g.coordinate_fallback=1")
        if bbox:
            clauses.extend(["g.longitude between %(min_lon)s and %(max_lon)s", "g.latitude between %(min_lat)s and %(max_lat)s"])
            params.update(min_lon=bbox[0], min_lat=bbox[1], max_lon=bbox[2], max_lat=bbox[3])
        if site_group_id is not None:
            clauses.append("g.site_group_id=%(site_group_id)s")
            params["site_group_id"] = site_group_id
        organ_clauses, organ_params = self._organ_filter_sql(**self._public_map_organ_filters(filters))
        params.update(organ_params)
        prefix = area_match = ""
        site_groups = f"{SCHEMA}.map_site_group g"
        grouping = "g.site_group_id"
        if area_identifier:
            params["identifier"] = area_identifier
            if bbox:
                # Bound the candidates before checking their documented
                # membership. Flattening EXISTS lets the planner join the
                # whole place/coordinate corpus before applying the tile box.
                prefix = f"""with tile_sites as materialized (
                    select g.site_group_id, g.latitude, g.longitude, g.coordinate_fallback, g.coordinate_precision
                    from {site_groups}
                    where {" and ".join(clauses)}
                )"""
                site_groups = "tile_sites g"
                grouping += ", g.latitude, g.longitude, g.coordinate_fallback, g.coordinate_precision"
                area_match = f"join lateral ({AREA_MAP_MEMBER_MATCH} limit 1) area_member on true"
                clauses = []
            else:
                organ_clauses.append(AREA_MAP_MEMBER_EXISTS)
        if not organ_clauses and not area_match:
            where = "where " + " and ".join(clauses) if clauses else ""
            return site_groups, where, params
        conditions = [*clauses, *organ_clauses]
        where = "where " + " and ".join(conditions) if conditions else ""
        # Count and label only members that satisfy every filter together.
        relation = f"""(
            {prefix}
            select g.site_group_id, g.latitude, g.longitude,
                   g.coordinate_fallback, g.coordinate_precision,
                   min(m.title) as title,
                   min(m.organ_mdvs_id) as representative_organ_mdvs_id,
                   count(distinct m.organ_mdvs_id)::int as entity_count,
                   count(*)::int as location_count
            from {site_groups}
            join {SCHEMA}.map_site_member m on m.site_group_id=g.site_group_id
            join {SCHEMA}.organ o on o.mdvs_id=m.organ_mdvs_id
            {area_match}
            {where}
            group by {grouping}
        ) g"""
        return relation, "", params

    def public_map_site_groups(
        self,
        *,
        limit: int = 250_000,
        coordinate_scope: str = "all",
        bbox: tuple[float, float, float, float] | None = None,
        query: str | None = None,
        builder: str | None = None,
        source: str | None = None,
        **filters: Any,
    ) -> list[dict[str, Any]]:
        relation, where, params = self._public_map_relation(
            coordinate_scope=coordinate_scope,
            bbox=bbox,
            query=query,
            builder=builder,
            source=source,
            **filters,
        )
        params["limit"] = max(1, min(int(limit), 250_000))
        with connect(self.settings) as conn:
            rows = conn.execute(
                f"select g.* from {relation} {where} order by g.site_group_id limit %(limit)s",
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def public_map_tile_features(
        self,
        *,
        zoom: int,
        tile_x: int,
        tile_y: int,
        coordinate_scope: str = "exact",
        density_version: str | None = None,
        selectable_grid: bool = False,
        query: str | None = None,
        builder: str | None = None,
        source: str | None = None,
        **filters: Any,
    ) -> list[dict[str, Any]]:
        """Return a bounded zoom-dependent map projection for one slippy tile.

        Broad views retain the count and mean position of mapped sites within
        each occupied Web Mercator cell. Close views return the site groups
        themselves, preserving site selection without transmitting the global
        point collection.
        """
        bounds = public_map_tile_bounds(zoom, tile_x, tile_y)
        grid_size = public_map_tile_grid_size(zoom, density_version=density_version)
        longitude_buffer = bounds.longitude_span / 64 if grid_size is None else 0
        latitude_buffer = (bounds.latitude_max - bounds.latitude_min) / 64 if grid_size is None else 0
        relation, where, params = self._public_map_relation(
            coordinate_scope=coordinate_scope,
            bbox=(
                max(-180.0, bounds.longitude_min - longitude_buffer),
                max(-90.0, bounds.latitude_min - latitude_buffer),
                min(180.0, bounds.longitude_max + longitude_buffer),
                min(90.0, bounds.latitude_max + latitude_buffer),
            ),
            query=query,
            builder=builder,
            source=source,
            **filters,
        )
        if grid_size is None:
            sql = f"""select
                    g.site_group_id,
                    g.latitude,
                    g.longitude,
                    g.coordinate_fallback,
                    g.coordinate_precision,
                    g.title,
                    g.entity_count,
                    g.location_count,
                    1::int as group_count,
                    false as aggregate
                from {relation}
                {where}
                order by g.site_group_id"""
        else:
            # Every site contributes to one aggregate cell. Individual tiles
            # retain their rendering buffer, but aggregated tiles own only
            # their interior and one side of each shared edge.
            ownership = []
            if tile_x < 2**zoom - 1:
                ownership.append("g.longitude < %(tile_longitude_max)s")
            if tile_y > 0:
                ownership.append("g.latitude < %(tile_latitude_max)s")
            if ownership:
                where = " and ".join([where, *ownership]) if where else "where " + " and ".join(ownership)
            params.update(
                grid_size=grid_size,
                tile_longitude_min=bounds.longitude_min,
                tile_longitude_max=bounds.longitude_max,
                tile_latitude_max=bounds.latitude_max,
                tile_longitude_span=bounds.longitude_span,
                tile_projected_y_min=(bounds.projected_y_min / WEB_MERCATOR_RADIUS),
                tile_projected_y_span=(bounds.projected_y_span / WEB_MERCATOR_RADIUS),
            )
            # Grid cells are local to the tile, so these bounds cannot wrap
            # across the antimeridian. Keep their true extent for a fitted
            # zoom and preserve the persisted identity of one-site cells.
            grid_selection = """
                    case when count(*) = 1 then min(g.site_group_id) end as site_group_id,
                    case when count(*) = 1 then min(g.title) end as title,
                    min(g.longitude) as west, min(g.latitude) as south,
                    max(g.longitude) as east, max(g.latitude) as north,
                    count(*) > 1 as aggregate,
            """ if selectable_grid else "true as aggregate,"
            sql = f"""select
                    avg(g.longitude)::double precision as longitude,
                    avg(g.latitude)::double precision as latitude,
                    g.coordinate_fallback,
                    case
                        when min(g.coordinate_precision) = max(g.coordinate_precision)
                            then min(g.coordinate_precision)
                        when g.coordinate_fallback = 1 then 'mixed locality precision'
                        else 'mixed persisted position precision'
                    end as coordinate_precision,
                    count(*)::int as group_count,
                    coalesce(sum(g.entity_count), 0)::bigint as entity_count,
                    coalesce(sum(g.location_count), 0)::bigint as location_count,
                    {grid_selection}
                    least(%(grid_size)s - 1, greatest(0, floor(
                        (g.longitude - %(tile_longitude_min)s)
                        / %(tile_longitude_span)s * %(grid_size)s
                    )::int)) as grid_x,
                    least(%(grid_size)s - 1, greatest(0, floor(
                        (
                            ln(tan(pi() / 4 + radians(g.latitude) / 2))
                            - %(tile_projected_y_min)s
                        ) / %(tile_projected_y_span)s * %(grid_size)s
                    )::int)) as grid_y
                from {relation}
                {where}
                group by g.coordinate_fallback, grid_x, grid_y
                order by g.coordinate_fallback, grid_x, grid_y"""
        with connect(self.settings) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    @lru_cache(maxsize=128)
    def public_map_summary(
        self,
        *,
        coordinate_scope: str = "all",
        bbox: tuple[float, float, float, float] | None = None,
        query: str | None = None,
        builder: str | None = None,
        source: str | None = None,
        **filters: Any,
    ) -> dict[str, Any]:
        relation, where, params = self._public_map_relation(
            coordinate_scope=coordinate_scope,
            bbox=bbox,
            query=query,
            builder=builder,
            source=source,
            **filters,
        )
        # Use the existing count query for the camera extent. The unfiltered
        # map keeps its default view, and filtered tiles can stay pageless.
        fit_selection = bool(query or builder or source or any(
            value for name, value in filters.items() if name != "temperament_scope"
        ))
        extent_fields = """, min(g.longitude) as west, min(g.latitude) as south,
                             max(g.longitude) as east, max(g.latitude) as north,
                             min(case when g.longitude < 0 then g.longitude + 360 else g.longitude end) as shifted_west,
                             max(case when g.longitude < 0 then g.longitude + 360 else g.longitude end) as shifted_east""" if fit_selection else ""
        with connect(self.settings) as conn:
            row = conn.execute(
                f"""select
                        count(*)::int as group_count,
                        coalesce(sum(g.entity_count), 0)::bigint as entity_count,
                        coalesce(sum(g.location_count), 0)::bigint as location_count,
                        count(*) filter(where g.coordinate_fallback=0)::int as exact_group_count,
                        count(*) filter(where g.coordinate_fallback=1)::int as fallback_group_count,
                        coalesce(sum(g.entity_count) filter(where g.coordinate_fallback=0), 0)::bigint as exact_entity_count,
                        coalesce(sum(g.entity_count) filter(where g.coordinate_fallback=1), 0)::bigint as fallback_entity_count,
                        coalesce(sum(g.location_count) filter(where g.coordinate_fallback=0), 0)::bigint as exact_location_count,
                        coalesce(sum(g.location_count) filter(where g.coordinate_fallback=1), 0)::bigint as fallback_location_count
                        {extent_fields}
                    from {relation}
                    {where}""",
                params,
            ).fetchone()
        summary = {
            "contract": "modavis.navigator.public-map-summary/v1",
            "dataProfile": PROFILE,
            "coordinateScope": coordinate_scope,
            "groupCount": int(row["group_count"]),
            "entityCount": int(row["entity_count"]),
            "locationCount": int(row["location_count"]),
            "exactGroupCount": int(row["exact_group_count"]),
            "fallbackGroupCount": int(row["fallback_group_count"]),
            "exactEntityCount": int(row["exact_entity_count"]),
            "fallbackEntityCount": int(row["fallback_entity_count"]),
            "exactLocationCount": int(row["exact_location_count"]),
            "fallbackLocationCount": int(row["fallback_location_count"]),
            "canonicalMutationAllowed": False,
        }
        if fit_selection and row["group_count"]:
            west, east = float(row["west"]), float(row["east"])
            shifted_west, shifted_east = float(row["shifted_west"]), float(row["shifted_east"])
            if shifted_east - shifted_west < east - west:
                west, east = shifted_west, shifted_east
            summary["bounds"] = [west, float(row["south"]), east, float(row["north"])]
        return summary

    def public_map_has_site_group(self, **filters: Any) -> bool:
        return bool(self.public_map_site_groups(limit=1, **filters))

    @snapshot_cached
    def public_map_records(
        self, *, coordinate_scope, area_identifier, record_query=None, after=None, limit=12, **filters,
    ):
        area = self.public_areas.resolve(area_identifier)
        if area is None:
            return None

        organ_clauses, params = self._organ_filter_sql(**self._public_map_organ_filters(filters))
        params["limit"] = limit + 1
        organs = f"{SCHEMA}.organ"
        if after:
            organ_clauses.append(f"""(lower(o.label), o.mdvs_id) > (
                (select lower(anchor.label) from {organs} anchor where anchor.mdvs_id = %(after)s), %(after)s
            )""")
            params["after"] = after
        site_clauses = []
        record_query = normalize_search_text(record_query)
        if record_query:
            patterns = literal_search_patterns(record_query, "record_q")
            site_clauses.append(literal_match_sql("concat_ws(' ', o.label, g.title, m.title)", patterns))
            params.update(patterns)
        if coordinate_scope in {"exact", "fallback"}:
            site_clauses.append("g.coordinate_fallback = %(coordinate_fallback)s")
            params["coordinate_fallback"] = int(coordinate_scope == "fallback")

        projection = """g.site_group_id, g.title as site_title, g.coordinate_fallback,
                        coalesce(m.coordinate_precision, g.coordinate_precision) as coordinate_precision,
                        g.longitude, g.latitude, m.coordinate_source"""
        members = f"{SCHEMA}.map_site_member"
        sites = f"{SCHEMA}.map_site_group"
        ctes = ""
        area_match = ""
        params["identifier"] = area.identifier
        place_ids = self.public_areas.index().candidate_places.get(area.identifier, [])
        probe_area = len(place_ids) >= MAP_RECORD_AREA_PROBE_MIN_PLACES
        if probe_area and (record_query or organ_clauses):
            # If only a few records match, check their routes instead
            # of expanding the full administrative hierarchy.
            area_match = f"join lateral ({AREA_MAP_MEMBER_MATCH} limit 1) area_member on true"
        else:
            ctes = f"with {AREA_MAP_MEMBERS_CTES}"
            members = "area_site_members"
            params["place_ids"] = place_ids
        # Start from matching sites for local pages and selective searches.
        where = " and ".join([*organ_clauses, *site_clauses]) or "true"
        matching_sql = f"""
            {ctes}
            select * from (
                select distinct on (o.mdvs_id) o.mdvs_id, o.label, {projection}
                from {members} m
                join {sites} g on g.site_group_id = m.site_group_id
                join {organs} o on o.mdvs_id = m.organ_mdvs_id
                {area_match}
                where {where}
                order by o.mdvs_id, g.coordinate_fallback,
                         (m.coordinate_precision = 'source_grid_cell') desc nulls last,
                         g.site_group_id, m.source_organ_mdvs_id
            ) matching
            order by lower(label), mdvs_id
            limit %(limit)s
        """
        ordered_sql = None
        if probe_area:
            # Walk indexed labels before expanding a whole country. Check
            # the place route for this exact coordinate before ranking sites.
            where = " and ".join(organ_clauses) or "true"
            site_where = " and ".join(["m.organ_mdvs_id = o.mdvs_id", *site_clauses, AREA_MAP_MEMBER_EXISTS])
            params["probe_limit"] = MAP_RECORD_SEARCH_PROBE
            ordered_sql = f"""
                select o.mdvs_id, o.label, site.*
                from (
                    select o.mdvs_id, o.label, lower(o.label) as sort_label from {organs} o where {where}
                    order by sort_label, o.mdvs_id limit %(probe_limit)s
                ) o
                join lateral (
                    select {projection}
                    from {SCHEMA}.map_site_member m
                    join {sites} g on g.site_group_id = m.site_group_id
                    where {site_where}
                    order by g.coordinate_fallback, (m.coordinate_precision = 'source_grid_cell') desc nulls last,
                             g.site_group_id, m.source_organ_mdvs_id
                    limit 1
                ) site on true
                order by o.sort_label, o.mdvs_id
                limit %(limit)s
            """
        with connect(self.settings) as conn:
            # Keep country-sized probes on a plan for this cursor and page.
            options = {"prepare": False} if probe_area else {}
            rows = conn.execute(ordered_sql, params, **options).fetchall() if ordered_sql else []
            if len(rows) <= limit:
                rows = conn.execute(matching_sql, params, **options).fetchall()
        page = rows[:limit]
        has_more = len(rows) > limit
        return {
            "area": area.link(),
            "contract": "modavis.navigator.public-map-records/v1",
            "coordinateScope": coordinate_scope,
            "items": [{
                "id": row["mdvs_id"],
                "title": row["label"] or row["site_title"] or row["mdvs_id"],
                **venue_report(row["mdvs_id"], self.source_release_version),
                "url": _organ_page_route(row["mdvs_id"]),
                "site": {
                    "id": row["site_group_id"], "title": row["site_title"],
                    "approximate": bool(row["coordinate_fallback"]),
                    "precision": row["coordinate_precision"],
                    "longitude": row["longitude"], "latitude": row["latitude"],
                    "coordinateSource": row["coordinate_source"],
                    **map_position_accuracy(row["coordinate_precision"], row["coordinate_fallback"]),
                },
            } for row in page],
            "next": page[-1]["mdvs_id"] if has_more else None,
            "total": len(page) if not after and not has_more else None,
        }

    def public_map_area_summary(
        self, identifier: str, *, coordinate_scope: str, **filters: Any,
    ) -> dict[str, Any] | None:
        area = self.public_areas.resolve(identifier)
        if area is None:
            return None
        clauses, params = self._organ_filter_sql(**self._public_map_organ_filters(filters))
        organ_count_key = "mapped_organ_count" if coordinate_scope == "all" else f"{coordinate_scope}_mapped_organ_count"
        if clauses:
            sites = organs = self.public_areas.filtered_map_counts(area, clauses, params)
        else:
            # The verified area projection already counts distinct organs across
            # precision classes. Summing the two classes can count one organ twice.
            sites = self.area_startup.map_data(area.identifier) if self.area_startup else None
            if sites is None or organ_count_key not in (sites.get("mapped_organ_counts") or {}):
                sites = self.public_areas.map_data(area)
            organs = sites["mapped_organ_counts"]
        exact_sites = sites["exact_group_count"] if coordinate_scope != "fallback" else 0
        fallback_sites = sites["fallback_group_count"] if coordinate_scope != "exact" else 0
        group_count = exact_sites + fallback_sites
        return {
            "contract": "modavis.navigator.public-map-area-summary/v1",
            "area": area.link(),
            "dataProfile": PROFILE,
            "countsScope": "documented_area_membership",
            "coordinateScope": coordinate_scope,
            "groupCount": group_count,
            "siteExpansionAvailable": 0 < group_count <= AREA_SITE_EXPANSION_LIMIT,
            "exactGroupCount": exact_sites,
            "fallbackGroupCount": fallback_sites,
            "mappedOrganCount": organs[organ_count_key],
            "canonicalMutationAllowed": False,
        }

    def public_map_area_site_groups(self, area, *, coordinate_scope, **filters):
        clauses, params = self._organ_filter_sql(**self._public_map_organ_filters(filters))
        if coordinate_scope != "all":
            clauses.append("g.coordinate_fallback = %(fallback)s")
            params["fallback"] = int(coordinate_scope == "fallback")
        where = "where " + " and ".join(clauses) if clauses else ""
        params.update(identifier=area.identifier, limit=AREA_SITE_EXPANSION_LIMIT + 1,
                      place_ids=self.public_areas.index().candidate_places.get(area.identifier, []))
        # Match the area and catalogue predicates at the position assertion
        # level before grouping. Several mapped organs can share one point.
        with connect(self.settings) as conn:
            return conn.execute(f"""
                with {AREA_MAP_MEMBERS_CTES}
                select g.site_group_id, g.latitude, g.longitude, g.coordinate_fallback, g.coordinate_precision,
                       min(m.title) as title, min(m.organ_mdvs_id) as representative_organ_mdvs_id,
                       count(distinct m.organ_mdvs_id) as entity_count, count(*) as location_count
                from area_site_members m
                join {SCHEMA}.map_site_group g on g.site_group_id = m.site_group_id
                join {SCHEMA}.organ o on o.mdvs_id = m.organ_mdvs_id
                {where}
                group by g.site_group_id
                order by g.site_group_id
                limit %(limit)s
            """, params).fetchall()

    def public_map_group_at(
        self,
        *,
        longitude: float,
        latitude: float,
        coordinate_scope: str = "exact",
        **filters: Any,
    ) -> dict[str, Any] | None:
        """Resolve one compact exact feature without embedding its long id.

        Persisted exact site groups are unique by coordinate.  A metre-scale
        indexed window tolerates the pinned vector-tile renderer's coordinate
        quantization; more than one candidate fails closed instead of opening
        an arbitrary identity.
        """
        tolerance = COMPACT_EXACT_SELECTION_TOLERANCE
        rows = self.public_map_site_groups(
            limit=2,
            coordinate_scope=coordinate_scope,
            bbox=(
                longitude - tolerance,
                latitude - tolerance,
                longitude + tolerance,
                latitude + tolerance,
            ),
            **filters,
        )
        if len(rows) != 1:
            return None
        row = rows[0]
        return {
            "contract": "modavis.navigator.public-map-site-lookup/v1",
            "siteGroupId": str(row["site_group_id"]),
            "coordinateFallback": bool(row["coordinate_fallback"]),
            "coordinatePrecision": str(
                row.get("coordinate_precision")
                or ("locality" if row["coordinate_fallback"] else "venue")
            ),
            "entityCount": int(row.get("entity_count") or 0),
        }

    def public_map_group_members(
        self, site_group_id: str, *, limit: int = 24, offset: int = 0,
        area_identifier: str | None = None, **filters: Any,
    ) -> dict[str, Any]:
        limit = _bounded(limit, 24)
        offset = max(0, int(offset or 0))
        if area_identifier is not None:
            area = self.public_areas.resolve(area_identifier)
            if area is None:
                raise ValueError("unknown public map area")
            area_identifier = area.identifier
        relation, where, params = self._public_map_relation(
            site_group_id=site_group_id, area_identifier=area_identifier, **filters,
        )
        organ_clauses, organ_params = self._organ_filter_sql(**self._public_map_organ_filters(filters))
        params.update(organ_params, limit=limit, offset=offset)
        if area_identifier is not None:
            organ_clauses.append(AREA_MAP_MEMBER_EXISTS)
        member_where = " and ".join(["m.site_group_id=%(site_group_id)s", *organ_clauses])
        with connect(self.settings) as conn:
            group = conn.execute(f"select g.* from {relation} {where}", params).fetchone()
            if not group:
                raise ValueError("unknown public map site group for these filters")
            total = int(group["entity_count"])
            rows = conn.execute(
                f"""select * from (
                        select distinct on (m.organ_mdvs_id) m.*
                        from {SCHEMA}.map_site_member m
                        join {SCHEMA}.organ o on o.mdvs_id=m.organ_mdvs_id
                        where {member_where}
                        order by m.organ_mdvs_id, m.source_organ_mdvs_id
                    ) members order by title, organ_mdvs_id
                    limit %(limit)s offset %(offset)s""",
                params,
            ).fetchall()
        return {
            "contract": "modavis.navigator.public-map-site-members/v1",
            "siteGroupId": str(group["site_group_id"]),
            "title": str(group.get("title") or "Selected map site"),
            "coordinateFallback": bool(group["coordinate_fallback"]),
            "coordinatePrecision": str(
                group.get("coordinate_precision")
                or ("locality" if group["coordinate_fallback"] else "venue")
            ),
            "siteGroup": dict(group),
            "items": [
                {**self._public_map_member(row), **venue_report(row["organ_mdvs_id"], self.source_release_version)}
                for row in rows
            ],
            "total": total,
            "limit": limit,
            "offset": offset,
            "hasPrevious": offset > 0,
            "hasMore": offset + len(rows) < total,
        }

    @staticmethod
    def _public_map_member(row: Mapping[str, Any]) -> dict[str, Any]:
        organ_mdvs_id = str(row["organ_mdvs_id"])
        organ_code = (
            organ_mdvs_id.removeprefix("MDVS:ENTY:")
            if organ_mdvs_id.startswith("MDVS:ENTY:")
            else organ_mdvs_id
        )
        navigator_url = _organ_page_route(organ_code)
        return {
            "organMdvsId": organ_mdvs_id,
            "organCode": organ_code,
            "title": row.get("title") or organ_mdvs_id,
            "navigatorUrl": navigator_url,
            "coordinateState": row.get("coordinate_state"),
            "markerLayer": row.get("marker_layer"),
            "coordinatePrecision": row.get("coordinate_precision"),
            # Retain the release-overlay field names for older clients while the
            # canonical public contract above prevents an identity-less /id/ URL.
            "id": row.get("source_organ_mdvs_id") or organ_mdvs_id,
            "mdvsId": organ_mdvs_id,
            "pageUrl": navigator_url,
        }

    @lru_cache(maxsize=128)
    def organ_map_context(self, organ_id: str) -> dict[str, Any] | None:
        resolved = self._resolve_organ_mdvs_id(organ_id)
        if not resolved:
            return None
        mdvs_id = resolved[0]
        with connect(self.settings) as conn:
            organ = conn.execute(f"select label from {SCHEMA}.organ where mdvs_id=%(id)s", {"id": mdvs_id}).fetchone()
            builder = conn.execute(
                f"""select b.actor_mdvs_id, a.label from {SCHEMA}.organ_builder b join {SCHEMA}.actor a on a.mdvs_id=b.actor_mdvs_id
                    where b.organ_mdvs_id=%(id)s order by b.assertion_count desc, b.actor_mdvs_id limit 1""", {"id": mdvs_id}
            ).fetchone()
            builder_ids = ()
            if builder:
                rows = conn.execute(
                    f"""select distinct organ_mdvs_id from {SCHEMA}.organ_builder
                        where actor_mdvs_id=%(actor)s and organ_mdvs_id<>%(organ)s
                        order by organ_mdvs_id""",
                    {"actor": builder["actor_mdvs_id"], "organ": mdvs_id},
                ).fetchall()
                builder_ids = tuple(row["organ_mdvs_id"] for row in rows)
        current_groups = self.public_map_site_groups(organ_ids=(mdvs_id,))
        builder_groups = self.public_map_site_groups(organ_ids=builder_ids, limit=5000) if builder_ids else []
        return {
            "mdvsId": mdvs_id, "title": organ["label"] if organ else mdvs_id,
            "currentGroups": [dict(row) for row in current_groups],
            "builderGroups": [dict(row) for row in builder_groups],
            "builderLabel": builder["label"] if builder else None,
        }

    @lru_cache(maxsize=128)
    def actor_map_context(self, actor_id: str) -> dict[str, Any] | None:
        resolved = self._resolve_actor_mdvs_id(actor_id)
        if not resolved:
            return None
        mdvs_id = resolved[0]
        with connect(self.settings) as conn:
            actor = conn.execute(f"select label, actor_type from {SCHEMA}.actor where mdvs_id=%(id)s", {"id": mdvs_id}).fetchone()
            related_count = conn.execute(
                f"select count(distinct organ_mdvs_id)::int as count from {SCHEMA}.organ_builder where actor_mdvs_id=%(id)s",
                {"id": mdvs_id},
            ).fetchone()["count"]
            rows = conn.execute(
                f"""select distinct on (m.organ_mdvs_id)
                           m.organ_mdvs_id, o.label, g.longitude, g.latitude,
                           g.coordinate_fallback, g.coordinate_precision
                    from {SCHEMA}.map_site_group g
                    join {SCHEMA}.map_site_member m on m.site_group_id=g.site_group_id
                    join {SCHEMA}.organ_builder b on b.organ_mdvs_id=m.organ_mdvs_id
                    join {SCHEMA}.organ o on o.mdvs_id=m.organ_mdvs_id
                    where b.actor_mdvs_id=%(id)s
                    order by m.organ_mdvs_id, g.coordinate_fallback, g.site_group_id
                    limit 5001""", {"id": mdvs_id}
            ).fetchall()
        if not actor:
            return None
        features = [
            {
                "type": "Feature", "id": row["organ_mdvs_id"],
                "geometry": {"type": "Point", "coordinates": [row["longitude"], row["latitude"]]},
                "properties": {
                    "organMdvsId": row["organ_mdvs_id"], "title": row["label"],
                    "navigatorUrl": _organ_page_route(row["organ_mdvs_id"]),
                    "coordinateFallback": bool(row["coordinate_fallback"]),
                    "coordinatePrecision": row["coordinate_precision"],
                    "locationLabel": precision_label(row["coordinate_precision"], row["coordinate_fallback"]),
                    **venue_report(row["organ_mdvs_id"], self.source_release_version),
                    "activities": [{"label": "Builder association"}],
                },
            }
            for row in rows[:5000]
        ]
        return {
            "mdvsId": mdvs_id, "title": actor["label"], "category": actor["actor_type"],
            "relatedOrganCount": related_count, "bounded": len(rows) > 5000,
            "collection": {"type": "FeatureCollection", "features": features},
        }
