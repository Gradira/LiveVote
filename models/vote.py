import datetime

from models import Country, CountryCache, User, Vote


def get_latest_votes(limit: int = 20) -> list[Vote]:
    """
    Newest first. Ordered by id, not timestamp: ids are strictly increasing, local timestamps jump back an hour when
    daylight saving time ends. User, country and cache are joined so serialising them needs no extra queries
    (previously 3 lazy queries per vote).
    """
    return list(
        Vote.select(Vote, User, Country, CountryCache)
        .join(User).switch(Vote)
        .join(Country).join(CountryCache)
        .where(Vote.redacted == False)
        .order_by(Vote.vote_id.desc())
        .limit(limit)
    )


def get_recent_activity(window_seconds: int = 1800, limit: int = 3000) -> list[list]:
    """
    [[unix_time, alpha2], ...] of the valid votes in the last `window_seconds`, oldest first, for the page's activity
    meter (votes per minute, currently popular countries). Read newest-first via the primary key and capped, so it
    stays cheap on a big table.
    """
    since = datetime.datetime.now() - datetime.timedelta(seconds=window_seconds)
    rows = (Vote.select(Vote.timestamp, Vote.country)
            .where(Vote.redacted == False)
            .order_by(Vote.vote_id.desc())
            .limit(limit)
            .tuples())
    recent = [[round(ts.timestamp(), 1), alpha2] for ts, alpha2 in rows if ts >= since]
    recent.reverse()
    return recent
