"""Source-specific organ terminology queries on a small in-memory snapshot."""
from contextlib import contextmanager
import sqlite3
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from flask import Flask
import pytest

from navigator_app.connection_terms import register_connection_terms


@pytest.fixture
def client():
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.executescript("""
        attach ':memory:' as core;
        create table core.organ(mdvs_id text primary key);
        create table core.specification_component(component_id text,organ_mdvs_id text,
          component_type text,label text,source_record_id text);
        create index core.component_organ on specification_component(organ_mdvs_id,component_type);
        create table core.technical_fact(fact_id text,organ_mdvs_id text,
          family text,display_value text,source_record_id text);
        create index core.fact_organ on technical_fact(organ_mdvs_id,family);
        create table term_occurrence(id text,kind text,organ text,source text,source_key text,
          description text,label text,search text,pitch text,division text);
        create index term_kind_name on term_occurrence(kind,search,id);

        insert into core.organ values ('MDVS:ENTY:A'), ('MDVS:ENTY:B');
        insert into core.technical_fact values
          ('f1','MDVS:ENTY:A','key_action','Mechanical','s:1'),
          ('f2','MDVS:ENTY:A','stop_action','Mechanical','s:1'),
          ('f3','MDVS:ENTY:A','windchests','Unindexed','s:1');
        insert into core.specification_component values
          ('d1','MDVS:ENTY:A','division','Hauptwerk','s:1'),
          ('s1','MDVS:ENTY:A','stop','Octave  Wood','s:1'),
          ('s2','MDVS:ENTY:A','stop','OCTAVE WOOD','s:2'),
          ('s3','MDVS:ENTY:A','stop','Unavailable','s:1'),
          ('s4','MDVS:ENTY:A','stop','Wrong source','s:1');
        insert into term_occurrence values
          ('f1','key_action','MDVS:ENTY:A','s:1','first',null,'Mechanical','mechanical',null,null),
          ('f2','stop_action','MDVS:ENTY:A','s:1','first',null,'Mechanical','mechanical',null,null),
          ('d1','divisions','MDVS:ENTY:A','s:1','first','d:1','Hauptwerk','hauptwerk',null,null),
          ('s1','stops','MDVS:ENTY:A','s:1','first','d:1','Octave  Wood','octave wood','8','Hauptwerk'),
          ('s2','stops','MDVS:ENTY:A','s:2','second','d:2','OCTAVE WOOD','octave wood','4','Pedal'),
          ('s3','stops','MDVS:ENTY:B','s:1','first','d:1','Unavailable','unavailable',null,null),
          ('s4','stops','MDVS:ENTY:A','s:3','other','d:3','Wrong source','wrong source',null,null),
          ('s5','stops','MDVS:ENTY:B','s:4','other','d:4','Octave Wood','octave wood','4','Pedal');
    """)
    c.executemany("insert into term_occurrence values (?, 'key_action','B','s:4','other',null,"
                  "'Mechanical','mechanical',null,null)", [(i,) for i in range(500)])
    c.execute('pragma query_only=on')

    @contextmanager
    def connect(_):
        yield c

    app = Flask(__name__)
    app.extensions['research_workbench'] = SimpleNamespace(
        manifest={'core': {'sha256': 'core'}, 'index': {'sha256': 'index'}},
        assert_binding=lambda: None, connect=connect,
    )
    register_connection_terms(app)
    yield app.test_client()
    c.close()


PATH = '/api/research-exploration/organ-terms?'


def test_wording_requires_matching_occurrence_source_and_organ(client):
    data = client.get(PATH + 'organ=A&limit=2').json
    assert data['total'] == 4 and data['hasMore']
    key, stop = data['items']
    assert key['id'] != stop['id'] and key['family'] == 'key_action' and stop['family'] == 'stop_action'
    assert key['organs'] is None and key['occurrences'] == 501
    assert stop['organs'] == stop['occurrences'] == 1
    assert key['examples'][0]['href'] == '/source/s%3A1'
    page = client.get(PATH + 'organ=A&limit=2&page=1&snapshot=core').json
    assert not page['hasMore'] and page['offset'] == 2
    word, division = page['items']
    assert division['family'] == 'divisions' and word['family'] == 'stops'
    assert (word['localOccurrences'], word['occurrences'], word['organs']) == (2, 3, 2)
    assert [x['pitch'] for x in word['examples']] == ['8', '4']
    assert word['examples'][1]['href'] == '/organs/A?tab=specification&description=d%3A2'
    assert word['examples'][1]['sourceHref'] == '/source/s%3A2'
    url = urlsplit(word['href'])
    assert url.path == '/vocab/usage/stops'
    assert parse_qs(url.query) == {'term': ['Octave  Wood'], 'match': ['exact'],
                                   'section': ['organs'], 'snapshot': ['core']}
    assert client.get(PATH + 'organ=A&q=wood+octave').json['items'] == [word]
    assert client.get(PATH + 'organ=A&q=missing').json['total'] == 0
    assert client.get(PATH + 'organ=A&page=100').json['total'] == 4
    assert client.get(PATH + 'organ=B').json['items'] == []


def test_term_views_enforce_query_boundaries(client):
    for query in ('q=hello', 'organ=A&limit=41', 'organ=A&organ=B', 'organ=A&unexpected=1', 'organ=A&page=-1'):
        assert client.get(PATH + query).status_code == 400
    assert client.get(PATH + 'organ=missing').status_code == 404
    assert client.get(PATH + 'organ=A&snapshot=old').status_code == 409
