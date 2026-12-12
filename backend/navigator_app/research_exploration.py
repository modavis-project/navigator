"""Bounded charts and connection exploration over immutable research evidence."""
import csv,hashlib,io,json,os,sqlite3
from functools import lru_cache
from itertools import chain
import unicodedata
from pathlib import Path
from urllib.parse import quote, urlencode
from flask import request,Response,jsonify
from .exploration_policy import bucket_sql,bucket_label,COUNTS,FAMILIES,POLICY
from .research_workbench import norm,canonical,full_id
from .organological_research import actor_url,digest,organ_url
from .public_query_identity import MAX_SEARCH_TEXT_LENGTH, normalize_search_text
from .public_query_cache import BoundedQueryCache

MODES={'shared':'Shared organs','joint':'Joint controlled event assertions','later':'Later work by connected actor','earlier':'Earlier work by connected actor'}

def bind(work):
    return {'publicCoreSha256':work.manifest['core']['sha256'],'researchIndexSha256':work.manifest['index']['sha256'],'querySha256':digest(Path(__file__))}

def validate(args,allowed,work):
    if set(args)-set(allowed) or any(len(v)>500 for v in args.values()):raise ValueError('Invalid research parameters')
    if args.get('snapshot') and args['snapshot']!=work.manifest['core']['sha256']:raise RuntimeError('Requested core snapshot is unavailable')
    page=int(args.get('page','0'))
    if not 0<=page<=100000:raise ValueError('Invalid page')
    return page

class Exploration:
    def __init__(self,path,work):
        self.path=Path(path);self.manifest=json.loads(self.path.read_text());self.sha=digest(self.path)
        m=self.manifest
        if m['contract']!='modavis.navigator-research-exploration/v1' or m['coreSha256']!=work.manifest['core']['sha256'] or m['workbenchIndexSha256']!=work.manifest['index']['sha256']:raise ValueError('Exploration inputs differ')
        if m['policySha256']!=digest(Path(__file__).with_name('exploration_policy.py')):raise ValueError('Exploration policy differs')
        self.db=(self.path.parent/m['coverage']['path']).resolve()
        if digest(self.db)!=m['coverage']['sha256']:raise ValueError('Exploration coverage differs')
    def coverage(self,family,source,dimension):
        c=sqlite3.connect(self.db.as_uri()+'?mode=ro&immutable=1',uri=True);c.row_factory=sqlite3.Row
        from .db import constrain_sqlite_reads
        try:
            constrain_sqlite_reads(c, 10)
            return [dict(r) for r in c.execute('select * from coverage where family=? and scope=? and dimension=? order by bucket',(family,source or '*',dimension))]
        finally:c.close()

@lru_cache(maxsize=96)
def _term_counts(index,core,root,family,term,match,source,dimension):
    # Cache aggregate rows only; scoped evidence remains in the normal usage API.
    import time
    c=sqlite3.connect(Path(index).as_uri()+'?mode=ro&immutable=1',uri=True);c.row_factory=sqlite3.Row
    from .db import constrain_sqlite_reads
    try:constrain_sqlite_reads(c, 10)
    except BaseException:
        c.close()
        raise
    where='kind=? and search'+('=?' if match=='exact' else " like ? escape '\\'")
    key=norm(term) if match=='exact' else '%'+norm(term).replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
    values=[family,key]
    if source:where+=' and source_key=?';values.append(source)
    try:return [dict(r) for r in c.execute('select '+bucket_sql(dimension)+' bucket,'+COUNTS+' from term_occurrence indexed by term_kind_name where '+where+' group by 1 order by 1',values)]
    finally:c.close()

