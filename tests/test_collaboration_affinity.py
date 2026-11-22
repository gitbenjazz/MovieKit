from dataclasses import FrozenInstanceError
from pathlib import Path
import tempfile
import unittest

from moviekit.personal_analytics_models import (
    AnalyticsMovie,
    AnalyticsSnapshot,
    AnalyticsVerifiedActor,
    AnalyticsVerifiedDirector,
    AnalyticsWatch,
)
from moviekit.personal_analytics_repository import PersonalAnalyticsRepository
from moviekit.personal_library_models import AccountRecord, PersonalMovieRecord
from moviekit.personal_library_repository import PersonalLibraryRepository
from moviekit.personal_metadata_repository import PersonalMetadataRepository
from moviekit.personal_preferences import PersonalPreferenceProfile
from moviekit.universal_identity_repository import UniversalIdentityRepository


class CollaborationAffinityTests(unittest.TestCase):
    @staticmethod
    def snapshot(watches):
        return AnalyticsSnapshot(
            "user",
            (
                AnalyticsMovie(1, 2000, None, 5, True),
                AnalyticsMovie(2, 2001, None, 1, False),
                AnalyticsMovie(3, 2002, None, 1, False),
            ),
            tuple(watches), (), (), 0, (),
            (
                AnalyticsVerifiedActor(1, 101, "Actor A"),
                AnalyticsVerifiedActor(1, 101, "Actor A"),  # duplicate credit
                AnalyticsVerifiedActor(2, 202, "Actor B"),
                AnalyticsVerifiedActor(3, 202, "Actor B"),
                AnalyticsVerifiedActor(1, 0, "Missing actor ID"),
            ),
            (
                AnalyticsVerifiedDirector(1, 11, "Director A"),
                AnalyticsVerifiedDirector(1, 11, "Director A"),  # duplicate credit
                AnalyticsVerifiedDirector(1, 12, "Director B"),  # multiple directors
                AnalyticsVerifiedDirector(2, 11, "Director A"),
                AnalyticsVerifiedDirector(3, 22, "Director C"),
                AnalyticsVerifiedDirector(1, 0, "Missing director ID"),
            ),
        )

    def test_residual_pairs_are_id_based_deduplicated_and_explainable(self):
        profile = PersonalPreferenceProfile(self.snapshot((
            AnalyticsWatch(1, "2020-01-01", True, "letterboxd_diary"),
            AnalyticsWatch(2, "2020-01-02", False, "letterboxd_watched"),
            AnalyticsWatch(3, "2020-01-03", False, "letterboxd_watched"),
        )))

        favorite_pair = profile.collaboration_affinity(11, 101)
        disliked_pair = profile.collaboration_affinity(11, 202)
        self.assertEqual([(item.director_tmdb_person_id, item.actor_tmdb_person_id)
                          for item in profile.collaboration_affinities],
                         [(11, 101), (11, 202), (12, 101), (22, 202)])
        self.assertEqual((favorite_pair.evidence.movies, favorite_pair.evidence.rated,
                          favorite_pair.evidence.rewatched), (1, 1, 1))
        self.assertGreater(favorite_pair.residual_affinity, 0)
        self.assertLess(disliked_pair.residual_affinity, 0)
        self.assertLess(abs(favorite_pair.residual_affinity), 1)  # regularized one-film signal
        director = profile.director_affinity(11)
        actor = profile.actor_affinity(101)
        self.assertEqual(favorite_pair.residual_affinity,
                         favorite_pair.evidence.affinity - (director.evidence.affinity + actor.evidence.affinity) / 2)
        self.assertIsNone(profile.collaboration_affinity(0, 101))
        self.assertIsNone(profile.collaboration_affinity(11, 0))
        self.assertEqual([(item.director_tmdb_person_id, item.actor_tmdb_person_id)
                          for item in profile.collaboration_affinities_for((12, 11, 12), (101, 202, 101))],
                         [(12, 101), (11, 101), (11, 202)])
        self.assertEqual(profile.collaboration_explanations((11,), (101,)),
                         ("Director A (TMDb 11) + Actor A (TMDb 101): residual "
                          f"{favorite_pair.residual_affinity:+.6f}; 5.00/5 across 1 rated, "
                          "1 liked, 1 rewatched, 1 watched",))
        with self.assertRaises(FrozenInstanceError):
            favorite_pair.actor_name = "Changed"

    def test_repeated_watches_do_not_duplicate_pair_evidence(self):
        one = PersonalPreferenceProfile(self.snapshot((
            AnalyticsWatch(1, "2020-01-01", True, "letterboxd_diary"),
            AnalyticsWatch(2, "2020-01-02", False, "letterboxd_watched"),
            AnalyticsWatch(3, "2020-01-03", False, "letterboxd_watched"),
        )))
        repeated = PersonalPreferenceProfile(self.snapshot(tuple(
            AnalyticsWatch(1, "2020-01-01", True, "letterboxd_diary") for _ in range(10)
        ) + (
            AnalyticsWatch(2, "2020-01-02", False, "letterboxd_watched"),
            AnalyticsWatch(3, "2020-01-03", False, "letterboxd_watched"),
        )))
        self.assertEqual(one.collaboration_affinity(11, 101), repeated.collaboration_affinity(11, 101))


class CollaborationRepositoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "library.db"
        self.library = PersonalLibraryRepository(self.path)
        self.metadata = PersonalMetadataRepository(self.path)
        self.identities = UniversalIdentityRepository(self.path)
        self.user = self.library.upsert_account(AccountRecord("letterboxd", "user"))
        self.other = self.library.upsert_account(AccountRecord("letterboxd", "other"))

    def add_enriched_movie(self, account, title, tmdb_id, director_ids, actor_ids):
        movie = self.library.upsert_personal_movie(PersonalMovieRecord(
            account.id, title, 2000, f"https://letterboxd.com/film/{title}/",
        ))
        credits = ([{"id": director_id, "name": f"Director {director_id}", "role": "director",
                    "billing_order": None} for director_id in director_ids] +
                   [{"id": actor_id, "name": f"Actor {actor_id}", "role": "actor",
                    "billing_order": order} for order, actor_id in enumerate(actor_ids)])
        identity_id = self.identities.save(tmdb_id, title, title, 2000, (), credits)
        self.metadata.save(movie, "complete", tmdb_id, identity_id=identity_id)

    def test_repository_supplies_verified_pairs_with_top_ten_cast_and_account_isolation(self):
        self.add_enriched_movie(self.user, "User film", 1, (10, 11), tuple(range(100, 111)))
        self.add_enriched_movie(self.other, "Other film", 2, (99,), (999,))

        user_snapshot = PersonalAnalyticsRepository(self.path).snapshot("user")
        self.assertEqual([director.tmdb_person_id for director in user_snapshot.verified_directors], [10, 11])
        self.assertEqual([actor.tmdb_person_id for actor in user_snapshot.verified_actors], list(range(100, 110)))
        self.assertEqual([director.tmdb_person_id for director in
                          PersonalAnalyticsRepository(self.path).snapshot("other").verified_directors], [99])
        self.assertNotIn(999, {actor.tmdb_person_id for actor in user_snapshot.verified_actors})


if __name__ == "__main__":
    unittest.main()
