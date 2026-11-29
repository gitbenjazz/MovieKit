"""Resumable enrichment of known canonical TMDb identities."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3

from .metadata_service import MetadataSyncService
from .personal_metadata_service import PersonalMetadataService
from .tmdb_client import (TMDbAPIError, TMDbAuthenticationError, TMDbClient, TMDbNotFoundError,
                          TMDbRateLimitError, TMDbServerError, TMDbTransportError)


class CanonicalUniversalEnrichment:
    def __init__(self, path, client=None):
        self.path = Path(path)
        self.client = client

    def status(self, movie_id=None):
        uri = self.path.resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            has_failures = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='canonical_enrichment_failures'").fetchone()
            join = 'LEFT JOIN canonical_enrichment_failures f ON f.movie_id=m.id' if has_failures else ''
            failure = 'f.category, f.message' if has_failures else 'NULL AS category, NULL AS message'
            return [dict(row) for row in db.execute(f"""SELECT m.id, m.title, m.year, m.tmdb_id,
                m.identity_id, i.tmdb_id AS identity_tmdb_id, i.metadata_fetched_at,
                k.id AS known_id, k.title AS known_title, k.original_title AS known_original_title,
                k.release_year AS known_year, k.metadata_fetched_at AS known_fetched_at, {failure}
                FROM movies m LEFT JOIN film_identities i ON i.id=m.identity_id
                LEFT JOIN film_identities k ON k.tmdb_id=m.tmdb_id {join}
                WHERE (? IS NULL OR m.id=?) ORDER BY m.title COLLATE NOCASE, m.year, m.id""",
                (movie_id, movie_id))]

    @staticmethod
    def classification(row):
        if row['identity_id'] is not None and row['identity_tmdb_id'] != row['tmdb_id']:
            return 'conflict'
        if row['tmdb_id'] is None:
            return 'missing_tmdb'
        if row['category']:
            return 'failed'
        if row['metadata_fetched_at']:
            return 'complete'
        return 'pending'

    def enrich(self, limit=None, movie_id=None, retry_failed=False, dry_run=False, progress=None):
        if limit is not None and limit < 1:
            raise ValueError('limit must be positive')
        rows = self.status(movie_id)
        if movie_id is not None and not rows:
            raise ValueError('canonical movie not found')
        eligible = [r for r in rows if self.classification(r) == ('failed' if retry_failed else 'pending')]
        result = {'eligible': len(eligible), 'processed': 0, 'enriched': 0, 'failed': 0, 'remaining': 0}
        client = self.client or TMDbClient()
        for row in eligible[:limit]:
            result['processed'] += 1
            try:
                if row['identity_id'] is None and row['known_fetched_at']:
                    known = {'id': row['tmdb_id'], 'title': row['known_title'],
                             'original_title': row['known_original_title'],
                             'release_date': str(row['known_year']) + '-01-01' if row['known_year'] else None,
                             'genres': [], 'credits': {'crew': [], 'cast': []}}
                    self._validate(row, known)
                    if not dry_run:
                        self._link_cached(row)
                    result['enriched'] += 1
                    if progress:
                        progress(row, 'cached identity' if not dry_run else 'cached identity validated')
                    continue
                details = client.get_json(f"movie/{row['tmdb_id']}", params={'append_to_response': 'credits'})
                self._validate(row, details)
                if not dry_run:
                    self._save(row, details)
            except (TMDbAPIError, ValueError) as exc:
                category = ('tmdb_not_found' if isinstance(exc, TMDbNotFoundError) else
                            'tmdb_authentication' if isinstance(exc, TMDbAuthenticationError) else
                            'tmdb_rate_limit' if isinstance(exc, TMDbRateLimitError) else
                            'tmdb_server' if isinstance(exc, TMDbServerError) else
                            'tmdb_transport' if isinstance(exc, TMDbTransportError) else
                            'tmdb_api' if isinstance(exc, TMDbAPIError) else 'identity_or_metadata')
                # Diagnostics use controlled messages and cannot contain API credentials.
                message = 'TMDb request failed' if isinstance(exc, TMDbAPIError) else str(exc)
                if isinstance(exc, TMDbAPIError):
                    if exc.status_code is not None:
                        message += f' (HTTP {exc.status_code})'
                    if exc.retry_after is not None:
                        message += f' Retry-After: {exc.retry_after}'
                if not dry_run:
                    self._record_failure(row, category, message)
                result['failed'] += 1
                if progress:
                    progress(row, f'failed [{category}]: {message}')
                if isinstance(exc, TMDbAPIError) and not isinstance(exc, TMDbNotFoundError):
                    break
                continue
            result['enriched'] += 1
            if progress:
                progress(row, 'validated' if dry_run else 'enriched')
        result['remaining'] = len(eligible) - result['processed']
        return result

    def _link_cached(self, row):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            existing = db.execute('SELECT tmdb_id,identity_id,title,year FROM movies WHERE id=?', (row['id'],)).fetchone()
            known = db.execute('SELECT tmdb_id,metadata_fetched_at,title,original_title,release_year FROM film_identities WHERE id=?', (row['known_id'],)).fetchone()
            if (existing != (row['tmdb_id'], None, row['title'], row['year']) or known !=
                    (row['tmdb_id'], row['known_fetched_at'], row['known_title'], row['known_original_title'], row['known_year'])):
                raise ValueError('canonical or cached identity changed during enrichment')
            db.execute('UPDATE movies SET identity_id=? WHERE id=?', (row['known_id'], row['id']))
            self._failure_table(db)
            db.execute('DELETE FROM canonical_enrichment_failures WHERE movie_id=?', (row['id'],))

    @staticmethod
    def _validate(row, details):
        if not isinstance(details, dict) or details.get('id') != row['tmdb_id']:
            raise ValueError('TMDb response ID mismatch')
        if (not isinstance(details.get('genres'), list) or not isinstance(details.get('credits'), dict)
                or not isinstance(details['credits'].get('crew'), list)
                or not isinstance(details['credits'].get('cast'), list)):
            raise ValueError('TMDb response lacks complete credits or genres')
        if row['year'] is None or not MetadataSyncService._matching_candidates(
                [details], row['title'], row['year']):
            raise ValueError('TMDb title or release year does not match canonical film')

    @staticmethod
    def _failure_table(db):
        db.execute('''CREATE TABLE IF NOT EXISTS canonical_enrichment_failures (
            movie_id INTEGER PRIMARY KEY REFERENCES movies(id) ON DELETE CASCADE,
            tmdb_id INTEGER NOT NULL, category TEXT NOT NULL, message TEXT NOT NULL,
            failure_count INTEGER NOT NULL DEFAULT 1, failed_at TEXT NOT NULL DEFAULT (datetime('now')))''')

    def _record_failure(self, row, category, message):
        with closing(sqlite3.connect(self.path)) as db, db:
            self._failure_table(db)
            db.execute('''INSERT INTO canonical_enrichment_failures(movie_id,tmdb_id,category,message)
                VALUES(?,?,?,?) ON CONFLICT(movie_id) DO UPDATE SET tmdb_id=excluded.tmdb_id,
                category=excluded.category,message=excluded.message,
                failure_count=canonical_enrichment_failures.failure_count+1,failed_at=datetime('now')''',
                (row['id'], row['tmdb_id'], category, message))

    def _save(self, row, details):
        metadata = MetadataSyncService._metadata_from_details(details)
        credits = PersonalMetadataService._credits(details)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE')
            try:
                current = db.execute('SELECT tmdb_id,identity_id,title,year FROM movies WHERE id=?', (row['id'],)).fetchone()
                if current != (row['tmdb_id'], row['identity_id'], row['title'], row['year']):
                    raise ValueError('canonical identity changed during enrichment')
                identity = db.execute('SELECT id,metadata_fetched_at FROM film_identities WHERE tmdb_id=?', (row['tmdb_id'],)).fetchone()
                if row['identity_id'] is not None and (identity is None or identity[0] != row['identity_id']):
                    raise ValueError('canonical identity conflicts with TMDb ID')
                if identity is None:
                    db.execute('INSERT INTO film_identities(tmdb_id,title,original_title,release_year,metadata_fetched_at) VALUES(?,?,?,?,datetime(\'now\'))',
                               (row['tmdb_id'], details.get('title'), details.get('original_title'), row['year']))
                    identity_id = db.execute('SELECT last_insert_rowid()').fetchone()[0]
                else:
                    identity_id = identity[0]
                    if identity[1] is None:
                        db.execute('UPDATE film_identities SET title=?,original_title=?,release_year=?,metadata_fetched_at=datetime(\'now\'),updated_at=datetime(\'now\') WHERE id=?',
                                   (details.get('title'), details.get('original_title'), row['year'], identity_id))
                if identity is None or identity[1] is None:
                    db.execute('DELETE FROM identity_genres WHERE identity_id=?', (identity_id,))
                    db.execute('DELETE FROM identity_credits WHERE identity_id=?', (identity_id,))
                    for name in sorted(set(metadata['genres'])):
                        db.execute('INSERT OR IGNORE INTO genres(name) VALUES(?)', (name,))
                        db.execute('INSERT OR IGNORE INTO identity_genres SELECT ?,id FROM genres WHERE name=?', (identity_id, name))
                    for credit in credits:
                        person_id, name, role = credit.get('id'), credit.get('name'), credit.get('role')
                        if type(person_id) is not int or person_id < 1 or not isinstance(name, str) or not name.strip():
                            continue
                        db.execute('INSERT INTO identity_people(tmdb_person_id,name) VALUES(?,?) ON CONFLICT(tmdb_person_id) DO UPDATE SET name=excluded.name,updated_at=datetime(\'now\')', (person_id, name.strip()))
                        db.execute('INSERT OR REPLACE INTO identity_credits SELECT ?,id,?,? FROM identity_people WHERE tmdb_person_id=?', (identity_id, role, credit.get('billing_order'), person_id))
                db.execute('UPDATE movies SET identity_id=? WHERE id=?', (identity_id, row['id']))
                self._failure_table(db)
                db.execute('DELETE FROM canonical_enrichment_failures WHERE movie_id=?', (row['id'],))
                db.commit()
            except Exception:
                db.rollback()
                raise