def distribution(work,explore,family,args,export=False):
    page=validate(args,{'term','match','source','dimension','page','snapshot','analysis','zeros','format'},work)
    if family not in FAMILIES:raise LookupError('Unknown terminology family')
    term=args.get('term','');match=args.get('match','exact');dimension=args.get('dimension','source');source=args.get('source','')
    if not norm(term) or match not in ('exact','contains') or dimension not in ('source','country','period','pitch','division') or (family=='activities' and dimension in ('pitch','division')):raise ValueError('Invalid term, match mode or distribution dimension')
    if args.get('analysis') and args['analysis']!=explore.sha:raise RuntimeError('Requested analysis snapshot is unavailable')
    if args.get('zeros','no') not in ('yes','no'):raise ValueError('Invalid zero-count scope')
    if args.get('format','json') not in ('json','csv','ro-crate'):raise ValueError('Invalid export format')
    matched=_term_counts(str(work.index),work.manifest['core']['sha256'],work.manifest['index']['sha256'],family,term,match,source,dimension)
    denominators={r['bucket']:r for r in explore.coverage(family,source,dimension)}
    if not denominators:raise LookupError('No recorded coverage for this source and family')
    base=explore.coverage(family,source,'all')[0]
    by_bucket={r['bucket']:r for r in matched};rows=[]
    for bucket,den in denominators.items():
        x=by_bucket.get(bucket,dict.fromkeys(['occurrences','organs','sourceRecords','accounts','records'],0))
        if not x['occurrences'] and args.get('zeros','no')=='no':continue
        unit='records' if family=='activities' else 'accounts'
        r={'bucket':bucket,'label':bucket_label(dimension,bucket),'matches':{k:x[k] for k in ['occurrences','organs','sourceRecords','accounts','records']},'coverage':{k:den[k] for k in ['occurrences','organs','sourceRecords','accounts','records']}}
        for k in r['matches']:assert r['matches'][k]<=r['coverage'][k],'Matching count exceeds coverage'
        r['accountPercent']=100*x[unit]/den[unit] if den[unit] else None
        r['occurrencePercent']=100*x['occurrences']/den['occurrences'] if den['occurrences'] else None
        r['href']='/vocab/usage/'+family+'?'+urlencode({'term':term,'match':match,'snapshot':work.manifest['core']['sha256'],'dimension':dimension,'bucket':bucket,**({'source':source} if source else {})})
        rows.append(r)
    rows.sort(key=(lambda x:(not x['bucket'].startswith('y:'),int(x['bucket'][2:]) if x['bucket'].startswith('y:') else 0,x['bucket'])) if dimension=='period' else (lambda x:(-x['matches']['occurrences'],x['bucket'])))
    total=len(rows);offset=page*15
    selection={k:args.get(k,default) for k,default in [('term',term),('match','exact'),('source',''),('dimension','source'),('zeros','no')]}
    identity={**bind(work),'analysisSha256':explore.sha,'policySha256':explore.manifest['policySha256']}
    return {**identity,'family':family,'term':term,'match':match,'dimension':dimension,'source':source,'items':rows if export else rows[offset:offset+15],'total':total,'offset':0 if export else offset,'hasMore':False if export else offset+15<total,'completeSelection':export,'selection':selection,'selectionSha256':hashlib.sha256(canonical({'binding':identity,'selection':selection}).encode()).hexdigest(),'unit':'recorded events' if family=='activities' else 'accounts with recorded '+family+' entries','coverage':{k:base[k] for k in ['occurrences','organs','sourceRecords','accounts','records']},'matchingOccurrences':sum(r['occurrences'] for r in matched),'method':POLICY,'zeroMeaning':'Zero matching documentation in this bucket, not absence from an instrument or historical population.'}

