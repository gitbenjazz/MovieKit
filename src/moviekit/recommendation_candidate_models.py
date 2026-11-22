"""Immutable, read-only candidate records for future recommendation engines."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LegacyCandidateCredit:
    """A canonical credit keyed only by MovieKit's legacy local person ID."""

    person_id: int
    name: str
    role: str
    billing_order: int | None


@dataclass(frozen=True)
class VerifiedCandidateCredit:
    """A TMDb-person-backed credit from a complete universal identity."""

    tmdb_person_id: int
    name: str
    role: str
    billing_order: int | None


@dataclass(frozen=True)
class RecommendationCandidate:
    """One canonical candidate with isolated legacy and verified feature sets."""

    canonical_movie_id: int
    title: str
    year: int | None
    letterboxd_url: str
    tmdb_id: int | None
    tmdb_title: str | None
    rating: float | None
    runtime: int | None
    legacy_genres: tuple[str, ...]
    legacy_credits: tuple[LegacyCandidateCredit, ...]
    identity_id: int | None
    identity_complete: bool
    verified_genres: tuple[str, ...]
    verified_credits: tuple[VerifiedCandidateCredit, ...]

    @property
    def v2_genres(self) -> tuple[str, ...]:
        """Prefer complete verified identity metadata without combining sources."""
        return self.verified_genres if self.identity_complete else self.legacy_genres

    @property
    def v2_director_names(self) -> tuple[str, ...]:
        """Use verified director names when possible; otherwise preserve legacy names."""
        if self.identity_complete:
            return tuple(credit.name for credit in self.verified_credits if credit.role == "director")
        return tuple(credit.name for credit in self.legacy_credits if credit.role == "director")

    @property
    def verified_directors(self) -> tuple[VerifiedCandidateCredit, ...]:
        return tuple(credit for credit in self.verified_credits if credit.role == "director")

    @property
    def verified_actors(self) -> tuple[VerifiedCandidateCredit, ...]:
        return tuple(credit for credit in self.verified_credits if credit.role == "actor")
