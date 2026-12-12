from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3

import pytest


script = Path(__file__).resolve().parents[2] / "scripts/audit_record_quality.py"
spec = importlib.util.spec_from_file_location("audit_record_quality", script)
quality = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quality)


@pytest.fixture
def core(tmp_path):
    path = tmp_path / "core #1.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT);
            INSERT INTO metadata VALUES('release_version','1.6.0');
            CREATE TABLE actor(mdvs_id TEXT PRIMARY KEY,actor_type TEXT);
            INSERT INTO actor VALUES('p','person'),('q','person'),('org','organization');
            CREATE TABLE actor_temporal_assertion(
                actor_mdvs_id TEXT,anchor_code TEXT,start_year INTEGER,end_year INTEGER,raw_expression TEXT);
            INSERT INTO actor_temporal_assertion VALUES
                ('p','anchetype:death',1920,1920,'1920'), ('org','anchetype:death',1900,1900,'1900'),
                ('q','anchetype:birth',2001,2001,'2001'), ('q','anchetype:birth',2010,2010,'2010');
            CREATE TABLE organ_builder_assertion(assertion_id TEXT PRIMARY KEY,actor_mdvs_id TEXT,source_key TEXT);
            INSERT INTO organ_builder_assertion VALUES ('1',NULL,'src:a'), ('2','p','src:b');
            CREATE TABLE source_membership(source_record_id TEXT PRIMARY KEY,source_key TEXT);
            INSERT INTO source_membership VALUES ('a','src:a'), ('b','src:b');
            CREATE TABLE specification_description(
                description_id TEXT PRIMARY KEY,source_record_id TEXT,time_kind TEXT,sort_year INTEGER);
            INSERT INTO specification_description VALUES
                ('1','a','relative',NULL), ('2','a','source_listing',NULL), ('3','b','year',1980);
            CREATE TABLE documented_event(
                event_id TEXT PRIMARY KEY,organ_mdvs_id TEXT,source_record_id TEXT,source_key TEXT,
                date_values_json TEXT,evidence_sha256 TEXT,row_sha256 TEXT);
            CREATE TABLE documented_event_context(event_id TEXT PRIMARY KEY,participants_json TEXT,row_sha256 TEXT);
            INSERT INTO documented_event VALUES ('3','o','b','src:b','[]','e','row');
        """)
        year = {"kind": "exact", "startYear": 2000, "endYear": 2000}
        ambiguous = {"identityCorrespondence": "conflicting_canonical_targets",
                     "nativeBuilder": {"nativeId": "123"}, "sourceRevisionSha256": "rev"}
        participants = [
            {"targetId": "p", "sourceNativeEvidence": ambiguous, "evidencePath": "events[2].involved[1]"},
            {"targetId": "org"}, {"targetId": "q"}, {"targetId": None, "sourceNativeEvidence": ambiguous},
            {"targetId": "MDVS:ENTY:F4A2-9CQ6-6", "sourceNativeEvidence": {"nativeBuilder": {"nativeId": "1232"}}},
        ]
        for key, dates, people in (
            ("1", [year], participants),
            ("2", [{**year, "approximate": True}], [{"targetId": "p"}]),
            ("4", [{**year, "startYear": 1900, "endYear": 1900}, year], [{"targetId": "p"}]),
        ):
            db.execute("INSERT INTO documented_event VALUES (?,'o','a','src:a',?,'e','row')", (key, json.dumps(dates)))
            db.execute("INSERT INTO documented_event_context VALUES (?,?,'ctx')", (key, json.dumps(people)))
        db.commit()
    return path


def test_read_only_per_source_coverage_and_conflict_scope(core):
    before = quality.digest(core)
    result = quality.audit(core, limit=None)
    assert quality.digest(core) == before and list(core.parent.iterdir()) == [core]
    assert not result["coreChecksumVerified"] and not result["truncatedTables"]
    assert result["totals"] == {
        "builderAssertions": 2, "unresolvedBuilderAssertions": 1, "specificationAccounts": 3,
        "undatedAccounts": 1, "accountsWithoutSortYear": 2, "events": 4, "undatedEvents": 1,
        "participants": 7, "outsideLifetime": 2, "nativeAmbiguities": 2,
        "flaggedEvents": 1, "flaggedParticipants": 3,
    }
    assert result["bySource"]["src:a"]["unresolvedBuilderAssertions"] == 1
    assert result["bySource"]["src:b"]["unresolvedBuilderAssertions"] == 0
    assert result["bySource"]["src:b"]["undatedEvents"] == 1


def test_bounded_scan_does_not_sample_the_vital_date_evidence(core):
    result = quality.audit(core, limit=1)
    assert result["truncatedTables"] == ["builders", "accounts", "events"]
    assert result["totals"]["events"] == result["totals"]["specificationAccounts"] == 1
    assert result["totals"]["outsideLifetime"] == 2
    assert result["candidatesWritten"] == 0 and result["candidatesOmitted"] == 3
    with pytest.raises(ValueError):
        quality.audit(core, limit=-1)


def test_review_batch_requires_checksum_and_preserves_receipts(core, monkeypatch):
    folder = core.parent / "review"
    with pytest.raises(ValueError, match="frozen"):
        quality.audit(core, output=folder)
    assert not folder.exists()
    release = json.loads(quality.RELEASE.read_text())
    for item in release["files"]:
        if item["name"].endswith("-public-core.sqlite.gz"):
            item["decodedSha256"] = quality.digest(core)
    fixture = core.parent / "release.json"
    fixture.write_text(json.dumps(release))
    monkeypatch.setattr(quality, "RELEASE", fixture)
    result = quality.audit(core, output=folder, max_candidates=1)
    assert result["coreChecksumVerified"] and result["candidatesOmitted"] == 2
    assert json.loads((folder / "summary.json").read_text()) == result
    candidate = json.loads((folder / "candidates.jsonl").read_text())
    assert candidate["nativeAmbiguity"] and candidate["review"]["basis"] == "recorded_vital_date"
    assert candidate["occurrenceId"] == "1#participant-0" and candidate["organId"] == "o"
    assert candidate["sourcePath"] == "events[2].involved[1]" and candidate["contextRowSha256"] == "ctx"
    assert candidate["exactEventYears"] == [2000] and candidate["sourceRevisionSha256"] == "rev"
    index = json.loads((folder / "pod-review-index.json").read_text())
    assert index["parent"] == result["parent"]
    for obj in [index, result, candidate]:
        assert obj["publicationAuthorized"] is obj["canonicalWriteAuthorized"] is False
    for receipt in index["batches"][0]["receipts"]:
        assert quality.digest(folder / receipt["path"]) == receipt["sha256"]
    with pytest.raises(FileExistsError):
        quality.audit(core, output=folder)


def test_archived_release_is_not_silently_analyzed_as_current(core):
    with closing(sqlite3.connect(core)) as db:
        db.execute("UPDATE metadata SET value='1.5.5'")
        db.commit()
    with pytest.raises(ValueError, match="1.6.0"):
        quality.audit(core)