# The page size limits DOM nodes and evidence payloads. Complete selections
# have a separate budget and must fail explicitly rather than silently clip.
NETWORK_PAGE_LIMIT = 40
NETWORK_EXPORT_LIMIT = 5000
CROSS_LINK_LIMIT = 80
BUCKETS = {'1': 'weight=1', '2': 'weight=2', '3-4': 'weight between 3 and 4', '5+': 'weight>=5'}
NETWORK_METHOD = (
    'Counts include all retained attributions, including unresolved and unassessed identities. '
    'Shared organs are catalogue associations. Joint counts are controlled source event assertions. '
    'Directed counts are strictly ordered non-overlapping pairs of eligible event assertions on one '
    'organ, excluding actors jointly present in either event. None establishes collaboration, '
    'apprenticeship, family ties, company succession or continuity of physical fabric. '
    'Source assertions can repeat historical events.'
)


def _search_key(value):
    text = norm(value)
    if text.isascii():
        return text
    return ''.join(ch for ch in unicodedata.normalize('NFD', text) if not unicodedata.combining(ch))


def _network_actor(connection, identifier):
    row = connection.execute('select * from research.actor where id=?', (identifier,)).fetchone()
    if not row:
        raise LookupError('Actor not found')
    return {**dict(row), 'href': actor_url(identifier, row['kind'])}


def _identity_notes(work, actors):
    # Limit the attached findings to actors on the current page.
    selected = {row['id']: row for row in actors}
    for row in actors:
        row['identityNotes'] = []
    for group in getattr(work, 'identities', {}).get('groups', []):
        for member in group.get('actors', []):
            row = selected.get(member['mdvs_id'])
            if row:
                row['identityNotes'].append({
                    'cohort': group['nativeId'], 'finding': group.get('finding'),
                    'remaining': group.get('remaining'),
                })


def _evidence_href(left, right, mode, snapshot):
    section = {'shared': 'organs', 'joint': 'events'}.get(mode, 'sequences')
    return '/use-cases/research-workbench?' + urlencode({
        'view': 'selection', 'section': section,
        'actor': left, 'other': right, 'snapshot': snapshot,
    })


def _sequence_join(mode):
    # Start with one actor's indexed participation. Only strictly separated
    # intervals count, and neither event may include both actors.
    order = 'a.end<b.start' if mode == 'later' else 'b.end<a.start'
    return f'''from research.participant p
        join research.event a on a.id=p.event
        join research.event b on b.organ=a.organ and {order}
        join research.participant q on q.event=b.id
        where p.actor=:actor and q.actor!=:actor and a.eligible=1 and b.eligible=1
          and not exists(select 1 from research.participant x where x.actor=:actor and x.event=b.id)
          and not exists(select 1 from research.participant y where y.actor=q.actor and y.event=a.id)'''


def _sequence_weights(connection, mode, params, cache):
    # A chronology join can traverse thousands of events. Share just the
    # compact weights across pages, filters and exports of this immutable
    # research database. Labels, evidence and identity notes stay paged.
    sql = f"""select json_group_array(json_array(id,weight,organs)) from (
        select q.actor id,count(*) weight,count(distinct a.organ) organs
        {_sequence_join(mode)} group by q.actor
    )"""

    def read():
        return connection.execute(sql, params).fetchone()[0].encode()

    if cache is None:
        return read().decode()
    key = canonical([params['actor'], mode])
    payload, _ = cache.get_or_create(key, read, timeout=10)
    return payload.decode()


