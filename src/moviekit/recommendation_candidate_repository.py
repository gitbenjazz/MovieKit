"""Batch, read-only loading of canonical recommendation candidates."""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from pathlib import Path
import sqlite3

from .collection_repository import CollectionNotFoundError, CollectionRepository
from .recommendation_candidate_models import (
    LegacyCandidateCredit,
    RecommendationCandidate,
    VerifiedCandidateCredit,
)
from .recommendation_request import RecommendationRequest


class RecommendationCandidateRepository:
    """Load candidates in bounded batches without changing canonical records."""

    def __init__(self, database_path, batch_size: int = 500):
        if not isinstance(batch_size, int) or isinstance(batch_size, bool) or not 1 <= batch_size <= 500:
            raise ValueError("batch_size must be an integer between 1 and 500")
        self.database_path = Path(database_path)
        self.batch_size = batch_size

    def load(self, request: RecommendationRequest, *, from_year=None, to_year=None) -> tuple[RecommendationCandidate, ...]:
        if not isinstance(request, RecommendationRequest):
            raise TypeError("request must be a RecommendationRequest")
        self._validate_years(from_year, to_year)
        uri = self.database_path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN")
            self._require_imported_collection(connection, request.collection)
            movies = self._movies(connection, request, from_year, to_year)
            if not movies:
                return ()
            legacy_genres, legacy_credits, verified_genres, verified_credits = self._features(connection, movies)
        return tuple(
            RecommendationCandidate(
                canonical_movie_id=row["id"], title=row["title"], year=row["year"],
                letterboxd_url=row["letterboxd_url"], tmdb_id=row["tmdb_id"],
                tmdb_title=row["tmdb_title"], rating=row["rating"], runtime=row["runtime"],
                legacy_genres=legacy_genres[row["id"]], legacy_credits=legacy_credits[row["id"]],
                identity_id=row["identity_id"], identity_complete=bool(row["identity_complete"]),
                verified_genres=verified_genres[row["id"]], verified_credits=verified_credits[row["id"]],
            )
            for row in movies
        )

    @staticmethod
    def _validate_years(from_year, to_year) -> None:
        for name, value in (("from_year", from_year), ("to_year", to_year)):
            if value is not None and (not isinstance(value, int) or isinstance(value, bool)):
                raise ValueError(name + " must be an integer")
        if from_year is not None and to_year is not None and from_year > to_year:
            raise ValueError("from_year must be less than or equal to to_year")

    @staticmethod
    def _require_imported_collection(connection, selector: str) -> None:
        if selector == CollectionRepository.CANONICAL_SLUG:
            return
        row = connection.execute(
            "SELECT 1 FROM collections WHERE slug = ?", (CollectionRepository.EDITION_2013_SLUG,)
        ).fetchone()
        if row is None:
            raise CollectionNotFoundError("2013 collection is not imported; run moviekit collections import")

    @staticmethod
    def _movies(connection, request, from_year, to_year):
        clauses = [
            "NOT EXISTS (SELECT 1 FROM watched w WHERE w.movie_id = m.id)",
        ]
        values = []
        if request.profile_username is not None:
            clauses.append(
                """NOT EXISTS (
                   SELECT 1 FROM personal_movies pm
                   JOIN accounts a ON a.id = pm.account_id
                   JOIN watch_events w ON w.account_id = pm.account_id
                                      AND w.personal_movie_id = pm.id
                   WHERE pm.canonical_movie_id = m.id
                     AND a.source = ? AND a.username = ?
                )"""
            )
            values.extend((request.profile_source, request.profile_username))
        if request.collection in {CollectionRepository.EDITION_2013_SLUG, "intersection"}:
            clauses.append(
                """EXISTS (
                   SELECT 1 FROM collection_entries ce
                   JOIN collections c ON c.id = ce.collection_id
                   WHERE c.slug = ? AND ce.canonical_movie_id = m.id
                     AND ce.match_state = 'matched'
                     AND ce.verification_status != 'needs_review'
                     AND ce.editorial_group IS NULL
                )"""
            )
            values.append(CollectionRepository.EDITION_2013_SLUG)
        if from_year is not None:
            clauses.append("m.year >= ?")
            values.append(from_year)
        if to_year is not None:
            clauses.append("m.year <= ?")
            values.append(to_year)
        return connection.execute(
            """SELECT m.id, m.title, m.year, m.letterboxd_url, m.tmdb_id,
                      m.tmdb_title, m.rating, m.runtime, m.identity_id,
                      CASE WHEN i.metadata_fetched_at IS NOT NULL THEN 1 ELSE 0 END AS identity_complete
               FROM movies m
               LEFT JOIN film_identities i ON i.id = m.identity_id
               WHERE """ + " AND ".join(clauses) + " ORDER BY m.title, m.year, m.id",
            values,
        ).fetchall()

    def _features(self, connection, movies):
        legacy_genres = defaultdict(tuple)
        legacy_credits = defaultdict(tuple)
        verified_genres = defaultdict(tuple)
        verified_credits = defaultdict(tuple)
        for ids in self._batches([row["id"] for row in movies]):
            placeholders = ", ".join("?" for _ in ids)
            self._extend_genres(legacy_genres, connection.execute(
                f"""SELECT mg.movie_id, g.name FROM movie_genres mg
                   JOIN genres g ON g.id = mg.genre_id
                   WHERE mg.movie_id IN ({placeholders}) ORDER BY mg.movie_id, g.name""", ids
            ).fetchall())
            self._extend_legacy_credits(legacy_credits, connection.execute(
                f"""SELECT mc.movie_id, mc.person_id, p.name, mc.role, mc.billing_order
                   FROM movie_credits mc JOIN people p ON p.id = mc.person_id
                   WHERE mc.movie_id IN ({placeholders})
                   ORDER BY mc.movie_id, mc.role, mc.billing_order, p.name""", ids
            ).fetchall())
            self._extend_genres(verified_genres, connection.execute(
                f"""SELECT m.id, g.name FROM movies m
                   JOIN film_identities i ON i.id = m.identity_id AND i.metadata_fetched_at IS NOT NULL
                   JOIN identity_genres ig ON ig.identity_id = i.id
                   JOIN genres g ON g.id = ig.genre_id
                   WHERE m.id IN ({placeholders}) ORDER BY m.id, g.name""", ids
            ).fetchall())
            self._extend_verified_credits(verified_credits, connection.execute(
                f"""SELECT m.id, p.tmdb_person_id, p.name, c.role, c.billing_order
                   FROM movies m
                   JOIN film_identities i ON i.id = m.identity_id AND i.metadata_fetched_at IS NOT NULL
                   JOIN identity_credits c ON c.identity_id = i.id
                   JOIN identity_people p ON p.id = c.person_id
                   WHERE m.id IN ({placeholders}) AND c.role IN ('director', 'actor')
                   ORDER BY m.id, c.role, c.billing_order, p.tmdb_person_id""", ids
            ).fetchall())
        return legacy_genres, legacy_credits, verified_genres, verified_credits

    def _batches(self, ids):
        for offset in range(0, len(ids), self.batch_size):
            yield ids[offset:offset + self.batch_size]

    @staticmethod
    def _extend_genres(target, rows) -> None:
        grouped = defaultdict(list)
        for row in rows:
            grouped[row[0]].append(row[1])
        for movie_id, names in grouped.items():
            target[movie_id] = tuple(names)

    @staticmethod
    def _extend_legacy_credits(target, rows) -> None:
        grouped = defaultdict(list)
        for row in rows:
            grouped[row[0]].append(LegacyCandidateCredit(row[1], row[2], row[3], row[4]))
        for movie_id, credits in grouped.items():
            target[movie_id] = tuple(credits)

    @staticmethod
    def _extend_verified_credits(target, rows) -> None:
        grouped = defaultdict(list)
        for row in rows:
            grouped[row[0]].append(VerifiedCandidateCredit(row[1], row[2], row[3], row[4]))
        for movie_id, credits in grouped.items():
            directors = [credit for credit in credits if credit.role == "director"]
            actors = [credit for credit in credits if credit.role == "actor"][:10]
            target[movie_id] = tuple(directors + actors)
