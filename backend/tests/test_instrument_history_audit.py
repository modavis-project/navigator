from contextlib import closing
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3

import pytest


script = Path(__file__).resolve().parents[2] / "scripts/audit_instrument_history.py"
spec = importlib.util.spec_from_file_location("audit_instrument_history", script)
history = importlib.util.module_from_spec(spec)
spec.loader.exec_module(history)

ORGAN = "MDVS:ENTY:MF06-JGKW-W"
LINKED = "event:r13:bd502c44f1653cdb5130372e"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def core(tmp_path):
    path = tmp_path / "core #1.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT);
            INSERT INTO metadata VALUES('release_version','1.6.0');
            CREATE TABLE source_membership(source_record_id TEXT PRIMARY KEY,organ_mdvs_id TEXT,
                source_key TEXT,source_revision_sha256 TEXT,row_sha256 TEXT);
            CREATE TABLE documented_event(event_id TEXT PRIMARY KEY,organ_mdvs_id TEXT,source_record_id TEXT,
                source_key TEXT,date_values_json TEXT,evidence_sha256 TEXT,row_sha256 TEXT,
                controlled_event_type TEXT,source_event_type TEXT,mapping_kind TEXT,source_only INTEGER,
                interpretation_scope TEXT);
            CREATE TABLE documented_event_interpretation(event_id TEXT PRIMARY KEY, narrative TEXT,
                interpretation_sha256 TEXT, row_sha256 TEXT);
            CREATE TABLE documented_event_representation(representation_id TEXT PRIMARY KEY,
                event_id TEXT,evidence_json TEXT,row_sha256 TEXT);
            CREATE TABLE relocation_evidence(activity_id TEXT PRIMARY KEY,event_id TEXT,organ_mdvs_id TEXT,
                source_record_id TEXT,payload_json TEXT,row_sha256 TEXT);
        """)
        db.execute("INSERT INTO source_membership VALUES ('src',?,'orgbase','revision','membership')", (ORGAN,))
        db.executemany("INSERT INTO documented_event VALUES (?,?, 'src','orgbase','[]','e','row',?,?,'close',?,'source')", [
            (LINKED, ORGAN, "activity", None, 0),  # independent, event-bound component evidence
            ("a", ORGAN, "activity", "Versetzung", 1),
            ("b", ORGAN, "repair", "inspection", 0),  # narrative only
            ("c", ORGAN, "rebuild", "Umbau", 0),  # cannot infer reconstruction
            ("d", ORGAN, "partial_loss", None, 0),
        ])
        db.execute("INSERT INTO documented_event_interpretation VALUES ('b',?, 'ih','ir')",
                   ("A" * 550 + " Die Vorgängerorgel wurde vermutlich nicht vollständig zerstört.",))
        db.executemany("INSERT INTO documented_event_representation VALUES (?, 'c',?, 'repr')", [
            ("f", json.dumps({"wording": "L’ancien orgue a été démonté. Le buffet fut partiellement détruit.",
                               "fragmentSha256": "fragment", "sourcePath": "notes[1]"})),
            ("g", json.dumps({"wording": "Entretien"})),
        ])
        movement = {"eventMdvsId": "a", "evidenceId": "ev", "status": "endpoint_coordinates_unresolved",
                    "origin": {"label": "Köln", "coordinatePrecision": "locality", "sourcePath": "history[1]"}}
        db.executemany("INSERT INTO relocation_evidence VALUES (?, 'a',?, 'src',?,'move')", [
            ("x", ORGAN, json.dumps(movement)), ("y", "other", json.dumps(movement)),
        ])
        db.commit()
    return path


def bind_fixture(core, monkeypatch):
    manifest = json.loads(history.RELEASE.read_text())
    for item in manifest["files"]:
        if item["name"].endswith("-public-core.sqlite.gz"):
            item["decodedSha256"] = digest(core)
    fixture = core.parent / "release.json"
    fixture.write_text(json.dumps(manifest))
    monkeypatch.setattr(history, "RELEASE", fixture)


def test_preview_is_read_only_ordered_and_bounded(core):
    before = digest(core)
    result = history.audit(core, limit=1)
    assert digest(core) == before and list(core.parent.iterdir()) == [core]
    assert not result["coreChecksumVerified"] and result["candidatesWritten"] == 0
    assert result["truncatedTables"] == ["events", "representations", "relocations"]
    assert result["totals"]["eventReportMatches"] == 0 and result["candidatesOmitted"] == 3
    with pytest.raises(ValueError):
        history.audit(core, limit=0)
    with pytest.raises(ValueError):
        history.audit(core, max_candidates=0)


def test_evidence_keeps_original_wording_scope_and_binding(core, monkeypatch):
    folder = core.parent / "review"
    with pytest.raises(ValueError, match="frozen"):
        history.audit(core, output=folder)
    assert not folder.exists()
    bind_fixture(core, monkeypatch)
    result = history.audit(core, limit=None, output=folder)
    assert result["coreChecksumVerified"] and result["truncatedTables"] == []
    assert result["historySha256"] == history.HISTORY_DIGEST
    assert result["totals"] == {
        "events": 5, "eventsFlagged": 4, "eventReportMatches": 1, "contextReportMatches": 0,
        "representations": 2, "representationsFlagged": 1, "relocations": 2, "relocationsFlagged": 2,
    }
    assert result["bySource"]["unknown"]["relocations"] == 1
    items = {r["occurrenceId"]: r for r in map(json.loads, (folder / "candidates.jsonl").read_text().splitlines())}
    assert len(items) == result["candidatesWritten"] == 7 and "events/c" not in items
    for item in items.values():
        assert not item["canonicalWriteAuthorized"] and not item["publicationAuthorized"]
        assert item["review"]["requiresEditorialReview"] and "status" not in item
    linked = items["events/" + LINKED]
    assert linked["review"]["eventReportIds"] == ["MF06-JGKW-W/partial_loss/1944"]
    assert linked["review"]["cautions"] == ["component"]
    a = items["events/a"]
    assert not a["review"]["eventReportIds"] and a["review"]["organReportIds"]
    assert a["review"]["cuesByField"] == {"sourceEventType": ["relocation"]}
    assert a["sourceEventType"] == "Versetzung" and a["sourceOnly"] and not a["dates"]
    assert a["sourceRecordId"] == "src" and a["sourceRevisionSha256"] == "revision"
    assert a["membershipRowSha256"] == "membership" and a["eventRowSha256"] == "row"
    b = items["events/b"]
    assert "zerstört" in b["narrative"]["text"] and b["narrative"]["offset"] > 0
    assert b["interpretationSha256"] == "ih" and b["interpretationRowSha256"] == "ir"
    assert b["review"]["cautions"] == ["negation", "predecessor", "uncertain"]
    assert items["events/d"]["review"]["cautions"] == ["partial"]
    fragment = items["representations/f"]
    assert fragment["eventId"] == "c" and fragment["sourcePath"] == "notes[1]"
    assert fragment["representationRowSha256"] == "repr" and fragment["fragmentSha256"] == "fragment"
    assert fragment["review"]["cuesByField"]["wording"] == ["destruction", "dismantling"]
    assert fragment["review"]["cautions"] == ["component", "partial", "predecessor"]
    move = items["relocations/x"]
    assert move["origin"]["label"] == "Köln" and move["origin"]["coordinatePrecision"] == "locality"
    assert move["relocationRowSha256"] == "move" and move["review"]["cautions"] == ["destinationMissing"]
    other = items["relocations/y"]
    assert other["eventRowSha256"] is None and not other["review"]["organReportIds"]
    assert "checkEventLink" in other["review"]["cautions"]
    assert json.loads((folder / "summary.json").read_text()) == result
    index = json.loads((folder / "pod-review-index.json").read_text())
    batch, = index["batches"]
    assert batch["kind"] == "instrument-history" and batch["contract"] == history.CONTRACT
    assert index["parent"]["binding"]["publicCoreSha256"] == digest(core)
    for receipt in batch["receipts"]:
        assert digest(folder / receipt["path"]) == receipt["sha256"]
    with pytest.raises(FileExistsError):
        history.audit(core, output=folder)


def test_cap_interleaves_streams_without_changing_totals(core, monkeypatch):
    bind_fixture(core, monkeypatch)
    runs = [core.parent / name for name in ("first", "second")]
    for folder in runs:
        result = history.audit(core, output=folder, max_candidates=3)
        assert result["candidatesWritten"] == 3 and result["candidatesOmitted"] == 4
        assert result["totals"]["eventReportMatches"] == 1
        items = list(map(json.loads, (folder / "candidates.jsonl").read_text().splitlines()))
        assert [r["occurrenceId"] for r in items] == ["events/a", "representations/f", "relocations/x"]
    for path in runs[0].iterdir():
        assert digest(path) == digest(runs[1] / path.name)


def test_refuse_different_core_version(core):
    with closing(sqlite3.connect(core)) as db:
        db.execute("UPDATE metadata SET value='1.5.6'")
        db.commit()
    with pytest.raises(ValueError, match="1.6.0"):
        history.audit(core)


def test_predecessor_corrections_never_count_as_direct_matches(core, monkeypatch):
    event = "event:r13:764fae722dbe52f14f97b00f"
    with closing(sqlite3.connect(core)) as db:
        db.execute("""UPDATE documented_event SET event_id=?, organ_mdvs_id='MDVS:ENTY:WCJG-ESPJ-J',
                   controlled_event_type='destruction' WHERE event_id='d'""", (event,))
        db.commit()
    bind_fixture(core, monkeypatch)
    folder = core.parent / "review"
    result = history.audit(core, output=folder)
    assert result["totals"]["contextReportMatches"] == result["totals"]["eventReportMatches"] == 1
    items = map(json.loads, (folder / "candidates.jsonl").read_text().splitlines())
    review, = [item["review"] for item in items if item["eventId"] == event]
    assert review["eventReportIds"] == [] and review["cautions"] == ["predecessor"]
    assert review["contextReportIds"] == ["WCJG-ESPJ-J/destruction/1976"]
    reference, = review["references"]
    assert reference["scope"] == "predecessor" and reference["relatedOrganId"] == "MDVS:ENTY:MM6K-16R2-2"


def test_invalid_input_never_leaves_a_completed_intake(core, monkeypatch):
    with closing(sqlite3.connect(core)) as db:
        db.execute("UPDATE relocation_evidence SET payload_json='{'")
        db.commit()
    bind_fixture(core, monkeypatch)
    folder = core.parent / "review"
    with pytest.raises(ValueError):
        history.audit(core, output=folder)
    assert not (folder / "pod-review-index.json").exists()
