"""
CountryCache holds the running vote/point totals per country, so rankings don't have to aggregate the whole Vote
table. register_vote() keeps it up to date incrementally; recalc_cache() rebuilds it from scratch (run on startup,
which also repairs it after manual edits such as redacting votes).
"""
from peewee import fn

from models import db, Vote, CountryCache, Country


def recalc_cache() -> None:
    totals = {
        alpha2: (int(votes or 0), int(points or 0))
        for alpha2, votes, points in (
            Vote.select(Vote.country, fn.SUM(Vote.vote_count), fn.SUM(Vote.points))
            .where(Vote.redacted == False)
            .group_by(Vote.country)
            .tuples()
        )
    }
    with db.atomic():
        CountryCache.update(votes=0, points=0).execute()
        for alpha2, (votes, points) in totals.items():
            updated = CountryCache.update(votes=votes, points=points).where(CountryCache.alpha2 == alpha2).execute()
            if not updated:
                CountryCache.create(alpha2=alpha2, votes=votes, points=points)
