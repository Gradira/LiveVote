"""
Game rules: a chat message becomes a vote, which updates the user's XP and the country's totals and may create
milestone events. Message parsing is in vote_parser.py, the messages for the page in reports.py.
"""
import datetime
import math

from peewee import fn

import config
import eventlog
from admin import votes_paused
from cache import recalc_cache
from models import db, ALL_MODELS, Country, CountryCache, Event, User, Vote
from models.country import seed_countries
from models.event import compute_power_milestones
from reports import gen_vote_report
from vote_parser import parse_vote

BASE_POINTS = 100   # points per vote, plus the voter's (integer) level
XP_DECIMALS = 6     # XP is rounded: adding 0.04 repeatedly in floating point drifts (8.999999 instead of 9)


class Game:
    """Opens the database and prepares tables, countries and caches. Use as a context manager."""

    def __enter__(self):
        db.connect(reuse_if_open=True)
        # Tables first: seeding and cache rebuilding need them.
        db.create_tables(ALL_MODELS, safe=True)
        created = seed_countries()
        if created:
            eventlog.info('system', f'Seeded {created} countries.')
        recalc_cache()
        # repair XP values that drifted before XP was rounded (e.g. 8.9999999 shown as level 8)
        User.update(leveling=fn.ROUND(User.leveling, XP_DECIMALS)).where(
            User.leveling != fn.ROUND(User.leveling, XP_DECIMALS)).execute()
        return self

    def __exit__(self, typ, val, tb):
        if not db.is_closed():
            db.close()
        return False


_valid_codes: set[str] | None = None


def _is_country(alpha2: str) -> bool:
    """In-memory check, saves a query for every 2-letter message that isn't a country ("ok", "lol")."""
    global _valid_codes
    if _valid_codes is None:
        _valid_codes = {c for (c,) in Country.select(Country.alpha2).tuples()}
    return alpha2 in _valid_codes


def _in_cooldown(user: User, now: datetime.datetime) -> bool:
    """Anti-spam: votes faster than VOTE_COOLDOWN seconds after the user's last counted vote are ignored."""
    return (config.VOTE_COOLDOWN > 0 and user.latest_vote is not None
            and 0 <= (now - user.latest_vote).total_seconds() < config.VOTE_COOLDOWN)


def _update_profile(user: User, author) -> None:
    """Names and avatars change, so they are refreshed with every vote."""
    user.username = str(author.name)
    user.channel_url = str(author.channelUrl)
    user.image_url = str(author.imageUrl)
    user.is_mod = bool(author.isChatModerator)


def process_chat_message(author, message: str, timestamp: datetime.datetime | None = None,
                         ignored=None) -> dict | None:
    """
    Turns one chat message into a Vote. `author` is a pytchat author object (name, channelId, channelUrl, imageUrl,
    isChatModerator). Returns the update report for the page, or None if the message is not a (counting) vote.
    `ignored(reason, alpha2)` is called for a vote that doesn't count: "paused" (maintenance), "cooldown" or "banned".
    """
    ignored = ignored or (lambda reason, alpha2: None)
    alpha2 = parse_vote(message)
    if alpha2 is None or not _is_country(alpha2):
        return None
    if votes_paused():  # scheduled maintenance: votes are not counted (and not stored)
        ignored('paused', alpha2)
        return None
    country = Country.select(Country, CountryCache).join(CountryCache).where(Country.alpha2 == alpha2).get()
    now = timestamp or datetime.datetime.now()

    with db.atomic():
        user, created = User.get_or_create(user_id=author.channelId, defaults={
            'username': str(author.name),
            'channel_url': str(author.channelUrl),
            'image_url': str(author.imageUrl),
            'is_mod': bool(author.isChatModerator),
        })
        if not created:
            if _in_cooldown(user, now):
                ignored('cooldown', alpha2)
                return None
            _update_profile(user, author)

        vote = Vote.create(user=user, country=country, vote_count=1,
                           points=BASE_POINTS + math.floor(user.leveling or 0), timestamp=now)
        events = register_vote(vote)  # saves the user

    if vote.redacted:
        ignored('banned', alpha2)
        return None
    return gen_vote_report(vote, events)


def register_vote(vote: Vote) -> list[Event]:
    """Applies a freshly created Vote: checks blocks, updates user and country totals, creates milestone events."""
    user = vote.user
    with db.atomic():
        if user.blocked_until is not None:
            if datetime.datetime.now() < user.blocked_until:  # still blocked: stored, but doesn't count
                vote.redacted = True
                vote.save()
                user.save()
                return []
            user.blocked_until = None  # block expired

        cache = vote.country.cache
        old_level = float(user.leveling or 0)
        old_points = int(cache.points or 0)

        user.leveling = round(old_level + float(vote.xp_gain or 0), XP_DECIMALS)
        user.total_votes = float(user.total_votes or 0) + float(vote.vote_count or 0)
        user.total_points = float(user.total_points or 0) + float(vote.points or 0)
        user.latest_vote = vote.timestamp
        user.save()

        cache.votes = int(cache.votes or 0) + int(vote.vote_count or 0)
        cache.points = old_points + int(vote.points or 0)
        cache.save()

        events = [Event.create(type='user_level_up', user=user, country=None, milestone=m)       # level 1, 10, 100..
                  for m in compute_power_milestones(old_level, user.leveling, base=10)]
        events += [Event.create(type='country_points', user=user, country=vote.country, milestone=m)  # 1k, 10k..
                   for m in compute_power_milestones(old_points, cache.points, base=10, minimum=1000)]
    return events