def _peer_page(connection, mode, params, sequences=None):
    if mode in ('shared', 'joint'):
        # Keep payloads (including the audit) out of the sort and counts.
        edges = f'''select other id, {mode} weight, null organs
            from research.neighbor where actor=:actor and {mode}>0'''
        extra = ', n.shared, n.joint, n.audit'
        details = 'left join research.neighbor n on n.actor=:actor and n.other=v.id'
    else:
        params['weights'] = _sequence_weights(connection, mode, params, sequences)
        edges = '''select json_extract(value,'$[0]') id,json_extract(value,'$[1]') weight,
                          json_extract(value,'$[2]') organs from json_each(:weights)'''
        extra = ', v.organs'
        details = ''
    filters = []
    if params['kind']:
        filters.append('a.kind=:kind')
    if params['q']:
        filters.append('graph_match(a.label,a.id)')
    where = 'where ' + ' and '.join(filters) if filters else ''
    bucket = BUCKETS.get(params['bucket'], '1=1')
    # One evaluation of the expensive sequence join per query. Even an
    # out-of-range page returns the full facet counts for the active search.
    sql = f'''with edges as ({edges}), ranked as materialized (
            select e.id,e.weight,e.organs from edges e join research.actor a on a.id=e.id {where}
        ), counts as (
            select count(*) filter (where {bucket}) total,
                count(*) filter (where weight=1) singles,
                count(*) filter (where weight=2) doubles,
                count(*) filter (where weight between 3 and 4) mid,
                count(*) filter (where weight>=5) multiple from ranked
        ), visible as (
            select * from ranked where {bucket} order by weight desc,id limit :limit offset :offset
        )
        select c.*,v.id,v.weight,a.label,a.kind {extra}
        from counts c left join visible v on 1=1
        left join research.actor a on a.id=v.id {details}
        order by v.weight desc,v.id'''
    cursor = connection.execute(sql, params)
    first = cursor.fetchone()
    keys = ('singles', 'doubles', 'mid', 'multiple')
    counts = dict(zip(BUCKETS, (first[key] for key in keys)))
    rows = [{k: row[k] for k in row.keys() if k != 'total' and k not in keys}
            for row in chain((first,), cursor) if row['id'] is not None]
    return rows, first['total'], counts


def _visible_links(connection, rows, mode, snapshot):
    ids = [row['id'] for row in rows]
    if len(ids) < 2:
        return [], False
    placeholders = ','.join('?' for _ in ids)
    sql = f'''select min(actor,other) left_id, max(actor,other) right_id,
                  max(shared) shared, max(joint) joint
              from research.neighbor
              where actor in ({placeholders}) and other in ({placeholders})
              and actor!=other and {mode}>0
              group by 1,2 order by max({mode}) desc,1,2 limit ?'''
    links = []
    for row in connection.execute(sql, ids + ids + [CROSS_LINK_LIMIT + 1]):
        left, right = row['left_id'], row['right_id']
        links.append({'from': left, 'to': right, 'shared': row['shared'],
                      'joint': row['joint'], 'weight': row[mode],
                      'evidenceHref': _evidence_href(left, right, mode, snapshot)})
    return links[:CROSS_LINK_LIMIT], len(links) > CROSS_LINK_LIMIT


def _pair_page(connection, mode, params):
    if mode == 'shared':
        select = 'a.organ organ,null first_id,null second_id'
        join = '''from research.association a join research.association b on a.organ=b.organ
            where a.actor=:actor and b.actor=:other'''
        order = 'label,organ'
    elif mode == 'joint':
        select = 'a.organ organ,a.id first_id,a.id second_id,a.start first_year'
        join = '''from research.participant p join research.event a on a.id=p.event
            join research.participant q on q.event=p.event
            where p.actor=:actor and q.actor=:other and a.eligible=1'''
        order = 'first_year is null,first_year,first_id'
    else:
        years = 'a.end first_year,b.start second_year' if mode == 'later' else 'b.end first_year,a.start second_year'
        select = f'a.organ organ,a.id first_id,b.id second_id,{years}'
        join = _sequence_join(mode) + ' and q.actor=:other'
        order = 'first_year,second_year,' + ('first_id,second_id' if mode == 'later' else 'second_id,first_id')
    search = 'where graph_match(o.label,o.id)' if params['q'] else ''
    sql = f'''with pairs as (select {select} {join}), matches as materialized (
            select pairs.*,o.label from pairs join research.organ o on o.id=pairs.organ {search}
        ), visible as (select * from matches order by {order} limit :limit offset :offset)
        select total,visible.* from (select count(*) total from matches)
        left join visible on 1=1 order by {order}'''
    result = connection.execute(sql, params).fetchall()
    return [r for r in result if r['organ'] is not None], result[0]['total']


