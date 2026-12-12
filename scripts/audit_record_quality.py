#!/usr/bin/env python3
"""Inspect a frozen, uncompressed POD 1.6.0 public core without changing it."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))
from pod_audit import RELEASE, REVIEW_ONLY, digest, run_audit, run_cli
from navigator_app.attribution_quality import attribution_review, exact_years, identity_issue, vital_bounds

CONTRACT = "modavis.pod-record-quality-review/v1"
METRICS = (
    "builderAssertions", "unresolvedBuilderAssertions", "specificationAccounts",
    "undatedAccounts", "accountsWithoutSortYear", "events", "undatedEvents",
    "participants", "nativeAmbiguities", "outsideLifetime", "flaggedEvents", "flaggedParticipants",
)


def inspect_event(event, bounds, counts):
    dates = json.loads(event["date_values_json"])
    participants = json.loads(event["participants_json"] or "[]")
    counts["events"] += 1
    counts["undatedEvents"] += not dates
    counts["participants"] += len(participants)
    flagged = False
    for index, person in enumerate(participants):
        actor = person.get("targetId") or person.get("mdvsId")
        # An exact lifetime conflict and an ambiguous source key can coexist.
        ambiguous = identity_issue(person, []) == "conflicting_canonical_targets"
        review = attribution_review(person, dates, bounds.get(actor))
        if not review:
            continue
        counts["nativeAmbiguities"] += ambiguous
        counts["outsideLifetime"] += review["issue"] == "outside_person_lifetime"
        counts["flaggedEvents"] += not flagged
        flagged = True
        counts["flaggedParticipants"] += 1
        native = person.get("sourceNativeEvidence") or {}
        yield {
            "occurrenceId": f"{event['event_id']}#participant-{index}",
            "organId": event["organ_mdvs_id"], "eventId": event["event_id"], "actorId": actor,
            "sourceRecordId": event["source_record_id"], "sourceKey": event["source_key"],
            "eventRowSha256": event["row_sha256"], "contextRowSha256": event["context_hash"],
            "sourcePath": person.get("evidencePath") or native.get("sourcePath"),
            "sourceRevisionSha256": native.get("sourceRevisionSha256"),
            "evidenceSha256": person.get("evidenceSha256") or event["evidence_sha256"],
            "nativeBuilderId": (native.get("nativeBuilder") or {}).get("nativeId"),
            "role": person.get("role"), "exactEventYears": exact_years(dates),
            "nativeAmbiguity": ambiguous, "review": review, **REVIEW_ONLY,
        }


def scan(db, limit, candidates, max_candidates):
    by_source = defaultdict(lambda: Counter(dict.fromkeys(METRICS, 0)))
    truncated = []

    def rows(name, sql):
        for offset, row in enumerate(db.execute(sql + " LIMIT ?", (-1 if limit is None else limit + 1,))):
            if offset == limit:
                truncated.append(name)
                break
            yield row, by_source[row["source_key"] or "unknown"]

    # Never sample a person's vital dates, as omitted disagreements could turn
    # an uncertain life date into a seemingly exact one.
    bounds = vital_bounds(dict(r) for r in db.execute("""
        SELECT t.actor_mdvs_id, t.anchor_code, t.raw_expression, t.start_year, t.end_year
        FROM actor_temporal_assertion t JOIN actor a ON a.mdvs_id=t.actor_mdvs_id
        WHERE a.actor_type='person' AND t.anchor_code IN ('anchetype:birth','anchetype:death')
    """))
    for row, counts in rows("builders", """
        SELECT source_key,actor_mdvs_id FROM organ_builder_assertion ORDER BY assertion_id
    """):
        counts["builderAssertions"] += 1
        counts["unresolvedBuilderAssertions"] += row["actor_mdvs_id"] is None
    for row, counts in rows("accounts", """
        SELECT s.source_key,d.time_kind,d.sort_year FROM specification_description d
        LEFT JOIN source_membership s USING(source_record_id) ORDER BY d.description_id
    """):
        counts["specificationAccounts"] += 1
        counts["accountsWithoutSortYear"] += row["sort_year"] is None
        counts["undatedAccounts"] += row["sort_year"] is None and row["time_kind"] in ("source_listing", "undated")
    written = 0
    for event, counts in rows("events", """
        SELECT e.event_id,e.organ_mdvs_id,e.source_key,e.source_record_id,e.date_values_json,
               e.evidence_sha256,e.row_sha256,c.participants_json,c.row_sha256 AS context_hash
        FROM documented_event e LEFT JOIN documented_event_context c USING(event_id) ORDER BY e.event_id
    """):
        for item in inspect_event(event, bounds, counts):
            if candidates and written < max_candidates:
                candidates.write(json.dumps(item, sort_keys=True) + "\n")
                written += 1
    totals = Counter(dict.fromkeys(METRICS, 0))
    for counts in by_source.values():
        totals.update(counts)
    return {
        "releaseVersion": "1.6.0", "limitPerTable": limit, "truncatedTables": truncated,
        "bySource": dict(by_source), "totals": totals, "candidatesWritten": written,
        "candidatesOmitted": totals["flaggedParticipants"] - written, **REVIEW_ONLY,
    }


def audit(core, *, limit=1000, output=None, max_candidates=5000):
    return run_audit(core, limit=limit, output=output, max_candidates=max_candidates,
                     descriptor=RELEASE, contract=CONTRACT, kind="record-quality", scan=scan)


if __name__ == "__main__":
    run_cli(audit, __doc__)
