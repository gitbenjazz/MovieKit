import unittest

from moviekit.database_repository import MovieCredit, MovieDetails
from moviekit.personal_analytics_models import (
    AnalyticsMovie,
    AnalyticsSnapshot,
    AnalyticsVerifiedActor,
    AnalyticsVerifiedDirector,
    AnalyticsWatch,
)
from moviekit.personal_preferences import PersonalPreferenceProfile
from moviekit.recommendation_candidate_models import (
    LegacyCandidateCredit,
    RecommendationCandidate,
    VerifiedCandidateCredit,
)
from moviekit.recommendation_engine import RecommendationEngine
from moviekit.recommendation_scoring_v2 import (
    RecommendationScoringEngineV2,
    RecommendationScoringWeights,
)


def candidate(identifier, title, *, identity_complete=True, legacy_genres=(), legacy_credits=(), verified_credits=()):
    return RecommendationCandidate(
        canonical_movie_id=identifier, title=title, year=None,
        letterboxd_url=f"https://letterboxd.com/film/{identifier}/", tmdb_id=None, tmdb_title=None,
        rating=None, runtime=None, legacy_genres=tuple(legacy_genres), legacy_credits=tuple(legacy_credits),
        identity_id=identifier if identity_complete else None, identity_complete=identity_complete,
        verified_genres=(), verified_credits=tuple(verified_credits),
    )