def _event_link(identifier):
    return '/events/' + quote(identifier, safe='')


def _source_entry(payload, role):
    source = payload.get('source_record_id')
    entry = {'source': (payload.get('source_key') or '').removeprefix('src:'), 'role': role or ''}
    if source:
        entry['sourceUrl'] = '/source/' + quote(source, safe='')
    return entry


def _event_entry(row, payload, actor):
    roles = dict.fromkeys(p['role'] for p in (payload.get('participants') or [])
                          if p.get('targetId') == actor and p.get('role'))
    dates = dict.fromkeys(d['expression'] for d in (payload.get('dates') or []) if d.get('expression'))
    # Retain qualified date expressions and distinguish a source role from
    # the controlled event type. A missing participant role stays empty.
    return {**_source_entry(payload, ', '.join(roles)),
            'date': ' / '.join(dates), 'eventUrl': _event_link(row['id']),
            'activity': payload.get('controlled_event_type'),
            'sourceActivity': payload.get('source_event_type')}


def _comparison_items(connection, mode, rows, actor, other):
    if not rows:
        return []
    items = []
    by_organ = {}
    events = {}
    for row in rows:
        organ = row['organ']
        href = organ_url(organ)
        identifier = (organ if mode == 'shared' else row['first_id'] if mode == 'joint'
                      else canonical([row['first_id'], row['second_id']]))
        item = {'id': identifier, 'label': row['label'], 'organ': organ, 'organHref': href,
                'href': _event_link(identifier) if mode == 'joint' else href,
                'left': [], 'right': []}
        items.append(item)
        if mode == 'shared':
            by_organ[organ] = item
        else:
            for field, side in (('first_id', 'left'), ('second_id', 'right')):
                events.setdefault(row[field], []).append((item, side))
    # Fetch only the selected evidence in batches. For shared organs, include
    # all documented roles, even when the event lacks a controlled type.
    ids = list(by_organ or events)
    for start in range(0, len(ids), 200):
        batch = ids[start:start + 200]
        slots = ','.join('?' for _ in batch)
        if mode == 'shared':
            sql = f'''select e.*,p.actor from research.event e
                join research.participant p on p.event=e.id
                where p.actor in (?,?) and e.organ in ({slots})
                order by e.start is null,e.start,e.id'''
            for row in connection.execute(sql, [actor, other] + batch):
                side = 'left' if row['actor'] == actor else 'right'
                by_organ[row['organ']][side].append(_event_entry(row, json.loads(row['payload']), row['actor']))
            sql = f'''select organ,actor,payload from research.assertion
                where actor in (?,?) and organ in ({slots}) order by id'''
            for row in connection.execute(sql, [actor, other] + batch):
                side = 'left' if row['actor'] == actor else 'right'
                payload = json.loads(row['payload'])
                entry = _source_entry(payload, payload.get('relation_role'))
                entry['assertionId'] = payload.get('assertion_id')
                by_organ[row['organ']][side].append(entry)
        else:
            for row in connection.execute(f'select id,payload from research.event where id in ({slots})', batch):
                payload = json.loads(row['payload'])
                for item, side in events[row['id']]:
                    item[side].append(_event_entry(row, payload, actor if side == 'left' else other))
    return items


