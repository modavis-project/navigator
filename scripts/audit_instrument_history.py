#!/usr/bin/env python3
"""Collect review leads about historical organs from a frozen POD 1.6.0 public core."""
from collections import Counter, defaultdict
from itertools import zip_longest
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))
from pod_audit import RELEASE, REVIEW_ONLY, run_audit, run_cli
from navigator_app.venue_evidence import HISTORY_DIGEST, INSTRUMENT_REPORTS, VERIFIED_ON

CONTRACT = "modavis.pod-instrument-history-review/v1"

# Search cues only. A fire at the church, a replaced stop, a rebuild, or a
# predecessor mentioned in the same catalogue entry cannot establish survival.
def patterns(terms):
    return {key: re.compile(r"\b(?:" + expr + r")\b", re.I) for key, expr in terms.items()}


CUES = patterns({
    "destruction": r"destr(?:oy|uction|uit|uíd|uid)\w*|zerstör\w*|vernicht\w*|verwoest\w*|détruit\w*|distrut\w*|zniszcz\w*",
    "fire": r"fire|burn(?:ed|t)|brand|verbrann\w*|ausgebrannt|verbrand\w*|incendi\w*|brûl\w*|pożar\w*",
    "loss": r"loss|lost|verloren\w*|verlust|verschollen|perdu\w*|verdwenen|utracon\w*",
    "relocation": r"transfer\w*|relocat\w*|moved|versetz\w*|umsetz\w*|umgesetzt|verlegt|verplaats\w*|overgeplaatst|transfér\w*|déplac\w*|traslad\w*|trasfer\w*|przenies\w*",
    "replacement": r"replac\w*|ersatz\w*|ersetz\w*|vervang\w*|remplac\w*|sostitu\w*|sustitu\w*|zastąp\w*",
    "dismantling": r"dismantl\w*|demol\w*|removal|removed|abbau\w*|abgebaut|abbruch|abgebrochen|demont\w*|abgebouwd|afgebroken|démont\w*|smont\w*|zdemont\w*",
    "restoration": r"restor\w*|restaur\w*|gerestaureerd|odrestaurow\w*",
    "reconstruction": r"reconstru\w*|rekonstru\w*|reconstit\w*|ricostru\w*|gereconstrueerd",
})
CAUTIONS = patterns({
    "component": r"pipes?|pipework|case|bellows|console|windchest\w*|stops?|\w*pfeifen?|gehäuse|prospekt|register\w*|spieltisch|pijpen|kas|tuyaux|buffet|piszczał\w*",
    "partial": r"part(?:ly|ial\w*|s)?|teil\w*|gedeeltelijk|partiel\w*|parzial\w*|części\w*",
    "predecessor": r"predecessor\w*|(?:old|former|earlier|previous) (?:organ|instrument)|vorgänger\w*|alte[nrs]? orgel|vorläufer\w*|voorganger\w*|oude orgel|ancien\w* orgue|poprzedni\w*",
    "venue": r"church|chapel|cathedral|\w*kirche|dom|kerk|église|cathédrale|kościół",
    "negation": r"never|not|no|nicht|nie|kein\w*|niet|geen|pas|jamais|non",
    "uncertain": r"possibly|probably|unknown|uncertain|vermutlich|wohl|vielleicht|onbekend|mogelijk|probablement|peut-être|forse|prawdopodobnie",
})

