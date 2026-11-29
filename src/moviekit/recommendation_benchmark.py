"""Offline temporal benchmark. Run with ``python -m moviekit.recommendation_benchmark``."""
from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import replace
from datetime import date
import math
from pathlib import Path
import sqlite3

from .personal_analytics_repository import PersonalAnalyticsRepository
from .personal_preferences import PersonalPreferenceProfile
from .recommendation_candidate_repository import RecommendationCandidateRepository
from .recommendation_request import RecommendationRequest
from .recommendation_scoring_v2 import RecommendationScoringEngineV2, RecommendationScoringWeights


def valid_date(value):
    try:
        return date.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def metrics(ranked_ids, relevant, k):
    relevant = set(relevant)
    if not relevant:
        raise ValueError("no eligible held-out positives")
    hits = [int(identifier in relevant) for identifier in ranked_ids[:k]]
    dcg = sum(hit / math.log2(index + 2) for index, hit in enumerate(hits))
    ideal = sum(1 / math.log2(index + 2) for index in range(min(k, len(relevant))))
    return (float(any(hits)), sum(hits) / len(relevant), dcg / ideal)


class _AllCanonicalCandidates(RecommendationCandidateRepository):
    @staticmethod
    def _movies(connection, request, from_year, to_year):
        return connection.execute("""SELECT m.id, m.title, m.year, m.letterboxd_url, m.tmdb_id,
            m.tmdb_title, m.rating, m.runtime, m.identity_id,
            CASE WHEN i.metadata_fetched_at IS NOT NULL THEN 1 ELSE 0 END AS identity_complete
            FROM movies m LEFT JOIN film_identities i ON i.id = m.identity_id
            ORDER BY m.title, m.year, m.id""").fetchall()


def load_dates(path, username):
    uri = Path(path).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        account = connection.execute("SELECT id FROM accounts WHERE source='letterboxd' AND username=?", (username,)).fetchone()
        if account is None:
            raise ValueError('unknown Letterboxd account')
        account_id = account[0]
        ratings = {r[0]: (r[1], valid_date(r[2])) for r in connection.execute(
            'SELECT personal_movie_id, rating, rated_at FROM ratings WHERE account_id=?', (account_id,))}
        likes = {r[0]: valid_date(r[1]) for r in connection.execute(
            'SELECT personal_movie_id, liked_at FROM likes WHERE account_id=?', (account_id,))}
    return ratings, likes


def split(snapshot, ratings, likes, start, end, candidates, positive=4.0):
    """Create training-only profile and eligible canonical positives in [start, end)."""
    watches = tuple(w for w in snapshot.watches if valid_date(w.watched_date) is not None
                    and valid_date(w.watched_date) < start)
    # Unknown watch dates cannot establish whether a film was unseen at the cutoff.
    uncertain = {w.movie_id for w in snapshot.watches if valid_date(w.watched_date) is None}
    watched = {w.movie_id for w in watches} | uncertain
    movies = tuple(replace(m, rating=ratings[m.id][0] if m.id in ratings and ratings[m.id][1]
                           and ratings[m.id][1] < start else None,
                           liked=m.id in likes and likes[m.id] is not None and likes[m.id] < start)
                   for m in snapshot.movies)
    training = replace(snapshot, movies=movies, watches=watches)
    blocked = {m.canonical_id for m in movies if m.id in watched and m.canonical_id is not None}
    pool = tuple(c for c in candidates if c.canonical_movie_id not in blocked
                 and (c.year is None or c.year <= start.year))
    pool_ids = {c.canonical_movie_id for c in pool}
    relevant = {m.canonical_id for m in movies if m.canonical_id in pool_ids and m.id in ratings
                and ratings[m.id][1] is not None and start <= ratings[m.id][1] < end
                and positive <= ratings[m.id][0] <= 5}
    return training, pool, relevant, len(uncertain), len(blocked)


