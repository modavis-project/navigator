"""Read-only, release-bound review batches for Navigator's offline audits."""
import argparse
from contextlib import closing, nullcontext
import hashlib
import json
from pathlib import Path
import sqlite3

RELEASE = Path(__file__).resolve().parents[1] / "releases/pod-1.6.0.json"
REVIEW_ONLY = {"canonicalWriteAuthorized": False, "publicationAuthorized": False}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified_parent(core, descriptor):
    release = json.loads(descriptor.read_bytes())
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


def run_audit(core, *, limit, output, max_candidates, descriptor, contract, kind, scan):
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
            parent = verified_parent(core, descriptor)
            output.mkdir(mode=0o700)
            stream = (output / "candidates.jsonl").open("x", encoding="utf-8")
        with stream as candidates:
            summary = scan(db, limit, candidates, max_candidates)
    after = core.stat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError("Input changed during inspection")
    summary["coreChecksumVerified"] = output is not None
    if output is not None:
        summary.update(contract=contract, parent=parent)
        with (output / "summary.json").open("x") as f:
            print(json.dumps(summary, indent=2, sort_keys=True), file=f)
        batch = {
            "kind": kind, "contract": contract, "state": "collected_pending_editorial_review",
            "receipts": [{"path": name, "sha256": digest(output / name)}
                         for name in ("summary.json", "candidates.jsonl")],
        }
        # Write the index last so a partial run never looks like a complete intake.
        index = {"contract": "modavis.pod-review-intake/v1", "parent": parent, "batches": [batch], **REVIEW_ONLY}
        with (output / "pod-review-index.json").open("x") as f:
            print(json.dumps(index, indent=2, sort_keys=True), file=f)
    return summary


def run_cli(audit, description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("core", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--limit", type=int, default=1000, help="first N rows per table (default 1000)")
    group.add_argument("--all", action="store_true", help="inspect all rows")
    parser.add_argument("--output", type=Path, help="verify the entire file and write a review batch to a new directory")
    parser.add_argument("--max-candidates", type=int, default=5000, help="maximum exported candidates (default 5000)")
    args = parser.parse_args()
    try:
        summary = audit(args.core, limit=None if args.all else args.limit,
                        output=args.output, max_candidates=args.max_candidates)
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(summary, indent=2, sort_keys=True))
