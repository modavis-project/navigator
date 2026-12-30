"""Optional, source-bound interpretations of positions in printed stop lists."""
from copy import deepcopy
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re


COLUMNS = Path(__file__).with_name("printed_columns_160.json")
ENTRIES = Path(__file__).with_name("printed_entries_160.json")
PINS = tuple(os.environ.get(f"NAVIGATOR_PRINTED_{key}_SHA256", "")
             for key in ("CORE", "COLUMNS", "ENTRIES"))
_DIGEST = re.compile(r"[0-9a-f]{64}")
_TOKEN = re.compile(r"[0-9a-f]{24}")
_LEGENDS = {
    "enclosed", "enclosed-with-choir", "from-earlier-instrument", "heading-only",
    "new-pipes", "pipe-stop", "preparation-only", "unenclosed", "walker-digital",
}


def _token(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def _require(condition):
    if not condition:
        raise ValueError("Invalid printed reading index")


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs))
    return result


def _invalid_number(_):
    raise ValueError("Non-finite number in printed readings")


def _parse(raw):
    return json.loads(raw, object_pairs_hook=_unique, parse_constant=_invalid_number)


def _text(value):
    return isinstance(value, str) and value.isprintable() and bool(value.strip())


def _positive(value):
    return type(value) is int and value > 0


def _reading(original, change):
    """Allow only public display fields. A printed position never authorizes a count."""
    _require(original["role"] == "position" and original["preventDerivation"] is True)
    reason = original["reason"]
    _require(reason in {"column", "symbol", "parallel"})
    field = "division" if reason == "column" else "label"
    _require(_text(original[field]) and set(original) <= {
        "role", "reason", "preventDerivation", "pitch", field, "sourcePipes",
    })
    pitch = original["pitch"]
    _require(_text(pitch) or (pitch is None and reason == "column"))
    if "sourcePipes" in original:
        _require(_positive(original["sourcePipes"]))

    _require(set(change) <= {"division", "label", "realization", "printedColumn"})
    _require(_text(change["division"]))
    if "realization" in change:
        _require(change["realization"] == "prepared_for")
    pos = change["printedColumn"]
    _require(isinstance(pos, dict) and set(pos) <= {"line", "column", "headingLine", "legend", "legendLine",
                          "adjacentColumn", "rankMark"})
    _require(all(_positive(pos[k]) for k in ("line", "column", "headingLine")))
    _require(pos["headingLine"] < pos["line"])
    if "legend" in pos:
        legend = pos["legend"]
        _require(legend in _LEGENDS or re.fullmatch(r"addition-[0-9]{4}-[A-Z][0-9]+", legend))
        _require(_positive(pos["legendLine"]))
        _require((legend == "preparation-only") == ("realization" in change))
    else:
        _require("legendLine" not in pos)
    if "label" in change:
        # A separated cell needs its adjacent boundary and the same prior division.
        _require("legend" not in pos and "realization" not in change)
        _require(change["division"] == original.get("division"))
        label = change["label"]
        _require(_text(label) and label == " ".join(label.split()))
        _require(_positive(pos["adjacentColumn"]) and pos["adjacentColumn"] > pos["column"] + len(label))
        if "rankMark" in pos:
            _require(pos["rankMark"] == "III" and pitch is None)
        else:
            _require(pitch is not None)
    else:
        _require("adjacentColumn" not in pos and "rankMark" not in pos)
    return {**original, **change}


def _subjects(stream, digest):
    """Read the versioned subject array one record at a time."""
    header = stream.readline()
    _require(header == b'{"version":1,"subjects":[\n')
    check = hashlib.sha256(header)
    seen = set()
    more = True
    for line in stream:
        check.update(line)
        if line == b']}\n':
            _require(not more and not stream.read(1) and check.hexdigest() == digest)
            return
        _require(more and line.endswith(b"\n"))
        more = line.endswith(b",\n")
        subject = _parse(line[:-2] if more else line)
        _require(isinstance(subject, list) and len(subject) == 2)
        owner, groups = subject
        _require(_text(owner) and owner not in seen and isinstance(groups, dict))
        seen.add(owner)
        yield owner, groups
    raise ValueError("Incomplete printed entry table")


def _select(groups, columns):
    selected, seen = {}, set()
    for scope, rows in groups.items():
        _require(_TOKEN.fullmatch(scope) and isinstance(rows, list) and rows)
        for row in rows:
            _require(isinstance(row, list) and len(row) == 4)
            suffix, entry, component, original = row
            _require(_TOKEN.fullmatch(suffix) and suffix not in seen)
            _require(_TOKEN.fullmatch(entry) and isinstance(original, dict))
            _require(component is None or _TOKEN.fullmatch(component))
            seen.add(suffix)
            if suffix not in columns:
                continue
            annotation = columns[suffix]
            _require(component is not None and isinstance(annotation, list) and len(annotation) == 2)
            proof, change = annotation
            _require(isinstance(change, dict))
            _require(proof == _token([scope, *row]))
            selected[suffix] = (scope, entry, component, _reading(original, change))
    _require(selected.keys() == columns.keys())
    return selected


@lru_cache(maxsize=1)
def _load():
    if not any(PINS):
        return {}
    if not all(_DIGEST.fullmatch(v) for v in PINS):
        raise ValueError("Expected three SHA-256 pins for printed readings")
    try:
        raw = COLUMNS.read_bytes()
        _require(hashlib.sha256(raw).hexdigest() == PINS[1])
        table = _parse(raw)
        _require(set(table) == {"version", "subjects"} and type(table["version"]) is int and table["version"] == 1)
        columns = table["subjects"]
        _require(isinstance(columns, dict) and columns)
        selected = {}
        with ENTRIES.open("rb") as stream:
            for owner, groups in _subjects(stream, PINS[2]):
                annotations = columns.get(owner, {})
                _require(isinstance(annotations, dict))
                if owner in columns:
                    _require(annotations)
                rows = _select(groups, annotations)
                if rows:
                    selected[owner] = rows
        _require(selected.keys() == columns.keys())
        return selected
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("Cannot verify configured printed readings") from exc


def snapshot(binding):
    if not _load():
        return None
    if binding.get("sourceReleaseVersion") != "1.6.0" or binding.get("publicCoreSha256") != PINS[0]:
        raise ValueError("Printed readings require their reviewed public snapshot")
    return PINS


def candidates(repo, owner):
    subjects = _load()
    if owner not in subjects:
        return {}
    snapshot(repo.snapshot_binding())
    return subjects[owner]


def component(item, selected):
    if not selected:
        return item
    row = selected.get(item["id"][-24:])
    if row and row[2] == _token(item):
        item["reading"] = deepcopy(row[3])
    return item


def describe(description, selected):
    if not selected:
        return
    scope = _token([description["id"], description["revision"], description["sourceRevision"],
                    description["source"]["id"]])
    for group in description["groups"]:
        for item in group["entries"]:
            row = selected.get(item["id"][-24:])
            if row and row[0] == scope and row[1] == _token(item):
                item["reading"] = deepcopy(row[3])
