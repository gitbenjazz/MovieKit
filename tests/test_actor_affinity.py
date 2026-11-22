from dataclasses import FrozenInstanceError
from pathlib import Path
import tempfile
import unittest

from moviekit.personal_analytics_models import (
    AnalyticsMovie,
    AnalyticsSnapshot,
    AnalyticsVerifiedActor,
    AnalyticsWatch,
)
from moviekit.personal_analytics_repository import PersonalAnalyticsRepository
from moviekit.personal_library_models import AccountRecord, PersonalMovieRecord
from moviekit.personal_library_repository import PersonalLibraryRepository
from moviekit.personal_metadata_repository import PersonalMetadataRepository
from moviekit.personal_preferences import PersonalPreferenceProfile
from moviekit.universal_identity_repository import UniversalIdentityRepository


class ActorAffinityTests(unittest.TestCase):
    @staticmethod
    def snapshot(watches, verified_actors):
        return AnalyticsSnapshot(
            "user",
            (
                AnalyticsMovie(1, 2000, None, 5, True),
                AnalyticsMovie(2, 2001, None, 1, False),
                AnalyticsMovie(3, 2002, None, None, False),
            ),
            tuple(watches), (), (), 0, (), tuple(verified_actors),
        )

    def test_verified_actor_affinity_is_id_based_deduplicated_and_explainable(self):
        watches = (
            AnalyticsWatch(1, "2020-01-01", True, "letterboxd_diary"),
            AnalyticsWatch(2, "2020-01-02", False, "letterboxd_watched"),
        )
        actors = (
            AnalyticsVerifiedActor(1, 101, "Same Name"),
            AnalyticsVerifiedActor(1, 101, "Same Name"),  # duplicate metadata must not amplify evidence
            AnalyticsVerifiedActor(2, 202, "Same Name"),  # names never join identities
            AnalyticsVerifiedActor(1, 404, "Recurring Actor"),
            AnalyticsVerifiedActor(2, 404, "Recurring Actor"),
            AnalyticsVerifiedActor(3, 303, "No Evidence"),
        )
        profile = PersonalPreferenceProfile(self.snapshot(watches, actors))

        positive = profile.actor_affinity(101)
        negative = profile.actor_affinity(202)
        self.assertEqual([item.tmdb_person_id for item in profile.actor_affinities], [101, 202, 404])
        self.assertEqual((positive.evidence.movies, positive.evidence.rated, positive.evidence.rewatched), (1, 1, 1))
        self.assertEqual(profile.actor_affinity(404).evidence.movies, 2)
        self.assertGreater(positive.evidence.affinity, 0)
        self.assertLess(negative.evidence.affinity, 0)
        self.assertLess(abs(positive.evidence.affinity), 1)  # five neutral virtual films shrink weak evidence
        self.assertIsNone(profile.actor_affinity(303))
        self.assertEqual([item.tmdb_person_id for item in profile.actor_affinities_for((202, 101, 202, 999))],
                         [202, 101])
        self.assertEqual(profile.actor_explanations((101,)),
                         ("Same Name (TMDb 101): 5.00/5 across 1 rated, 1 liked, 1 rewatched, 1 watched",))
        with self.assertRaises(FrozenInstanceError):
            positive.name = "Changed"

    def test_repeated_watches_do_not_duplicate_actor_film_evidence_and_missing_credits_are_neutral(self):
        actor = (AnalyticsVerifiedActor(1, 101, "Actor"),)
        once = PersonalPreferenceProfile(self.snapshot(
            (AnalyticsWatch(1, "2020-01-01", True, "letterboxd_diary"),), actor,
        ))
        repeated = PersonalPreferenceProfile(self.snapshot(
            tuple(AnalyticsWatch(1, "2020-01-01", True, "letterboxd_diary") for _ in range(10)), actor,
        ))
        self.assertEqual(once.actor_affinity(101).evidence, repeated.actor_affinity(101).evidence)
        neutral = PersonalPreferenceProfile(self.snapshot((), ()))
        self.assertEqual(neutral.actor_affinities, ())
        self.assertEqual(neutral.actor_explanations((101,)), ())


class VerifiedActorRepositoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "library.db"
        self.library = PersonalLibraryRepository(self.path)
        self.metadata = PersonalMetadataRepository(self.path)
        self.identities = UniversalIdentityRepository(self.path)
        self.user = self.library.upsert_account(AccountRecord("letterboxd", "user"))
        self.other = self.library.upsert_account(AccountRecord("letterboxd", "other"))

    def add_enriched_movie(self, account, title, tmdb_id, actor_ids):
        movie = self.library.upsert_personal_movie(PersonalMovieRecord(
            account.id, title, 2000, f"https://letterboxd.com/film/{title}/",
        ))
        identity_id = self.identities.save(
            tmdb_id, title, title, 2000, (),
            [{"id": actor_id, "name": f"Actor {actor_id}", "role": "actor", "billing_order": order}
             for order, actor_id in enumerate(actor_ids)],
        )
        self.metadata.save(movie, "complete", tmdb_id, identity_id=identity_id)

    def test_repository_uses_complete_tmdb_identities_top_ten_and_account_isolation(self):
        self.add_enriched_movie(self.user, "User film", 1, tuple(range(100, 111)))
        self.add_enriched_movie(self.other, "Other film", 2, (999,))
        unresolved = self.library.upsert_personal_movie(PersonalMovieRecord(
            self.user.id, "No identity", 2001, "https://letterboxd.com/film/no-identity/",
        ))
        self.metadata.save(unresolved, "unmatched")

        snapshot = PersonalAnalyticsRepository(self.path).snapshot("user")
        self.assertEqual([actor.tmdb_person_id for actor in snapshot.verified_actors], list(range(100, 110)))
        self.assertTrue(all(actor.movie_id != unresolved.id for actor in snapshot.verified_actors))
        self.assertNotIn(999, {actor.tmdb_person_id for actor in snapshot.verified_actors})
        self.assertEqual([actor.tmdb_person_id for actor in PersonalAnalyticsRepository(self.path).snapshot("other").verified_actors],
                         [999])


if __name__ == "__main__":
    unittest.main()
