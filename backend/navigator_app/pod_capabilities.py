"""Public POD discovery over explicit publication-safe readers and tables.

Counts describe retained records, never inferred physical objects. No source
payloads, local asset paths, credentials or operator tables enter this surface.
"""
from __future__ import annotations

from copy import deepcopy
from threading import Lock
from pathlib import Path
from urllib.parse import quote
import re
import os

from flask import jsonify, request
from .db import connect

SCHEMA = 'release_1_5_public'
CONTRACT = 'modavis.pod-explorer/v1'

# These are product tasks, not one card per implementation table.
FAMILIES = [
    ('organs', 'Organs', 'organ', 'organ records', 'Find an instrument and follow its separately attributed accounts.', '/organs', '/api/organs', 'Source coverage is not a worldwide census.'),
    ('actors', 'People & organizations', 'actor_directory_entry', 'directory entries', 'Explore identified actors and unresolved source mentions.', '/persons', '/api/persons', 'Directory entries include source mentions; they are not all distinct identified people.'),
    ('places', 'Places', 'place_detail', 'place records', 'Browse recorded venues, settlements and their geographic evidence.', '/pod-explorer?collection=places', '/api/pod/places', 'Place identifiers and source assertions remain distinct; approximate coordinates do not locate an organ.'),
    ('maps', 'Maps & movement', 'coordinate_assertion', 'coordinate assertions', 'Explore recorded geography, coordinate precision and qualified relocations.', '/map', '/api/map/summary.json', 'Current source locations, approximate localities and evidenced historical movements are distinct.'),
    ('events', 'Documented history', 'documented_event', 'event assertions', 'Follow interventions, participants and qualified dates.', '/events', '/api/events', 'Several sources may describe the same intervention; assertions are not unique historical events.'),
    ('accounts', 'Configuration accounts', 'specification_description', 'source accounts', 'Select dated or undated descriptions and compare captured stoplists.', '/use-cases/research-workbench?view=selection&section=configurations', '/api/workbench/selection', 'Account dates, physical states and source publication dates have separate meanings.'),
    ('components', 'Stops & pipework', 'specification_component', 'captured specification entries', 'Inspect stops, divisions, couplers and functional pipe positions in an organ account.', '/use-cases/research-workbench?view=terms&mode=stops', '/api/workbench/terms', 'Captured entries and calculated functional pipe positions are not counts of observed physical pipes.'),
    ('media', 'Images & media', 'public_media_reference', 'external media references', 'Find media-bearing organs and inspect source credits and rights.', '/organs?media_state=available', '/api/organs', 'Media are external references; original source media are not redistributed by this projection.'),
    ('sources', 'Sources & provenance', 'source_membership', 'source records', 'Browse source records and inspect the facts retained from each.', '/pod-explorer?collection=sources', '/api/pod/sources', 'Source membership establishes provenance, not independence between sources.'),
    ('literature', 'Literature', 'literature_publication', 'publication records', 'Search bibliographic records, digitized access and source citations.', '/literature', '/api/literature', 'A publication in the collection is not automatically associated with an organ.'),
    ('scores', 'Digital scores', 'digital_score', 'score records', 'Find source-backed editions, score assets and precomputed pitch ranges.', '/scores', '/api/scores', 'A computed musical range does not establish compatibility with, or projection onto, an organ.'),
    ('temperaments', 'Temperaments', 'tuning_system', 'tuning systems', 'Inspect cent vectors, source commentary and separately qualified organ wording.', '/temperaments', '/api/temperaments', 'Related family wording does not establish one exact tuning variant.'),
    ('virtual-instruments', 'Virtual instruments', 'virtual_instrument', 'virtual instruments', 'Explore documented sample sets and retained organ relationships.', '/virtual-instruments', '/api/virtual-instruments', 'Instrument binaries are not included; unresolved or probable relationships remain qualified.'),
    ('vocabulary', 'Vocabulary & terminology', 'vocabulary_concept', 'core concepts', 'Follow controlled concepts, source wording and contextual usage.', '/vocab', '/api/vocab/overview', 'The core concept count excludes separately versioned vocabulary resources and unnormalized source terms.'),
    ('research', 'Research workbench', None, None, 'Build selections, compare accounts and retain complete evidence packages.', '/use-cases/research-workbench', '/api/workbench/context', 'Snapshot, assessment and account revision pins identify the evidence behind a result.'),
    ('data-access', 'Data access & releases', None, None, 'Query a pinned snapshot and reuse entity, semantic and bulk exports.', '/pod-explorer?collection=data-access', '/api/graphql', 'Queries are read-only and bounded. Historical releases remain independently versioned.'),
]


