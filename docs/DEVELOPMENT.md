# Development

Python dependencies are locked in `backend/requirements-test.txt`; Node dependencies
are locked in `frontend/package-lock.json`. Runtime images are pinned by digest.
Use Python 3.14, Node.js 24 and PostgreSQL 15. See the
[synthetic fixture guide](FIXTURE.md) for the small database check and optional capabilities.

```bash
python3.14 -m venv .venv
.venv/bin/pip install -r backend/requirements-test.txt
.venv/bin/pip check
PYTHONPATH=backend .venv/bin/python -m pytest backend/tests tests -q
cd frontend
npm ci
npm test
npm run build
cd ..
.venv/bin/python scripts/measure_frontend.py --report .runtime/frontend-first.json
npm --prefix frontend run build
.venv/bin/python scripts/measure_frontend.py --compare .runtime/frontend-first.json
```

For interactive development, set `NAVIGATOR_BACKEND_URL` to a local backend and
run `npm run dev` in `frontend`. For maps, set `NAVIGATOR_GEOLIBRE_RUNTIME` to
the verified resources `web/geolibre` directory (an absolute path or a path
relative to `frontend`). Alternatively, create an ignored
`frontend/.runtime/geolibre` symlink to that directory. Both the Vite development
server and `npm run preview` mount it read-only at `/geolibre/`. The directory
must contain the verified runtime's `index.html`, assets and accompanying license.
The mount checks real paths and refuses traversal or symlink escapes. No machine
path is returned in its public errors. Run `node --test
frontend/scripts/geolibre-runtime.test.mjs` for the boundary and serving checks.

Keep this local mount outside `frontend/public`: Vite copies its public directory
into application builds, whereas `.runtime` and the external mount are never
copied into `dist`. The existing public/dist runtime guard remains available for
deployments that explicitly assemble the runtime separately.
Production Compose mounts those resources separately; application builds do not
silently download or rebuild the mapping dependency.

GeoLibre is pinned to upstream commit
`477e9cfb4e0cdde0623007bf98b97f6cfb401493` in
https://github.com/opengeos/GeoLibre. Its original MIT license accompanies the
resources attachment. To rebuild its embedded web runtime, check out that commit,
run `npm ci`, then run `npm run build` with `GEOLIBRE_APP_BASE=/geolibre/`,
`GEOLIBRE_EMBED=1` and `VITE_WELCOME_DISABLED=1`. Preserve its public runtime
assets and license. The supplied attachment is the verified runtime used for this
release; rebuilds must be checked before replacing that attachment.

The browser scripts in `frontend/scripts` accept `BASE_URL`, `OUTPUT` and
`PLAYWRIGHT_MODULE`. Run them against a populated POD instance with Chromium and
Firefox installed. The FAQ suite uses both a desktop and a 390-pixel viewport;
these checks do not claim physical-device testing.

Public data assertions and vocabulary literals retain their wording and
provenance. A display correction must not silently change canonical identity,
chronology, counts, or semantic exports. Source and runtime changes belong in
separate commits; regenerate release manifests only after verification.

All database settings (`DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`) must be
provided explicitly. `DB_PORT` defaults to 5432. Use a SELECT-only application
role; the application additionally starts read-only transactions. No saved
endpoint, default password or private workspace is needed for default tests.

`python3 scripts/measure_frontend.py` enforces 300 KiB gzip for the largest
JavaScript file and 595 KiB gzip for general application JavaScript, CSS and
HTML, including on-demand area pages and instrument history. The sources guide
and featured records each have a separate 4 KiB gzip budget. Vocabulary readers,
suggestions and the event type picker have a separate 39 KiB gzip budget. First-page assets still
have their 384 KiB gzip budget. The map interaction assets have an 11 KiB
gzip budget. The standalone public map viewer, including its MapLibre worker
and on-demand area and site records, has a separate 420 KiB gzip budget.
Historical geography adds up to 29 KiB
gzip for its timeline, boundary viewer and evidence panels on demand at
`/map?mode=historical`. The client total includes each group of assets.
Gzip uses level 9 and a fixed timestamp for comparable measurements. The
retained main chunk still exceeds Vite's raw 500 kB advisory, which remains
visible. The budget does not certify full-POD response time or browser
memory. CI also requires repeated builds to match every output file byte-for-byte.

