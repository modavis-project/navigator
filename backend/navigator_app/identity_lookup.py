"""Build and validate a disposable lookup index for an immutable identity ledger."""

from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile


LOOKUP_CONTRACT = "modavis.navigator.identity-lookup/v1"
LEDGER_CONTRACT = "modavis.identity.ledger/v1"


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def immutable_uri(path: Path) -> str:
    return f"{path.as_uri()}?mode=ro&immutable=1"


def lookup_path(ledger_path: Path) -> Path:
    return ledger_path.with_suffix(ledger_path.suffix + ".lookup.sqlite")


def lookup_matches(path: Path, ledger_sha256: str) -> bool:
    if not path.is_file():
        return False
    try:
        with closing(sqlite3.connect(immutable_uri(path), uri=True)) as connection:
            metadata = dict(connection.execute("SELECT key, value FROM metadata"))
            connection.execute("SELECT identifier_value, ambiguous FROM identifier_lookup LIMIT 0")
    except sqlite3.DatabaseError:
        return False
    return metadata == {"contract": LOOKUP_CONTRACT, "ledgerSha256": ledger_sha256}


def build_lookup(ledger_path: Path, expected_sha256: str, *, output: Path | None = None) -> Path:
    ledger_path = ledger_path.resolve(strict=True)
    expected_sha256 = expected_sha256.strip().lower()
    if sha256_file(ledger_path) != expected_sha256:
        raise ValueError("The source identity ledger does not match the expected SHA-256")

    target = output.resolve() if output is not None else lookup_path(ledger_path)
    if target.exists():
        if lookup_matches(target, expected_sha256):
            return target
        raise FileExistsError("The existing lookup file does not match this ledger")

    with NamedTemporaryFile(dir=target.parent, prefix=f".{target.name}.", delete=False) as file:
        candidate = Path(file.name)
    try:
        with closing(sqlite3.connect(candidate, uri=True)) as connection, connection:
            connection.execute("ATTACH DATABASE ? AS ledger", (immutable_uri(ledger_path),))
            metadata = dict(connection.execute(
                "SELECT key, value FROM ledger.metadata WHERE key IN ('contract', 'ledgerState')"
            ))
            if metadata != {"contract": LEDGER_CONTRACT, "ledgerState": "validated"}:
                raise ValueError("The source is not a validated identity ledger")
            # A failed build never publishes the temporary database.
            connection.execute("PRAGMA main.journal_mode = OFF")
            connection.executescript("""
                CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
                CREATE TABLE identifier_lookup (
                    identifier_value TEXT COLLATE NOCASE PRIMARY KEY,
                    ambiguous INTEGER NOT NULL DEFAULT 0 CHECK (ambiguous IN (0, 1))
                ) WITHOUT ROWID;
            """)
            connection.execute("""
                INSERT INTO identifier_lookup (identifier_value)
                SELECT identifier_value FROM ledger.identifier WHERE TRUE
                ON CONFLICT(identifier_value) DO UPDATE SET ambiguous = 1
            """)
            connection.executemany("INSERT INTO metadata VALUES (?, ?)", (
                ("contract", LOOKUP_CONTRACT), ("ledgerSha256", expected_sha256),
            ))
        candidate.chmod(0o644)
        try:
            os.link(candidate, target)
        except FileExistsError:
            if not lookup_matches(target, expected_sha256):
                raise
    finally:
        candidate.unlink(missing_ok=True)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path, help="Path to the immutable SQLite identity ledger")
    parser.add_argument("expected_sha256", help="Pinned SHA-256 of that ledger")
    parser.add_argument("--output", type=Path, help="Write the lookup to a separate staging directory")
    args = parser.parse_args()
    print(build_lookup(args.ledger, args.expected_sha256, output=args.output))
