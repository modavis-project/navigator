"""Package the verified builder graph for a single Navigator reader. Runs offline."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import re

from network_layout import layout


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(',', ':'), sort_keys=True).encode()


def package(data, sample, reader):
    binding = data['binding']
    if (sample['mode'] != 'shared' or not sample['completeSelection']
            or any(binding[k] != sample[k] for k in ('connectionIndexSha256', 'researchIndexSha256',
                                                       'identityEvidenceSha256', 'publicCoreSha256'))):
        raise ValueError('Provide a complete shared-organ export from the same reader')
    meta = dict(binding, schema=1, release=reader['releaseVersion'], readSnapshot=reader['readSnapshot'],
                querySha256=sample['querySha256'])
    return encode_graph(data, meta, sample)


def encode_graph(data, meta, sample=None):
    if any(meta.get(k) != v for k, v in data['binding'].items()):
        raise ValueError('Index does not match the release')
    if any(not re.fullmatch('[a-f0-9]{64}', v) for k, v in meta.items() if k not in ('release', 'schema')):
        raise ValueError('Invalid network binding')
    actors = data['actors']
    ids = {row[0]: i for i, row in enumerate(actors)}
    if len(actors) != data['nodeCount'] or len(ids) != len(actors):
        raise ValueError('Invalid builder count')
    positions = layout(data)
    rows = []
    for (key, kind, label, review, count), (x, y, group) in zip(actors, positions):
        if (not re.fullmatch('MDVS:ENTY:[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]', key)
                or kind not in ('person', 'organization') or not label or review not in (0, 1)
                or type(count) is not int or count < 0):
            raise ValueError(f'Invalid public builder row {key}')
        rows.append([key[10:], int(kind == 'organization'), label, review, count, x, y, group])
    focus = ids[sample['focus']['id']] if sample else None
    peers = {}
    pairs = []
    for a, b, weight, _ in data['edges']:
        pairs.append([a, b, weight])
        if focus in (a, b):
            peers[b if a == focus else a] = weight
    if sample:
        verify_example(sample, ids, actors, peers, focus)
    return encode(dict(meta=meta, nodes=rows, edges=pairs))


def verify_example(sample, ids, actors, peers, focus):
    if len(peers) != sample['total'] or len(peers) != len(sample['items']):
        raise ValueError('Incomplete example')
    for item in [sample['focus'], *sample['items']]:
        i = ids[item['id']]
        if ((i != focus and peers.get(i) != item['shared']) or actors[i][1:4] !=
                [item['kind'], item['label'], int(bool(item['identityNotes']))]):
            raise ValueError(f'Example differs at row {i}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('index', 'sample', 'reader', 'assets', 'manifest'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    content = package(*(json.loads(path.read_bytes()) for path in (args.index, args.sample, args.reader)))
    digest = write_graph(content, args.assets)
    data = json.loads(content)
    manifest = dict(sha256=digest, records=len(data['nodes']), links=len(data['edges']), **data['meta'])
    args.manifest.write_text(json.dumps(manifest, sort_keys=True, indent=2) + '\n')


def write_graph(content, directory, expected=None):
    compressed = gzip.compress(content, compresslevel=9, mtime=0)
    if len(compressed) > 750 * 1024:
        raise ValueError('Network exceeds 750 KiB compressed')
    digest = hashlib.sha256(content).hexdigest()
    if expected is not None and digest != expected:
        raise ValueError('Network differs from the published edition')
    directory.mkdir(exist_ok=True, parents=True)
    path = directory / f'builder-network-{digest}.json'
    path.write_bytes(content)
    path.with_suffix('.json.gz').write_bytes(compressed)
    print(path, len(content), len(compressed))
    return digest


if __name__ == '__main__':
    main()
