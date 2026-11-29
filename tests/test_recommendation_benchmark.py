from datetime import date
import math
import unittest

from moviekit.personal_analytics_models import AnalyticsMovie, AnalyticsSnapshot, AnalyticsWatch
from moviekit.personal_preferences import PersonalPreferenceProfile
from moviekit.recommendation_benchmark import evaluate, metrics, split
from moviekit.recommendation_scoring_v2 import RecommendationScoringWeights
from tests.test_recommendation_scoring_v2 import candidate


class BenchmarkTests(unittest.TestCase):
    def test_metrics(self):
        hit, recall, ndcg = metrics([2, 1, 3], {1, 3}, 2)
        self.assertEqual((hit, recall), (1, .5))
        self.assertAlmostEqual(ndcg, (1 / math.log2(3)) / (1 + 1 / math.log2(3)))
        with self.assertRaises(ValueError):
            metrics([], set(), 10)

    def test_temporal_split_prevents_future_signals_and_excludes_unknown_watches(self):
        snapshot = AnalyticsSnapshot('user', (AnalyticsMovie(1, 2000, 1, 5, True),
                                               AnalyticsMovie(2, 2000, 2, 5, True),
                                               AnalyticsMovie(3, 2000, 3, 4, False)),
            (AnalyticsWatch(1, '2020-01-01', False, 'letterboxd_diary'),
             AnalyticsWatch(1, '2022-01-01', True, 'letterboxd_diary'),
             AnalyticsWatch(2, '2022-01-01', True, 'letterboxd_diary'),
             AnalyticsWatch(3, None, False, 'letterboxd_watched')), (), (), 3)
        candidates = tuple(candidate(i, str(i)) for i in (1, 2, 3))
        result = split(snapshot, {1: (5, date(2022, 1, 1)), 2: (5, date(2022, 1, 1)),
                                  3: (4, date(2022, 1, 1))},
                       {1: date(2022, 1, 1), 2: date(2022, 1, 1)},
                       date(2021, 1, 1), date(2023, 1, 1), candidates)
        training, pool, relevant, uncertain, blocked = result
        self.assertEqual(len(training.watches), 1)
        self.assertTrue(all(m.rating is None and not m.liked for m in training.movies))
        self.assertEqual([c.canonical_movie_id for c in pool], [2])
        self.assertEqual(relevant, {2})
        self.assertEqual((uncertain, blocked), (1, 2))
        self.assertEqual(result, split(snapshot, {1: (5, date(2022, 1, 1)), 2: (5, date(2022, 1, 1)),
                                                3: (4, date(2022, 1, 1))},
                                       {1: date(2022, 1, 1), 2: date(2022, 1, 1)},
                                       date(2021, 1, 1), date(2023, 1, 1), candidates))

    def test_evaluation_is_deterministic_and_missing_credits_are_neutral(self):
        films = [candidate(2, 'B', identity_complete=False), candidate(1, 'A', identity_complete=False)]
        profile = PersonalPreferenceProfile()
        baseline = evaluate(profile, films, {2}, RecommendationScoringWeights(0, 0))
        self.assertEqual(baseline, evaluate(profile, films, {2}, RecommendationScoringWeights(1, 1)))
        self.assertEqual(baseline, evaluate(profile, list(reversed(films)), {2}, RecommendationScoringWeights(1, 1)))


if __name__ == '__main__':
    unittest.main()
