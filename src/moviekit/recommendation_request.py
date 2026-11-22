"""Immutable recommendation selection contract for future entry points.

The current recommendation CLI continues to use its existing arguments and
Prime verification path.  This contract only records the supported selection
intent so a future CLI, UI, or MCP adapter can share one validated request.
"""
from __future__ import annotations

from dataclasses import dataclass

from .collection_repository import CollectionRepository


LETTERBOXD_PROFILE = "letterboxd"
LOCAL_COLLECTION_CATALOG = "local_collection"
PRIME_US_PROVIDER_IDS = (9, 2100)
SUBSCRIPTION_ACCESS_TYPE = "subscription"

LOCAL_COLLECTION_SELECTORS = frozenset({
    CollectionRepository.CANONICAL_SLUG,
    CollectionRepository.EDITION_2013_SLUG,
    "intersection",
    "all",
})


@dataclass(frozen=True)
class RecommendationRequest:
    """A validated local Letterboxd/Prime US recommendation selection.

    ``profile_source`` and ``catalog_source`` are explicit extension points.
    Version 1 accepts only the local Letterboxd profile and local collection
    selectors already supported by MovieKit.  Likewise, ``provider_ids`` and
    ``access_types`` model future provider selection but intentionally accept
    only the current Prime US subscription combination.
    """

    profile_source: str = LETTERBOXD_PROFILE
    profile_username: str | None = None
    catalog_source: str = LOCAL_COLLECTION_CATALOG
    collection: str = CollectionRepository.CANONICAL_SLUG
    country_code: str = "US"
    provider_ids: tuple[int, ...] = PRIME_US_PROVIDER_IDS
    access_types: tuple[str, ...] = (SUBSCRIPTION_ACCESS_TYPE,)

    def __post_init__(self) -> None:
        profile_source = self._normalized_name(self.profile_source, "profile_source")
        if profile_source != LETTERBOXD_PROFILE:
            raise ValueError("Only the local Letterboxd profile is supported")
        object.__setattr__(self, "profile_source", profile_source)

        if self.profile_username is not None:
            username = self._normalized_name(self.profile_username, "profile_username")
            object.__setattr__(self, "profile_username", username)

        catalog_source = self._normalized_name(self.catalog_source, "catalog_source")
        if catalog_source != LOCAL_COLLECTION_CATALOG:
            raise ValueError("Only local collection catalogs are supported")
        object.__setattr__(self, "catalog_source", catalog_source)

        collection = self._normalized_name(self.collection, "collection")
        if collection not in LOCAL_COLLECTION_SELECTORS:
            raise ValueError("Unsupported local collection selector: " + collection)
        object.__setattr__(self, "collection", collection)

        country_code = self._normalized_name(self.country_code, "country_code").upper()
        if country_code != "US":
            raise ValueError("Only US availability is supported")
        object.__setattr__(self, "country_code", country_code)

        provider_ids = self._provider_ids(self.provider_ids)
        if provider_ids != PRIME_US_PROVIDER_IDS:
            raise ValueError("Only Amazon Prime Video US providers are supported")
        object.__setattr__(self, "provider_ids", provider_ids)

        access_types = self._access_types(self.access_types)
        if access_types != (SUBSCRIPTION_ACCESS_TYPE,):
            raise ValueError("Only subscription availability is supported")
        object.__setattr__(self, "access_types", access_types)

    @staticmethod
    def _normalized_name(value: str, field: str) -> str:
        if not isinstance(value, str) or not (normalized := value.strip().lower()):
            raise ValueError(field + " must be a non-empty string")
        return normalized

    @staticmethod
    def _provider_ids(value: tuple[int, ...]) -> tuple[int, ...]:
        if not isinstance(value, tuple) or not value:
            raise ValueError("provider_ids must be a non-empty tuple")
        if any(type(provider_id) is not int or provider_id < 1 for provider_id in value):
            raise ValueError("provider_ids must contain positive integer TMDb provider IDs")
        if len(set(value)) != len(value):
            raise ValueError("provider_ids must not contain duplicates")
        return tuple(sorted(value))

    @staticmethod
    def _access_types(value: tuple[str, ...]) -> tuple[str, ...]:
        if not isinstance(value, tuple) or not value:
            raise ValueError("access_types must be a non-empty tuple")
        normalized = tuple(RecommendationRequest._normalized_name(item, "access_types") for item in value)
        if len(set(normalized)) != len(normalized):
            raise ValueError("access_types must not contain duplicates")
        return normalized
