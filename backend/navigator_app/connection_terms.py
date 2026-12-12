"""Indexed wording links between organ records and the public terminology views."""
from __future__ import annotations

import hashlib
from urllib.parse import quote, urlencode

from flask import request

from .organological_research import organ_url
from .public_query_cache import BoundedQueryCache
from .research_workbench import canonical, full_id, norm
from .vocabulary_query import (
    bounded_integer, byte_response, query_arguments, require_snapshot, vocabulary_endpoint, workbench_resource,
)

# These are source-wording families exposed by vocabulary_usage. Field and
# occurrence ID must both match. A label alone is never evidence of a link.
FAMILIES = (
    'key_action', 'stop_action', 'action_system', 'windchests', 'wind_system', 'wind_pressure',
    'pitch_standard', 'temperament', 'stops', 'divisions', 'accessory', 'coupler', 'keyboard',
    'console', 'case', 'compound_stop', 'manual_compass', 'pedal_compass', 'manual_total',
    'stop_total', 'rank_total', 'pipe_total', 'functional_pipe_position',
)
MAX_EXAMPLES = 6
# Distinct organs require random table lookups. Frequent terms use the exact
# covering-index occurrence count, with full statistics on the usage page.
DISTINCT_LIMIT = 256


def _wordings(c, organ, terms, limit, offset):
    def matches(*values):
        value = norm(' '.join(str(v or '') for v in values))
        return all(term in value for term in terms)

    c.create_function('term_matches', 4, matches, deterministic=True)
    c.create_function('term_key', 1, norm, deterministic=True)
    families = ','.join('(?,?)' for _ in FAMILIES)
    values = [value for rank, family in enumerate(FAMILIES) for value in (family, rank)]
    # term_occurrence is indexed by (kind, search, id), not organ. Start at
    # the small organ-specific indexes, then confirm public occurrence IDs.
    sql = f"""
        with families(kind, rank) as (values {families}),
        candidates as materialized (
            select component_id id, source_record_id source, label,
                case component_type when 'stop' then 'stops' when 'division' then 'divisions'
                                    else component_type end kind
            from core.specification_component indexed by component_organ where organ_mdvs_id=?
            union all
            select fact_id, source_record_id, display_value, family
            from core.technical_fact indexed by fact_organ where organ_mdvs_id=?
        ), matched as materialized (
            select f.rank,t.id,t.kind,t.search,t.label,t.source,t.source_key,t.description,t.pitch,t.division
            from candidates a join families f on f.kind=a.kind
            cross join term_occurrence t indexed by term_kind_name
            where t.kind=a.kind and t.search=term_key(a.label) and t.id=a.id
                and t.organ=? and t.source=a.source and length(t.label) between 1 and 500
                and t.search!='' and term_matches(t.label,t.pitch,t.division,t.kind)
        ), grouped as materialized (
            select rank,kind,search,count(*) occurrences from matched group by rank,kind,search
        ), visible as materialized (
            select * from grouped order by rank,search limit ? offset ?
        ), examples as (
            select m.*, v.occurrences,
                   row_number() over(partition by m.kind,m.search order by m.id) ordinal
            from matched m join visible v on m.kind=v.kind and m.search=v.search
        )
        select total,examples.* from (select count(*) total from grouped)
        left join examples on ordinal<=? order by rank,search,ordinal
    """
    rows = c.execute(sql, [*values, organ, organ, organ, limit, offset, MAX_EXAMPLES]).fetchall()
    return rows[0]['total'], [row for row in rows if row['id'] is not None]


def _totals(c, keys):
    if not keys:
        return {}
    wanted = ','.join('(?,?)' for _ in keys)
    sql = f"""
        with wanted(kind,search) as (values {wanted}), counts as materialized (
            select w.*,(select count(*) from term_occurrence t indexed by term_kind_name
                        where t.kind=w.kind and t.search=w.search) occurrences
            from wanted w
        )
        select m.*,case when occurrences<=? then (
            select count(distinct organ) from term_occurrence t indexed by term_kind_name
            where t.kind=m.kind and t.search=m.search
        ) end organs from counts m
    """
    values = [value for key in keys for value in key]
    return {(r['kind'], r['search']): (r['occurrences'], r['organs'])
            for r in c.execute(sql, [*values, DISTINCT_LIMIT])}


def organ_terms(work, args):
    snapshot = work.manifest['core']['sha256']
    require_snapshot(args, snapshot)
    if not args.get('organ', '').strip():
        raise ValueError('Select an organ')
    organ = full_id(args['organ'])
    limit = bounded_integer(args, 'limit', 8, 1, 40)
    offset = bounded_integer(args, 'page', 0, 0, 100000) * limit
    terms = norm(args.get('q')).split()
    with work.connect(5) as c:
        if not c.execute('select 1 from core.organ where mdvs_id=?', (organ,)).fetchone():
            raise LookupError('Organ not found')
        total, rows = _wordings(c, organ, terms, limit, offset)
        items = {}
        for row in rows:
            key = row['kind'], row['search']
            if key not in items:
                params = urlencode({'term': row['label'], 'match': 'exact', 'section': 'organs', 'snapshot': snapshot})
                items[key] = {
                    'id': 'term:' + hashlib.sha256(canonical(key).encode()).hexdigest()[:24],
                    'family': row['kind'], 'label': row['label'], 'examples': [],
                    'localOccurrences': row['occurrences'], 'href': '/vocab/usage/' + row['kind'] + '?' + params,
                }
            href = '/source/' + quote(row['source'], safe='')
            if row['description']:
                href = organ_url(organ) + '?' + urlencode({'tab': 'specification', 'description': row['description']})
            items[key]['examples'].append({
                'label': row['label'], 'pitch': row['pitch'], 'division': row['division'],
                'source': row['source_key'], 'href': href, 'sourceHref': '/source/' + quote(row['source'], safe=''),
            })
        for key, counts in _totals(c, items).items():
            items[key]['occurrences'], items[key]['organs'] = counts
    return {'organ': organ, 'publicCoreSha256': snapshot, 'offset': offset, 'total': total,
            'hasMore': offset + len(items) < total, 'items': list(items.values())}


def register_connection_terms(app):
    cache = BoundedQueryCache(max_entries=64, max_bytes=2 * 1024 * 1024, ttl=300)

    @app.get('/api/research-exploration/organ-terms')
    @vocabulary_endpoint
    def connection_terms():
        args = query_arguments(request.args, {'organ', 'limit', 'q', 'snapshot', 'page'}, pins={'snapshot'})
        work = workbench_resource(app)
        key = canonical([work.manifest['core']['sha256'], work.manifest['index']['sha256'], args])
        body, _ = cache.get_or_create(key, lambda: canonical(organ_terms(work, args)).encode(), timeout=5)
        return byte_response(body, 'application/json')
