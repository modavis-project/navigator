from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest

from navigator_app import db, identity_ledger
from navigator_app.config import Settings, load_settings
from navigator_app.fixture_contract import AUTHORITY, RELEASE
from navigator_app.identity_ledger import IdentityLedgerError, IdentityLedgerResolver
from navigator_app.identity_lookup import build_lookup, lookup_path, sha256_file
from navigator_app.public_repository import PublicReleaseRepository
from navigator_app.uri_policy import UriPolicy
from tools.fixture_support import FIXTURE, build_ledger


POLICY = UriPolicy.for_release(
    RELEASE, canonical_id_base=AUTHORITY, resolver_base=AUTHORITY, data_base=AUTHORITY, human_base=AUTHORITY,
)
ORGAN = "MDVS:ENTY:TEST-0001-A"


def make_ledger(path):
    return build_ledger(path, json.loads((FIXTURE / "records.json").read_text()))


def test_shared_ledger_checks_file_fixity_once_and_rejects_later_changes(tmp_path, monkeypatch):
    ledger = tmp_path / "ledger.sqlite"
    expected = make_ledger(ledger)
    hashed = []

    def measured_sha(path):
        hashed.append(path)
        return sha256_file(path)

    monkeypatch.setattr(identity_ledger, "sha256_file", measured_sha)
    left = IdentityLedgerResolver(ledger, policy=POLICY, expected_sha256=expected)
    right = IdentityLedgerResolver(ledger, policy=POLICY, expected_sha256=expected)
    assert left.resolve(ORGAN) == right.resolve(ORGAN)
    with pytest.raises(IdentityLedgerError, match="SHA-256 does not match"):
        IdentityLedgerResolver(ledger, policy=POLICY, expected_sha256="0" * 64)
    assert hashed == [ledger]

    previous = ledger.stat()
    with closing(sqlite3.connect(ledger)) as connection, connection:
        connection.execute("UPDATE metadata SET value='modified' WHERE key='release'")
    os.utime(ledger, ns=(previous.st_atime_ns, previous.st_mtime_ns))
    assert ledger.stat().st_size == previous.st_size
    with pytest.raises(IdentityLedgerError, match="SHA-256 does not match"):
        IdentityLedgerResolver(ledger, policy=POLICY, expected_sha256=expected)
    assert hashed == [ledger, ledger]


def test_ledger_change_during_verification_does_not_cache_a_digest(tmp_path, monkeypatch):
    ledger = tmp_path / "ledger.sqlite"
    expected = make_ledger(ledger)
    replacement = tmp_path / "changed.sqlite"
    make_ledger(replacement)
    with closing(sqlite3.connect(replacement)) as connection, connection:
        connection.execute("INSERT INTO metadata VALUES ('extra', 'modified')")

    def replace_after_hash(path):
        digest = sha256_file(path)
        replacement.replace(path)
        return digest

    monkeypatch.setattr(identity_ledger, "sha256_file", replace_after_hash)
    with pytest.raises(IdentityLedgerError, match="changed during SHA-256 verification"):
        IdentityLedgerResolver(ledger, policy=POLICY, expected_sha256=expected)


def test_indexed_lookup_preserves_case_and_bypasses_the_full_scan(tmp_path, monkeypatch):
    path = tmp_path / "ledger.sqlite"
    make_ledger(path)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            """INSERT INTO binding VALUES (
                'legacy', ?, 'fixture', 'organ', 'old', 'legacy:OldHandle',
                'legacy_identifier', 'organ', ?, NULL, NULL, 'active'
            )""",
            (ORGAN, RELEASE),
        )
    digest = sha256_file(path)
    index = build_lookup(path, digest)
    resolver = IdentityLedgerResolver(path, policy=POLICY, expected_sha256=digest)
    assert resolver.lookup == index
    assert build_lookup(path, digest) == index
    assert sha256_file(path) == digest

    with closing(sqlite3.connect(index)) as connection:
        plan = connection.execute(
            "EXPLAIN QUERY PLAN SELECT identifier_value FROM identifier_lookup WHERE identifier_value = ?",
            (ORGAN.lower(),),
        ).fetchone()[3]
    assert "SEARCH identifier_lookup USING PRIMARY KEY" in plan

    queries = []
    original_connect = resolver._connect

    @contextmanager
    def trace_connections():
        with original_connect() as connection:
            connection.set_trace_callback(queries.append)
            yield connection

    monkeypatch.setattr(resolver, "_connect", trace_connections)
    for identifier in (ORGAN, ORGAN.lower(), "LEGACY:oldhandle"):
        result = resolver.resolve(identifier)
        assert result["identityMdvsId"] == ORGAN
        assert result["requestedIdentifier"] == identifier
    assert resolver.resolve("MDVS:ENTY:MISSING-A") is None
    assert any("SELECT * FROM identifier WHERE identifier_value =" in query for query in queries)
    assert not any("SELECT * FROM identifier WHERE" in query and "NOCASE" in query for query in queries)


