"""Exercise the published access rule in list, detail and digitized filters."""

from contextlib import contextmanager
import re
import sqlite3
from types import SimpleNamespace

from navigator_app import public_repository as public


def test_reviewed_link_withdrawal_keeps_live_and_imported_evidence_separate(monkeypatch):
    unavailable = public.LITERATURE_ACCESS_WITHDRAWAL
    target = unavailable["withdrawn_literature_id"]
    file_url = unavailable["withdrawn_file_url"]
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    try:
        connection.executescript("""
            attach database ':memory:' as release_1_5_public;
            create table release_1_5_public.literature_publication (
                literature_id text, mdvs_id text, source_record_id text, title text,
                collection_key text, collection_name text, publication_year integer, iiif_manifest_url text,
                source_url text
            );
            create table release_1_5_public.literature_access_link (
                literature_id text, url text, link_kind text, provider text, verified_at text, link_id integer
            );
        """)
        connection.executemany("insert into release_1_5_public.literature_publication values (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
            (target, "MDVS:LITR:6XSZ-PGM4-0", target, "Harmonium", "test", "Fixture", 2001, None,
             public.GDO_LITERATURE_CATALOG_URL),
            ("other", "MDVS:LITR:QX81-44P6-8", "other", "Serassi", "test", "Fixture", 1972, None, None),
            ("iiif", "MDVS:LITR:40XR-304F-W", "iiif", "IIIF", "test", "Fixture", 1970,
             "https://example.test/manifest", None),
        ])
        good_pdf = "https://example.test/edition.pdf"
        connection.executemany("insert into release_1_5_public.literature_access_link values (?, ?, ?, ?, ?, ?)", [
            (target, file_url, "public_pdf", "catalogue", "2026-07-20", 1),
            ("other", good_pdf, "public_pdf", "catalogue", "2026-07-20", 2),
        ])

        class Adapter:
            def execute(self, sql, params):
                params = dict(params)
                if "ids" in params:
                    ids = dict(zip((f"id{index}" for index in range(len(params["ids"]))), params.pop("ids")))
                    sql = sql.replace("=any(%(ids)s)", " in (" + ", ".join(f"%({key})s" for key in ids) + ")")
                    params.update(ids)
                sql = re.sub(r"%\((\w+)\)s", r":\1", sql).replace("::int", "")
                cursor = connection.execute(sql, params)

                def one():
                    row = cursor.fetchone()
                    return dict(row) if row is not None else None

                return SimpleNamespace(fetchall=lambda: [dict(row) for row in cursor.fetchall()], fetchone=one)

        @contextmanager
        def connect(_settings):
            yield Adapter()

        monkeypatch.setattr(public, "connect", connect)
        repo = object.__new__(public.PublicReleaseRepository)
        repo.settings = SimpleNamespace(public_source_release_version="1.6.0")
        repo._metadata = lambda: {"initiator_schema_version": "fixture"}
        repo._has_catalog_context = lambda: True
        repo._literature_facets = lambda: {}
        repo.resolve_mdvs_id = lambda _identifier: None
        catalogue = repo.list_literature()
        assert [(row["literatureId"], row["digitized"]) for row in catalogue["items"]] == [
            (target, False), ("other", True), ("iiif", True),
        ]
        assert [row["literatureId"] for row in repo.list_literature(digitized=True)["items"]] == ["other", "iiif"]
        assert [row["literatureId"] for row in repo.list_literature(digitized=False)["items"]] == [target]
        detail = repo.get_literature("6XSZ-PGM4-0")
        assert detail["sourceUrl"] == public.LITERATURE_EXACT_CATALOGUE_URL
        assert detail["digitized"] is False
        assert detail["publicAccessLinks"] == []
        control = repo.get_literature("QX81-44P6-8")
        assert control["digitized"] is True
        assert [link["url"] for link in control["publicAccessLinks"]] == [good_pdf]
        assert connection.execute(
            "select url from release_1_5_public.literature_access_link where literature_id=?", (target,),
        ).fetchone()["url"] == file_url
    finally:
        connection.close()
