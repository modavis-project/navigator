"""Synthetic source entries only. Never require operator-supplied catalogues."""
from contextlib import nullcontext
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from navigator_app import printed_readings as printed, public_repository
from navigator_app.catalogue_first_page import catalogue_snapshot
from navigator_app.config import Settings
from navigator_app.public_read_cache import public_read_snapshot
from navigator_app.public_specifications import CONTRACT

OWNER = "test-instrument"
BINDING = {"sourceReleaseVersion": "1.6.0", "publicCoreSha256": "1" * 64, "publicManifestSha256": "2" * 64}
SUFFIX = "a" * 24
ORIGINAL = {"role": "position", "reason": "column", "division": "Upper", "pitch": "8",
            "sourcePipes": 12, "preventDerivation": True}
CHANGE = {"division": "Upper", "label": "Flute",
          "printedColumn": {"line": 6, "column": 4, "headingLine": 2, "adjacentColumn": 25}}


@pytest.fixture(autouse=True)
def reset(monkeypatch, tmp_path):
    printed._load.cache_clear()
    monkeypatch.setattr(printed, "PINS", ("", "", ""))
    monkeypatch.setattr(printed, "COLUMNS", tmp_path / "columns.json")
    monkeypatch.setattr(printed, "ENTRIES", tmp_path / "entries.json")
    yield
    printed._load.cache_clear()


def token(value):
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(text.encode()).hexdigest()[:24]


def install(monkeypatch, *, entry=None, item=None, change=CHANGE, original=ORIGINAL,
            rewrite=lambda row: row, scope=None):
    account = scope or token(["main", "revision", "edition", "book"])
    row = [SUFFIX, token(entry), token(item), original]
    columns = {OWNER: {SUFFIX: [token([account, *row]), change]}}
    index = json.dumps({"version": 1, "subjects": columns}).encode()
    line = json.dumps([OWNER, {account: [row]}]).encode()
    data = b'{"version":1,"subjects":[\n' + rewrite(line) + b'\n]}\n'
    printed.COLUMNS.write_bytes(index)
    printed.ENTRIES.write_bytes(data)
    pins = (BINDING["publicCoreSha256"], sha256(index).hexdigest(), sha256(data).hexdigest())
    monkeypatch.setattr(printed, "PINS", pins)
    printed._load.cache_clear()
    return pins


class Connection:
    label = "Flute 12"

    def execute(self, sql, params):
        if ".specification_description d" in sql:
            self.data = [{
                "description_id": "main", "description_kind": "main", "period_label": None,
                "source_heading": "Sample", "time_kind": "source_listing", "time_relation": "unspecified",
                "sort_year": None, "subject_kind": "record_context", "realization": "reported",
                "coverage": "structured_stops", "state_ref": None, "description_revision": "revision",
                "source_revision": "edition", "source_paths_json": "[]", "normalization_profile": None,
                "stop_count": 1, "component_count": 1, "source_record_id": "book",
                "source_key": "Survey", "source_url": None,
            }]
        elif ".specification_component" in sql:
            self.data = [{
                "component_id": "stop:" + SUFFIX, "component_type": "stop", "source_record_id": "book",
                "label": self.label, "division_label": "Upper", "pitch_label": "12",
                "detail_json": "{}", "source_path": "rows[0]",
            }]
        elif "from " in sql and ".source_membership" in sql and ".technical_fact" not in sql:
            self.data = [{"source_record_id": "book", "source_key": "Survey", "source_url": None}]
        else:
            assert ".technical_fact" in sql or ".organ_temperament_assertion" in sql
            self.data = []
        return self

    def fetchone(self):
        return self.data[0]

    def fetchall(self):
        return self.data


def test_bundle_and_description_preserve_originals(monkeypatch):
    conn = Connection()
    monkeypatch.setattr(public_repository, "connect", lambda settings: nullcontext(conn))
    repo = public_repository.PublicReleaseRepository(Settings())
    repo._metadata_cache = {"specification_description_contract": CONTRACT}
    repo._resolve_organ_mdvs_id = lambda identifier: (identifier, None)
    repo._tuning_systems = lambda: []
    repo.snapshot_binding = lambda: BINDING

    def description(owner=OWNER):
        return repo.get_organ_specification_description(owner, "main")

    def bundle(owner=OWNER):
        return repo.get_organ_specification_bundle(owner)

    def component(payload):
        return payload["componentHierarchy"][0]["items"][0]

    def entry(payload):
        return payload["groups"][0]["entries"][0]

    baseline = description()
    original = bundle()
    assert "reading" not in entry(baseline) and "reading" not in component(original)
    install(monkeypatch, entry=entry(baseline), item=component(original))
    updated = description()
    annotated = bundle()
    expected = {**ORIGINAL, **CHANGE}
    assert entry(updated).pop("reading") == expected
    assert updated == baseline
    for group in (annotated, annotated["sourceSpecifications"][0]):
        assert component(group).pop("reading") == expected
        assert group["specification"]["stops"][0].pop("reading") == expected
    assert annotated == original
    assert "reading" not in component(bundle("other"))
    assert "reading" not in entry(description("other"))
    conn.label = "Different wording"
    assert "reading" not in component(bundle())
    assert "reading" not in entry(description())