def network(work, args, export=False, *, sequences=None):
    page = validate(args, {'actor', 'mode', 'page', 'snapshot', 'assessment', 'format',
                           'limit', 'q', 'kind', 'bucket', 'other', 'crosslinks'}, work)
    identifier = full_id(args.get('actor', ''))
    mode = args.get('mode', 'shared')
    other = full_id(args['other']) if args.get('other') else None
    kind = args.get('kind', '')
    query = normalize_search_text(args.get('q'))
    bucket = args.get('bucket', '')
    limit = int(args.get('limit', '8'))
    crosslinks = args.get('crosslinks', 'no')
    if mode not in MODES:
        raise ValueError('Invalid connection type')
    if not 1 <= limit <= NETWORK_PAGE_LIMIT or len(query) > MAX_SEARCH_TEXT_LENGTH:
        raise ValueError('Invalid network page size or search length')
    if kind not in ('', 'person', 'organization') or (bucket and bucket not in BUCKETS):
        raise ValueError('Invalid network filter')
    if other and (kind or bucket or other == identifier):
        raise ValueError('Select two distinct actors without peer filters')
    if crosslinks not in ('yes', 'no') or (crosslinks == 'yes' and (other or mode not in ('shared', 'joint'))):
        raise ValueError('Cross-links require a shared-organ or joint-event network')
    if args.get('format', 'json') not in ('json', 'ro-crate'):
        raise ValueError('Network exports use JSON')
    assessment = work.manifest.get('identities', {}).get('sha256')
    if args.get('assessment') and args['assessment'] != assessment:
        raise RuntimeError('Requested identity assessment is unavailable')

    binding = {**bind(work), 'identityEvidenceSha256': assessment,
               'connectionIndexSha256': work.research.manifest.get('files', {}).get('research.sqlite', {}).get('sha256')}
    selection = {'actor': identifier, 'mode': mode}
    selection.update({k: v for k, v in [('kind', kind), ('bucket', bucket), ('q', query), ('other', other)] if v})
    snapshot = binding['publicCoreSha256']
    offset = 0 if export else page * limit
    params = {'actor': identifier, 'other': other, 'kind': kind, 'q': query, 'bucket': bucket,
              'limit': NETWORK_EXPORT_LIMIT + 1 if export else limit, 'offset': offset}
    extra = {}
    with work.connect(10) as c:
        focus = _network_actor(c, identifier)
        if query:
            terms = _search_key(query).split()

            def matches(label, record_id):
                value = _search_key(f'{label} {record_id}')
                return all(term in value for term in terms)

            c.create_function('graph_match', 2, matches, deterministic=True)

        if other:
            peer = _network_actor(c, other)
            rows, total = _pair_page(c, mode, params)
        else:
            rows, total, buckets = _peer_page(c, mode, params, sequences)
        if export and total > NETWORK_EXPORT_LIMIT:
            raise OverflowError('More than 5,000 connections. Narrow the selection. No partial export was produced.')

        if other:
            _identity_notes(work, [focus, peer])
            left, right = (other, identifier) if mode == 'earlier' else (identifier, other)
            extra = {'other': peer, 'evidenceHref': _evidence_href(left, right, mode, snapshot)}
            items = _comparison_items(c, mode, rows, identifier, other)
        else:
            items = rows
            _identity_notes(work, [focus, *items])
            links, truncated = ([], False)
            if crosslinks == 'yes' and not export:
                links, truncated = _visible_links(c, rows, mode, snapshot)
            extra = {'buckets': buckets, 'crossLinks': links, 'crossLinksTruncated': truncated}
            for item in items:
                item['href'] = actor_url(item['id'], item['kind'])
                left, right = (item['id'], identifier) if mode == 'earlier' else (identifier, item['id'])
                item.update({'from': left, 'to': right, 'directed': mode in ('earlier', 'later'),
                             'evidenceHref': _evidence_href(left, right, mode, snapshot)})
                item['exploreHref'] = '/use-cases/builder-workshop-networks?' + urlencode({
                    'actor': item['id'], 'network': 'yes', 'networkMode': mode,
                    'snapshot': snapshot, 'assessment': assessment or ''})

    signature = canonical({'binding': binding, 'selection': selection}).encode()
    return {**binding, **extra, 'focus': focus, 'mode': mode, 'title': MODES[mode],
            'items': items, 'total': total, 'offset': offset, 'hasMore': offset + len(items) < total,
            'completeSelection': export, 'selection': selection, 'selectionSha256': hashlib.sha256(signature).hexdigest(),
            'method': NETWORK_METHOD}