def evaluate(profile, pool, relevant, weights):
    ranking = RecommendationScoringEngineV2(weights).rank(pool, profile)
    ids = [item.candidate.canonical_movie_id for item in ranking]
    return {k: metrics(ids, relevant, k) for k in (10, 20, 50)}, ids


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', default='movies.db')
    parser.add_argument('--username', required=True)
    parser.add_argument('--calibration-start', required=True, type=date.fromisoformat)
    parser.add_argument('--test-start', required=True, type=date.fromisoformat)
    parser.add_argument('--test-end', required=True, type=date.fromisoformat, help='exclusive date')
    parser.add_argument('--weights', type=float, nargs='+', default=[0, 0.5, 1])
    args = parser.parse_args(argv)
    if not args.calibration_start < args.test_start < args.test_end:
        parser.error('dates must be strictly increasing')
    if not args.weights or any(not math.isfinite(w) or w < 0 for w in args.weights):
        parser.error('weights must be finite and non-negative')
    username = args.username.strip().lower()
    snapshot = PersonalAnalyticsRepository(args.database).snapshot(username)
    if snapshot is None:
        parser.error('unknown Letterboxd account')
    ratings, likes = load_dates(args.database, username)
    candidates = _AllCanonicalCandidates(args.database).load(RecommendationRequest())
    splits = [split(snapshot, ratings, likes, args.calibration_start, args.test_start, candidates),
              split(snapshot, ratings, likes, args.test_start, args.test_end, candidates)]
    for label, (training, pool, relevant, uncertain, blocked) in zip(('calibration', 'test'), splits):
        print(f'{label}: personal={len(snapshot.movies)} training_watches={len(training.watches)} '
              f'pool={len(pool)} blocked_watched={blocked} undated_watch_films={uncertain} '
              f'heldout_positives={len(relevant)} verified_identity={sum(c.identity_complete for c in pool)} '
              f'actor_coverage={sum(bool(c.verified_actors) for c in pool)} '
              f'no_verified_director={sum(not c.verified_directors for c in pool)} '
              f'excluded_from_pool={len(candidates)-len(pool)}')
    print(f'ratings_without_valid_date={sum(d is None for _, d in ratings.values())} '
          f'likes_without_valid_date={sum(d is None for d in likes.values())}')
    if any(not s[2] for s in splits):
        print('Insufficient eligible held-out positives; no calibration or evaluation performed.')
        return 1
    training, pool, relevant, _, _ = splits[0]
    profile = PersonalPreferenceProfile(training)
    grid = sorted(set(args.weights) | {0.0})
    results = []
    for actor in grid:
        for collaboration in grid:
            weights = RecommendationScoringWeights(actor, collaboration)
            score, _ = evaluate(profile, pool, relevant, weights)
            results.append((score[20][2], actor, collaboration))
            print(f'calibration actor={actor:g} collaboration={collaboration:g} ndcg@20={score[20][2]:.4f}')
    _, actor, collaboration = min(results, key=lambda row: (-row[0], row[1], row[2]))
    print(f'calibrated weights (NDCG@20): actor={actor:g}, collaboration={collaboration:g}')
    training, pool, relevant, _, _ = splits[1]
    profile = PersonalPreferenceProfile(training)
    baseline_ids = None
    for label, weights in [('v1', RecommendationScoringWeights(0, 0)),
                           ('actors-only', RecommendationScoringWeights(actor, 0)),
                           ('collaboration-only', RecommendationScoringWeights(0, collaboration)),
                           ('full-v2', RecommendationScoringWeights(actor, collaboration))]:
        result, ids = evaluate(profile, pool, relevant, weights)
        if baseline_ids is None:
            baseline_ids = ids
        positions = {identifier: i + 1 for i, identifier in enumerate(baseline_ids)}
        print(f'{label}: mean_abs_rank_change={sum(abs(positions[x] - i - 1) for i, x in enumerate(ids)) / len(ids):.3f}')
        for k, (hit, recall, ndcg) in result.items():
            changed = len(set(ids[:k]) - set(baseline_ids[:k]))
            print(f'  @{k}: hit={hit:.4f} recall={recall:.4f} ndcg={ndcg:.4f} new_in_top={changed}')
    print('Unknown relevance is not a dislike; timestamps and current metadata may be incomplete or retrospective.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
