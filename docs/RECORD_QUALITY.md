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

## Historical instrument status

The supplementary register in `backend/navigator_app/instrument_history.py` is scoped to the source release and the canonical instrument identifier. Each entry describes one documented change with its own date or interval, subject, publisher, URL and bilingual interpretation. A source may corroborate a POD event, contradict its scope or supply an event that the POD omits. Keep the original assertion in the timeline in each case.

Check the subject first. Distinguish the instrument from its case, pipes, building, predecessor and successor. Check the history against the source record and a reference that identifies this instrument. A newly built organ at the same church receives its own record. Retain the old venue as evidence when an instrument has moved. The historical geography date selects a boundary and does not by itself date a report or establish the instrument’s position at that time.

To look for candidates in an existing frozen core, run the bounded audit offline.

```sh
.venv/bin/python -B scripts/audit_instrument_history.py /path/to/public-core.sqlite --limit 1000
```

The audit examines event classifications, interpretation text, source fragments and transfer evidence in three independently bounded streams. Several hits can describe the same event. Review negation, uncertainty, component wording, venue references, transfer endpoints and earlier instruments in context. A matched term alone cannot supply a historical status. The output distinguishes direct event references from contextual links. The same checksum, output directory and maximum candidate options as above apply. A checksum-bound review batch remains pending editorial review.

Before extending the register, record the POD parent and source hashes, evidence locator, decision, conflicting claims and negative controls in a separate review batch. Retain stable report IDs. Use `eventId` for direct links and `contextEventIds` for other relevant source assertions. Use `relatedOrganId` only for an identified instrument. Keep the original six bookmarked location filters stable. Verify affected instruments, successors, co-located instruments, map and catalogue filters and all export profiles. The supplementary register has its own checksum. Changes to a selection made with an earlier checksum require a fresh selection.

## Stop totals and captured lists

A technical fact can carry a `stopReading` when the organ, source record, edition and original row match the reviewed input. The account identifier limits the note to the corresponding main description. A note with no account stays on the source fact. Alternative descriptions keep their own evidence.

The catalogue number is `reported`. The original entry count is `captured`. The count of positions after a review is `reviewed`. When the list is unavailable, the absence of rows cannot establish zero stops. Reclassifying an accessory may change a count of positions without changing the historical instrument. A match between two catalogues does not establish that their evidence is independent.

A reading has `headlineEligible: false`. It cannot supply a new headline or replace a missing observation. An existing source figure may still appear under the normal catalogue rules. A restricted figure keeps its source wording and drops out of numeric summaries and sorting. Previous disagreements remain traceable.

### Configuring a reviewed collection

The reader works without an index. To enable the optional layer, install a separately reviewed `stop_readings_160.json` alongside `navigator_app/stop_readings.py`, pin its SHA-256 with `NAVIGATOR_STOP_READINGS_SHA256` and restart the service. An unset or empty variable disables the index. Use 64 lowercase hexadecimal characters for an enabled index. A malformed pin, missing file or digest mismatch prevents a verified reader from issuing a snapshot. Restart every worker after a change. The validated digest changes both the browser snapshot and the key for prebuilt catalogue pages. Regenerate the release bootstrap and first pages against the restarted service.

The index uses the `modavis.stop-readings/v1` contract. Its `readings` object maps the result of `fingerprint(row, edition)` to an array of status, account ID or null, reviewed positions or null, a multiple-account flag and a prior-disagreement flag. The sorted `restrictedRows` array contains each restricted source row digest once. Generate both from the same review. Never put source documents, editorial notes or private identifiers in that file. For a minimal example, see [the reader tests](../backend/tests/test_stop_readings.py).

### Optional printed columns

A stop list can have several printed columns. A capture can join the start of one stop name to a figure from the next column or assign a marker to the wrong heading. When the evidence identifies the cell, the specification bundle and the corresponding account entry can each carry a separate `reading`. The original entry, its identifier and the source wording remain available. Look for the printed reading beside the captured entry and open its details for the line, column, division heading and any legend.

A reading has `role: "position"` and `preventDerivation: true`. A printed position alone cannot establish installation, a pipe quantity or a total. A neighboring figure may survive in `sourcePipes` for context. The interface keeps those figures out of calculated component summaries. A rank mark remains distinct from pitch. This optional layer leaves catalogue totals, searches of the server catalogue and source exports unchanged.

For POD 1.6.0 the two files below must come from the same reviewed edition. Neither file ships with the repository or image. Mount the files read-only alongside `navigator_app/printed_readings.py` and supply the three lowercase SHA-256 digests to the backend.

| Environment variable | Reviewed input |
|---|---|
| `NAVIGATOR_PRINTED_CORE_SHA256` | Public core digest in the verified database snapshot |
| `NAVIGATOR_PRINTED_COLUMNS_SHA256` | `printed_columns_160.json` |
| `NAVIGATOR_PRINTED_ENTRIES_SHA256` | `printed_entries_160.json` |

Leave all three values unset or empty to disable the layer. Partial configuration, a different core, unreadable files, invalid digests or unbound annotations prevent startup. Restart all workers and rebuild the release bootstrap and first pages after changing the pins. Both tables contribute to the browser and catalogue snapshot keys.

The entries file starts with `{"version":1,"subjects":[` on its own line. Each subsequent subject occupies one line with a comma between subjects. The final line is `]}`. Use UTF-8 with LF endings. A subject pairs an instrument identifier with an object mapping account signatures to rows. A row is `[idSuffix, entrySignature, componentSignature, originalReading]`. The suffix is a lookup hint only. The reader checks the full public object separately on each endpoint. The account signature binds the description ID, revision, source revision and source record ID in that order.

The column index is a version 1 object. Its `subjects` map selects instruments and maps their entry suffixes to `[rowSignature, interpretation]`. The row signature binds the account signature followed by all four row elements. Signatures use the first 24 lowercase hexadecimal digits of SHA-256 over compact, sorted-key, UTF-8 JSON. They check correspondence within the pinned files. The full file digests still require independent review. The [synthetic test](../backend/tests/test_printed_readings.py) demonstrates the formats, changed-account checks and restrictions.
