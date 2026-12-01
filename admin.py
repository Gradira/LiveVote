"""
Admin actions, shared by every admin tool: the CLI (livevote-admin), the Discord bot and the admin panel.

    find_users     search users by name / channel id / channel URL
    ban / unban    a banned user's votes are stored but don't count (optionally for a limited time)
    purge          remove the effect of all votes a user has cast so far (spam), keeps the user
    banned         list of currently banned users
    maintenance    stream maintenance mode: stream.sh stops the browser and shows the fallback picture
    audit log      every action is appended to ADMIN_LOG as one JSON line: who did what, when

Functions raise AdminError with a message meant for the person using the tool. Actions are applied to the database
directly, so they also work while the backend is stopped; a running backend shows them on the stream within its
next resync (immediately when the action came through the backend: bot, panel, or the CLI while the backend runs).
"""
import datetime
import json
import re
import secrets
from pathlib import Path
from urllib.parse import urlencode

from peewee import fn

import config
import eventlog
from models import User
from models.user import PERMANENT_BLOCK_SECONDS, purge_user

MAX_RESULTS = 15
_CHANNEL_URL = re.compile(r'youtube\.com/channel/(UC[\w-]{22})')
_CHANNEL_ID = re.compile(r'^UC[\w-]{22}$')
_DURATION = re.compile(r'^(\d+)\s*(s|m|min|h|d|w)?$', re.IGNORECASE)
_UNIT_SECONDS = {'s': 1, 'm': 60, 'min': 60, 'h': 3600, 'd': 86400, 'w': 604800}


class AdminError(Exception):
    """A request that can't be carried out (unknown user, ambiguous name, bad duration...)."""


# --- helpers ---------------------------------------------------------------------------------------------------------

def parse_duration(text: str | int | None) -> int | None:
    """
    "30m", "2h", "7d", "1w", "90" (seconds) -> seconds; None, "", "perm", "permanent", "forever" -> None (permanent).
    """
    if text is None or isinstance(text, int):
        return text if text is None or text > 0 else None
    text = str(text).strip().lower()
    if text in ('', 'perm', 'permanent', 'forever', 'never'):
        return None
    m = _DURATION.match(text)
    if not m or int(m.group(1)) <= 0:
        raise AdminError(f'Invalid duration "{text}". Examples: 30m, 2h, 7d, 1w, perm')
    return int(m.group(1)) * _UNIT_SECONDS[(m.group(2) or 's').lower()]


def format_duration(seconds: int | None) -> str:
    if seconds is None:
        return 'permanently'
    for unit, size in (('week', 604800), ('day', 86400), ('hour', 3600), ('minute', 60), ('second', 1)):
        if seconds >= size and seconds % size == 0:
            n = seconds // size
            return f'for {n} {unit}{"" if n == 1 else "s"}'
    return f'for {seconds} seconds'


def _now() -> datetime.datetime:
    return datetime.datetime.now()


def is_banned(user: User) -> bool:
    return user.blocked_until is not None and user.blocked_until > _now()