def test_complete_entry_and_source_scope_must_match(monkeypatch):
    item = {"id": "stop:" + SUFFIX, "label": "Flute 12"}
    install(monkeypatch, entry=item, item=item)
    selected = printed._load()[OWNER]
    before = {"id": "main", "source": {"id": "book"}, "revision": "revision",
              "sourceRevision": "edition", "groups": [{"entries": [item]}]}
    for field in ("id", "revision", "sourceRevision", "source"):
        changed = deepcopy(before)
        changed[field] = {"id": "other"} if field == "source" else "other"
        printed.describe(changed, selected)
        assert "reading" not in changed["groups"][0]["entries"][0]
    for changed in ({**item, "id": "other:" + SUFFIX}, {**item, "label": "Other"}):
        assert "reading" not in printed.component(changed, selected)
    printed.component(dict(item), selected)["reading"]["printedColumn"]["line"] = 100
    assert printed.component(dict(item), selected)["reading"]["printedColumn"]["line"] == 6


def test_optional_snapshot_and_catalogue_cache(monkeypatch):
    def snapshots():
        reader = public_read_snapshot(BINDING, Settings())
        return reader, catalogue_snapshot(BINDING, reader=reader)

    baseline = snapshots()
    assert printed.snapshot({}) is None
    assert not printed.candidates(object(), OWNER)
    first = install(monkeypatch)
    assert printed.snapshot(BINDING) == first
    one = snapshots()
    assert one == snapshots()
    install(monkeypatch, change={**CHANGE, "label": "Flauto"})
    two = snapshots()
    install(monkeypatch, original={**ORIGINAL, "pitch": "4"})
    three = snapshots()
    assert all(len(set(values)) == 4 for values in zip(baseline, one, two, three))
    for other in ({}, {**BINDING, "sourceReleaseVersion": "other"}, {**BINDING, "publicCoreSha256": "0"*64}):
        with pytest.raises(ValueError):
            public_read_snapshot(other, Settings())


@pytest.mark.parametrize("pins", [("", "", "f" * 64), ("1" * 64, "x" * 64, "a" * 64),
                                  ("1" * 64, "b" * 64, "a" * 64)])
def test_bad_pins_and_missing_files_fail_at_startup(monkeypatch, pins):
    monkeypatch.setattr(printed, "PINS", pins)
    with pytest.raises(ValueError):
        public_read_snapshot(BINDING, Settings())


@pytest.mark.parametrize("table", ["ENTRIES", "COLUMNS"])
def test_digest_mismatch(monkeypatch, table):
    install(monkeypatch)
    f = getattr(printed, table)
    f.write_bytes(f.read_bytes() + b" ")
    with pytest.raises(ValueError):
        printed.snapshot(BINDING)


@pytest.mark.parametrize("rewrite", [
    lambda line: line + b",\n" + line,
    lambda line: line.replace(b"test-instrument", b"unrelated"),
    lambda line: line.replace(b'"Upper"', b'"Lower"'),
    lambda line: line + b",",
])
def test_unbound_or_duplicate_target_fails_even_with_matching_digests(monkeypatch, rewrite):
    install(monkeypatch, rewrite=rewrite)
    with pytest.raises(ValueError):
        printed.snapshot(BINDING)


@pytest.mark.parametrize("change", [
    {"label": "", "printedColumn": CHANGE["printedColumn"]},
    {"division": "Lower"}, {"privateNote": "prohibited"}, {"realization": "installed"},
    {"printedColumn": {**CHANGE["printedColumn"], "headingLine": 6}},
    {"printedColumn": {**CHANGE["printedColumn"], "column": True}},
    {"printedColumn": {**CHANGE["printedColumn"], "adjacentColumn": 9}},
    {"printedColumn": {**CHANGE["printedColumn"], "legend": "other", "legendLine": 2}},
    {"printedColumn": {**CHANGE["printedColumn"], "rankMark": "III"}},
])
def test_scope_and_disclosure_guards(monkeypatch, change):
    install(monkeypatch, change={**CHANGE, **change})
    with pytest.raises(ValueError):
        printed.snapshot(BINDING)


@pytest.mark.parametrize("reason,legend", [
    ("symbol", "preparation-only"), ("parallel", "walker-digital"), ("parallel", "new-pipes"),
    ("parallel", "heading-only"), ("parallel", "addition-1991-B123"),
])
def test_legends_cannot_promote_a_count(monkeypatch, reason, legend):
    position = {"line": 10, "column": 3, "headingLine": 2, "legendLine": 15, "legend": legend}
    change = {"division": "Main", "printedColumn": position}
    if legend == "preparation-only":
        change["realization"] = "prepared_for"
    prior = {"role": "position", "label": "Flute", "pitch": "4", "reason": reason, "preventDerivation": True}
    install(monkeypatch, original=prior, change=change)
    assert printed._load()[OWNER][SUFFIX][3] == {**prior, **change}
    for invalid in ({"preventDerivation": False}, {"sourcePipes": True}, {"extra": "never expose"}):
        install(monkeypatch, original={**prior, **invalid}, change=change)
        with pytest.raises(ValueError):
            printed.snapshot(BINDING)
