"""Opt-in recommendation engines and availability-consistent comparisons."""
from __future__ import annotations

from dataclasses import dataclass
import time

from .collection_repository import CollectionRepository
from .personal_analytics_repository import PersonalAnalyticsRepository
from .personal_preferences import PersonalPreferenceProfile
from .recommendation_candidate_repository import RecommendationCandidateRepository
from .recommendation_request import RecommendationRequest
from .recommendation_scoring_v2 import RecommendationScoringEngineV2, RecommendationScoringWeights
from . import recommendation_service
from .recommendation_service import InvalidYearRange, RecommendationAccountError
from .tmdb_client import load_tmdb_api_key


@dataclass(frozen=True)
class EngineScore:
    rank: int
    score: float
    actor: float
    collaboration: float


@dataclass(frozen=True)
class ExperimentalRecommendation:
    movie: object
    score: float
    reasons: tuple[str, ...]
    provider: str
    comparisons: tuple[tuple[str, EngineScore], ...] = ()


def recommend_experimental(*, database_path, engine='v2', compare=False, limit=10,
                           from_year=None, to_year=None, username=None, collection=None, api_key=None, verbose=True):
    if engine not in ('v1', 'v2-actors', 'v2'):
        raise ValueError('unsupported recommendation engine')
    if from_year is not None and to_year is not None and from_year > to_year:
        raise InvalidYearRange('--from-year must be less than or equal to --to-year')
    if limit <= 0:
        return []
    analytics = PersonalAnalyticsRepository(database_path)
    usernames = analytics.usernames()
    if username is not None:
        username = username.strip().lower()
        if username not in usernames:
            raise RecommendationAccountError(f'No personal library found for {username}')
    elif len(usernames) > 1:
        raise RecommendationAccountError('Multiple personal accounts: specify --username')
    elif usernames:
        username = usernames[0]
    profile = PersonalPreferenceProfile(analytics.snapshot(username) if username else None)
    return _recommend_for_profile(database_path, profile, engine, compare, limit, from_year, to_year,
                                  username, api_key, verbose, collection)


def _recommend_for_profile(database_path, profile, engine, compare, limit, from_year, to_year,
                           username, api_key, verbose, collection=None):
    request = RecommendationRequest(profile_username=username,
        collection=collection or CollectionRepository.CANONICAL_SLUG)
    candidates = RecommendationCandidateRepository(database_path).load(request, from_year=from_year, to_year=to_year)
    weights = {'v1': RecommendationScoringWeights(0, 0),
               'v2-actors': RecommendationScoringWeights(0.75, 0),
               'v2': RecommendationScoringWeights(0.75, 0.50)}
    if api_key is None:
        api_key = load_tmdb_api_key()
    if verbose:
        print(f"Preference profile: {username or 'none (neutral ranking)'}")
    provider = 'Amazon Prime Video US (subscription) — reported by TMDb/JustWatch; confirm on Prime Video'
    if not compare:
        ranked = RecommendationScoringEngineV2(weights[engine]).rank(candidates, profile)
        results = []
        availability = {}
        for item in ranked:
            movie = item.candidate
            if verbose:
                print(f'Checking: {movie.title} ({movie.year})')
            if movie.tmdb_id is None:
                continue
            if movie.tmdb_id not in availability:
                availability[movie.tmdb_id] = recommendation_service.has_prime(movie.tmdb_id, api_key)
                time.sleep(0.2)
            if availability[movie.tmdb_id]:
                results.append(ExperimentalRecommendation(movie, item.score, item.reasons, provider))
                if len(results) == limit:
                    break
        return results

    # Check a single common pool before ranking; no engine can observe a different availability set.
    available = []
    availability = {}
    for movie in candidates:
        if movie.tmdb_id is None:
            continue
        if verbose:
            print(f'Checking: {movie.title} ({movie.year})')
        if movie.tmdb_id not in availability:
            availability[movie.tmdb_id] = recommendation_service.has_prime(movie.tmdb_id, api_key)
            time.sleep(0.2)
        if availability[movie.tmdb_id]:
            available.append(movie)
    rankings = {name: RecommendationScoringEngineV2(weight).rank(available, profile)
                for name, weight in weights.items()}
    scores = {name: {item.candidate.canonical_movie_id: EngineScore(index, item.score,
                    item.actor_contribution, item.collaboration_contribution)
                    for index, item in enumerate(ranking, 1)} for name, ranking in rankings.items()}
    return [ExperimentalRecommendation(item.candidate, item.score, item.reasons, provider,
                tuple((name, scores[name][item.candidate.canonical_movie_id]) for name in weights))
            for item in rankings[engine][:limit]]
