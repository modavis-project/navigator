#!/usr/bin/env python3
"""Inspect a frozen, uncompressed POD 1.6.0 public core without changing it."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing, nullcontext
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from navigator_app.attribution_quality import attribution_review, exact_years, identity_issue, vital_bounds

RELEASE = ROOT / "releases/pod-1.6.0.json"
CONTRACT = "modavis.pod-record-quality-review/v1"
REVIEW_ONLY = {"canonicalWriteAuthorized": False, "publicationAuthorized": False}
METRICS = (
    "builderAssertions", "unresolvedBuilderAssertions", "specificationAccounts",
    "undatedAccounts", "accountsWithoutSortYear", "events", "undatedEvents",
    "participants", "nativeAmbiguities", "outsideLifetime", "flaggedEvents", "flaggedParticipants",
)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified_parent(core):
    release = json.loads(RELEASE.read_bytes())
    files = {f["name"]: f for f in release["files"]}
    expected = files["modavis-pod-1.6.0-public-core.sqlite.gz"]["decodedSha256"]
    if release["version"] != "1.6.0" or digest(core) != expected:
        raise ValueError("The SQLite file does not match the frozen POD 1.6.0 public core")
    return {
        "releaseVersion": "1.6.0", "identityLedgerRelease": "1.5.5", "doi": release["doi"],
        "binding": {
            "sourceReleaseVersion": "1.6.0", "uriPolicyVersion": "2",
            "publicCoreSha256": expected,
            "publicManifestSha256": files["PUBLIC_POSTGRESQL_MANIFEST.json"]["sha256"],
            "identifierLedgerSha256": files["modavis-pod-1.5.5-identifier-ledger.sqlite.gz"]["decodedSha256"],
        },
    }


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
    if (limit is not None and limit < 1) or max_candidates < 1:
        raise ValueError("Limits must be positive")
    core = core.resolve(strict=True)
    before = core.stat()
    if output is not None and output.exists():
        raise FileExistsError(output)
    with closing(sqlite3.connect(core.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.row_factory = sqlite3.Row
        version = db.execute("SELECT value FROM metadata WHERE key='release_version'").fetchone()
        if not version or version[0] != "1.6.0":
            raise ValueError("Expected POD 1.6.0")
        stream = nullcontext()
        if output is not None:
            parent = verified_parent(core)
            output.mkdir(mode=0o700)
            stream = (output / "candidates.jsonl").open("x", encoding="utf-8")
        with stream as candidates:
            summary = scan(db, limit, candidates, max_candidates)
    after = core.stat()
    if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError("Input changed during inspection")
    summary["coreChecksumVerified"] = output is not None
    if output is not None:
        summary.update(contract=CONTRACT, parent=parent)
        with (output / "summary.json").open("x") as f:
            print(json.dumps(summary, indent=2, sort_keys=True), file=f)
        batch = {
            "kind": "record-quality", "contract": CONTRACT, "state": "collected_pending_editorial_review",
            "receipts": [{"path": name, "sha256": digest(output / name)}
                         for name in ("summary.json", "candidates.jsonl")],
        }
        # Write the index last so a partial run never looks like a complete intake.
        index = {"contract": "modavis.pod-review-intake/v1", "parent": parent, "batches": [batch], **REVIEW_ONLY}
        with (output / "pod-review-index.json").open("x") as f:
            print(json.dumps(index, indent=2, sort_keys=True), file=f)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("core", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--limit", type=int, default=1000, help="first N rows per table (default 1000)")
    group.add_argument("--all", action="store_true", help="inspect all rows")
    parser.add_argument("--output", type=Path, help="verify the entire file and write a review batch to a new directory")
    parser.add_argument("--max-candidates", type=int, default=5000, help="maximum exported participants (default 5000)")
    args = parser.parse_args()
    try:
        summary = audit(args.core, limit=None if args.all else args.limit,
                        output=args.output, max_candidates=args.max_candidates)
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
