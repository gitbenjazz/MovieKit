from dataclasses import FrozenInstanceError
import unittest

from moviekit.collection_repository import CollectionRepository
from moviekit.recommendation_request import (
    LETTERBOXD_PROFILE,
    LOCAL_COLLECTION_CATALOG,
    PRIME_US_PROVIDER_IDS,
    SUBSCRIPTION_ACCESS_TYPE,
    RecommendationRequest,
)
from moviekit.recommendation_service import PRIME_US_PROVIDER_IDS as CURRENT_PRIME_US_PROVIDER_IDS


class RecommendationRequestTests(unittest.TestCase):
    def test_defaults_match_current_letterboxd_canonical_prime_us_selection(self):
        request = RecommendationRequest()

        self.assertEqual(request.profile_source, LETTERBOXD_PROFILE)
        self.assertIsNone(request.profile_username)
        self.assertEqual(request.catalog_source, LOCAL_COLLECTION_CATALOG)
        self.assertEqual(request.collection, CollectionRepository.CANONICAL_SLUG)
        self.assertEqual(request.country_code, "US")
        self.assertEqual(request.provider_ids, tuple(sorted(CURRENT_PRIME_US_PROVIDER_IDS)))
        self.assertEqual(request.provider_ids, PRIME_US_PROVIDER_IDS)
        self.assertEqual(request.access_types, (SUBSCRIPTION_ACCESS_TYPE,))

    def test_normalizes_existing_account_and_collection_selectors(self):
        selectors = (
            CollectionRepository.CANONICAL_SLUG,
            CollectionRepository.EDITION_2013_SLUG,
            "intersection",
            "all",
        )
        for selector in selectors:
            with self.subTest(selector=selector):
                request = RecommendationRequest(
                    profile_username="  ExampleUser  ",
                    collection=selector.upper() if selector == "all" else selector,
                    provider_ids=(2100, 9),
                    access_types=(" SUBSCRIPTION ",),
                )
                self.assertEqual(request.profile_username, "exampleuser")
                self.assertEqual(request.collection, selector)
                self.assertEqual(request.provider_ids, PRIME_US_PROVIDER_IDS)
                self.assertEqual(request.access_types, (SUBSCRIPTION_ACCESS_TYPE,))

    def test_request_is_immutable(self):
        request = RecommendationRequest()
        with self.assertRaises(FrozenInstanceError):
            request.collection = "all"
        with self.assertRaises(ValueError):
            RecommendationRequest(provider_ids=[9, 2100])

    def test_rejects_invalid_or_not_yet_supported_combinations(self):
        cases = (
            {"profile_source": "trakt"},
            {"profile_username": "   "},
            {"catalog_source": "external_discovery"},
            {"collection": "unknown"},
            {"country_code": "FR"},
            {"provider_ids": (9,)},
            {"provider_ids": (9, 9)},
            {"provider_ids": ("9", 2100)},
            {"access_types": ("rent",)},
            {"access_types": ("subscription", "rent")},
        )
        for values in cases:
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    RecommendationRequest(**values)
