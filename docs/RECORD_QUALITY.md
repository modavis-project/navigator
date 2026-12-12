# Offline record quality review

Use Navigator's backend environment and a frozen, already uncompressed POD 1.6.0 public core. The command opens SQLite in immutable read-only mode. It never connects to a server, requests source pages, changes the POD or runs automatically.

```sh
.venv/bin/python -B scripts/audit_record_quality.py /path/to/public-core.sqlite --limit 1000
```

This preview checks the release metadata and prints counts by source. Each table contributes the first 1,000 records in identifier order by default. Check `truncatedTables` before comparing totals. These are deterministic samples and cannot establish population rates. The small person life-date table is always checked in full to catch disagreements.

- A builder assertion is unresolved when the actor identifier is null. A missing link alone does not establish a matching person.
- Events with empty date lists count as undated, including events without participant context. Undated specification accounts are source listings or explicitly undated accounts without a sort year. The broader count of accounts without a sort year also covers relative or unparsed descriptions.
- A lifetime warning requires all event dates to be exact and outside an unambiguous recorded birth or death bound, or a separately documented person and source identifier pair matching Navigator's reference checks. An ambiguous native identifier requires the explicit conflicting-targets annotation. The two counts may overlap. Each flagged participant is counted once per occurrence and each affected event once.

To collect evidence, choose a **new directory** on a volume with enough space. Allow time for the complete file checksum, even with a row limit. `--all` requests a full scan.

```sh
.venv/bin/python -B scripts/audit_record_quality.py /path/to/public-core.sqlite --all \
    --output /path/to/new-review --max-candidates 5000
```

The decoded core must match the release descriptor. `summary.json` records scope and counts. `candidates.jsonl` holds at most 5,000 flagged participant occurrences by default, with record identifiers, source paths, row hashes and the reason for review. Check `candidatesOmitted` before treating the file as complete. The cap affects only exported lines. The final `pod-review-index.json` binds both files to the frozen parent. Disregard partial directories without an index.

Review the cited evidence and the event context before proposing a correction in a separate POD candidate. The report never assigns a replacement actor, merges identities or authorizes publication.