def user_info(user: User) -> dict:
    """What the admin tools show about a user."""
    banned = is_banned(user)
    permanent = banned and user.blocked_until - _now() > datetime.timedelta(seconds=PERMANENT_BLOCK_SECONDS // 2)
    return {
        'user_id': user.user_id,
        'username': user.username,
        'channel_url': user.channel_url or f'https://www.youtube.com/channel/{user.user_id}',
        'image_url': user.image_url,
        'level': int(user.leveling or 0),
        'votes': int(user.total_votes or 0),
        'points': int(user.total_points or 0),
        'latest_vote': user.latest_vote.isoformat() if user.latest_vote else None,
        'banned': banned,
        'banned_until': None if not banned or permanent else user.blocked_until.isoformat(),
        'permanent': bool(permanent),
    }


def find_users(query: str, limit: int = MAX_RESULTS) -> list[dict]:
    """
    Users matching a channel id, a channel URL, or (a part of) the display name, case-insensitive. Exact name matches
    first, then the most active users.
    """
    query = (query or '').strip()
    if not query:
        return []
    m = _CHANNEL_URL.search(query)
    by_id = User.get_or_none(User.user_id == (m.group(1) if m else query))
    if by_id or m or _CHANNEL_ID.match(query):
        return [user_info(by_id)] if by_id else []
    q = query.lstrip('@').lower()
    exact = fn.LOWER(User.username) == q
    users = (User.select()
             .where(fn.LOWER(User.username).contains(q) | (fn.LOWER(User.username) == '@' + q))
             .order_by(exact.desc(), User.total_votes.desc())
             .limit(limit))
    return [user_info(u) for u in users]


def resolve_user(ref: str) -> User:
    """
    The one user meant by `ref` (channel id, channel URL or exact display name). Raises AdminError when there is no
    such user, or when several users have that name (then the message lists their channel ids).
    """
    ref = (ref or '').strip()
    if not ref:
        raise AdminError('No user given.')
    m = _CHANNEL_URL.search(ref)
    user = User.get_or_none(User.user_id == (m.group(1) if m else ref))
    if user:
        return user
    if m or _CHANNEL_ID.match(ref):
        raise AdminError(f'No user with channel id {m.group(1) if m else ref} has voted yet.')
    name = ref.lower()
    matches = list(User.select().where((fn.LOWER(User.username) == name) |
                                       (fn.LOWER(User.username) == '@' + name.lstrip('@'))).limit(10))
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        ids = ', '.join(f'{u.username} ({u.user_id})' for u in matches)
        raise AdminError(f'Several users are called "{ref}", use the channel id: {ids}')
    similar = find_users(ref, limit=5)
    hint = (' Did you mean: ' + ', '.join(f'{u["username"]} ({u["user_id"]})' for u in similar)) if similar else ''
    raise AdminError(f'No user called "{ref}".{hint}')


# --- audit log -------------------------------------------------------------------------------------------------------

def _log_path() -> Path:
    path = Path(config.ADMIN_LOG)
    return path if path.is_absolute() else config.BASE_DIR / path


AUDIT_WORDS = {'ban': 'banned', 'unban': 'unbanned', 'purge': 'removed the votes of',
               'maintenance_on': 'started maintenance', 'maintenance_off': 'ended maintenance',
               'stress_on': 'started a stress test', 'stress_off': 'stopped the stress test'}


def audit(actor: str, action: str, **details) -> None:
    entry = {'time': _now().isoformat(timespec='seconds'), 'actor': actor, 'action': action, **details}
    with open(_log_path(), 'a', encoding='utf-8') as f:
        f.write(json.dumps(entry, ensure_ascii=False) + '\n')
    # also in the main log, so the panel's log shows admin actions next to what they caused
    text = f'{actor} {AUDIT_WORDS.get(action, action)}'
    if details.get('username'):
        text += f' {details["username"]}'
    extra = [str(details[k]) for k in ('duration', 'until', 'rates') if details.get(k)]
    if details.get('purged_votes'):
        extra.append(f'{details["purged_votes"]} votes removed')
    if extra:
        text += f' ({", ".join(extra)})'
    if details.get('reason'):
        text += f': {details["reason"]}'
    eventlog.info('admin', text, action=action, **{k: v for k, v in details.items() if v is not None})


def recent_actions(limit: int = 50) -> list[dict]:
    """Newest first."""
    try:
        lines = _log_path().read_text(encoding='utf-8').splitlines()
    except FileNotFoundError:
        return []
    out = []
    for line in reversed(lines[-limit:]):
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


# --- actions ---------------------------------------------------------------------------------------------------------

def ban(ref: str, duration: str | int | None = None, purge: bool = False, reason: str = '', actor: str = '?') -> dict:
    """Bans a user: their new votes are stored but don't count. `purge` also removes the votes they cast so far."""
    seconds = parse_duration(duration)
    user = resolve_user(ref)
    user.blocked_until = _now() + datetime.timedelta(seconds=seconds or PERMANENT_BLOCK_SECONDS)
    user.save()
    purged = purge_user(user) if purge else 0
    audit(actor, 'ban', user_id=user.user_id, username=user.username, duration=format_duration(seconds),
          purged_votes=purged, reason=reason or None)
    result = user_info(User.get_by_id(user.user_id))
    result['purged_votes'] = purged
    result['message'] = (f'Banned {user.username} {format_duration(seconds)}'
                         + (f', removed {purged} earlier votes' if purge else '') + '.')
    return result


def unban(ref: str, actor: str = '?') -> dict:
    user = resolve_user(ref)
    was_banned = is_banned(user)
    user.blocked_until = None
    user.save()
    audit(actor, 'unban', user_id=user.user_id, username=user.username)
    result = user_info(user)
    result['message'] = f'Unbanned {user.username}.' if was_banned else f'{user.username} was not banned.'
    return result


def purge(ref: str, actor: str = '?') -> dict:
    """Removes the effect of all votes a user cast so far (they stay stored, marked redacted). Doesn't ban."""
    user = resolve_user(ref)
    count = purge_user(user)
    audit(actor, 'purge', user_id=user.user_id, username=user.username, purged_votes=count)
    result = user_info(User.get_by_id(user.user_id))
    result['purged_votes'] = count
    result['message'] = f'Removed {count} votes of {user.username}.'
    return result


def banned_users(limit: int = 100) -> list[dict]:
    users = (User.select().where(User.blocked_until > _now()).order_by(User.blocked_until.desc()).limit(limit))
    return [user_info(u) for u in users]


# --- maintenance -----------------------------------------------------------------------------------------------------

def _maintenance_path() -> Path:
    path = Path(config.MAINTENANCE_FILE)
    return path if path.is_absolute() else config.BASE_DIR / path


MAX_MAINTENANCE = datetime.timedelta(days=31)
_WEEKDAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
_CLOCK = re.compile(r'(?:(?P<date>\d{4}-\d{2}-\d{2})[ T]+|(?P<day>[a-z]{3,9})\s+)?'
                    r'(?P<h>\d{1,2}):(?P<m>\d{2})\s*(?P<utc>utc|z)?', re.IGNORECASE)


def _clock_time(m: re.Match, now: datetime.datetime) -> datetime.datetime:
    """A matched "[date | weekday] HH:MM [UTC]": in UTC with the suffix, else in the Pi's time zone."""
    base = now.astimezone(datetime.timezone.utc) if m.group('utc') else now
    hour, minute = int(m.group('h')), int(m.group('m'))
    if m.group('date'):
        day = datetime.date.fromisoformat(m.group('date'))
        return base.replace(year=day.year, month=day.month, day=day.day, hour=hour, minute=minute, second=0,
                            microsecond=0).astimezone()
    until = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if m.group('day'):  # the next such weekday (today, if that time is still ahead; else in a week)
        name = m.group('day')[:3].lower()
        if name not in _WEEKDAYS:
            raise ValueError(name)
        until += datetime.timedelta(days=(_WEEKDAYS.index(name) - base.weekday()) % 7)
        if until <= base:
            until += datetime.timedelta(days=7)
    elif until <= base:  # a bare time that has passed today: tomorrow
        until += datetime.timedelta(days=1)
    return until.astimezone()


def parse_until(text: str | None, for_: str | None = None) -> datetime.datetime | None:
    """
    End of a scheduled maintenance as an aware local datetime: `for_` ("30m", "2h", "3d") from now, or `text`:
    "17:00 UTC" (today, or tomorrow if that has passed), "Saturday 17:00 UTC" (the next Saturday), "2026-12-05 17:00 UTC"
    or an ISO date-time. A time with "UTC" / "Z" is UTC, without it the Pi's time zone. None if neither is given.
    """
    now = datetime.datetime.now().astimezone()
    if for_:
        seconds = parse_duration(for_)
        if seconds is None:
            raise AdminError('Give a duration like 30m, 2h or 3d (not permanent).')
        until = now + datetime.timedelta(seconds=seconds)
    elif text:
        text = text.strip()
        m = _CLOCK.fullmatch(text)
        try:
            if m:
                until = _clock_time(m, now)
            else:
                until = datetime.datetime.fromisoformat(text)
                until = until.astimezone() if until.tzinfo else until.replace(tzinfo=now.tzinfo)
        except ValueError:
            raise AdminError(f'Invalid time "{text}". Examples: 17:00 UTC, Saturday 17:00 UTC, '
                             f'2026-12-05 17:00 UTC, 18:30 (Pi time)') from None
    else:
        return None
    if until <= now:
        raise AdminError('The end of the maintenance must be in the future.')
    if until - now > MAX_MAINTENANCE:
        raise AdminError('Scheduled maintenance can last at most 31 days.')
    return until.replace(microsecond=0)


def _read_maintenance() -> dict | None:
    try:
        return json.loads(_maintenance_path().read_text(encoding='utf-8') or '{}')
    except FileNotFoundError:
        return None
    except ValueError:
        return {}


def maintenance_status() -> dict:
    """
    State of the maintenance switch. A scheduled maintenance whose end has passed is switched off here (stream.sh does
    the same on its side, so it also ends while the backend is down).
    """
    info = _read_maintenance()
    if info is None:
        return {'maintenance': False}
    until = info.get('until')
    if until:
        end = datetime.datetime.fromisoformat(until)
        left = (end - datetime.datetime.now().astimezone()).total_seconds()
        if left <= 0:
            _maintenance_path().unlink(missing_ok=True)
            audit('timer', 'maintenance_off', reason='scheduled end reached')
            return {'maintenance': False}
    else:
        left = None
    return {'maintenance': True, 'since': info.get('since'), 'by': info.get('by'), 'reason': info.get('reason'),
            'until': until, 'seconds_left': None if left is None else int(left),
            'public_message': info.get('message'), 'votes_paused': bool(info.get('pause_votes'))}


_paused_cache = (None, False)  # (mtime of the switch file, votes paused)


def votes_paused() -> bool:
    """Checked for every chat message: cheap (one stat) unless the switch file changed or a scheduled end passed."""
    global _paused_cache
    try:
        mtime = _maintenance_path().stat().st_mtime
    except FileNotFoundError:
        _paused_cache = (None, False)
        return False
    cached_mtime, paused = _paused_cache
    if mtime != cached_mtime or paused:  # while paused, re-check so the scheduled end is noticed at once
        status = maintenance_status()
        paused = status['maintenance'] and status['votes_paused']
        _paused_cache = (mtime, paused)
    return paused


def _describe_until(until: datetime.datetime) -> str:
    left = int((until - datetime.datetime.now().astimezone()).total_seconds())
    minutes = round(left / 60)
    d, h, m = minutes // 1440, minutes % 1440 // 60, minutes % 60
    utc = until.astimezone(datetime.timezone.utc).strftime('%a %H:%M UTC')
    span = (f'{d} d ' if d else '') + (f'{h} h ' if d or h else '') + f'{m} min'
    return f'until {until.strftime("%Y-%m-%d %H:%M %Z").strip()} = {utc} (in {span})'


def set_maintenance(on: bool, actor: str = '?', reason: str = '', until: datetime.datetime | None = None,
                    public_message: str = '', pause_votes: bool | None = None) -> dict:
    """
    On without `until`: stream.sh stops the browser within a second and streams the fallback picture; votes keep
    counting. On with `until` (scheduled maintenance): the stream shows a countdown page (maintenance.html) with
    `public_message`, votes are paused (unless pause_votes=False), and everything switches back by itself at `until`.
    Off: back to the normal page. The switch is a file, so it works even when the backend is down.
    """
    path = _maintenance_path()
    was_on = path.exists()
    if on:
        if pause_votes is None:
            pause_votes = until is not None
        info = {'since': _now().isoformat(timespec='seconds'), 'by': actor, 'reason': reason or None,
                'until': until.isoformat() if until else None, 'message': (public_message or '').strip()[:200] or None,
                'pause_votes': bool(pause_votes)}
        if until:  # ready-made, URL-encoded query for the countdown page: stream.sh only has to copy it
            info['page_query'] = urlencode({k: v for k, v in (('until', info['until']), ('message', info['message']),
                                                              ('paused', None if pause_votes else '0')) if v})
        path.write_text(json.dumps(info), encoding='utf-8')
        audit(actor, 'maintenance_on', reason=reason or None, until=info['until'], votes_paused=info['pause_votes'])
        result = maintenance_status()
        what = f'scheduled {_describe_until(until)}, the stream shows a countdown' if until else \
            'the stream shows the fallback picture'
        votes = 'votes are paused' if pause_votes else 'votes keep counting'
        result['message'] = f'Maintenance mode {"updated" if was_on else "ON"}: {what}; {votes}.'
        return result
    path.unlink(missing_ok=True)
    if was_on:
        audit(actor, 'maintenance_off', reason=reason or None)
    result = maintenance_status()
    result['message'] = 'Maintenance mode OFF: the browser is starting again.' if was_on else \
        'Maintenance mode was already off.'
    return result


def maintenance_command(state: str, actor: str, reason: str = '', until: str | None = None, for_: str | None = None,
                        public_message: str = '', pause_votes: bool | None = None) -> dict:
    """The maintenance command of every admin tool: state on|off|status, optionally scheduled (until "18:30" / for "2h")."""
    state = (state or 'status').lower()
    if state == 'status':
        return maintenance_status()
    if state not in ('on', 'off'):
        raise AdminError('state must be on, off or status')
    if state == 'off':
        return set_maintenance(False, actor, reason)
    if until and for_:
        raise AdminError('Give either a duration (for) or an end time (until), not both.')
    end = parse_until(until, for_)
    if pause_votes and not end:
        raise AdminError('Pausing votes needs an end time (--for / --until), so they can never stay off by accident.')
    return set_maintenance(True, actor, reason, until=end, public_message=public_message, pause_votes=pause_votes)


# --- stress test (page override) --------------------------------------------------------------------------------------

STRESS_RATES = (2, 5, 10, 20, 40)


def _override_path() -> Path:
    path = Path(config.PAGE_OVERRIDE_FILE)
    return path if path.is_absolute() else config.BASE_DIR / path


def stress_url(rates=STRESS_RATES, step_s: int = 180, warmup_s: int = 600) -> str:
    """The stream page with the offline busy-chat simulation (?simulate=...), see LiveVoteWeb js/simulation.js."""
    if not rates or any(r <= 0 or r > 500 for r in rates):
        raise AdminError('Rates must be between 0 and 500 votes per second.')
    base = config.PAGE_URL.split('#')[0]
    sep = '&' if '?' in base else '?'
    return (f'{base}{sep}simulate={",".join(f"{r:g}" for r in rates)}'
            f'&step={int(step_s)}&warmup={int(warmup_s)}')


def stress_status() -> dict:
    path = _override_path()
    url = path.read_text(encoding='utf-8').strip() if path.exists() else ''
    return {'stress': 'simulate=' in url, 'url': url or None}


def set_stress(on: bool, rates=STRESS_RATES, step_s: int = 180, warmup_s: int = 600, actor: str = '?') -> dict:
    """
    On: stream.sh switches the stream's browser to the offline simulation (rates rising every step_s seconds) within a
    second; the YouTube broadcast keeps running and real votes keep being counted by the backend, just not shown.
    Off: back to the normal page.
    """
    path = _override_path()
    if on:
        url = stress_url(rates, step_s, warmup_s)
        path.write_text(url + '\n', encoding='utf-8')
        audit(actor, 'stress_on', rates=','.join(f'{r:g}' for r in rates), step=f'{int(step_s)} s')
        minutes = len(rates) * step_s / 60
        return {**stress_status(), 'message': f'Stress test ON: {" → ".join(f"{r:g}" for r in rates)} votes/s, '
                                              f'{step_s} s per stage (about {minutes:.0f} min).'}
    was_on = path.exists()
    path.unlink(missing_ok=True)
    if was_on:
        audit(actor, 'stress_off')
    return {**stress_status(), 'message': 'Stress test OFF: the stream shows the normal page again.'
            if was_on else 'No stress test was running.'}


# --- tokens for the admin panel --------------------------------------------------------------------------------------

def parse_tokens(text: str | None) -> dict[str, str]:
    """ADMIN_TOKENS="alice:<token>,bob:<token>" -> {token: name}. Tokens shorter than 24 characters are ignored."""
    tokens = {}
    for item in (text or '').split(','):
        name, _, token = item.strip().partition(':')
        if name and len(token.strip()) >= 24:
            tokens[token.strip()] = name.strip()
    return tokens


def new_token() -> str:
    return secrets.token_urlsafe(32)