def test_registered_targets_follow_retained_ids_and_skip_local_binding_scans(tmp_path, monkeypatch):
    path = tmp_path / "ledger.sqlite"
    make_ledger(path)
    retained = "MDVS:ENTY:TEST-F10W-1"
    missing = "MDVS:LOCN:TEST-F10W-1"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            "INSERT INTO identifier VALUES (?, 'ENTY', 'TEST-F10W-1', 'mdvs-v1', 'identity', ?, 'organ', ?, ?, 'prepared')",
            (retained, POLICY.identity_uri(retained), POLICY.human_route("organ", retained), "Retained identity"),
        )
        connection.execute(
            "INSERT INTO relation VALUES ('alias', ?, ?, 'merged_into', 'active', ?, NULL, NULL, '{}')",
            (retained, ORGAN, RELEASE),
        )
        connection.execute(
            """INSERT INTO binding VALUES ('local', ?, 'fixture', 'organ', 'old', ?,
                'legacy_identifier', 'organ', ?, NULL, NULL, 'active')""",
            (ORGAN, missing, RELEASE),
        )
    resolver = IdentityLedgerResolver(path, policy=POLICY)
    original_connect = resolver._connect
    queries = []

    @contextmanager
    def trace_connections():
        with original_connect() as connection:
            connection.set_trace_callback(queries.append)
            yield connection

    monkeypatch.setattr(resolver, "_connect", trace_connections)
    assert resolver.registered_target(retained) == (ORGAN, False)
    assert resolver.registered_target(missing) is None
    assert not any("binding" in query or "NOCASE" in query for query in queries)
    assert resolver.resolve(missing)["identityMdvsId"] == ORGAN

    for state in ("retired", "tombstoned"):
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute("UPDATE identifier SET publication_state = ? WHERE identifier_value = ?", (state, ORGAN))
        assert resolver.registered_target(retained) == (ORGAN, True)


def test_case_collisions_and_redirects_preserve_existing_resolution(tmp_path):
    path = tmp_path / "ledger.sqlite"
    make_ledger(path)
    collision = ("MDVS:ENTY:TEST-COLL-I", "MDVS:ENTY:TEST-Coll-i")
    with closing(sqlite3.connect(path)) as connection, connection:
        for identifier in collision:
            token = identifier.rsplit(":", 1)[1]
            connection.execute(
                "INSERT INTO identifier VALUES (?, 'ENTY', ?, 'mdvs-v1', 'identity', ?, 'person', ?, ?, 'prepared')",
                (identifier, token, POLICY.identity_uri(identifier), POLICY.human_route("person", identifier), token),
            )
        connection.execute(
            "INSERT INTO relation VALUES ('alias', ?, ?, 'merged_into', 'active', ?, NULL, NULL, '{}')",
            (collision[0], ORGAN, RELEASE),
        )
    digest = sha256_file(path)
    original = IdentityLedgerResolver(path, policy=POLICY, expected_sha256=digest)
    index = build_lookup(path, digest)
    resolver = IdentityLedgerResolver(path, policy=POLICY, expected_sha256=digest)
    assert original.lookup is None and resolver.lookup == index

    with closing(sqlite3.connect(index)) as connection:
        assert connection.execute(
            "SELECT ambiguous FROM identifier_lookup WHERE identifier_value = ?", (collision[0],),
        ).fetchone() == (1,)
    for identifier in (*collision, collision[0].lower()):
        assert resolver.resolve(identifier) == original.resolve(identifier)


