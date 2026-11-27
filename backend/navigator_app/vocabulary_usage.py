"""Read-only, snapshot-bound source wording navigation; no concept promotion."""
import hashlib
import json
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode, quote
from flask import request, Response
from .research_workbench import norm, canonical, EXPORT_LIMIT
from .organological_research import organ_url
from .exploration_policy import bucket_sql
from .vocabulary_query import query_arguments, bounded_integer, require_snapshot, workbench_resource, vocabulary_endpoint, byte_response

FAMILIES = {
    'activities': 'Events and activities', 'stops': 'Stops', 'divisions': 'Divisions',
    'key_action': 'Key action', 'stop_action': 'Stop action', 'action_system': 'Other action descriptions',
    'windchests': 'Windchests', 'wind_system': 'Wind supply', 'wind_pressure': 'Wind pressure',
    'accessory': 'Accessories', 'coupler': 'Couplers', 'keyboard': 'Keyboards', 'console': 'Consoles',
    'case': 'Cases', 'compound_stop': 'Compound-stop designations',
    'manual_compass': 'Manual compass', 'pedal_compass': 'Pedal compass',
    'manual_total': 'Reported manual totals', 'stop_total': 'Reported stop totals',
    'rank_total': 'Reported rank totals', 'pipe_total': 'Reported pipe totals',
    'pitch_standard': 'Pitch standards', 'temperament': 'Temperaments',
    'functional_pipe_position': 'Functional pipe positions',
    'accessory_summary': 'Accessory summaries', 'coupler_summary': 'Coupler summaries',
    'division_summary': 'Division summaries', 'manual_summary': 'Manual summaries',
    'source_summary': 'Source summaries', 'source_note': 'Public source notes',
    'stoplist_availability': 'Stoplist coverage statements',
}
FAMILY_GROUPS = {
    **dict.fromkeys(['activities'], 'events'),
    **dict.fromkeys(['stops', 'divisions', 'accessory', 'coupler', 'keyboard', 'console', 'case', 'compound_stop'], 'designations'),
    **dict.fromkeys(['key_action', 'stop_action', 'action_system', 'windchests', 'wind_system'], 'actions_and_wind'),
    **dict.fromkeys(['wind_pressure', 'manual_compass', 'pedal_compass', 'manual_total', 'stop_total', 'rank_total', 'pipe_total', 'pitch_standard', 'temperament', 'functional_pipe_position'], 'technical_statements'),
    **dict.fromkeys(['accessory_summary', 'coupler_summary', 'division_summary', 'manual_summary', 'source_summary', 'source_note', 'stoplist_availability'], 'source_context'),
}
FAMILY_DESCRIPTIONS = {
    'events': 'Recorded activity wording and independently retained event assertions.',
    'designations': 'Source component designations. Matching wording does not establish equivalent or identical physical components.',
    'actions_and_wind': 'Source-qualified construction wording. Key action, stop action and windchest descriptions remain separate fields.',
    'technical_statements': 'Recorded technical statements and reported values. These are source wording, not newly approved vocabulary concepts or physical measurements.',
    'source_context': 'Publicly disclosed source summaries, notes and coverage wording. Generated or withheld labels remain excluded.',
}
METHOD = 'Case and whitespace normalize lookup keys only. Original labels, punctuation, pitches and source accounts remain distinct evidence. Text matches do not establish synonymy or physical identity.'
PAGE = 30
USAGE_ARGUMENTS = {'q', 'term', 'match', 'page', 'section', 'snapshot', 'sort', 'source',
                   'dimension', 'bucket', 'organ_q', 'format', 'part'}


def usage_capabilities(app, family):
    health = app.extensions.get('capability_health')
    return {'distributions': family in {'activities','stops','divisions'}
        and bool(app.extensions.get('research_exploration'))
        and (not health or health.resource_state('exploration')['available'])}


