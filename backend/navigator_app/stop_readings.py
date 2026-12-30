"""Bind a catalogue figure to its own account without creating a measurement."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re


CONTRACT = "modavis.stop-readings/v1"
RESTRICTED = frozenset({
    "historical-disagreement", "withheld-summary", "multiple-readings",
    "transposition", "uncorroborated-source",
})
STATUSES = RESTRICTED | {
    "source-match", "reviewed-recount", "qualified-pitch", "historical-match",
    "no-inventory", "divisions-only", "source-labelled", "reviewed-count",
    "unpaired", "historical-alternative", "ambiguous-divisions",
}
INDEX = Path(__file__).with_name("stop_readings_160.json")
EXPECTED = os.environ.get("NAVIGATOR_STOP_READINGS_SHA256")
_HASH = re.compile(r"[0-9a-f]{64}")
_FIELDS = (
    "organ_mdvs_id", "fact_id", "source_record_id", "family", "evidence_sha256",
    "display_value", "normalized_number", "captured_component_count",
    "conflict_state", "support_state", "source_path", "row_sha256",
)


def fingerprint(row, edition):
    values = [row.get(k) for k in _FIELDS]
    for i in (6, 7):
        if values[i] is not None:
            number = int(values[i])
            if number != values[i] or isinstance(values[i], bool):
                return None
            values[i] = number
    raw = json.dumps([edition, *values], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _validate(payload, expected):
    if hashlib.sha256(payload).hexdigest() != expected:
        raise ValueError("Unexpected stop reading digest")
    data = json.loads(payload)
    if data["contract"] != CONTRACT:
        raise ValueError("Unsupported stop reading contract")
    entries, guards = data["readings"], data["restrictedRows"]
    restricted = 0
    for key, (status, account, count, multiple, conflict) in entries.items():
        if not (_HASH.fullmatch(key) and status in STATUSES
                and (account is None or isinstance(account, str))
                and (count is None or (type(count) is int and count >= 0))
                and type(multiple) is bool and type(conflict) is bool):
            raise ValueError("Invalid stop reading")
        restricted += status in RESTRICTED
    if (len(guards) != restricted or guards != sorted(set(guards))
            or not all(_HASH.fullmatch(key) for key in guards)):
        raise ValueError("Invalid summary restrictions")
    return entries, guards


@lru_cache(maxsize=1)
def _load():
    if not EXPECTED:
        return {}, []
    if not _HASH.fullmatch(EXPECTED):
        raise ValueError("Invalid stop reading digest configuration")
    return _validate(INDEX.read_bytes(), EXPECTED)


def metadata():
    entries, _ = _load()
    return {"technicalDigest": EXPECTED or None, "technicalReadings": len(entries)}


def annotate(facts, rows, editions):
    """Match the unmodified source row even if a previous review qualified its value."""
    entries, _ = _load()
    if not entries:
        return
    for fact, row in zip(facts, rows, strict=True):
        if row.get("family") != "stop_total" or fact["id"] != row.get("fact_id"):
            continue
        source = row["source_record_id"]
        edition = editions.get(source)
        if not edition or source != fact.get("sourceRecordId"):
            continue
        reading = entries.get(fingerprint(row, edition))
        if not reading:
            continue
        status, account, reviewed, multiple, prior = reading
        fact["stopReading"] = {
            "status": status, "sourceRecordId": source, "account": account,
            "reported": row.get("normalized_number"),
            "captured": row.get("captured_component_count"), "reviewed": reviewed,
            "multiple": multiple, "priorConflict": prior, "headlineEligible": False,
        }
        if status in RESTRICTED:
            fact["normalizedNumber"] = None
            qualification = fact.get("aggregateQualification")
            if qualification:
                fact["aggregateQualification"] = {
                    **qualification, "headlineEligible": False, "normalizedNumber": None,
                }


def stop_headline(expression):
    """Suppress restricted source rows in list, detail and sorted catalogue queries."""
    _, guards = _load()
    if not guards:
        return expression
    # The complete set is pinned at load time. Only lowercase SHA-256 values pass.
    hashes = ",".join("'" + key + "'" for key in guards)
    return f"case when bool_or(row_sha256 in ({hashes})) then null else {expression} end"
