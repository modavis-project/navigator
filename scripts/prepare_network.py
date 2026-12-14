"""Build the pinned Navigator network from an extracted POD runtime, offline."""
import argparse
import hashlib
import json
from pathlib import Path

from build_network_overview import encode_graph, write_graph
from export_network_index import extract


ROOT = Path(__file__).resolve().parents[1]


def install(data, destination):
    manifest = json.loads((ROOT / 'frontend/src/overviewManifest.json').read_bytes())
    query = ROOT / 'backend/navigator_app/research_exploration.py'
    if hashlib.sha256(query.read_bytes()).hexdigest() != manifest['querySha256']:
        raise ValueError('Network query differs from the release')
    expected = manifest.pop('sha256')
    if manifest.pop('records') != len(data['actors']) or manifest.pop('links') != len(data['edges']):
        raise ValueError('Unexpected network coverage')
    content = encode_graph(data, manifest)
    return write_graph(content, destination, expected)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', type=Path, help='Prepared Navigator runtime directory')
    runtime = parser.parse_args().runtime.resolve()
    models = runtime / 'artifacts/runtime-models'
    install(extract(models / 'research', models / 'workbench/manifest.json'),
            runtime / 'resources/web/network')
