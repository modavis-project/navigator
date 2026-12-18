"""Supplementary instrument history. Neither a venue nor an event establishes survival."""

from copy import deepcopy
from hashlib import sha256
import json

from .instrument_history import INSTRUMENT_REPORTS, VERIFIED_ON
from .research_selection_snapshot import MapSnapshotUnavailable


# Preserve the meaning of bookmarked location_state selections and their complements.
_ORIGINAL_REPORTS = ("FTJR-30J3-3", "2HG3-YJ9G-G", "35YK-7Z8N-N", "0E6S-R2YB-B", "F2KC-DRCJ-J", "P8ED-SCWS-S")
HISTORICAL_STATUSES = (
    "reported", "unreported", "destruction", "loss", "partial_loss", "relocation",
    "replacement", "dismantling", "restoration", "reconstruction",
)
HISTORY_DIGEST = sha256(json.dumps(
    ["instrument-history/v1", VERIFIED_ON, INSTRUMENT_REPORTS], sort_keys=True, separators=(",", ":")
).encode()).hexdigest()


def reported_organ_ids(version):
    return tuple("MDVS:ENTY:" + token for token in _ORIGINAL_REPORTS) if version == "1.6.0" else ()


def parse_historical_status(args, *, version=None):
    """The supplementary register has its own lifecycle, independent of the POD."""
    status = args.get("historical_status")
    if hasattr(args, "getlist") and any(len(args.getlist(key)) > 1 for key in ("historical_status", "history_sha256")):
        raise ValueError("Choose one historical status and register version.")
    if "historical_status" in args and (status not in HISTORICAL_STATUSES or version not in {None, "1.6.0"}):
        raise ValueError("Unsupported historical status for this release.")
    if "history_sha256" in args:
        if not status:
            raise ValueError("A historical register version requires a status filter.")
        if args["history_sha256"] != HISTORY_DIGEST:
            raise MapSnapshotUnavailable()
    return status


def historical_status_ids(version, status):
    """IDs for a membership test. Callers negate that test for 'unreported'."""
    if version != "1.6.0" or status not in HISTORICAL_STATUSES:
        return ()
    scope = "component" if status == "partial_loss" else "instrument"
    return tuple(
        "MDVS:ENTY:" + token for token, reports in INSTRUMENT_REPORTS.items()
        if status in ("reported", "unreported")
        or any(report["kind"] == status and report["scope"] == scope for report in reports)
    )


def venue_report(identifier, version, *, event_id=None):
    if version != "1.6.0" or not identifier:
        return {}
    reports = INSTRUMENT_REPORTS.get(identifier.removeprefix("MDVS:ENTY:"))
    if reports and event_id is not None:
        reports = [
            report for report in reports
            if report.get("eventId") == event_id or event_id in report.get("contextEventIds", ())
        ]
    if not reports:
        return {}
    # The short summary remains available to older clients. It is not a present condition.
    primary = reports[0]
    return {"venueReport": {
        "basis": "external_reference",
        **{key: primary[key] for key in ("kind", "year", "scope", "url")},
        "reports": [
            dict(deepcopy(report), confidence="verified", verifiedOn=VERIFIED_ON)
            for report in reports
        ],
    }}


def precision_label(precision, fallback=False):
    if precision == "source_grid_cell":
        return "Source-grid position"
    if fallback or precision == "locality":
        return "Approximate locality"
    if precision in ("venue", "exact_venue"):
        return "Documented venue"
    return "Recorded position"
