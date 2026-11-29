from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from moviekit import cli
from moviekit.canonical_universal_enrichment import CanonicalUniversalEnrichment
from moviekit.database_repository import DatabaseRepository
from moviekit.models import MovieRecord
from moviekit.personal_analytics_repository import PersonalAnalyticsRepository
from moviekit.personal_library_models import AccountRecord, PersonalMovieRecord
from moviekit.personal_metadata_repository import PersonalMetadataRepository
from moviekit.tmdb_client import (TMDbAPIError, TMDbNotFoundError, TMDbRateLimitError,
                                  TMDbAuthenticationError, TMDbServerError, TMDbTransportError)
from moviekit.universal_identity_repository import UniversalIdentityRepository


def details(identifier, title):
    return {'id': identifier, 'title': title, 'original_title': title, 'release_date': '2000-01-01',
            'genres': [{'name': 'Drama'}], 'credits': {
                'crew': [{'id': 100, 'name': 'Director', 'job': 'Director'}],
                'cast': [{'id': 200 + i, 'name': f'Actor {i}', 'order': i} for i in range(12)]}}


class CanonicalUniversalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'test.db'
        self.repo = DatabaseRepository(self.path)
        self.repo.save_movies([MovieRecord('Alpha', 2000, 'https://letterboxd.com/film/alpha/', tmdb_id=1),
                               MovieRecord('Beta', 2000, 'https://letterboxd.com/film/beta/', tmdb_id=2)])
        self.client = Mock()
        self.service = CanonicalUniversalEnrichment(self.path, self.client)

    def test_bounded_batches_idempotent_and_keep_canonical_count(self):
        self.client.get_json.side_effect = [details(1, 'Alpha'), details(2, 'Beta')]
        self.assertEqual(self.service.enrich(limit=1)['remaining'], 1)
        self.assertEqual(self.service.enrich(limit=1)['enriched'], 1)
        self.assertEqual(self.service.enrich()['processed'], 0)
        self.assertEqual(self.client.get_json.call_count, 2)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM movies').fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM identity_credits WHERE role='actor'").fetchone()[0], 20)
            self.assertEqual(db.execute("SELECT count(*) FROM identity_credits WHERE role='director'").fetchone()[0], 2)

    def test_failure_persisted_skipped_and_explicitly_retryable(self):
        self.client.get_json.side_effect = [TMDbAPIError('sensitive token'), details(2, 'Beta'), details(1, 'Alpha')]
        self.assertEqual(self.service.enrich(limit=2)['failed'], 1)
        failed = self.service.status()[0]
        self.assertEqual((failed['category'], failed['message']), ('tmdb_api', 'TMDb request failed'))
        self.assertEqual(self.service.enrich(limit=2)['enriched'], 1)
        self.assertEqual(self.service.enrich(retry_failed=True)['enriched'], 1)
        self.assertIsNone(self.service.status()[0]['category'])

    def test_film_404_is_persisted_and_later_film_enriched(self):
        self.client.get_json.side_effect = [TMDbNotFoundError('hidden', status_code=404), details(2, 'Beta')]
        result = self.service.enrich(limit=2)
        self.assertEqual((result['processed'], result['enriched'], result['failed']), (2, 1, 1))
        failed = self.service.status()[0]
        self.assertEqual((failed['category'], failed['message']), ('tmdb_not_found', 'TMDb request failed (HTTP 404)'))
        self.assertEqual(self.service.enrich()['processed'], 0)

    def test_systemic_errors_stop_before_next_film(self):
        for error, category in ((TMDbAuthenticationError('secret', status_code=401), 'tmdb_authentication'),
                                (TMDbRateLimitError('secret', status_code=429, retry_after='60'), 'tmdb_rate_limit'),
                                (TMDbServerError('secret', status_code=503), 'tmdb_server'),
                                (TMDbTransportError('secret'), 'tmdb_transport')):
            with self.subTest(category=category):
                self.client.get_json.side_effect = [error, details(2, 'Beta')]
                result = self.service.enrich(limit=2, dry_run=True)
                self.assertEqual((result['processed'], result['failed'], result['remaining']), (1, 1, 1))
                self.assertEqual(self.client.get_json.call_count, 1)
                self.client.reset_mock()

    def test_wrong_title_or_identity_is_not_saved(self):
        self.client.get_json.return_value = details(1, 'Wrong')
        self.assertEqual(self.service.enrich(limit=1)['failed'], 1)
        self.assertEqual(self.service.status()[0]['category'], 'identity_or_metadata')
        with sqlite3.connect(self.path) as db:
            self.assertIsNone(db.execute('SELECT metadata_fetched_at FROM film_identities WHERE tmdb_id=1').fetchone()[0])
            db.execute('UPDATE movies SET identity_id=(SELECT id FROM film_identities WHERE tmdb_id=2) WHERE tmdb_id=1')
        self.assertEqual(self.service.classification(self.service.status()[0]), 'conflict')
        self.client.reset_mock()
        self.service.enrich(movie_id=self.service.status()[0]['id'], retry_failed=True)
        self.client.get_json.assert_not_called()

    def test_status_offline_and_dry_run_do_not_write(self):
        before = self.path.read_bytes()
        with patch('moviekit.tmdb_client.TMDbClient.get_json', side_effect=AssertionError('network')), redirect_stdout(StringIO()):
            args = cli.build_parser().parse_args(['metadata', 'canonical-universal', '--database', str(self.path), '--status'])
            self.assertEqual(args.func(args), 0)
        self.assertEqual(before, self.path.read_bytes())
        self.client.get_json.return_value = details(1, 'Alpha')
        self.assertEqual(self.service.enrich(limit=1, dry_run=True)['enriched'], 1)
        self.assertEqual(before, self.path.read_bytes())

    def test_reuses_complete_unlinked_identity_without_tmdb_request(self):
        UniversalIdentityRepository(self.path).save(1, 'Alpha', 'Alpha', 2000, ['Drama'], [])
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE movies SET identity_id=NULL WHERE tmdb_id=1')
        movie_id = self.repo.get_movie_by_tmdb_id(1).id
        self.assertEqual(self.service.enrich(movie_id=movie_id)['enriched'], 1)
        self.client.get_json.assert_not_called()
        self.assertEqual(self.service.classification(self.service.status(movie_id)[0]), 'complete')

    def test_failed_response_id_and_targeted_cli(self):
        movie_id = self.repo.get_movie_by_tmdb_id(1).id
        self.client.get_json.return_value = details(2, 'Alpha')
        with patch('moviekit.canonical_universal_enrichment.TMDbClient', return_value=self.client), redirect_stdout(StringIO()) as output:
            args = cli.build_parser().parse_args(['metadata', 'canonical-universal', '--database', str(self.path), '--movie-id', str(movie_id)])
            self.assertEqual(args.func(args), 1)
        self.assertIn('ID mismatch', output.getvalue())
        self.assertEqual(self.service.status(movie_id)[0]['category'], 'identity_or_metadata')
        self.client.get_json.return_value = details(1, 'Alpha')
        self.assertEqual(self.service.enrich(movie_id=movie_id, retry_failed=True)['enriched'], 1)

    def test_stale_personal_identity_credits_excluded(self):
        metadata = PersonalMetadataRepository(self.path)
        account = metadata.library.upsert_account(AccountRecord('letterboxd', 'user'))
        movie = metadata.library.upsert_personal_movie(PersonalMovieRecord(account.id, 'Personal', 2000,
                                                  'https://letterboxd.com/film/personal/'))
        identity = UniversalIdentityRepository(self.path).save(3, 'Personal', 'Personal', 2000, ['Drama'], [
            {'id': 22, 'name': 'Actor', 'role': 'actor', 'billing_order': 0},
            {'id': 23, 'name': 'Director', 'role': 'director'}])
        metadata.save(movie, 'complete', 3, ['Drama'], ['Director'], identity_id=identity)
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE personal_movies SET title='Changed' WHERE id=?", (movie.id,))
        snapshot = PersonalAnalyticsRepository(self.path).snapshot('user')
        self.assertEqual((snapshot.verified_actors, snapshot.verified_directors, snapshot.actors,
                          snapshot.directors, snapshot.genres), ((), (), (), (), ()))

    def test_conflicting_personal_identity_is_not_relinked_or_merged(self):
        personal = PersonalMetadataRepository(self.path)
        account = personal.library.upsert_account(AccountRecord('letterboxd', 'user'))
        canonical = self.repo.get_movie_by_tmdb_id(1)
        movie = personal.library.upsert_personal_movie(PersonalMovieRecord(
            account.id, 'Alpha', 2000, canonical.letterboxd_url, canonical_movie_id=canonical.id))
        identity = UniversalIdentityRepository(self.path).save(99, 'Different', 'Different', 2000, (), [])
        personal.save(movie, 'complete', 99, identity_id=identity)
        self.client.get_json.return_value = details(1, 'Alpha')
        self.assertEqual(self.service.enrich(movie_id=canonical.id)['enriched'], 1)
        self.assertEqual(personal.cached(movie)['identity_id'], identity)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT tmdb_id FROM film_identities WHERE id=?', (identity,)).fetchone()[0], 99)
            self.assertEqual(db.execute('SELECT count(*) FROM movies').fetchone()[0], 2)


if __name__ == '__main__':
    unittest.main()
