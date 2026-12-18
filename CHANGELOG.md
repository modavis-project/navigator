# Changelog

## Unreleased

- Open the network overview directly from a record. Organs show their own documented connections, and builders without shared instruments open on their direct links.
- Select a large area count to browse mapped records with the current filters, search by organ or site and locate individual results.
- Explore optional historical boundary editions. Selecting an area starts loading its first page of recorded sites and shows the matching count in the evidence panel.
- Reuse spatial matches across identical boundaries and load source evidence for the requested page. POD remains at 1.6.0.

## 1.1.0 — 2026-12-14

This software release works with the existing [Pipe Organ Dataset (POD) 1.6.0](https://zenodo.org/records/22308263).
It leaves the published data and identifiers unchanged.

### Explore records and connections

- **Featured records**, at the end of Collections, offers examples by topic.
  **Sources** groups collections and references by their use in Navigator.
- Switch between English and German in the interface. Catalogue pages have
  updated filters, loading indicators and contextual help. Virtual instrument
  links preserve the catalogue filters.
- Data stories identify their dataset snapshot and link back to records.
  The Dalmatia fire study retains its earlier POD 1.5.5 and observation dates.
- Search across place names, aliases and administrative areas. Generic entity
  links now open the appropriate published profile. A compact dialog explains
  retained identifiers and the evidence behind them.
- Follow **Connections** from a record, page through large sets of relationships
  and open the organs that connect two builders. Distinct views cover shared
  instruments, participation in the same event, sequences of work and named relationships.
- The [network overview](https://github.com/modavis-project/navigator/blob/v1.1.0/docs/RESEARCH.md#network-overview)
  opens in a large dialog with optional full screen, keyboard controls and a
  searchable list. Explore one workshop or all 11,778 builders, including 1,115
  without links. The 59,094 linked pairs share at least one documented organ.
  Builders may have worked on it years apart. Search by name, adjust the
  minimum number of shared organs, then follow a pair back to its evidence.

### Maps and areas

- The density view retains visible markers for sparsely documented places.
  Select a boundary for counts and a link to the area. Small groups expand to
  documented sites. Marker positions and selection now update after zooming
  and as tiles finish loading.
- Search within smaller areas and organ lists, inspect coverage and sources,
  and cite or export selections as JSON, CSV or GeoJSON. Filter transfers by
  documented endpoints and follow mapped connections between known locations.

### Specifications, terminology and evidence

- Compare source accounts and stoplists side by side, down to the original
  wording, dates and field references. **Find stop combinations** searches
  for two to four stops within one account or division.
- Compare historical temperaments from the Bund Deutscher Orgelbaumeister and
  follow exact and related wording to the relevant specification accounts.
- Review evidence for destruction, relocation and replacement separately
  from reports about buildings, components and earlier instruments.
  Attribution and lifetime warnings flag uncertain links for review.
- Browse pipe-organ specifications, participation roles and the musiXplora
  vocabulary alongside MODAVIS, VAO and OMARO references. Activity
  suggestions search controlled terms and recorded wording as you type.
  Shorter links preserve access through earlier vocabulary URLs.

### Research tools and data access

- Save records, terms and views in a portable research workspace. Where a
  compilation licence is configured, download complete selections as RO-Crate
  1.3 packages with checksums and an offline replay script.
- **POD Explorer** and the API guide provide REST examples, a read-only GraphQL
  example pinned to a dataset snapshot, entity exports and links to bulk downloads.
  Inspect field coverage, review updated VAO profiles and validate RDF exports
  offline. New audit scripts collect potential record and instrument history
  corrections for editorial review.

### Performance and installation

- Preloaded catalogue pages, indexed identifier and area lookups, and reuse of
  verified release metadata reduce initial work. Optional prebuilt tiles
  speed up the first map view. The network loads on demand
  and runs in a browser worker. Panning, zooming and filtering use local data.
- The web proxy limits request bursts, returns HTTP 429 on excess traffic
  and directs known crawlers to the POD archive. Updated checks cover
  startup, backend recovery, historical connections and reproducible builds.
- A small synthetic fixture supports testing without downloading the full
  dataset. New guides cover configuration, evidence, terminology, research
  packages, record quality, comparisons and network construction.
- [Installation and upgrade instructions](https://github.com/modavis-project/navigator/blob/v1.1.0/docs/INSTALLATION.md)
  use the same [verified resources archive from 1.0.0](https://github.com/modavis-project/navigator/releases/download/v1.0.0/navigator-1.0.0-resources.tar.gz).
  Fresh installations prepare the network automatically. For an existing
  POD 1.6.0 runtime, run `python3 scripts/prepare_network.py /path/to/runtime`
  before rebuilding the application.

[Full comparison with 1.0.0](https://github.com/modavis-project/navigator/compare/v1.0.0...v1.1.0)

## 1.0.0 — 2026-09-09

First standalone Navigator software release, accompanying POD 1.6.0.

Includes the public organ, actor, place, event and virtual-instrument views;
source-qualified specifications; maps; JSON and semantic evidence delivery;
vocabulary and OMARO browsing; terminology searches and related-organ filters;
research comparisons and builder networks; and contextual page FAQs.

The distribution adds a portable Docker Compose setup, verified input manifests,
locked application dependencies, separate read-only runtime access, a pinned
resources attachment and reproduction checks. It does not modify POD 1.6.0 or
assign a new dataset release.
