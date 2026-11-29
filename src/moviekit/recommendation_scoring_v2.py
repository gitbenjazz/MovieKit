"""Pure, opt-in recommendation scoring built on the v1 preference baseline."""
from __future__ import annotations

from dataclasses import dataclass
import math

from .recommendation_candidate_models import RecommendationCandidate


@dataclass(frozen=True)
class RecommendationScoringWeights:
    """Conservative score multipliers for verified v2-only evidence.

    Affinity values are already shrunk toward zero by the personal profile.
    The score uses ``100 * weight * mean(affinity)`` for each feature family.
    """

    actor: float = 0.75
    collaboration: float = 0.50

    def __post_init__(self) -> None:
        for name, value in (("actor", self.actor), ("collaboration", self.collaboration)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError(name + " weight must be a finite non-negative number")


@dataclass(frozen=True)
class ScoredRecommendationV2:
    """A scored candidate with a decomposed v1 baseline and v2 additions."""

    candidate: RecommendationCandidate
    v1_score: float
    actor_contribution: float
    collaboration_contribution: float
    score: float
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class RecommendationScoreComparison:
    """One deterministic v1/v2 rank comparison, returned in v2 rank order."""

    candidate: RecommendationCandidate
    v1_rank: int
    v2_rank: int
    v1_score: float
    v2_score: float
    delta: float


@dataclass(frozen=True)
class _LegacyScoringMovie:
    """The exact MovieDetails surface consumed by PersonalPreferenceProfile.score."""

    id: int
    title: str
    year: int | None
    genres: tuple[str, ...]
    credits: tuple


class RecommendationScoringEngineV2:
    """Rank immutable candidates without SQLite, network, or availability concerns.

    The legacy candidate payload supplies the unchanged v1 baseline. Verified
    TMDb credits are used only for the additive actor and residual
    director/actor collaboration features.
    """

    def __init__(self, weights: RecommendationScoringWeights | None = None):
        self.weights = weights or RecommendationScoringWeights()

    def rank(self, candidates, profile) -> tuple[ScoredRecommendationV2, ...]:
        return self._rank(candidates, profile, self.weights)

    def rank_v1(self, candidates, profile) -> tuple[ScoredRecommendationV2, ...]:
        """Return the v1-equivalent baseline in the same deterministic order."""
        return self._rank(candidates, profile, RecommendationScoringWeights(0, 0))

    def compare(self, candidates, profile) -> tuple[RecommendationScoreComparison, ...]:
        """Compare v1 and configured-v2 ranks without changing either ranking."""
        candidates = tuple(candidates)
        v1 = self.rank_v1(candidates, profile)
        v2 = self.rank(candidates, profile)
        if len({item.candidate.canonical_movie_id for item in v1}) != len(v1):
            raise ValueError("candidate IDs must be unique for comparison")
        v1_ranks = {item.candidate.canonical_movie_id: index for index, item in enumerate(v1, start=1)}
        return tuple(RecommendationScoreComparison(
            item.candidate, v1_ranks[item.candidate.canonical_movie_id], v2_rank,
            item.v1_score, item.score, round(item.score - item.v1_score, 6),
        ) for v2_rank, item in enumerate(v2, start=1))

    @staticmethod
    def _rank(candidates, profile, weights) -> tuple[ScoredRecommendationV2, ...]:
        scored = [RecommendationScoringEngineV2._score(candidate, profile, weights) for candidate in candidates]
        return tuple(sorted(scored, key=lambda item: (
            -item.score, item.candidate.title.casefold(),
            item.candidate.year if item.candidate.year is not None else 10000,
            item.candidate.canonical_movie_id,
        )))

    @staticmethod
    def _score(candidate, profile, weights) -> ScoredRecommendationV2:
        if not isinstance(candidate, RecommendationCandidate):
            raise TypeError("candidates must be RecommendationCandidate instances")
        legacy = _LegacyScoringMovie(
            candidate.canonical_movie_id, candidate.title, candidate.year,
            candidate.legacy_genres, candidate.legacy_credits,
        )
        v1_score, v1_reasons = profile.score(legacy)
        actor_contribution, actor_reasons = RecommendationScoringEngineV2._actor_contribution(
            candidate, profile, weights.actor,
        )
        collaboration_contribution, collaboration_reasons = RecommendationScoringEngineV2._collaboration_contribution(
            candidate, profile, weights.collaboration,
        )
        additions = actor_contribution + collaboration_contribution
        score = v1_score if additions == 0 else round(v1_score + additions, 6)
        if actor_reasons or collaboration_reasons:
            v1_reasons = [reason.replace("neutral score", "neutral v1 baseline") for reason in v1_reasons]
        return ScoredRecommendationV2(
            candidate, v1_score, actor_contribution, collaboration_contribution, score,
            tuple(v1_reasons + actor_reasons + collaboration_reasons),
        )

    @staticmethod
    def _actor_contribution(candidate, profile, weight):
        if weight == 0 or not candidate.identity_complete:
            return 0.0, []
        affinities = profile.actor_affinities_for(
            RecommendationScoringEngineV2._top_ten_actor_ids(candidate),
        )
        if not affinities:
            return 0.0, []
        contribution = 100 * weight * sum(item.evidence.affinity for item in affinities) / len(affinities)
        description = "; ".join(item.describe() for item in affinities)
        return contribution, [f"Actor {contribution:+.2f}: {description}"]

    @staticmethod
    def _collaboration_contribution(candidate, profile, weight):
        if weight == 0 or not candidate.identity_complete:
            return 0.0, []
        affinities = profile.collaboration_affinities_for(
            RecommendationScoringEngineV2._director_ids(candidate),
            RecommendationScoringEngineV2._top_ten_actor_ids(candidate),
        )
        if not affinities:
            return 0.0, []
        contribution = 100 * weight * sum(item.residual_affinity for item in affinities) / len(affinities)
        description = "; ".join(item.describe() for item in affinities)
        return contribution, [f"Collaboration {contribution:+.2f}: {description}"]

    @staticmethod
    def _director_ids(candidate):
        return RecommendationScoringEngineV2._unique_tmdb_ids(candidate.verified_directors)

    @staticmethod
    def _top_ten_actor_ids(candidate):
        credits = sorted(candidate.verified_actors, key=lambda credit: (
            credit.billing_order is None,
            credit.billing_order if credit.billing_order is not None else 0,
            credit.tmdb_person_id if type(credit.tmdb_person_id) is int else 0,
        ))
        return RecommendationScoringEngineV2._unique_tmdb_ids(credits)[:10]

    @staticmethod
    def _unique_tmdb_ids(credits):
        seen = set()
        ids = []
        for credit in credits:
            person_id = credit.tmdb_person_id
            if (not isinstance(person_id, int) or isinstance(person_id, bool)
                    or person_id < 1 or person_id in seen):
                continue
            seen.add(person_id)
            ids.append(person_id)
        return tuple(ids)
