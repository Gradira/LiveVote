"""
Admin API: a WebSocket endpoint on the backend's server, path /admin/ws, used by the admin panel and the CLI.

    1. client: {"auth": "<token>"}                                   tokens: ADMIN_TOKENS in .env ("name:token,...")
       server: {"type": "auth", "ok": true, "name": "<name>"}         or closes the connection after a delay
    2. client: {"id": 1, "cmd": "ban", "user": "...", "duration": "7d", "purge": false, "reason": "..."}
       server: {"id": 1, "ok": true, "result": {...}}                 or {"id": 1, "ok": false, "error": "..."}

Commands: status, search {query}, latest {limit}, banned, log {limit} (admin actions),
logs {query, level, source, before, limit} (the log, see eventlog.search), ban {user, duration, purge, reason},
unban {user}, purge {user}, maintenance {state: on|off|status, reason, until | for, message, pause_votes},
resync.

The local CLI authenticates with a token the backend writes at startup to CLI_TOKEN_FILE (readable only by the user
running the backend), so it needs no configuration on the Pi.
"""
import asyncio
import hmac
import json
import os

from websockets.exceptions import ConnectionClosed

import admin
import config
import eventlog
from models import Country, User, Vote

AUTH_TIMEOUT_S = 10
FAILED_AUTH_DELAY_S = 2      # every wrong token costs the client this long: guessing is hopeless anyway (256 bit)
POLICY_VIOLATION = 1008
CLI_TOKEN_FILE = config.BASE_DIR / '.admin_cli_token'
CLI_NAME = 'cli'
MUTATING = {'ban', 'unban', 'purge', 'resync'}


def write_cli_token() -> str:
    """A fresh token for the local CLI on every backend start, in a file only this user can read."""
    token = admin.new_token()
    fd = os.open(CLI_TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write(token)
    return token


def latest_votes(limit: int = 30) -> list[dict]:
    """The newest votes including uncounted ones (banned users): the quickest way to spot a spammer."""
    rows = (Vote.select(Vote, User, Country)
            .join(User).switch(Vote).join(Country)
            .order_by(Vote.vote_id.desc())
            .limit(max(1, min(int(limit), 100))))
    return [{'time': v.timestamp.isoformat(timespec='seconds'), 'country': v.country.alpha2,
             'country_name': v.country.name, 'points': v.points, 'counted': not v.redacted,
             'user': admin.user_info(v.user)} for v in rows]


def status_summary(server) -> dict:
    votes = Vote.select().where(Vote.redacted == False).count()
    return {
        **admin.maintenance_status(),
        'health': getattr(getattr(server, 'health', None), 'latest', None),
        'votes': votes,
        'users': User.select().count(),
        'banned': len(admin.banned_users()),
        'viewers_public': len(server.public) if server else None,
        'viewers_local': (len(server.clients) - len(server.public)) if server else None,
    }


class AdminAPI:
    def __init__(self, server=None):
        self.server = server  # WebsocketServer, for viewer counts and resyncs after changes
        self.tokens = admin.parse_tokens(config.ADMIN_TOKENS)
        self.cli_token = write_cli_token()

    def _check_token(self, token: str) -> str | None:
        """The name belonging to `token`, compared in constant time."""
        name = None
        for known, known_name in list(self.tokens.items()) + [(self.cli_token, CLI_NAME)]:
            if hmac.compare_digest(known.encode(), str(token).encode()):
                name = known_name
        return name

    async def handle(self, websocket) -> None:
        raw_ok = False
        try:
            raw = await asyncio.wait_for(websocket.recv(), AUTH_TIMEOUT_S)
            raw_ok = True
            name = self._check_token(json.loads(raw).get('auth', ''))
        except (asyncio.TimeoutError, ValueError, AttributeError):
            name = None
        except Exception:
            return  # connection closed before logging in
        if not name:
            if name is None and raw_ok:
                eventlog.warn('admin', 'Admin login with a wrong token')
            await asyncio.sleep(FAILED_AUTH_DELAY_S)
            await websocket.close(POLICY_VIOLATION, 'invalid token')
            return
        await websocket.send(json.dumps({'type': 'auth', 'ok': True, 'name': name}))
        if name != CLI_NAME:  # the CLI connects for every single command
            eventlog.info('admin', f'{name} logged in to the admin panel')
        try:
            async for raw in websocket:
                reply = self.execute(raw, name)
                await websocket.send(json.dumps(reply, ensure_ascii=False))
        except ConnectionClosed:
            pass  # tab closed, laptop asleep, network gone: a normal end, not an error worth a traceback
        if name != CLI_NAME:
            eventlog.info('admin', f'{name} left the admin panel')

    def execute(self, raw: str, name: str) -> dict:
        try:
            msg = json.loads(raw)
            req_id, cmd = msg.get('id'), msg.get('cmd')
        except (ValueError, AttributeError):
            return {'ok': False, 'error': 'invalid message'}
        actor = CLI_NAME if name == CLI_NAME else f'panel:{name}'
        try:
            result = self.run(cmd, msg, actor)
        except admin.AdminError as e:
            return {'id': req_id, 'ok': False, 'error': str(e)}
        except Exception as e:  # never let one bad request kill the connection
            eventlog.error('admin', f'Admin command {cmd!r} failed: {type(e).__name__}: {e}', exc=e)
            return {'id': req_id, 'ok': False, 'error': f'internal error ({type(e).__name__})'}
        if cmd in MUTATING and self.server:
            self.server.broadcast_status()  # show the change on the stream at once
        return {'id': req_id, 'ok': True, 'result': result}

    def run(self, cmd: str, msg: dict, actor: str):
        if cmd == 'status':
            return status_summary(self.server)
        if cmd == 'search':
            return admin.find_users(str(msg.get('query', '')))
        if cmd == 'latest':
            return latest_votes(msg.get('limit', 30))
        if cmd == 'banned':
            return admin.banned_users()
        if cmd == 'log':
            return admin.recent_actions(int(msg.get('limit', 50)))
        if cmd == 'logs':
            result = eventlog.search(str(msg.get('query') or ''), str(msg.get('level') or ''),
                                     str(msg.get('source') or ''), str(msg.get('before') or ''),
                                     int(msg.get('limit') or 200))
            if not msg.get('before'):
                result['counts'] = eventlog.counts(24)
            return result
        if cmd == 'ban':
            return admin.ban(str(msg.get('user', '')), msg.get('duration'), bool(msg.get('purge')),
                             str(msg.get('reason') or ''), actor)
        if cmd == 'unban':
            return admin.unban(str(msg.get('user', '')), actor)
        if cmd == 'purge':
            return admin.purge(str(msg.get('user', '')), actor)
        if cmd == 'maintenance':
            pause = msg.get('pause_votes')
            return admin.maintenance_command(str(msg.get('state', 'status')), actor, str(msg.get('reason') or ''),
                                             msg.get('until') or None, msg.get('for') or None,
                                             str(msg.get('message') or ''), None if pause is None else bool(pause))
        if cmd == 'resync':
            return {'message': 'Stream resynced.'}
        raise admin.AdminError(f'unknown command {cmd!r}')
