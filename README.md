# backend

## Requirements

- **Node.js 22.5+** (uses built-in `node:sqlite` for the API data store)
- Python 3 with dependencies from `pythonscripts/requirements.txt`

Install Python dependencies:

```bash
pip install -r pythonscripts/requirements.txt
```

Install the Node `yaml` package (used when falling back to YAML files):

```bash
npm install yaml
```

## Data workflow

Source metadata is authored as YAML in `data/sources/`. For the HTTP API, import into SQLite first:

```bash
python pythonscripts/import_sources_to_sqlite.py all
node server.mjs
```

Re-run the import after editing YAML or running pipeline scripts (`tagdataset.py`, `variableextraction.py`, etc.) so the API reflects changes. To remove a dataset, delete its YAML and re-run `all`: a full import also deletes sources that are no longer imported.

The catalog is local data: a source whose `filters` show no state, county or ZIP breakdown stays in the YAML and SQLite but is left out of the catalog export and the API, and a source with no `filters` stops the import. Each downloadable source also declares its file type in `download.format` (for example `csv` or `zip/accdb`). Details: [docs/PIPELINE.md](docs/PIPELINE.md).

Then export the database for the website and commit the result:

```bash
python pythonscripts/export_catalog.py          # database/sources.db -> data/exports/catalog.json
python pythonscripts/export_catalog.py --check  # fails if the committed export is stale
```

The website builds from `data/exports/catalog.json`, so SQLite is what the site shows.

Then write the static preview files the website's Data Preview page reads, and commit them too:

```bash
python pythonscripts/export_previews.py         # data/exports/previews/ (standard library only)
```

Coverage FIPS codes are checked against `data/reference/geo-vocabulary.json` (Census 2025), which the web repo's `npm run geo:boundaries -- --backend ../backend` writes. ZIP coverage uses ZCTAs, checked against `data/reference/zcta-county.json`, which `python pythonscripts/build_zcta_county.py` writes. City and town (place) coverage is checked against `data/reference/place-county.json`, which `python pythonscripts/build_place_county.py` writes.

Tests: `python -m pytest pythonscripts -q`

## Server

On Node.js 22.5 through 22.12, SQLite requires the experimental flag:

```bash
npm start
```

Or directly:

```bash
node --experimental-sqlite server.mjs
```

Optional environment variables:

- `BACKEND_PORT` — listen port (default `4322`)
- `SOURCES_DB_PATH` — path to SQLite database (default `database/sources.db`)

If `database/sources.db` is missing, the server falls back to reading `data/sources/*.yml` directly.

## API

- `GET /api/health` — includes `dataSource`: `"sqlite"` or `"yaml"`
- `GET /api/sources` — list all sources
- `GET /api/sources/:id` — single source by id

Full reference: [docs/API.md](docs/API.md).

## Documentation

- [docs/PIPELINE.md](docs/PIPELINE.md) — the pipeline stage by stage, coverage, and the catalog and preview exports
- [docs/API.md](docs/API.md) — full HTTP API reference