def usage(work, family, args, export=False):
    if family not in FAMILIES:
        raise LookupError('Unknown terminology collection')
    declared = work.manifest.get('facets', {}).get('termKinds')
    if declared is not None and family not in declared:
        raise LookupError('Terminology collection is unavailable in this snapshot')
    args = query_arguments(args, USAGE_ARGUMENTS, pins={'snapshot'})
    if args.get('format', 'json') not in ({'json', 'ro-crate'} if export else {'json'}):
        raise ValueError('Unsupported export format')
    require_snapshot(args, work.manifest['core']['sha256'])
    page = bounded_integer(args, 'page', 0, 0, 100000)
    section = args.get('section', 'occurrences')
    match = args.get('match', 'exact')
    if page < 0 or page > 100000 or section not in {'occurrences', 'organs'} or match not in {'exact', 'contains'}:
        raise ValueError('Invalid page, section or match mode')
    sort = args.get('sort', 'frequency')
    if sort not in {'frequency','alphabetical'}:raise ValueError('Invalid wording order')
    term = args.get('term')
    part = args.get('part')
    if part is not None:
        if export or term is None or part not in {'records', 'summary'}:
            raise ValueError('Choose a term before requesting records or summary separately')
        if part == 'summary' and ('page' in args or 'section' in args):
            raise ValueError('A term summary applies to all pages and both views')
    if term is not None and not norm(term):
        raise ValueError('A nonempty term is required')
    if term is not None and args.get('q'):
        raise ValueError('Use a term or a collection search, not both')
    if term is None and any(key in args for key in ('match', 'section')):
        raise ValueError('Choose a term before selecting match mode or occurrence view')
    if term is not None and 'sort' in args:
        raise ValueError('Wording sort applies to collection browsing, not a selected term')
    organ_query = norm(args.get('organ_q', ''))
    if organ_query and term is None:
        raise ValueError('Select a term before searching related organs')
    if export and term is None:
        raise ValueError('Choose a term before exporting evidence')
    binding = {'publicCoreSha256': work.manifest['core']['sha256'], 'researchIndexSha256': work.manifest['index']['sha256'], 'methodSha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), 'groupingPolicySha256': hashlib.sha256(Path(__file__).with_name('exploration_policy.py').read_bytes()).hexdigest()}
    def href(word, mode='exact'):
        return '/vocab/usage/' + family + '?' + urlencode({'term': word, 'match': mode, 'snapshot': binding['publicCoreSha256'], **({'source':args['source']} if args.get('source') else {}), **({'organ_q':args['organ_q']} if organ_query else {}), **({k:args[k] for k in ('dimension','bucket')} if args.get('dimension') else {})})
    where = 'kind=?'
    values = [family]
    lookup = term if term is not None else args.get('q', '')
    if lookup:
        if term is not None and match == 'exact':
            where += ' and search=?'; values.append(norm(lookup))
        else:
            where += " and search like ? escape '\\'"; values.append('%' + norm(lookup).replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%')
    unscoped_where, unscoped_values = where, list(values)
    if args.get('source'):
        where += ' and source_key=?'; values.append(args['source'])
    if bool(args.get('dimension')) != ('bucket' in args):raise ValueError('Choose both a distribution dimension and bucket')
    if args.get('dimension'):
        if term is None:raise ValueError('Select a term before a distribution group')
        if args['dimension'] not in ('source','country','period','pitch','division'):raise ValueError('Invalid distribution dimension')
        where += ' and '+bucket_sql(args['dimension'])+'=?';values.append(args['bucket'])
        unscoped_where += ' and '+bucket_sql(args['dimension'])+'=?';unscoped_values.append(args['bucket'])
    offset = page * PAGE
    with work.connect(20 if export else 10) as c:
        if term is None:
            order = 'count(*) desc,search' if sort == 'frequency' else 'search'
            ordering_values = []
            if lookup:
                order = 'case when search=? then 0 else 1 end,' + order
                ordering_values = [norm(lookup)]
            collection = ' from term_occurrence indexed by term_kind_name where ' + where
            keys = list(c.execute(
                'select search,count(*) occurrences,count(*) over () total' + collection
                + ' group by search order by ' + order + ' limit ? offset ?',
                values + ordering_values + [PAGE, offset],
            ))
            total = keys[0]['total'] if keys else 0
            if not keys and offset:
                total = c.execute('select count(distinct search)' + collection, values).fetchone()[0]
            items = []
            for key in keys:
                row = c.execute('select label from term_occurrence where kind=? and search=?'+(' and source_key=?' if args.get('source') else '')+' order by id limit 1', [family,key['search']]+([args['source']] if args.get('source') else [])).fetchone()
                items.append({'label':row['label'],'key':key['search'],'occurrences':key['occurrences'],'href':href(row['label'])})
            candidates = [json.loads(r[0]) for r in c.execute('select payload from seed_concept order by id')] if work.manifest.get('terminologySeedSha256') else []
            candidates = [x for x in candidates if any(m['family'] == family for m in x['mappings'])]
            return {**binding, 'sort': sort, 'candidateConcepts': candidates, 'family': family, 'title': FAMILIES[family], 'group': FAMILY_GROUPS[family], 'description': FAMILY_DESCRIPTIONS[FAMILY_GROUPS[family]], 'query': args.get('q', ''), 'items': items, 'total': total, 'offset': offset, 'limit': PAGE, 'hasMore': offset + len(items) < total, 'countUnit': 'distinct case/spacing-normalized source wordings', 'method': METHOD, 'terminologySeedSha256': work.manifest.get('terminologySeedSha256')}
        filter_suffix = ' and source_key=?' if args.get('source') else ''
        filter_values = [args['source']] if args.get('source') else []
        if organ_query:
            c.create_function('usage_normalize', 1, norm, deterministic=True)
            filter_suffix += (' and (instr(usage_normalize(organ),?)>0 or exists '
                              '(select 1 from research.organ o where o.id=term_rows.organ and instr(usage_normalize(o.label),?)>0))')
            filter_values += [organ_query, organ_query]
        selection = {'family': family, 'term': norm(term), 'match': match, 'source': args.get('source', '')}
        if organ_query:
            selection['organQuery'] = organ_query
        if args.get('dimension'):
            selection.update(dimension=args['dimension'], bucket=args['bucket'])
        result = {
            **binding,
            'organQuery': args.get('organ_q', ''),
            'family': family,
            'title': FAMILIES[family],
            'group': FAMILY_GROUPS[family],
            'description': FAMILY_DESCRIPTIONS[FAMILY_GROUPS[family]],
            'term': term,
            'match': match,
            'status': 'source_wording',
            'canonicalConceptInferred': False,
            'method': METHOD,
            'href': href(term, match),
            'selectionSha256': hashlib.sha256(canonical({'binding': binding, 'selection': selection}).encode()).hexdigest(),
            'terminologySeedSha256': work.manifest.get('terminologySeedSha256'),
        }
        cohort = ' from term_occurrence as term_rows indexed by term_kind_name where ' + unscoped_where
        no_matches = 'No recorded occurrences match this term and match mode'
        if part != 'records':
            counts, variants, mappings, sources = term_summary(
                c, cohort, unscoped_values, filter_suffix, filter_values, href, result['terminologySeedSha256'],
            )
            if not counts['occurrences'] and not organ_query:
                raise LookupError(no_matches)
            if export and counts['occurrences'] > EXPORT_LIMIT:
                raise OverflowError('This selection exceeds the 50,000-occurrence export budget. Choose exact wording or a source; no partial export was produced.')
            result.update(counts=counts, variants=variants, variantsTruncated=len(variants) < counts['wordings'], mappings=mappings, sourceOptions=sources)
            if part == 'summary':
                return result
        if export:
            offset = 0
        page_query = cohort + filter_suffix
        if section == 'organs' and not export:
            page_sql = 'select organ,count(*) occurrences' + page_query + ' group by organ order by organ'
        else:
            columns = 'id,kind,organ,source,source_key,description,label,search,pitch,division,country,year,date_kind,concept,source_path'
            page_sql = 'select ' + columns + page_query + ' order by search,id,source,description'
        page_limit = EXPORT_LIMIT if export else PAGE
        # The extra row answers whether there is a next page without counting every match.
        sql_limit = page_limit + 1 if part == 'records' else page_limit
        page_values = unscoped_values + filter_values
        page_items = [dict(row) for row in c.execute(page_sql + ' limit ? offset ?', page_values + [sql_limit, offset])]
        if part == 'records' and not page_items and not organ_query:
            if not offset or not c.execute('select 1' + page_query + ' limit 1', page_values).fetchone():
                raise LookupError(no_matches)
        has_more = len(page_items) > page_limit
        items = page_items[:page_limit]
        if section == 'organs' and not export:
            for r in items:
                label = c.execute('select label from research.organ where id=?', (r['organ'],)).fetchone()
                r.update(label=label[0] if label else r['organ'], href=organ_url(r['organ']))
        else:
            for x in items:
                label = c.execute('select label from research.organ where id=?', (x['organ'],)).fetchone()
                x['organLabel'] = label[0] if label else x['organ']; x['organHref'] = organ_url(x['organ'])
                x['sourceHref'] = '/source/'+quote(x['source'],safe='')
                x['href'] = ('/events/'+quote(x['id'],safe='') if family=='activities'
                    else x['organHref']+'?'+urlencode({'tab':'specification','description':x['description']}) if x['description']
                    else x['sourceHref'])
                x['evidenceTarget'] = 'event' if family=='activities' else 'source_account' if x['description'] else 'source_record'
                member = c.execute('select source_url,source_revision_sha256,native_identifier from core.source_membership where source_record_id=?', (x['source'],)).fetchone()
                x['sourceEvidence'] = dict(member) if member else None
        result.update(items=items, section=section, offset=offset, limit=page_limit, hasMore=has_more, completeSelection=export)
        if part != 'records':
            result['total'] = counts['organs' if section == 'organs' and not export else 'occurrences']
            result['hasMore'] = not export and offset + len(items) < result['total']
        return result


def term_summary(connection, cohort, cohort_values, filter_suffix, filter_values, href, seed_digest):
    # Aggregate the term's narrow projection once. The unfiltered cohort also supplies
    # source choices so an existing source or organ filter cannot hide other choices.
    common = 'with matched as materialized (select organ,source,description,label,concept,source_key' + cohort + ')'
    selected = 'matched'
    if filter_suffix:
        common += ', selected as materialized (select * from matched as term_rows where ' + filter_suffix.removeprefix(' and ') + ')'
        selected = 'selected'
    sql = f'''{common}
        select (select json_object('occurrences',count(*),'organs',count(distinct organ),
                    'sourceRecords',count(distinct source),'accounts',count(distinct description),
                    'wordings',count(distinct label)) from {selected}),
               (select json_group_array(json_object('label',label,'occurrences',occurrences))
                from (select label,count(*) occurrences from {selected} group by label order by label limit 30)),
               (select json_group_array(json_object('concept',concept,'occurrences',occurrences))
                from (select concept,count(*) occurrences from {selected} group by concept order by concept)),
               (select json_group_array(json_object('source_key',source_key,'occurrences',occurrences))
                from (select source_key,count(*) occurrences from matched group by source_key order by source_key))'''
    counts, variants, mappings, sources = [json.loads(value) for value in connection.execute(sql, cohort_values + filter_values).fetchone()]
    for variant in variants:
        variant['href'] = href(variant['label'])
    for mapping in mappings:
        code = mapping['concept']
        concept = connection.execute('select payload_json,scheme_code,concept_code from core.vocabulary_concept where concept_code=? or mdvs_id=?', (code, code)).fetchone() if code else None
        seed = connection.execute('select payload from seed_concept where id=?', (code,)).fetchone() if code and seed_digest else None
        mapping.update(status='controlled' if concept else 'candidate' if seed else 'unmapped', definition=json.loads(concept[0]) if concept else json.loads(seed[0]) if seed else None, href='/vocab/'+quote(concept[1],safe='')+'/concepts/'+quote(concept[2],safe='') if concept else '/vocab/registry?'+urlencode({'concept':code,'snapshot':seed_digest}) if seed else None)
    return counts, variants, mappings, sources


def register_vocabulary_usage(app):
    @lru_cache(maxsize=96)
    def cached(family, args):
        return canonical(usage(app.extensions['research_workbench'], family, dict(args)))

    @app.get('/api/vocab/usage/<family>')
    @app.get('/api/vocab/usage/<family>/export')
    @vocabulary_endpoint
    def route(family):
        work = workbench_resource(app)
        args = query_arguments(request.args, USAGE_ARGUMENTS, pins={'snapshot'})
        export = request.path.endswith('/export')
        if args.get('format') == 'ro-crate' and not app.extensions.get('research_package_export'):
            raise ValueError('Research package export is unavailable; use JSON')
        content = canonical(usage(work,family,args,True)) if export else cached(family,tuple(sorted(args.items())))
        data = json.loads(content)
        data['capabilities'] = usage_capabilities(app, family)
        if family == 'activities' and data.get('term') and data.get('match') == 'exact' and not export:
            from .vocabulary_editions import ACTIVITY_GLOSSES
            if gloss := ACTIVITY_GLOSSES.get(norm(data['term'])):
                data['englishGloss'] = gloss
        term = data.get('term')
        if term and data.get('match') == 'exact' and not export:
            editions = app.extensions.get('vocabulary_editions')
            if editions and family in {'key_action', 'stop_action', 'windchests', 'stops', 'divisions', 'coupler'} and (terms := editions.specification_terms_for_wording(family, term)):
                data['specificationTerms'] = terms
            if family == 'coupler':
                from .coupler_terms import coupler_wording
                # Derive the reading from a retained original label, not the
                # user's case-folded lookup text.
                if data.get('variants') and (structured := coupler_wording(data['variants'][0]['label'])):
                    data['couplerWording'] = structured
        content = canonical(data)
        # The registered research-package adapter turns complete JSON selections
        # into RO-Crate archives; it still requires an exact core pin and license.
        if args.get('format') == 'ro-crate':
            return Response(content+'\n', mimetype='application/json')
        return byte_response(content+'\n','application/json',filename='modavis-source-terminology.json' if export else None)