See [Configuration](CONFIGURATION.md) for the supported entry point and evidence rules.
The standalone commands use the dependencies pinned in this repository.

Public deployments can preload the default first pages of Organs, People,
Events, Scores, Literature, Temperaments and Virtual instruments. After
building the frontend, capture the exact list responses from a verified reader
with the deployment's data, list logic and database collation. Place the
resulting directory under the web root in the deployment package.
Explore reuses the Organs capture for its catalogue examples and builder shortcuts.

```bash
.venv/bin/python scripts/generate_catalogue_first_pages.py \
  --origin http://127.0.0.1:8506 --release 1.6.0 \
  --output frontend/dist/catalogue-first-page/v1
```

The command captures all seven pages by default. Use repeated `--page` options
to capture a subset into a fresh directory when the package already has other
first pages for the same snapshot. Use one reviewed capture for both
reproducibility builds and regenerate it when the snapshot or default catalogue
output changes. A browser with missing or mismatched assets uses the list APIs.

For predictable first visits to large areas, build the area startup database
with the verified public reader's database and manifest settings:

```bash
.venv/bin/python scripts/build_area_startup.py --countries --large-regions 12 \
  --output "$NAVIGATOR_RUNTIME/artifacts/area-startup.sqlite"
```

Use repeated `--area` options to include specific administrative areas. Set
`NAVIGATOR_AREA_STARTUP_DB=/artifacts/area-startup.sqlite` for the Compose reader,
or use the full file path for a native reader. The database supplies area first
pages, map counts, indexed site groups, and first-view marker tiles. The reader
verifies its binding to the public core. Areas outside the file use the live
paginated and spatially bounded queries. Build a fresh file for a new snapshot
and keep the artifacts mount read-only.

For an active read-only public deployment, seal the built shell with the exact
reader it will use. Supply the verified `readSnapshot` from the candidate
reader's release context. Run the following after the frontend builds and
before packaging the deployment. Repeat `--dist` to seal independently built
copies using the same verified response.

```bash
.venv/bin/python scripts/seal_release_bootstrap.py \
  --origin http://127.0.0.1:8506 --release 1.6.0 \
  --read-snapshot "$NAVIGATOR_CANDIDATE_READ_SNAPSHOT" --dist frontend/dist
```

The paired release and exact whole-dataset counts in the shell replace the
initial metadata requests. The sealer verifies the discovery response's
`X-MODAVIS-POD-Snapshot` against the reader's `readSnapshot`. Older readers
without the response header produce a release-only bootstrap, and unsealed
builds load both documents from the API. Workbench context is fetched when the
workbench or workspace is used so its independent bindings stay current.
Seal fresh output whenever the paired reader changes and deploy the shell and
reader together. Nginx revalidates the shell on navigation, and Navigator
rechecks release context when a long-lived tab returns to the foreground.

Capture the default map's low-zoom vector tiles from the same reader for the
frontend deployment package:

```bash
.venv/bin/python scripts/generate_map_overview.py \
  --origin http://127.0.0.1:8506 --release 1.6.0 \
  --output frontend/dist/map-overview/v1
```

The versioned directory contains 85 tiles across zooms 0–3 and is bound to the
reader's application and POD digest. Nginx serves matching tiles directly.
Missing assets, filtered maps and higher zooms continue through the live API.

The frontend proxy regression runs real Nginx with a temporary DNS server and
synthetic HTTP backend. It checks unresolved startup, DNS address changes and
recovery without reload, backend readiness failure, and paths/query strings for
all five proxied route families. Nginx 1.29.3 or newer supports the frontend's
response-header configuration. To choose a local binary explicitly, run:

```bash
NGINX_BINARY=/path/to/nginx .venv/bin/python -m pytest tests/test_nginx_proxy.py -q
```

The `frontend-proxy` CI job takes the Nginx image pin from `frontend/Dockerfile`
and executes its BusyBox health command against healthy and failed backend
responses. The ordinary Python suite skips the integration check when it cannot
find a compatible Nginx on `PATH`. An incompatible explicit `NGINX_BINARY`
makes the check fail with the detected version.