# Each cursor walks its own primary key. A second account of the same event is
# a separate occurrence, never an additional count of instruments.
EVENT_COLUMNS = """
    e.event_id, e.organ_mdvs_id, e.source_record_id, e.source_key, e.date_values_json,
    e.controlled_event_type, e.source_event_type, e.mapping_kind, e.source_only,
    e.interpretation_scope, e.evidence_sha256, e.row_sha256 AS event_hash,
    s.source_revision_sha256, s.row_sha256 AS membership_hash
"""
MEMBERSHIP = """
    LEFT JOIN source_membership s ON s.source_record_id=e.source_record_id
                                AND s.organ_mdvs_id=e.organ_mdvs_id
"""
QUERIES = {
    "events": f"""
        SELECT {EVENT_COLUMNS}, i.narrative, i.row_sha256 AS interpretation_hash,
               i.interpretation_sha256
        FROM documented_event e {MEMBERSHIP}
        LEFT JOIN documented_event_interpretation i ON i.event_id=e.event_id
        ORDER BY e.event_id""",
    "representations": f"""
        SELECT {EVENT_COLUMNS}, r.representation_id, r.evidence_json, r.row_sha256 AS representation_hash
        FROM documented_event_representation r JOIN documented_event e ON e.event_id=r.event_id
        {MEMBERSHIP} ORDER BY r.representation_id""",
    "relocations": """
        SELECT r.activity_id, r.event_id, r.organ_mdvs_id, r.source_record_id, r.payload_json,
               r.row_sha256 AS relocation_hash, s.source_key, s.source_revision_sha256,
               s.row_sha256 AS membership_hash, e.row_sha256 AS event_hash, e.evidence_sha256
        FROM relocation_evidence r
        LEFT JOIN documented_event e ON e.event_id=r.event_id AND e.organ_mdvs_id=r.organ_mdvs_id
                                     AND e.source_record_id=r.source_record_id
        LEFT JOIN source_membership s ON s.source_record_id=r.source_record_id
                                     AND s.organ_mdvs_id=r.organ_mdvs_id
        ORDER BY r.activity_id""",
}


def excerpt(text, start):
    """Keep enough verbatim context to locate a hit without copying a long account."""
    offset = max(0, start - 120)
    return {"text": text[offset:offset+400], "offset": offset, "length": len(text)}


def inspect_row(table, row):
    organ_id, event_id = row["organ_mdvs_id"], row["event_id"]
    reports = INSTRUMENT_REPORTS.get(organ_id.removeprefix("MDVS:ENTY:"), ())
    details, fields, hits, flags = {}, {}, {}, set()
    if table == "relocations":
        key = row["activity_id"]
        movement = json.loads(row["payload_json"])
        hits["relocationEvidence"] = ["relocation"]
        fields["evidenceSummary"] = movement.get("evidenceSummary")
        details = {"activityId": key, "relocationRowSha256": row["relocation_hash"],
                   "evidenceId": movement.get("evidenceId"), "movementStatus": movement.get("status")}
        for role in ("origin", "destination"):
            endpoint = movement.get(role) or {}
            details[role] = {k: endpoint.get(k) for k in ("placeId", "label", "coordinatePrecision", "sourcePath")}
            if not endpoint.get("label"):
                flags.add(role + "Missing")
        if not row["event_hash"] or movement.get("eventMdvsId", event_id) != event_id:
            flags.add("checkEventLink")
    elif table == "representations":
        key = row["representation_id"]
        fragment = json.loads(row["evidence_json"])
        fields["wording"] = fragment.get("wording")
        details = {"representationId": key, "representationRowSha256": row["representation_hash"],
                   "fragmentSha256": fragment.get("fragmentSha256"), "sourcePath": fragment.get("sourcePath")}
    else:
        key = event_id
        fields = {"controlledEventType": row["controlled_event_type"], "sourceEventType": row["source_event_type"],
                  "narrative": row["narrative"]}
        details = {"interpretationRowSha256": row["interpretation_hash"],
                   "interpretationSha256": row["interpretation_sha256"]}
    for field, text in fields.items():
        if not text:
            continue
        normalized = text.replace("_", " ")
        matches = {cue: m.start() for cue, pattern in CUES.items() if (m := pattern.search(normalized))}
        if matches:
            hits[field] = sorted(matches)
        flags.update(k for k, pattern in CAUTIONS.items() if pattern.search(normalized))
        if "?" in text:
            flags.add("uncertain")
        if field not in ("sourceEventType", "controlledEventType"):
            details[field] = excerpt(text, min(matches.values(), default=0))
    # A contextual reference can indicate a predecessor or a contradicting
    # chronology. It must remain distinct from an event attributed to this organ.
    eligible = reports if row["event_hash"] and "checkEventLink" not in flags else ()
    linked = [r for r in eligible if r.get("eventId") == event_id]
    context = [r for r in eligible if event_id in r.get("contextEventIds", ())]
    if not hits and not (table == "events" and (linked or context)):
        return None
    references = []
    for report in linked + context:
        if report["scope"] in ("component", "predecessor"):
            flags.add(report["scope"])
        references.append({k: report[k] for k in ("id", "url", "scope", "relatedOrganId") if k in report})
    if table != "relocations":
        details.update(sourceEventType=row["source_event_type"], controlledEventType=row["controlled_event_type"],
                       sourceOnly=bool(row["source_only"]), mappingKind=row["mapping_kind"],
                       interpretationScope=row["interpretation_scope"], dates=json.loads(row["date_values_json"]))
    return {
        "occurrenceId": f"{table}/{key}", "table": table, "organId": organ_id, "eventId": event_id,
        "sourceRecordId": row["source_record_id"], "sourceKey": row["source_key"],
        "sourceRevisionSha256": row["source_revision_sha256"], "membershipRowSha256": row["membership_hash"],
        "eventRowSha256": row["event_hash"], "evidenceSha256": row["evidence_sha256"], **details,
        "review": {"cuesByField": hits, "cautions": sorted(flags), "requiresEditorialReview": True,
                   "organReportIds": [r["id"] for r in reports], "eventReportIds": [r["id"] for r in linked],
                   "contextReportIds": [r["id"] for r in context], "references": references},
        **REVIEW_ONLY,
    }


