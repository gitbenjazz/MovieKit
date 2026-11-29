# MovieKit

MovieKit is a local-first toolkit for tracking and exploring the 1001 movies list with CSV inputs, SQLite storage, and a small command-line interface.

## Current Scope

MovieKit Phase 1 manages the canonical Letterboxd 1001 movie library imported from `movies.csv`.

- The `movies` table contains only canonical movies from `movies.csv`.
- A clean rebuild is expected to contain exactly **1524 movies**.
- `moviekit sync` imports the canonical library and links watched history to those existing movies.
- Watched imports must never create additional movies.
- Metadata and availability synchronization enrich existing movies only.

Personal Library synchronization is available separately through `moviekit personal sync`.
It imports account-owned films and activity into Schema v3 personal tables, including
films outside the canonical list, without broadening `movies` or changing Phase 1
watched imports. Personal activity can contribute to recommendation ranking and
watched exclusions.

## What's New in v0.2

- Normalized SQLite Schema v2 with movies as the central table.
- `moviekit sync` now populates normalized movie and watched-history tables.
- `moviekit search "<text>"` searches the local database with watched/unwatched status.
- Search supports partial, case-insensitive matching, result limits, and watched filters.
- Watch history now resolves to canonical movie rows while preserving duplicate history entries.

## What's New in v0.3.9

- `moviekit tonight` recommends one unwatched movie from the local library.
- `moviekit availability sync "<movie title>"` syncs streaming providers for one movie.
- `moviekit metadata sync "<movie title>"` enriches one local movie with TMDb metadata.
- `moviekit sync metadata` runs TMDb metadata synchronization across the local library.
- `moviekit sync availability` runs streaming availability synchronization across the local library.
- `moviekit sync all` runs bulk metadata synchronization followed by bulk availability synchronization.

## Canonical universal metadata

Canonical universal identities can be enriched separately from legacy metadata:

```bash
moviekit metadata canonical-universal --status
moviekit metadata canonical-universal --movie-id 123 --status
moviekit metadata canonical-universal --limit 50 --dry-run
moviekit metadata canonical-universal --limit 50
moviekit metadata canonical-universal --movie-id 123
moviekit metadata canonical-universal --limit 50 --retry-failed
```

`--database PATH` selects a database (default `movies.db`). Status is offline and read-only.
Dry runs may make TMDb requests but save nothing. Normal batches use existing TMDb IDs;
films without an ID and conflicting identities are left for review. Completed identities
are skipped, failures are persisted and retried only with `--retry-failed`. A confirmed
film-specific HTTP 404 is recorded and the batch continues; authentication, rate-limit,
server, transport and unclassified TMDb failures stop the batch. Successful films remain
saved. Each normal batch can be repeated
to resume. Enrichment requires `TMDB_API_KEY` and network access. Strict title/year checks
may require manual review for legitimate alternative titles or inconsistent release dates.

## Common Commands

```bash
moviekit db init
moviekit sync
moviekit search "godfather"
moviekit search "godfather" --watched --limit 5
moviekit tonight
moviekit metadata sync "Alien"
moviekit availability sync "Alien"
moviekit sync metadata
moviekit sync availability
moviekit sync all
```

Bulk synchronization commands print concise summaries:

```bash
moviekit sync metadata
moviekit sync availability
moviekit sync all
```

If the console script is not installed on your shell path, use the repository virtual environment:

```bash
.venv/bin/moviekit sync
```

## Refresh Letterboxd history and recommend

MovieKit reads local exports; it does not connect to your Letterboxd account.
Export and unzip your latest Letterboxd data, then replace the project's
`watched.csv` and run `sync` **before** requesting recommendations. For a
local export, use:

```bash
cd /path/to/moviekit
cp /path/to/letterboxd-export/watched.csv ./watched.csv
.venv/bin/moviekit sync
.venv/bin/moviekit recommend
```