def csv_distribution(data):
    out=io.StringIO();w=csv.writer(out);w.writerow(['bucket','label','matching_occurrences','coverage_occurrences','matching_accounts','coverage_accounts','matching_events_or_records','coverage_events_or_records','matching_organs','coverage_organs','account_or_event_percent','occurrence_percent','evidence_url','selection_sha256','core_sha256','analysis_sha256'])
    def safe(x):return "'"+x if isinstance(x,str) and x.lstrip().startswith(('=','+','-','@')) else x
    for r in data['items']:
        w.writerow([safe(x) for x in [r['bucket'],r['label'],r['matches']['occurrences'],r['coverage']['occurrences'],r['matches']['accounts'],r['coverage']['accounts'],r['matches']['records'],r['coverage']['records'],r['matches']['organs'],r['coverage']['organs'],r['accountPercent'],r['occurrencePercent'],'https://navigator.modavis.org'+r['href'],data['selectionSha256'],data['publicCoreSha256'],data['analysisSha256']]])
    return out.getvalue()

def register_exploration(app):
    from .connection_terms import register_connection_terms
    register_connection_terms(app)
    work=app.extensions.get('research_workbench');explore=None
    path=os.environ.get('NAVIGATOR_EXPLORATION_MANIFEST')
    if path and work:
        try:explore=Exploration(path,work)
        except Exception:app.logger.exception('Research exploration binding failed')
    app.extensions['research_exploration']=explore
    cache = BoundedQueryCache(max_entries=96, max_bytes=6 * 1024 * 1024, ttl=300)
    sequences = BoundedQueryCache(max_entries=64, max_bytes=2 * 1024 * 1024, ttl=300)

    def cached(family, args):
        # The application owns this immutable set of manifests. Recheck
        # bindings before every lookup, including hits, in the route below.
        key = canonical([family, args])
        def read():
            result = distribution(work, explore, family, args) if family else network(work, args, sequences=sequences)
            return canonical(result).encode()
        return cache.get_or_create(key, read, timeout=10)[0]

    @app.get('/api/research-exploration/terms/<family>')
    @app.get('/api/research-exploration/terms/<family>/export')
    @app.get('/api/research-exploration/network',defaults={'family':None},endpoint='exploration_network')
    @app.get('/api/research-exploration/network/export',defaults={'family':None},endpoint='exploration_network_export')
    def research_exploration_route(family):
        if not work or (family and not explore):return jsonify({'error':'Research exploration is unavailable for this snapshot'}),503
        try:
            if any(len(values) != 1 for _, values in request.args.lists()):
                raise ValueError('Repeated research parameter')
            work.assert_binding();args=dict(request.args);export=request.path.endswith('/export')
            if export:
                data=distribution(work,explore,family,args,True) if family else network(work, args, True, sequences=sequences)
                csv_mode=args.get('format')=='csv';body=csv_distribution(data) if csv_mode else canonical(data)+'\n'
            else:body=cached(family, args);csv_mode=False
            r=Response(body,mimetype='text/csv' if csv_mode else 'application/json');r.headers['Cache-Control']='private, max-age=60'
            if export:r.headers['Content-Disposition']='attachment; filename="modavis-research-exploration.'+('csv' if csv_mode else 'json')+'"'
            return r
        except LookupError as e:return jsonify({'error':str(e)}),404
        except RuntimeError as e:return jsonify({'error':str(e)}),409
        except OverflowError as e:return jsonify({'error':str(e)}),422
        except (ValueError,TypeError) as e:return jsonify({'error':str(e)}),400
        except sqlite3.OperationalError as error:
            if 'interrupted' in str(error).lower():raise TimeoutError('Research query budget exhausted') from error
            return jsonify({'error':'The selected research resource is unavailable.'}),503
