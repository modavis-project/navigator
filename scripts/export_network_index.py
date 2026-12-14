"""Write the public builder network input to stdout from a verified read-only reader."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time


def extract(directory, work_manifest, timeout=None):
    research = json.loads((directory / 'manifest.json').read_bytes())
    work = json.loads(work_manifest.read_bytes())
    notes = (work_manifest.parent / work['identities']['path']).read_bytes()
    if (hashlib.sha256(notes).hexdigest() != work['identities']['sha256']
            or research['publicCoreSha256'] != work['core']['sha256']
            or json.loads(notes)['publicCoreSha256'] != work['core']['sha256']):
        raise ValueError('Identity evidence and core do not match')
    flagged = {actor['mdvs_id'] for group in json.loads(notes)['groups'] for actor in group['actors']}
    path = directory / 'research.sqlite'
    db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro&immutable=1', uri=True)
    try:
        db.execute('pragma query_only=ON')
        db.execute('pragma cache_size=-2048')
        db.execute('pragma temp_store=memory')
        if timeout:
            start = time.monotonic()
            db.set_progress_handler(lambda: int(time.monotonic()-start > timeout), 10000)
        actors = [[key, kind, name, int(key in flagged), count] for key, kind, name, count in
                  db.execute('select id,kind,label,organ_count from actor order by id')]
        ordinal = {row[0]: i for i, row in enumerate(actors)}
        pairs = {(ordinal[a], ordinal[b]): (n, k) for a, b, n, k in
                 db.execute('select actor,other,shared,joint from neighbor where shared>0 or joint>0')}
        if any(a == b or pairs.get((b, a)) != counts for (a, b), counts in pairs.items()):
            raise ValueError('Inconsistent undirected pair')
        edges = sorted([a, b, n, k] for (a, b), (n, k) in pairs.items() if a < b and n)
        if len(edges) != research['coverage']['sharedInstrumentPairs']:
            raise ValueError('Unexpected shared instrument coverage')
        return dict(nodeCount=len(actors), actors=actors, edges=edges, binding=dict(
            publicCoreSha256=research['publicCoreSha256'], policySha256=research['policySha256'],
            connectionIndexSha256=research['files']['research.sqlite']['sha256'],
            researchIndexSha256=work['index']['sha256'], identityEvidenceSha256=work['identities']['sha256']))
    finally:
        db.close()


if __name__ == '__main__':
    data = extract(Path(os.environ['NAVIGATOR_RESEARCH_INDEX']), Path(os.environ['NAVIGATOR_WORKBENCH_MANIFEST']), timeout=4)
    print(json.dumps(data, ensure_ascii=False, separators=(',', ':')))
