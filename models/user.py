import datetime
from typing import Literal

from peewee import fn

from models import User, Vote, to_dict


def _not_blocked():
    """peewee expression: user is not blocked or the block has expired."""
    return User.blocked_until.is_null() | (User.blocked_until < datetime.datetime.now())


def get_top_users(order_key: Literal['leveling', 'total_points', 'total_votes'] = 'leveling', limit: int = 20):
    key_to_val = {
        'leveling': User.leveling,
        'total_points': User.total_points,
        'total_votes': User.total_votes,
    }
    if order_key not in key_to_val:
        raise ValueError(f'Invalid order key: {order_key}. Must be one of {list(key_to_val)}')

    return list(
        User.select()
        .where(_not_blocked())
        .order_by(key_to_val[order_key].desc())
        .limit(limit)
    )


class AmbiguousUser(Exception):
    def __init__(self, users: list[User]):
        self.users = users
        super().__init__(', '.join(f'{u.username} ({u.user_id})' for u in users))


def get_user(user_id: str = None, user_name: str = None) -> User | None:
    """
    By channel id, or by display name. Display names are not unique: if several users have the name,
    AmbiguousUser is raised (listing their channel ids) instead of silently picking one.
    """
    if not user_id and not user_name:
        raise ValueError('Either user_id or user_name must be specified.')
    if user_id:
        return User.get_or_none(User.user_id == user_id)
    by_id = User.get_or_none(User.user_id == user_name)  # a channel id typed where a name was expected
    if by_id:
        return by_id
    matches = list(User.select().where(User.username == user_name).limit(10))
    if len(matches) > 1:
        raise AmbiguousUser(matches)
    return matches[0] if matches else None


def purge_user(user: User) -> int:
    """
    Removes the effect of all votes of a user (spammer): marks them redacted, resets the user's XP and totals and
    rebuilds the country totals. Votes stay in the database. Returns the number of votes redacted.
    """
    from cache import recalc_cache
    with User._meta.database.atomic():
        count = Vote.update(redacted=True).where((Vote.user == user) & (Vote.redacted == False)).execute()
        user.leveling = 0
        user.total_votes = 0
        user.total_points = 0
        user.save()
        recalc_cache()
    return count


def get_top_countries(users: list[User]) -> dict[str, str]:
    """
    Favourite country (most non-redacted votes) for each of the given users, in a single query.
    Returns {user_id: alpha2}; users without valid votes are missing from the result.
    """
    if not users:
        return {}
    total = fn.SUM(Vote.vote_count)
    rows = (
        Vote.select(Vote.user, Vote.country, total.alias('n'))
        .where(Vote.user.in_([u.user_id for u in users]) & (Vote.redacted == False))
        .group_by(Vote.user, Vote.country)
        .tuples()
    )
    best: dict[str, tuple[int, str]] = {}
    for user_id, alpha2, n in rows:
        n = int(n or 0)
        if user_id not in best or n > best[user_id][0] or (n == best[user_id][0] and alpha2 < best[user_id][1]):
            best[user_id] = (n, alpha2)
    return {user_id: alpha2 for user_id, (_, alpha2) in best.items()}


def rank_users(limit: int = 20) -> list[dict]:
    """Top users including their favourite country (`top_country`, alpha-2 or None)."""
    users = get_top_users(limit=limit)
    top_countries = get_top_countries(users)
    ranking = []
    for user in users:
        user_dict = to_dict(user)
        user_dict['top_country'] = top_countries.get(user.user_id)
        ranking.append(user_dict)
    return ranking


PERMANENT_BLOCK_SECONDS = 60 * 60 * 24 * 365 * 5  # "forever" = 5 years


def block_user(user_id: str = None, user_name: str = None, block_duration_seconds: int | bool | None = None) -> bool:
    """
    Blocks a user. block_duration_seconds: None/True -> "permanent", int -> that many seconds, False -> unblock.
    Votes of blocked users are stored but redacted (they don't count).
    """
    user = get_user(user_id, user_name)  # may raise AmbiguousUser
    if user is None:
        print('User not found!')
        return False
    if block_duration_seconds is False:
        user.blocked_until = None
    else:
        if block_duration_seconds is None or block_duration_seconds is True:
            block_duration_seconds = PERMANENT_BLOCK_SECONDS
        user.blocked_until = datetime.datetime.now() + datetime.timedelta(seconds=int(block_duration_seconds))
    user.save()
    return True
