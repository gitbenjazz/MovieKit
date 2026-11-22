from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from moviekit.collection_models import CollectionEntryRecord, CollectionRecord
from moviekit.collection_repository import CollectionRepository
from moviekit.database_repository import DatabaseRepository
from moviekit.models import MovieRecord, WatchedRecord
from moviekit.personal_library_models import AccountRecord, PersonalMovieRecord, WatchEventRecord
from moviekit.personal_library_repository import PersonalLibraryRepository
from moviekit.recommendation_candidate_repository import RecommendationCandidateRepository
from moviekit.recommendation_request import RecommendationRequest
from moviekit.universal_identity_repository import UniversalIdentityRepository


class RecommendationCandidateRepositoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "movies.db"
        self.canonical = DatabaseRepository(self.path)
        self.canonical.save_movies([
            MovieRecord("Alpha", 1999, "https://letterboxd.com/film/alpha/", tmdb_id=101,
                        genres="Legacy Drama", director="Legacy Director"),
            MovieRecord("Beta", 2000, "https://letterboxd.com/film/beta/", tmdb_id=102,
                        genres="Legacy Comedy", director="Fallback Director"),
            MovieRecord("Phase Seen", 2001, "https://letterboxd.com/film/phase-seen/", tmdb_id=103),
            MovieRecord("Personal Seen", 2002, "https://letterboxd.com/film/personal-seen/", tmdb_id=104),
        ])
        self.alpha = self.canonical.get_movie_by_tmdb_id(101)
        self.beta = self.canonical.get_movie_by_tmdb_id(102)
        self.phase_seen = self.canonical.get_movie_by_tmdb_id(103)
        self.personal_seen = self.canonical.get_movie_by_tmdb_id(104)
        self.canonical.save_watched([
            WatchedRecord("Phase Seen", 2001, "2020-01-01", "https://boxd.it/phase-seen"),
        ])
        self.personal = PersonalLibraryRepository(self.path)
        self.account = self.personal.upsert_account(AccountRecord("letterboxd", "user"))
        personal_movie = self.personal.upsert_personal_movie(PersonalMovieRecord(
            self.account.id, "Personal Seen", 2002, self.personal_seen.letterboxd_url,
            canonical_movie_id=self.personal_seen.id,
        ))
        self.personal.save_watch_events([WatchEventRecord(
            self.account.id, personal_movie.id, "2020-01-02", "https://boxd.it/personal-seen",
        )])
        self._save_complete_alpha_identity()
        self._save_2013_collection_entry_for_beta()

    def _save_complete_alpha_identity(self):
        credits = [{"id": 10, "name": "Verified Director", "role": "director", "billing_order": None}]
        credits.extend({"id": 100 + order, "name": f"Actor {order:02}", "role": "actor",
                        "billing_order": order} for order in range(11))
        identity_id = UniversalIdentityRepository(self.path).save(
            101, "Alpha", "Alpha", 1999, ["Verified Drama"], credits,
        )
        with sqlite3.connect(self.path) as connection, connection:
            connection.execute("UPDATE movies SET identity_id = ? WHERE id = ?", (identity_id, self.alpha.id))

    def _save_2013_collection_entry_for_beta(self):
        collections = CollectionRepository(self.path)
        collections.upsert_collection(CollectionRecord(
            "1001-2013", "Test 2013 collection", 2013, "https://example.test/2013",
        ))
        collections.replace_entries("1001-2013", [CollectionEntryRecord(
            1, "Beta", 2000, "https://example.test/beta", "verified", None, None, 102,
            self.beta.id, "matched", "tmdb",
        )])

    def load(self, request=None, **kwargs):
        return RecommendationCandidateRepository(self.path, **kwargs).load(
            request or RecommendationRequest(profile_username="user"),
        )

    def test_preserves_watched_exclusions_and_complete_identity_feature_boundaries(self):
        before = len(self.canonical.get_all_movies())
        candidates = self.load()

        self.assertEqual([candidate.title for candidate in candidates], ["Alpha", "Beta"])
        self.assertEqual(len(self.canonical.get_all_movies()), before)
        alpha, beta = candidates
        self.assertEqual(alpha.legacy_genres, ("Legacy Drama",))
        self.assertEqual([credit.name for credit in alpha.legacy_credits], ["Legacy Director"])
        self.assertTrue(alpha.identity_complete)
        self.assertEqual(alpha.verified_genres, ("Verified Drama",))
        self.assertEqual([credit.tmdb_person_id for credit in alpha.verified_directors], [10])
        self.assertEqual([credit.tmdb_person_id for credit in alpha.verified_actors], list(range(100, 110)))
        self.assertEqual(alpha.v2_genres, ("Verified Drama",))
        self.assertEqual(alpha.v2_director_names, ("Verified Director",))
        self.assertFalse(beta.identity_complete)
        self.assertEqual(beta.verified_genres, ())
        self.assertEqual(beta.verified_credits, ())
        self.assertEqual(beta.v2_genres, ("Legacy Comedy",))
        self.assertEqual(beta.v2_director_names, ("Fallback Director",))

    def test_collection_and_year_filters_match_existing_candidate_semantics(self):
        request = RecommendationRequest(profile_username="user", collection="1001-2013")
        candidates = RecommendationCandidateRepository(self.path).load(request, from_year=2000, to_year=2000)

        self.assertEqual([candidate.canonical_movie_id for candidate in candidates], [self.beta.id])
        with self.assertRaisesRegex(ValueError, "from_year"):
            RecommendationCandidateRepository(self.path).load(request, from_year=2001, to_year=2000)

    def test_batch_loading_uses_five_select_queries_per_candidate_batch(self):
        original_connect = sqlite3.connect
        statements = []

        def traced_connect(*args, **kwargs):
            connection = original_connect(*args, **kwargs)
            connection.set_trace_callback(statements.append)
            return connection

        request = RecommendationRequest(profile_username="user")
        with patch("moviekit.recommendation_candidate_repository.sqlite3.connect", side_effect=traced_connect):
            self.load(request, batch_size=500)
        selects = [statement for statement in statements if statement.lstrip().upper().startswith("SELECT")]
        self.assertEqual(len(selects), 5)

        statements.clear()
        with patch("moviekit.recommendation_candidate_repository.sqlite3.connect", side_effect=traced_connect):
            self.load(request, batch_size=1)
        selects = [statement for statement in statements if statement.lstrip().upper().startswith("SELECT")]
        self.assertEqual(len(selects), 9)

    def test_request_validation_and_repository_bounds_are_enforced(self):
        with self.assertRaisesRegex(ValueError, "batch_size"):
            RecommendationCandidateRepository(self.path, batch_size=0)
        with self.assertRaisesRegex(ValueError, "batch_size"):
            RecommendationCandidateRepository(self.path, batch_size=501)
        with self.assertRaisesRegex(TypeError, "RecommendationRequest"):
            RecommendationCandidateRepository(self.path).load(object())