def query_values(args, allowed):
    repeated = sorted(key for key, values in args.lists() if len(values) != 1)
    if repeated:
        raise ValueError('Repeated parameter: ' + ', '.join(repeated))
    unknown = sorted(set(args) - allowed)
    if unknown:
        raise ValueError('Unsupported parameter: ' + ', '.join(unknown))
    values = dict(args)
    if any(len(value) > 256 for value in values.values()):
        raise ValueError('Parameter exceeds 256 characters')
    for name, default, maximum in [('limit', 20, 50), ('offset', 0, 10000)]:
        raw = values.get(name, str(default))
        if not re.fullmatch(r'[0-9]+', raw) or not (1 if name == 'limit' else 0) <= int(raw) <= maximum:
            raise ValueError('Invalid ' + name)
        values[name] = int(raw)
    return values


def literal(value):
    return '%' + value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'


class PodCapabilities:
    def __init__(self, app, repository):
        self.app, self.repo = app, repository
        self._tables = None
        self._inventory = None
        self._lock = Lock()
        self._source_collections = None
        self._source_collections_lock = Lock()
        self._place_kinds = None
        self._place_kinds_lock = Lock()

    def tables(self):
        if self._tables is not None:
            return self._tables
        with self._lock:
            if self._tables is None:
                with connect(self.repo.settings) as conn:
                    rows = conn.execute(
                        "select table_name from information_schema.tables where table_schema=%s and table_type='BASE TABLE'",
                        (SCHEMA,),
                    ).fetchall()
                self._tables = frozenset(row['table_name'] for row in rows)
            return self._tables

    def inventory(self):
        tables = self.tables()
        manifest_counts = self.repo.public_manifest_table_counts()
        with self._lock:
            if self._inventory is not None:
                return deepcopy(self._inventory)
            primary = {item[2] for item in FAMILIES if item[2]} & tables
            if 'actor_directory_entry' not in tables and 'actor' in tables:
                primary.add('actor')
            counts = {name: manifest_counts[name] for name in primary if name in manifest_counts}
            missing = sorted(primary - counts.keys())
            if missing or 'rights_exclusion' in tables:
                with connect(self.repo.settings) as conn:
                    if missing:
                        sql = ' union all '.join(f"select '{table}' as name,count(*) as count from {SCHEMA}.{table}" for table in missing)
                        counts.update((row['name'], row['count']) for row in conn.execute(sql).fetchall())
                    exclusions = conn.execute(f'select category,rationale from {SCHEMA}.rights_exclusion where excluded_from_public=1 order by category').fetchall() if 'rights_exclusion' in tables else []
            else:
                exclusions = []
            self._inventory = {'tables': sorted(tables), 'counts': counts, 'sources': self.source_collections(), 'exclusions': exclusions}
            return deepcopy(self._inventory)

    def source_collections(self):
        if 'source_collection' not in self.tables():
            return []
        with self._source_collections_lock:
            if self._source_collections is None:
                with connect(self.repo.settings) as conn:
                    self._source_collections = conn.execute(
                        f'select source_key,source_record_count,canonical_organ_count from {SCHEMA}.source_collection order by source_key'
                    ).fetchall()
            return deepcopy(self._source_collections)

    def place_kinds(self):
        if 'place_detail' not in self.tables():
            return []
        with self._place_kinds_lock:
            if self._place_kinds is None:
                with connect(self.repo.settings) as conn:
                    rows = conn.execute(f'''select distinct place_kind from {SCHEMA}.place_detail
                        where place_kind is not null order by place_kind''').fetchall()
                self._place_kinds = tuple(row['place_kind'] for row in rows)
            return list(self._place_kinds)

    def document(self, *, include_place_kinds=True):
        inventory = self.inventory()
        work = self.app.extensions.get('research_workbench')
        health = self.app.extensions.get('capability_health')
        if health and not all(health.resource_state(key)['available'] for key in ('workbench', 'researchIndex')):
            work = None
        binding = {}
        if work:
            try:
                work.assert_binding()
                binding = work.binding()
            except (OSError, ValueError, RuntimeError):
                work = None
        # Retain only public snapshot identities, never paths or configuration.
        snapshot = binding.get('publicCoreSha256')
        families = []
        for key, title, table, unit, description, url, api, boundary in FAMILIES:
            if key == 'actors' and table not in inventory['tables']:
                table, unit = 'actor', 'identified actor records'
            available = table in inventory['tables'] if table else bool(work) if key == 'research' else True
            if key in {'accounts', 'components'}:
                available = available and bool(work)
            families.append({'id': key, 'title': title, 'description': description,
                             'count': inventory['counts'].get(table), 'unit': unit,
                             'available': available, 'url': url, 'api': api, 'boundary': boundary})
        release = self.repo.policy.release_version
        semantic_available = (health.resource_state('semanticDistributions')['available'] if health else
            bool(getattr(self.repo.settings, 'dataset_distribution_manifest_path', None)) and Path(self.repo.settings.dataset_distribution_manifest_path).is_file())
        reference_available = health.resource_state('vocabularyReference')['available'] if health else bool(os.getenv('NAVIGATOR_OMARO_MANIFEST'))
        return {'contract': CONTRACT, 'release': release, 'readOnly': True,
                'snapshot': snapshot, 'assessment': binding.get('occurrenceAssessmentSha256'),
                'families': families, 'sources': inventory['sources'], 'exclusions': inventory['exclusions'],
                **({'placeKinds': self.place_kinds()} if include_place_kinds else {}),
                'countScope': 'Exact rows in this public release, using its verified export inventory where available.',
                'baseTableCount': len(inventory['tables']),
                'dataAccess': {'graphqlAvailable': bool(work) and 'public_graphql' in self.app.view_functions,
                    'graphqlEndpoint': '/api/graphql', 'entityKinds': ['organ', 'person', 'organization', 'place', 'name', 'virtual_instrument'],
                    'profiles': ['modavis', 'cidoc', 'pon', 'edm'],
                    'semanticDistributionsAvailable': semantic_available,
                    'vocabularyReferenceAvailable': reference_available,
                    'distributionManifest': f'/dataset/pod/version/{quote(release, safe="")}/distribution-manifest.json',
                    'releaseContext': '/api/release-context', 'researchPackages': bool(work) and bool(self.app.config.get('RESEARCH_PACKAGE_LICENSE') or os.getenv('NAVIGATOR_RESEARCH_PACKAGE_LICENSE'))}}

    def readiness(self):
        return {'available': True, 'contract': CONTRACT, 'baseTableCount': len(self.tables()),
                'readOnly': True, 'countScope': 'immutable release repository'}

    def sources(self, values):
        clauses, parameters = [], {'limit': values['limit'], 'offset': values['offset']}
        if values.get('source'):
            clauses.append('s.source_key=%(source)s'); parameters['source'] = values['source']
        if values.get('q'):
            clauses.append("(s.native_identifier ilike %(q)s escape '\\' or s.source_key ilike %(q)s escape '\\' or o.label ilike %(q)s escape '\\')")
            parameters['q'] = literal(values['q'])
        source_table = f'{SCHEMA}.source_membership s'
        organ_join = f' join {SCHEMA}.organ o on o.mdvs_id=s.organ_mdvs_id'
        where = ' where ' + ' and '.join(clauses) if clauses else ''
        total = self.repo.public_manifest_table_counts().get('source_membership') if not clauses else None
        with connect(self.repo.settings) as conn:
            columns = 's.source_record_id,s.source_key,s.native_identifier,s.organ_mdvs_id'
            page_order = 'order by s.source_key,s.source_record_id limit %(limit)s offset %(offset)s'
            if values.get('q'):
                relation = source_table + organ_join
                total = conn.execute(f'select count(*) as n from {relation}{where}', parameters).fetchone()['n']
                rows = conn.execute(f'select {columns},o.label from {relation}{where} {page_order}', parameters).fetchall()
            else:
                # The public schema requires every source membership to reference
                # an organ, so labels can be joined after selecting the page.
                if total is None:
                    total = conn.execute(f'select count(*) as n from {source_table}{where}', parameters).fetchone()['n']
                rows = conn.execute(f'''select {columns},o.label
                    from (select {columns} from {source_table}{where} {page_order}) s{organ_join}
                    order by s.source_key,s.source_record_id''', parameters).fetchall()
        return {'total': total, 'items': [{'id': row['source_record_id'], 'title': row['source_key'] + ': ' + (row['native_identifier'] or row['source_record_id']),
            'description': row['label'], 'source': row['source_key'], 'url': '/source/' + quote(row['source_record_id'], safe=''),
            'organUrl': '/organs/' + quote(row['organ_mdvs_id'].removeprefix('MDVS:ENTY:'), safe='')} for row in rows],
            'limit': values['limit'], 'offset': values['offset'], 'unit': 'source records', 'readOnly': True}

    def places(self, values):
        clauses, parameters = [], {'limit': values['limit'], 'offset': values['offset']}
        if values.get('q'):
            clauses.append("(preferred_name ilike %(q)s escape '\\' or mdvs_id=%(id)s)")
            parameters.update(q=literal(values['q']), id=values['q'])
        if values.get('kind'):
            clauses.append('place_kind=%(kind)s'); parameters['kind'] = values['kind']
        where = ' where ' + ' and '.join(clauses) if clauses else ''
        total = self.repo.public_manifest_table_counts().get('place_detail') if not clauses else None
        with connect(self.repo.settings) as conn:
            if values.get('kind') and conn.execute(
                f'select 1 from {SCHEMA}.place_detail where place_kind=%(kind)s limit 1', parameters
            ).fetchone() is None:
                raise ValueError('Unknown place kind')
            if total is None:
                total = conn.execute(f'select count(*) as n from {SCHEMA}.place_detail{where}', parameters).fetchone()['n']
            rows = conn.execute(f'''select mdvs_id,preferred_name,place_kind,coordinate_state
                from {SCHEMA}.place_detail{where} order by preferred_name,mdvs_id limit %(limit)s offset %(offset)s''', parameters).fetchall()
        return {'total': total, 'items': [{'id': row['mdvs_id'], 'title': row['preferred_name'], 'description': row['place_kind'],
            'qualification': row['coordinate_state'], 'url': '/places/' + quote(row['mdvs_id'].removeprefix('MDVS:LOCN:'), safe='')} for row in rows],
            'limit': values['limit'], 'offset': values['offset'], 'unit': 'place records', 'readOnly': True}


def register_pod_capabilities(app, repository):
    catalog = PodCapabilities(app, repository)
    app.extensions['pod_capabilities'] = catalog

    @app.get('/api/pod/capabilities')
    def pod_capabilities():
        if request.args and request.args.to_dict(flat=False) != {'include_place_kinds': ['0']}:
            return jsonify({'error': 'Use include_place_kinds=0 to omit place filter choices'}), 400
        response = jsonify(catalog.document(include_place_kinds=not request.args))
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/api/pod/place-kinds')
    def pod_place_kinds():
        if request.args:
            return jsonify({'error': 'This endpoint accepts no query parameters'}), 400
        return jsonify({'placeKinds': catalog.place_kinds()})

    @app.get('/api/pod/sources')
    def pod_sources():
        try:
            return jsonify(catalog.sources(query_values(request.args, {'q', 'source', 'limit', 'offset'})))
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 400

    @app.get('/api/pod/places')
    def pod_places():
        try:
            return jsonify(catalog.places(query_values(request.args, {'q', 'kind', 'limit', 'offset'})))
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 400

    from .pod_related_resources import register_pod_related_resources
    register_pod_related_resources(app, repository)
    return catalog
