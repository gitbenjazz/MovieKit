from dataclasses import replace
import unittest
from unittest.mock import Mock, patch

from moviekit.recommendation_experimental import recommend_experimental
from moviekit.recommendation_service import RecommendationAccountError
from tests import test_recommendation_scoring_v2 as fixtures


class ExperimentalPipelineTests(unittest.TestCase):
    def setUp(self):
        self.profile = fixtures.RecommendationScoringV2Tests.profile()
        self.favorite = replace(fixtures.candidate(2, 'Z favorite', verified_credits=fixtures.RecommendationScoringV2Tests.credits(11, 101)), tmdb_id=2)
        self.neutral = replace(fixtures.candidate(1, 'A neutral'), tmdb_id=1)
        self.unavailable = replace(fixtures.candidate(3, 'Unavailable'), tmdb_id=3)
        self.analytics = Mock()
        self.analytics.usernames.return_value = ['user']
        self.analytics.snapshot.return_value = None
        self.repository = Mock()
        self.repository.load.return_value = (self.neutral, self.favorite, self.unavailable)

    def test_comparison_shares_availability_and_compares_actual_ranks(self):
        with patch('moviekit.recommendation_experimental.PersonalAnalyticsRepository', return_value=self.analytics), \
             patch('moviekit.recommendation_experimental.PersonalPreferenceProfile', return_value=self.profile), \
             patch('moviekit.recommendation_experimental.RecommendationCandidateRepository', return_value=self.repository), \
             patch('moviekit.recommendation_service.has_prime', side_effect=lambda movie_id, _: movie_id != 3) as prime, \
             patch('moviekit.recommendation_experimental.time.sleep'):
            result = recommend_experimental(database_path='unused', engine='v2', compare=True, api_key='test',
                                            verbose=False, collection='1001-2013', from_year=1970, to_year=1999)
        self.assertEqual([row.movie.title for row in result], ['Z favorite', 'A neutral'])
        self.assertEqual(prime.call_count, 3)
        request = self.repository.load.call_args.args[0]
        self.assertEqual((request.profile_username, request.collection), ('user', '1001-2013'))
        self.assertEqual(self.repository.load.call_args.kwargs, {'from_year': 1970, 'to_year': 1999})
        comparison = dict(result[0].comparisons)
        self.assertEqual((comparison['v1'].rank, comparison['v2'].rank), (2, 1))
        self.assertGreater(comparison['v2'].actor, 0)
        self.assertEqual(comparison['v2-actors'].collaboration, 0)

    def test_unknown_and_multiple_accounts_fail_before_availability(self):
        with patch('moviekit.recommendation_experimental.PersonalAnalyticsRepository', return_value=self.analytics), \
             patch('moviekit.recommendation_service.has_prime') as prime:
            with self.assertRaises(RecommendationAccountError):
                recommend_experimental(database_path='unused', username='missing', api_key='test')
            self.analytics.usernames.return_value = ['one', 'two']
            with self.assertRaises(RecommendationAccountError):
                recommend_experimental(database_path='unused', api_key='test')
        prime.assert_not_called()


if __name__ == '__main__':
    unittest.main()