For another export location, change the source path in `cp`. Use the full
`watched.csv` export, not a diary or an incremental list: `sync` replaces watched
history rather than appending to it. Re-importing the same export does not
accumulate watched entries. Separate viewing-history rows already present in
the source remain separate. Films outside `movies.csv` are skipped, never added
to the canonical collection by the watched import.

`sync` refreshes SQLite (used by `search`, `tonight`, and `recommend`) and the
CSV reports. Merely replacing `watched.csv` is not enough. Personal Library
synchronization is optional, but supplies the personalized ranking evidence.

Optional, inclusive release-year filters:

```bash
.venv/bin/moviekit recommend --from-year 1970
.venv/bin/moviekit recommend --to-year 1999
.venv/bin/moviekit recommend --from-year 1970 --to-year 1999
```

Filtering happens before TMDb lookups and selection of up to ten results.
An inverted range exits with status 2; omitting both options leaves years unrestricted.
Recommendations rank unwatched canonical movies using imported personal preferences,
and require Prime Video US subscription availability reported by TMDb.
They require network access and `TMDB_API_KEY`. CSV watched matching still
uses title and year, so differently named titles can require correction.

## Personal Library (Sprint 6)

Download and extract the official Letterboxd account export. Supply the directory
containing its CSV files and your Letterboxd username:

```bash
.venv/bin/moviekit personal sync --source "/path/to/extracted-letterboxd-export" --username your-letterboxd-username
.venv/bin/moviekit personal status --username your-letterboxd-username
```

For example, if the export has been extracted in a local data folder:

```bash
.venv/bin/moviekit personal sync --source "/path/to/extracted-letterboxd-export" --username your-letterboxd-username
```

Supported files: `watched.csv`, `ratings.csv`, `diary.csv`, `reviews.csv`, and
`likes/films.csv`. Missing optional files are allowed. A folder containing only
`watched.csv` imports watched films but cannot provide missing reviews or ratings.
Use the extracted directory, not the ZIP archive. No scraping or TMDb calls occur.

The sync reports processed movies, canonical match states, inserted/changed records,
account activity totals, and skipped rows. Status shows local account totals and the
last synchronization result. Exit status is 0 for success, 1 for import failure or
partial success with skipped rows, and 2 for invalid command syntax. On partial
success, valid rows are committed and the errors identify the source file and row.

Re-imports are idempotent. Partial exports do not delete absent personal data.
Personal synchronization does **not** refresh the Phase 1 watched table.
`recommend` excludes both Phase 1 watched movies and canonical movies watched by
the selected personal account. Continue using `watched.csv` + `moviekit sync`
to refresh the shared Phase 1 history used by other commands.
See [Personal Library synchronization](docs/PERSONAL_LIBRARY_SYNC.md) for identity,
watch-event reconciliation, transaction guarantees, and current limitations.

## Personal Analytics (Sprint 7)

```bash
.venv/bin/moviekit personal stats --username your-letterboxd-username
```

This command reads the local Personal Library without network calls or database
writes. It reports watched/rated/liked film totals, current rating distribution,
viewing activity by year, release decades, rewatches, genre/director preferences,
and canonical progress. Missing dates and metadata are shown explicitly.

- Watched totals count distinct personal films with a watch event; rated-only
  and liked-only films are not assumed watched.
- Activity uses actual `watched_date` values, not import dates. Undated watched
  markers and invalid dates appear in the unknown bucket.
- Decades cover all personal films, once each, including rated-only/liked-only films.
- Rewatches show explicit rewatch flags and, separately, films with multiple logged
  watches. Undated watched-state placeholders do not count as logged repeats.
- Highest-rated genres/directors use current **personal** ratings, with sample
  sizes shown. Favorites are ranked by film likes, not by public TMDb scores.
- Genre/director metadata can come from linked canonical films or previously
  enriched personal identities. The command shows coverage; it does not fetch
  missing metadata or infer it from titles.
