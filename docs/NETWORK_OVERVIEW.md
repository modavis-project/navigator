# Network data and build instructions

The [reader guide](RESEARCH.md#network-overview) explains the diagram and
the linked evidence. The graph uses the public research index. Each
undirected link carries the number of distinct organ records associated
with both builders. Duplicate mentions, joint participation counts and
directed event sequences never increase this weight.

For POD 1.6.0 the source contains 11,778 builders, including 1,115 without
links in this layer. There are 59,094 linked pairs. Of these, 46,972 have a
single organ in common. The initial minimum is one so that all are included.
The Walcker example contains the starting workshop, 631 neighbours, and
4,232 additional links between those neighbours.

## Install the published edition

`scripts/prepare.py` generates the network from the verified POD 1.6.0
runtime. For an existing installation, run
`python3 scripts/prepare_network.py /path/to/runtime` before rebuilding.
The installer reads the research database and workbench evidence locally,
checks the query, coverage and complete graph digest, then writes the
JSON and gzip files to `resources/web/network/` inside the runtime.
Compose mounts this directory read-only. The graph contains names and
identifiers from the POD and should stay outside the source tree.

Reader snapshots include the installation URL. On a different reader,
the worker verifies the core, research and connection indexes, identity
evidence and query against a single one-result request before display.
An explicitly pinned reader or edition must still match.

## Reproduce an edition

Use the immutable index, workbench manifest, identity evidence and public
reader from the same verified release. Work in a separate staging directory.
The export reads the public actor and neighbour tables in query-only mode
and compares reciprocal rows. Only the presence of an identity note is
included. No source documents are bundled. Do the layout and compression on
a build machine.

Run the following from the repository root with a writable temporary
directory in `STAGE`, the verified reader origin in `ORIGIN` and the usual
`NAVIGATOR_RESEARCH_INDEX` directory and `NAVIGATOR_WORKBENCH_MANIFEST`
file available. The example uses an unfiltered shared-organ export as an
independent check of the ordinals, labels, evidence flags and weights.

```sh
python3 -B scripts/export_network_index.py > "$STAGE/index.json"
curl -fsS "$ORIGIN/api/release-context" > "$STAGE/reader.json"
curl -fsS "$ORIGIN/api/research-exploration/network/export?actor=MDVS%3AENTY%3AHP7R-VT8E-E&mode=shared" > "$STAGE/example.json"
python3 -B scripts/build_network_overview.py "$STAGE/index.json" \
  "$STAGE/example.json" "$STAGE/reader.json" "$STAGE/network" \
  frontend/src/overviewManifest.json
(cd frontend && npm test && npm run build)
cp -R "$STAGE/network" frontend/dist/
```

Generate the manifest before Vite runs. Serve the matching JSON and gzip
companion under `/network/` on the same origin. For local Vite development
put those two generated files in `frontend/public/network/` temporarily.
Keep the source export outside the web root. Check the release and reader
snapshot against the live API, the filename against the SHA-256 digest of
the decoded bytes, and the compressed transfer against the 750 KiB limit.
Keep the preceding site and its assets together for rollback.

## Layout and performance

The offline layout uses weighted community detection and deterministic
packing. A collection of small disconnected components can share a display
group. Numbers on groups count entries, including people and organisations.
Groups do not represent places, schools of organ building or proven
collaborations. Neighbours in the focused view use angular sectors with
stronger links nearer the centre. Coordinates stay fixed when the minimum
changes.

The browser loads the graph only on opening the dialog. A worker checks the
digest, reader and index bindings, constructs adjacency lists and extracts
the induced neighbourhood. The canvas caches the background separately
from the highlight. During dense gestures it defers drawing the background
links until the view settles. Above 8,000 visible links, use the named list
or the points to identify a pair. This avoids scanning every line during
pointer movement. Selecting evidence opens the ordinary paginated reader.

Check both scales, the list, browser Back, saved links, a mismatched edition,
full screen and the comparison of Walcker with Steinmeyer on wide and narrow
screens. A change of zoom, minimum or starting point within a loaded
overview must not make additional API calls.