class RecommendationScoringV2Tests(unittest.TestCase):
    @staticmethod
    def profile():
        return PersonalPreferenceProfile(AnalyticsSnapshot(
            "user",
            (
                AnalyticsMovie(1, 2000, None, 5, True),
                AnalyticsMovie(2, 2001, None, 1, False),
                AnalyticsMovie(3, 2002, None, 1, False),
            ),
            (
                AnalyticsWatch(1, "2020-01-01", True, "letterboxd_diary"),
                AnalyticsWatch(2, "2020-01-02", False, "letterboxd_watched"),
                AnalyticsWatch(3, "2020-01-03", False, "letterboxd_watched"),
            ), (), (), 0, (),
            (
                AnalyticsVerifiedActor(1, 101, "Actor A"),
                AnalyticsVerifiedActor(2, 202, "Actor B"),
                AnalyticsVerifiedActor(3, 202, "Actor B"),
            ),
            (
                AnalyticsVerifiedDirector(1, 11, "Director A"),
                AnalyticsVerifiedDirector(2, 11, "Director A"),
                AnalyticsVerifiedDirector(3, 22, "Director B"),
            ),
        ))

    @staticmethod
    def credits(director_id, actor_id):
        return (
            VerifiedCandidateCredit(director_id, f"Director {director_id}", "director", None),
            VerifiedCandidateCredit(actor_id, f"Actor {actor_id}", "actor", 0),
        )

    def test_zero_weights_are_exactly_equivalent_to_v1_baseline(self):
        profile = PersonalPreferenceProfile(AnalyticsSnapshot(
            "user", (AnalyticsMovie(1, 2000, None, 5, True),),
            (AnalyticsWatch(1, "2020-01-01", False, "letterboxd_diary"),),
            ((1, "Drama"),), ((1, "Legacy Director"),), 1,
        ))
        legacy_credit = LegacyCandidateCredit(1, "Legacy Director", "director", 1)
        item = candidate(10, "Candidate", legacy_genres=("Drama",), legacy_credits=(legacy_credit,))
        legacy_movie = MovieDetails(10, "Candidate", None, item.letterboxd_url, None, None, None, None,
                                    ["Drama"], [MovieCredit(1, "Legacy Director", "director", 1)])

        expected = RecommendationEngine.rank([legacy_movie], profile)[0]
        actual = RecommendationScoringEngineV2(RecommendationScoringWeights(0, 0)).rank([item], profile)[0]
        self.assertEqual((actual.v1_score, actual.score, actual.reasons),
                         (expected.score, expected.score, tuple(expected.reasons)))
        self.assertEqual((actual.actor_contribution, actual.collaboration_contribution), (0.0, 0.0))

    def test_positive_negative_missing_and_duplicate_verified_credits_are_decomposed(self):
        profile = self.profile()
        favorite = candidate(2, "Z favorite", verified_credits=self.credits(11, 101))
        disliked = candidate(3, "M disliked", verified_credits=self.credits(11, 202))
        missing = candidate(1, "A missing", identity_complete=False, verified_credits=self.credits(11, 101))
        duplicated = candidate(4, "Duplicate", verified_credits=(
            *self.credits(11, 101),
            VerifiedCandidateCredit(101, "Renamed actor", "actor", 1),
            *(VerifiedCandidateCredit(900 + index, "Unknown", "actor", index + 2) for index in range(11)),
        ))
        engine = RecommendationScoringEngineV2(RecommendationScoringWeights(actor=1, collaboration=1))
        results = {item.candidate.canonical_movie_id: item for item in engine.rank(
            [missing, disliked, favorite, duplicated], profile,
        )}

        self.assertGreater(results[2].actor_contribution, 0)
        self.assertGreater(results[2].collaboration_contribution, 0)
        self.assertLess(results[3].actor_contribution, 0)
        self.assertLess(results[3].collaboration_contribution, 0)
        self.assertEqual((results[1].actor_contribution, results[1].collaboration_contribution), (0.0, 0.0))
        self.assertEqual(results[1].score, results[1].v1_score)
        self.assertFalse(any(reason.startswith(("Actor ", "Collaboration ")) for reason in results[1].reasons))
        self.assertEqual(results[4].actor_contribution, results[2].actor_contribution)
        self.assertEqual(results[4].collaboration_contribution, results[2].collaboration_contribution)
        self.assertEqual(results[2].score, round(
            results[2].v1_score + results[2].actor_contribution + results[2].collaboration_contribution, 6,
        ))
        self.assertTrue(any(reason.startswith("Actor +") for reason in results[2].reasons))
        self.assertIn("No supported personal preference signal; neutral v1 baseline", results[2].reasons)
        self.assertTrue(any(reason.startswith("Collaboration -") for reason in results[3].reasons))

    def test_weights_ties_and_comparison_are_deterministic(self):
        profile = self.profile()
        favorite = candidate(2, "Z favorite", verified_credits=self.credits(11, 101))
        neutral = candidate(1, "A neutral")
        actor_one = RecommendationScoringEngineV2(RecommendationScoringWeights(actor=1, collaboration=0))
        actor_two = RecommendationScoringEngineV2(RecommendationScoringWeights(actor=2, collaboration=0))
        one = actor_one.rank([neutral, favorite], profile)
        two = actor_two.rank([neutral, favorite], profile)
        one_favorite = next(item for item in one if item.candidate == favorite)
        two_favorite = next(item for item in two if item.candidate == favorite)
        self.assertEqual(two_favorite.actor_contribution, 2 * one_favorite.actor_contribution)
        self.assertEqual([item.candidate.title for item in actor_one.rank([favorite, neutral], profile)],
                         ["Z favorite", "A neutral"])
        zero = RecommendationScoringEngineV2(RecommendationScoringWeights(0, 0)).rank([favorite, neutral], profile)
        self.assertEqual([item.candidate.title for item in zero], ["A neutral", "Z favorite"])
        comparison = actor_one.compare([neutral, favorite], profile)
        self.assertEqual([(item.candidate.title, item.v1_rank, item.v2_rank)
                          for item in comparison], [("Z favorite", 2, 1), ("A neutral", 1, 2)])
        self.assertEqual(comparison[0].delta, round(one_favorite.actor_contribution, 6))

    def test_weights_reject_negative_or_non_finite_values(self):
        for values in ({"actor": -1}, {"collaboration": float("inf")}, {"actor": True}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                RecommendationScoringWeights(**values)

    def test_top_cast_uses_billing_order_and_comparison_rejects_duplicate_ids(self):
        profile = self.profile()
        credits = [VerifiedCandidateCredit(101, "Actor A", "actor", 10)]
        credits.extend(VerifiedCandidateCredit(900 + i, "Other", "actor", i) for i in range(10))
        film = candidate(1, "Film", verified_credits=credits)
        engine = RecommendationScoringEngineV2()
        self.assertEqual(engine.rank([film], profile)[0].actor_contribution, 0)
        with self.assertRaisesRegex(ValueError, "unique"):
            engine.compare([film, film], profile)


if __name__ == "__main__":
    unittest.main()
