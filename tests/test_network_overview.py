"""Reproduce the offline network using a miniature public research index."""
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3

import pytest


def test_prepared_network_verifies_graph_and_bindings(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / 'scripts'))
    from build_network_overview import encode_graph, write_graph
    from export_network_index import extract

    one, two = 'MDVS:ENTY:AAAA-1111-A', 'MDVS:ENTY:BBBB-2222-B'
    core, policy, research = 'f' * 64, 'a' * 64, '1' * 64
    notes = json.dumps({'publicCoreSha256': core, 'groups': [{'actors': [{'mdvs_id': two}]}]}).encode()
    (tmp_path / 'notes.json').write_bytes(notes)
    work = tmp_path / 'workbench.json'
    work.write_text(json.dumps({
        'core': {'sha256': core}, 'index': {'sha256': research},
        'identities': {'path': 'notes.json', 'sha256': hashlib.sha256(notes).hexdigest()},
    }))
    db = tmp_path / 'research.sqlite'
    con = sqlite3.connect(db)
    with con:
        con.execute('CREATE TABLE actor(id, kind, label, organ_count)')
        con.execute('CREATE TABLE neighbor(actor, other, shared, joint)')
        con.executemany('INSERT INTO actor VALUES (?, ?, ?, ?)',
                        [(two, 'organization', 'Workshop', 4), (one, 'person', 'Builder', 2)])
        con.executemany('INSERT INTO neighbor VALUES (?, ?, 2, 1)', [(one, two), (two, one)])
    con.close()
    (tmp_path / 'manifest.json').write_text(json.dumps({
        'publicCoreSha256': core, 'policySha256': policy, 'coverage': {'sharedInstrumentPairs': 1},
        'files': {'research.sqlite': {'sha256': hashlib.sha256(db.read_bytes()).hexdigest()}},
    }))
    data = extract(tmp_path, work)
    assert data['edges'] == [[0, 1, 2, 1]]
    assert [row[3] for row in data['actors']] == [0, 1]
    meta = dict(data['binding'], schema=1, release='1.6.0', readSnapshot='2'*64, querySha256='3'*64)
    graph = encode_graph(data, meta)
    assert json.loads(graph)['edges'] == [[0, 1, 2]]
    assert encode_graph(extract(tmp_path, work), meta) == graph
    out = tmp_path / 'network'
    with pytest.raises(ValueError, match='Index does not match'):
        encode_graph(data, dict(meta, researchIndexSha256='b' * 64))
    with pytest.raises(ValueError, match='differs'):
        write_graph(graph, out, '0' * 64)
    assert not out.exists()
    digest = hashlib.sha256(graph).hexdigest()
    write_graph(graph, out, digest)
    path = out / f'builder-network-{digest}.json'
    assert path.read_bytes() == gzip.decompress(path.with_suffix('.json.gz').read_bytes()) == graph
    (tmp_path / 'notes.json').write_bytes(b'{}')
    with pytest.raises(ValueError, match='Identity evidence'):
        extract(tmp_path, work)