def scan(db, limit, candidates, max_candidates):
    metrics = [name + suffix for name in QUERIES for suffix in ("", "Flagged")] + ["eventReportMatches", "contextReportMatches"]
    by_source = defaultdict(lambda: Counter(dict.fromkeys(metrics, 0)))
    truncated = []

    def leads(table, sql):
        for offset, row in enumerate(db.execute(sql + " LIMIT ?", (-1 if limit is None else limit + 1,))):
            if offset == limit:
                truncated.append(table)
                break
            counts = by_source[row["source_key"] or "unknown"]
            counts[table] += 1
            if item := inspect_row(table, row):
                counts[table + "Flagged"] += 1
                if table == "events" and item["review"]["eventReportIds"]:
                    counts["eventReportMatches"] += 1
                if table == "events" and item["review"]["contextReportIds"]:
                    counts["contextReportMatches"] += 1
                yield item

    # Interleave streams so a long event list cannot exhaust the export cap
    # before the first source fragment or movement is seen.
    written = 0
    for group in zip_longest(*(leads(table, sql) for table, sql in QUERIES.items())):
        for item in group:
            if item and candidates and written < max_candidates:
                candidates.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")
                written += 1
    totals = Counter(dict.fromkeys(metrics, 0))
    for counts in by_source.values():
        totals.update(counts)
    return {
        "releaseVersion": "1.6.0", "limitPerTable": limit,
        "truncatedTables": [table for table in QUERIES if table in truncated],
        "historySha256": HISTORY_DIGEST, "historyVerifiedOn": VERIFIED_ON,
        "bySource": dict(by_source), "totals": totals, "candidatesWritten": written,
        "candidatesOmitted": sum(totals[t + "Flagged"] for t in QUERIES) - written, **REVIEW_ONLY,
    }


def audit(core, *, limit=1000, output=None, max_candidates=5000):
    return run_audit(core, limit=limit, output=output, max_candidates=max_candidates,
                     descriptor=RELEASE, contract=CONTRACT, kind="instrument-history", scan=scan)


if __name__ == "__main__":
    run_cli(audit, __doc__)
