# Changelog

All notable changes to MovieKit are documented here.

## v0.5.0

### Added

- Experimental `v2-actors` and `v2` recommendation engines with verified TMDb
  actor and director–actor collaboration signals, plus engine comparison.
- Read-only batch candidate loading and a deterministic offline temporal
  benchmark with separate calibration and evaluation.
- Resumable canonical universal metadata enrichment with offline status,
  bounded batches, identity checks and persistent failure diagnostics.

### Changed

- `v1` remains the default recommendation engine. Experimental engines use
  existing actor and collaboration weights; missing verified metadata is neutral.
- TMDb failures distinguish authentication, not-found, rate-limit, server and
  transport errors. A film-specific 404 is recorded without blocking later films.
- Stale personal title/year metadata is excluded from identity credit lookups.

### Limitations

- TMDb availability and credits may be incomplete or stale; experimental modes
  skip candidates without a stored TMDb ID. The 2013 collection requires a
  user-supplied CSV and unresolved entries do not expand the canonical catalog.
- Offline benchmark results depend on a small temporal holdout and current,
  rather than historically snapshotted, metadata. They do not establish that
  v2 outperforms v1.

## v0.4.0

### Added

- Curated collection support with explicit user-supplied CSV imports and
  collection-aware recommendation filtering.
- Read-only personal analytics for viewing activity, ratings, rewatches, taste
  evidence, and canonical collection progress.
- Universal film identities backed by TMDb IDs, with normalized genre,
  director, and actor credits kept separate from canonical movie ownership.

### Changed

- Personal metadata enrichment is resumable, reports actionable progress, and
  retains persistent diagnostics for failed TMDb or metadata requests.
- Personal databases, Letterboxd exports, backups, generated package metadata,
  and the unlicensed development transcription are excluded from version
  control and distribution artifacts.

## v0.3.9

Prepared as the bulk synchronization release.

### Added

- `BulkSyncService` for coordinating library-wide synchronization through existing services.
- Bulk metadata synchronization through `moviekit sync metadata`.
- Bulk availability synchronization through `moviekit sync availability`.
- Full bulk synchronization through `moviekit sync all`, running metadata first and availability second.

### Changed

- Bulk sync CLI commands now share summary formatting for processed, updated, skipped, and failed counts.
- Bulk orchestration stays service-driven so the CLI does not duplicate metadata or provider synchronization logic.

## v0.2.0

Released as Milestone 1.5.

### Added

- `moviekit search "<text>"` for local SQLite-backed movie search.
- Search filters for `--watched`, `--unwatched`, and `--limit`.
- Case-insensitive partial matching across title, TMDB title, TMDB ID, and Letterboxd URL.
- Highlighted search matches in CLI output.
- Normalized SQLite Schema v2 centered on `movies`.
- Repository query layer returning Python objects instead of SQL join rows.
- Regression tests for search behavior and canonical watched detection.

### Changed

- `watched` rows now point to canonical `movies.id` values where title/year matches exist.
- Duplicate watch-history entries are preserved.
- Search watched status now uses `watched.movie_id -> movies.id`.
- SQLite initialization handles incompatible legacy tables before creating Schema v2.

### Fixed

- Fixed `moviekit sync` failures caused by legacy v1 tables missing v2 columns.
- Fixed The Godfather Part II being reported as unwatched when watched history used a short `boxd.it` URL.
