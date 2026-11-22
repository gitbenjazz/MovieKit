"""Explainable preference evidence, derived only from imported personal activity."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class PreferenceEvidence:
    movies: int
    rated: int
    average_rating: float | None
    liked: int
    rewatched: int
    watched: int
    affinity: float

    def describe(self):
        rating = f"{self.average_rating:.2f}/5 across {self.rated} rated" if self.rated else "no ratings"
        return f"{rating}, {self.liked} liked, {self.rewatched} rewatched, {self.watched} watched"


@dataclass(frozen=True)
class ActorAffinity:
    """Rating-backed affinity for one verified TMDb actor identity."""

    tmdb_person_id: int
    name: str
    evidence: PreferenceEvidence

    def describe(self):
        return f"{self.name} (TMDb {self.tmdb_person_id}): {self.evidence.describe()}"


@dataclass(frozen=True)
class DirectorAffinity:
    """Rating-backed affinity for one verified TMDb director identity."""

    tmdb_person_id: int
    name: str
    evidence: PreferenceEvidence

    def describe(self):
        return f"{self.name} (TMDb {self.tmdb_person_id}): {self.evidence.describe()}"


@dataclass(frozen=True)
class DirectorActorCollaborationAffinity:
    """Residual preference for a verified TMDb director/actor pairing.

    ``residual_affinity`` is the regularized pair affinity less the mean of
    the individual verified director and actor affinities. It expresses only
    evidence not already attributable to those people separately.
    """

    director_tmdb_person_id: int
    actor_tmdb_person_id: int
    director_name: str
    actor_name: str
    evidence: PreferenceEvidence
    residual_affinity: float

    def describe(self):
        return (f"{self.director_name} (TMDb {self.director_tmdb_person_id}) + "
                f"{self.actor_name} (TMDb {self.actor_tmdb_person_id}): "
                f"residual {self.residual_affinity:+.6f}; {self.evidence.describe()}")


class PersonalPreferenceProfile:
    def __init__(self, snapshot=None):
        self.username = snapshot.username if snapshot else None
        self.features = {}
        self.actor_affinities = ()
        self._actor_affinities_by_id = {}
        self.director_affinities = ()
        self._director_affinities_by_id = {}
        self.collaboration_affinities = ()
        self._collaboration_affinities_by_ids = {}
        self.watched_canonical_ids = set()
        if snapshot is None:
            return
        watched = {w.movie_id for w in snapshot.watches}
        logged = Counter(w.movie_id for w in snapshot.watches if w.source != "letterboxd_watched")
        rewatched = {w.movie_id for w in snapshot.watches if w.is_rewatch} | {m for m, n in logged.items() if n > 1}
        movies = {m.id: m for m in snapshot.movies}
        ratings = {m.id: m.rating for m in snapshot.movies if m.rating is not None
                   and math.isfinite(m.rating) and 0.5 <= m.rating <= 5
                   and m.rating * 2 == int(m.rating * 2)}
        baseline = sum(ratings.values()) / len(ratings) if ratings else 3.0
        groups = defaultdict(set)
        for movie in snapshot.movies:
            if movie.id in watched and movie.canonical_id is not None:
                self.watched_canonical_ids.add(movie.canonical_id)
            if movie.year is not None and 1 <= movie.year <= 9999:
                groups[("decade", str(movie.year // 10 * 10))].add(movie.id)
        for kind, pairs in (("genre", snapshot.genres), ("director", snapshot.directors)):
            for movie_id, name in pairs:
                if name.strip() and name.strip().lower() != "unknown":
                    groups[(kind, name.casefold())].add(movie_id)
        for key, ids in groups.items():
            ids = {i for i in ids if i in watched or i in ratings or movies[i].liked}
            if not ids:
                continue
            scores = [ratings[i] for i in ids if i in ratings]
            liked = sum(movies[i].liked for i in ids)
            repeats = len(ids & rewatched)
            seen = len(ids & watched)
            # Shrink toward neutral with five virtual neutral films. Rewatches are capped per film.
            signal = sum((r - baseline) / 2 for r in scores) + .5 * liked + .25 * repeats + .05 * seen
            self.features[key] = PreferenceEvidence(len(ids), len(scores),
                sum(scores) / len(scores) if scores else None, liked, repeats, seen,
                signal / (len(ids) + 5))
        self._set_actor_affinities(snapshot.verified_actors, movies, watched, ratings, rewatched, baseline)
        self._set_director_affinities(snapshot.verified_directors, movies, watched, ratings, rewatched, baseline)
        self._set_collaboration_affinities(
            snapshot.verified_directors, snapshot.verified_actors,
            movies, watched, ratings, rewatched, baseline,
        )

    def _set_actor_affinities(self, actors, movies, watched, ratings, rewatched, baseline):
        affinities = self._person_affinities(actors, movies, watched, ratings, rewatched, baseline, ActorAffinity)
        self.actor_affinities = tuple(affinities)
        self._actor_affinities_by_id = {affinity.tmdb_person_id: affinity for affinity in affinities}

    def _set_director_affinities(self, directors, movies, watched, ratings, rewatched, baseline):
        affinities = self._person_affinities(directors, movies, watched, ratings, rewatched, baseline, DirectorAffinity)
        self.director_affinities = tuple(affinities)
        self._director_affinities_by_id = {affinity.tmdb_person_id: affinity for affinity in affinities}

    @staticmethod
    def _person_affinities(people, movies, watched, ratings, rewatched, baseline, affinity_type):
        groups = defaultdict(set)
        names = {}
        for person in people:
            if (not isinstance(person.tmdb_person_id, int) or isinstance(person.tmdb_person_id, bool)
                    or person.tmdb_person_id < 1 or person.movie_id not in movies):
                continue
            groups[person.tmdb_person_id].add(person.movie_id)
            if isinstance(person.name, str) and person.name.strip():
                names[person.tmdb_person_id] = min(
                    names.get(person.tmdb_person_id, person.name.strip()), person.name.strip(), key=str.casefold,
                )
        affinities = []
        for person_id in sorted(groups):
            ids = {movie_id for movie_id in groups[person_id]
                   if movie_id in watched or movie_id in ratings or movies[movie_id].liked}
            if not ids:
                continue
            evidence = PersonalPreferenceProfile._evidence(ids, movies, watched, ratings, rewatched, baseline)
            affinities.append(affinity_type(
                person_id, names.get(person_id, f"TMDb person {person_id}"),
                evidence,
            ))
        return tuple(affinities)

    def actor_affinity(self, tmdb_person_id: int) -> ActorAffinity | None:
        """Return one verified actor affinity; names are never used as identity keys."""
        return self._actor_affinities_by_id.get(tmdb_person_id)

    def actor_affinities_for(self, tmdb_person_ids) -> tuple[ActorAffinity, ...]:
        """Return unique known affinities in candidate billing order for future v2 scoring."""
        seen = set()
        result = []
        for person_id in tmdb_person_ids:
            if person_id in seen:
                continue
            seen.add(person_id)
            if (affinity := self.actor_affinity(person_id)) is not None:
                result.append(affinity)
        return tuple(result)

    def actor_explanations(self, tmdb_person_ids) -> tuple[str, ...]:
        """Stable, human-readable evidence for future actor-based recommendation reasons."""
        return tuple(affinity.describe() for affinity in self.actor_affinities_for(tmdb_person_ids))

    def director_affinity(self, tmdb_person_id: int) -> DirectorAffinity | None:
        """Return one verified director affinity; names are never identity keys."""
        return self._director_affinities_by_id.get(tmdb_person_id)

    def _set_collaboration_affinities(self, directors, actors, movies, watched, ratings, rewatched, baseline):
        director_names, directors_by_movie = self._people_by_movie(directors, movies)
        actor_names, actors_by_movie = self._people_by_movie(actors, movies)
        pairs = defaultdict(set)
        for movie_id in sorted(set(directors_by_movie) & set(actors_by_movie)):
            for director_id in directors_by_movie[movie_id]:
                for actor_id in actors_by_movie[movie_id]:
                    pairs[(director_id, actor_id)].add(movie_id)
        collaborations = []
        for key in sorted(pairs):
            director_id, actor_id = key
            ids = {movie_id for movie_id in pairs[key]
                   if movie_id in watched or movie_id in ratings or movies[movie_id].liked}
            if not ids:
                continue
            director = self.director_affinity(director_id)
            actor = self.actor_affinity(actor_id)
            if director is None or actor is None:
                continue
            evidence = self._evidence(ids, movies, watched, ratings, rewatched, baseline)
            residual = evidence.affinity - (director.evidence.affinity + actor.evidence.affinity) / 2
            collaborations.append(DirectorActorCollaborationAffinity(
                director_id, actor_id, director_names.get(director_id, f"TMDb person {director_id}"),
                actor_names.get(actor_id, f"TMDb person {actor_id}"), evidence, residual,
            ))
        self.collaboration_affinities = tuple(collaborations)
        self._collaboration_affinities_by_ids = {
            (affinity.director_tmdb_person_id, affinity.actor_tmdb_person_id): affinity
            for affinity in collaborations
        }

    @staticmethod
    def _people_by_movie(people, movies):
        names = {}
        grouped = defaultdict(set)
        for person in people:
            if (not isinstance(person.tmdb_person_id, int) or isinstance(person.tmdb_person_id, bool)
                    or person.tmdb_person_id < 1 or person.movie_id not in movies):
                continue
            grouped[person.movie_id].add(person.tmdb_person_id)
            if isinstance(person.name, str) and person.name.strip():
                names[person.tmdb_person_id] = min(
                    names.get(person.tmdb_person_id, person.name.strip()), person.name.strip(), key=str.casefold,
                )
        return names, grouped

    @staticmethod
    def _evidence(ids, movies, watched, ratings, rewatched, baseline):
        scores = [ratings[movie_id] for movie_id in ids if movie_id in ratings]
        liked = sum(movies[movie_id].liked for movie_id in ids)
        repeats = len(ids & rewatched)
        seen = len(ids & watched)
        signal = (sum((rating - baseline) / 2 for rating in scores)
                  + .5 * liked + .25 * repeats + .05 * seen)
        return PreferenceEvidence(len(ids), len(scores), sum(scores) / len(scores) if scores else None,
                                  liked, repeats, seen, signal / (len(ids) + 5))

    def collaboration_affinity(self, director_tmdb_person_id: int, actor_tmdb_person_id: int):
        """Look up an exact verified pair; neither name nor missing IDs are inferred."""
        return self._collaboration_affinities_by_ids.get((director_tmdb_person_id, actor_tmdb_person_id))

    def collaboration_affinities_for(self, director_tmdb_person_ids, actor_tmdb_person_ids):
        """Return known unique pairs in deterministic director/actor billing order."""
        seen = set()
        result = []
        for director_id in director_tmdb_person_ids:
            for actor_id in actor_tmdb_person_ids:
                key = (director_id, actor_id)
                if key in seen:
                    continue
                seen.add(key)
                if (affinity := self.collaboration_affinity(*key)) is not None:
                    result.append(affinity)
        return tuple(result)

    def collaboration_explanations(self, director_tmdb_person_ids, actor_tmdb_person_ids):
        """Stable residual-collaboration explanations for future v2 scoring."""
        return tuple(affinity.describe() for affinity in self.collaboration_affinities_for(
            director_tmdb_person_ids, actor_tmdb_person_ids,
        ))

    def score(self, movie):
        reasons = []
        score = 0.0
        groups = [
            ("director", sorted({c.name for c in movie.credits if c.role.lower() == "director"}), 3.0),
            ("genre", sorted(set(movie.genres)), 2.0),
            ("decade", [str(movie.year // 10 * 10)] if movie.year is not None else [], 1.0),
        ]
        for kind, labels, weight in groups:
            evidence = [(label, self.features[(kind, label.casefold())]) for label in labels
                        if (kind, label.casefold()) in self.features]
            if not evidence:
                continue
            contribution = 100 * weight * sum(e.affinity for _, e in evidence) / len(evidence)
            score += contribution
            descriptions = "; ".join(f"{label}{'s' if kind == 'decade' else ''}: {e.describe()}"
                                     for label, e in evidence)
            reasons.append(f"{kind.capitalize()} {contribution:+.2f}: {descriptions}")
        if not reasons:
            reasons.append("No supported personal preference signal; neutral score")
        elif not movie.genres and not any(c.role.lower() == "director" for c in movie.credits):
            reasons.append("Era signal only: genre/director metadata unavailable")
        return round(score, 6), reasons