def test_stale_index_falls_back_to_the_immutable_ledger(tmp_path):
    supplied = tmp_path / "supplied.sqlite"
    other = tmp_path / "other.sqlite"
    supplied_sha256 = make_ledger(supplied)
    make_ledger(other)
    with closing(sqlite3.connect(other)) as connection, connection:
        connection.execute("DELETE FROM identifier")
    build_lookup(other, sha256_file(other)).rename(lookup_path(supplied))

    resolver = IdentityLedgerResolver(supplied, policy=POLICY, expected_sha256=supplied_sha256)
    assert resolver.lookup is None
    assert resolver.resolve(ORGAN.lower())["identityMdvsId"] == ORGAN
    with pytest.raises(FileExistsError):
        build_lookup(supplied, supplied_sha256)
    assert sha256_file(supplied) == supplied_sha256


def test_cli_builds_in_a_separate_staging_directory(tmp_path, monkeypatch):
    source = tmp_path / "ledger.sqlite"
    digest = make_ledger(source)
    staging = tmp_path / "staging"
    staging.mkdir()
    output = staging / lookup_path(source).name
    tool = Path(__file__).resolve().parents[1] / "navigator_app" / "identity_lookup.py"
    subprocess.run([sys.executable, tool, source, digest, "--output", output], check=True)

    assert output.is_file()
    assert not lookup_path(source).exists()
    assert sha256_file(source) == digest
    monkeypatch.setenv("NAVIGATOR_IDENTIFIER_LOOKUP_PATH", str(output))
    assert load_settings().identifier_lookup_path == str(output)
    settings = Settings(identifier_ledger_path=str(source), identifier_ledger_sha256=digest,
                        identifier_lookup_path=str(output), uri_release_version=RELEASE)
    resolver = PublicReleaseRepository(settings)._ledger()
    assert resolver.lookup == output
    assert resolver.resolve(ORGAN.lower())["identityMdvsId"] == ORGAN


def test_corrupt_index_falls_back_before_and_after_startup(tmp_path):
    source = tmp_path / "ledger.sqlite"
    digest = make_ledger(source)
    index = build_lookup(source, digest)
    running = IdentityLedgerResolver(source, policy=POLICY, expected_sha256=digest)
    assert running.lookup == index
    index.write_bytes(b"corrupt SQLite index")

    restarted = IdentityLedgerResolver(source, policy=POLICY, expected_sha256=digest)
    assert restarted.lookup is None
    assert running.resolve(ORGAN.lower()) == restarted.resolve(ORGAN.lower())
    assert running.resolve(ORGAN.lower())["identityMdvsId"] == ORGAN


def test_ledger_reads_have_shorter_own_budget(tmp_path, monkeypatch):
    path = tmp_path / "ledger.sqlite"
    resolver = IdentityLedgerResolver(path, policy=POLICY, expected_sha256=make_ledger(path))
    monkeypatch.setattr(db, "time", SimpleNamespace(monotonic=lambda: 0.0))
    with resolver._connect():
        assert db.query_deadline.get() == 2.0
    assert db.query_deadline.get() is None


def test_ledger_reads_inherit_the_request_deadline(tmp_path, monkeypatch):
    path = tmp_path / "ledger.sqlite"
    resolver = IdentityLedgerResolver(path, policy=POLICY, expected_sha256=make_ledger(path))
    now = [0.0]
    monkeypatch.setattr(db, "time", SimpleNamespace(monotonic=lambda: now[0]))
    token = db.query_deadline.set(1.0)
    try:
        with resolver._connect() as connection:
            assert db.query_deadline.get() == 1.0
            now[0] = 2.0
            with pytest.raises(sqlite3.OperationalError, match="interrupted"):
                connection.execute("""
                    WITH RECURSIVE numbers(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM numbers WHERE n < 1000)
                    SELECT SUM(n) FROM numbers
                """).fetchone()
        with pytest.raises(TimeoutError):
            resolver.resolve(ORGAN)
    finally:
        db.query_deadline.reset(token)