- Canonical progress counts distinct canonical IDs linked to this account's watched
  films, against the actual canonical collection size. It does not mix in Phase 1
  `watched` or another account's history.

Rankings show the top five. Mean-rating ties use rated-film count then name;
like-count ties use watched-film count then name. No minimum sample threshold is
imposed, so a one-film average is explicitly labeled as such. Multi-genre films
and co-directed films contribute once to each group, never once per watch event.

The figures describe the imported data, not live Letterboxd state. Missing
metadata, unresolved identities, and incomplete exports limit coverage. Personal
stats does not modify synchronization or recommendation behavior.

## Development checks

```bash
.venv/bin/python -m unittest discover
.venv/bin/python -m compileall -q src tests scripts
git diff --check
```

See [docs/DEVELOPER_GUIDE.md](docs/DEVELOPER_GUIDE.md) for schema, repository, and testing notes.

## Personalized recommendations

```bash
.venv/bin/moviekit personal sync --username your-letterboxd-username --source /path/to/extracted-letterboxd-export
.venv/bin/moviekit recommend --username your-letterboxd-username
.venv/bin/moviekit recommend --username your-letterboxd-username --from-year 1970 --to-year 1999
.venv/bin/moviekit recommend --engine v1
.venv/bin/moviekit recommend --engine v2-actors --username your-letterboxd-username
.venv/bin/moviekit recommend --engine v2 --from-year 1970 --to-year 1999
.venv/bin/moviekit recommend --engine v2 --compare-engines --username your-letterboxd-username
```

A single imported account is selected automatically; multiple accounts require
`--username`. With no account, scores are neutral. Results expose the score and
personal evidence behind it. Ratings relative to your average, likes, rewatches,
and weaker watch signals contribute to director, genre, and decade affinities.
Missing genre/director metadata leaves only an explicitly labeled era signal;
films with equal scores sort by title, year, and canonical ID.

The default `v1` engine is unchanged. `v2-actors` and `v2` are experimental:
they add verified TMDb actor affinity (weight 0.75); `v2` also adds the
director–actor collaboration residual (weight 0.50). Missing verified credits
are neutral. The experimental path skips films without a stored TMDb ID; it
does not search for or save missing IDs. The legacy v1 path retains its existing
availability lookup behavior.

`--compare-engines` is experimental and ranks the same eligible Prime US
subscription films with all three engines. The displayed top ten follows the
selected engine and shows each engine's score, available-film rank, signed
actor and collaboration contributions, and rank change versus v1 (positive
means a higher position). Comparison checks the complete candidate pool, so it
can take substantially longer and make more TMDb requests than normal top-ten
recommendations; availability is checked once per distinct stored TMDb ID.
TMDb/JustWatch availability is an estimate and should be confirmed on Prime.
The offline benchmark used one temporal split with only 11 calibration positives
and incomplete historical metadata; it did not establish that experimental v2
outperforms v1. In one local run, NDCG@20 was 0.2418 for v1 and 0.1793 for
full v2. These illustrative aggregate results are not a general quality claim;
the selected calibration weights were not adopted as defaults. Reproduce an
offline evaluation against your own library with:

```bash
.venv/bin/python -m moviekit.recommendation_benchmark --database movies.db \
  --username your-letterboxd-username --calibration-start 2024-01-01 \
  --test-start 2025-01-01 --test-end 2026-11-29
```

Remaining limitations include unresolved and potentially conflicting identities,
missing TMDb IDs, incomplete credits, and the lack of historical metadata snapshots.
Canonical enrichment requires human review when strict title/year checks fail; it
does not resolve films without known TMDb IDs. Comparison can issue many availability
requests and is not an offline benchmark. Recommendation scores are not availability
guarantees and should not be treated as evidence that unseen films are dislikes.

See [ranking details and limitations](docs/RECOMMENDATIONS.md). The separate
`tonight` command retains its existing behavior.
