"""
WebSocket server feeding the LiveVoteWeb page.

Path /admin/ws is the admin API instead (admin_api.py: admin panel, CLI), with token login.

Messages (JSON, server -> client only):
    {"type": "status", ...}  full state; sent on connect and every STATUS_INTERVAL seconds (self-healing resync)
    {"type": "update", ...}  one accepted vote plus the milestone events it triggered

Public viewers (connections that came through the Cloudflare tunnel, recognised by its CF-Connecting-IP header) are
capped at MAX_PUBLIC_VIEWERS; the stream's own local browser is always accepted. The status report is built once and
shared until something changes, so a wave of reconnecting viewers costs one build, not one per viewer.
"""
import asyncio
import collections
import json
import time

import websockets

import config
import eventlog
from chat import message_text
from game import process_chat_message
from reports import gen_status_report


SERVER_BUSY = 1013  # WebSocket close code "try again later", the page waits longer before reconnecting
SUMMARY_EVERY_S = 60
IGNORED_LINES_PER_MINUTE = 20   # single "ignored vote" lines; beyond that (a spammer) they are only counted
FULL_WARNING_EVERY_S = 300
IGNORED_REASONS = {'paused': 'votes are paused (maintenance)', 'cooldown': 'cooldown',
                   'banned': 'user is banned'}


class VoteStats:
    """What the chat did during the last minute, written to the log as one summary line."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.messages = 0
        self.counted = collections.Counter()   # alpha2 -> votes
        self.ignored = collections.Counter()   # reason -> votes
        self.ignored_lines = 0

    def summary(self) -> str | None:
        if not self.messages and not self.ignored:
            return None
        total = sum(self.counted.values())
        text = f'Last minute: {self.messages} chat messages, {total} votes counted'
        if total:
            text += ' (' + ', '.join(f'{c} {n}' for c, n in self.counted.most_common(5)) + \
                    (', ...' if len(self.counted) > 5 else '') + ')'
        if self.ignored:
            text += ', ' + ', '.join(f'{n} ignored: {IGNORED_REASONS.get(r, r)}' for r, n in self.ignored.items())
        return text


def _encode(report: dict) -> str:
    return json.dumps(report, ensure_ascii=False)  # keep emojis readable


def is_public(websocket) -> bool:
    """True for viewers coming through the Cloudflare tunnel (Cloudflare sets this header on every request)."""
    request = getattr(websocket, 'request', None)
    return bool(request and request.headers.get('CF-Connecting-IP'))


class WebsocketServer:
    def __init__(self, queue: asyncio.Queue, host: str = config.WS_HOST, port: int = config.WS_PORT,
                 status_interval: float = config.STATUS_INTERVAL, max_public: int = config.MAX_PUBLIC_VIEWERS):
        self.queue = queue
        self.host = host
        self.port = port
        self.status_interval = status_interval
        self.max_public = max_public
        self.clients: set = set()
        self.public: set = set()
        self._status: str | None = None  # encoded status report, None = stale
        self.stats = VoteStats()
        self.health = None
        self._full_warned = 0.0
        self.admin_api = None  # created in run(): it writes the local CLI's token file

    def invalidate_status(self) -> None:
        self._status = None

    def status_message(self) -> str:
        """The current status report, encoded. Built at most once per change, shared by all connections."""
        if self._status is None:
            self._status = _encode(gen_status_report())
        return self._status

    def broadcast(self, report: dict | str) -> None:
        if self.clients:
            # websockets.broadcast() never blocks on a slow client and drops dead ones itself
            websockets.broadcast(self.clients, report if isinstance(report, str) else _encode(report))

    def broadcast_status(self) -> None:
        """Full resync, e.g. after moderation changed totals."""
        self.invalidate_status()
        if self.clients:
            self.broadcast(self.status_message())

    async def handler(self, websocket):
        path = (getattr(getattr(websocket, 'request', None), 'path', '') or '').split('?')[0].rstrip('/')
        if path.endswith('/admin/ws'):
            if self.admin_api:
                await self.admin_api.handle(websocket)
            return
        public = is_public(websocket)
        if public and len(self.public) >= self.max_public:
            if time.monotonic() - self._full_warned > FULL_WARNING_EVERY_S:
                self._full_warned = time.monotonic()
                eventlog.warn('web', f'Website full: {self.max_public} viewers (MAX_PUBLIC_VIEWERS), new viewers are '
                                     f'turned away')
            await websocket.close(SERVER_BUSY, 'too many viewers, try again later')
            return
        self.clients.add(websocket)
        if public:
            self.public.add(websocket)  # counted, in the health line every 15 minutes
        else:
            eventlog.info('web', f'Stream page connected ({len(self.clients) - len(self.public)} local)')
        try:
            await websocket.send(self.status_message())
            await websocket.wait_closed()
        finally:
            self.clients.discard(websocket)
            self.public.discard(websocket)
            if not public:
                eventlog.info('web', f'Stream page disconnected ({len(self.clients) - len(self.public)} local)')

    async def process_chat(self):
        """Consumes chat messages one at a time (keeps DB writes strictly ordered)."""
        while True:
            c = await self.queue.get()
            self.stats.messages += 1

            def ignored(reason, alpha2, c=c):
                self.stats.ignored[reason] += 1
                if self.stats.ignored_lines < IGNORED_LINES_PER_MINUTE:
                    self.stats.ignored_lines += 1
                    eventlog.info('votes', f'Ignored vote by {c.author.name} for {alpha2}: '
                                           f'{IGNORED_REASONS.get(reason, reason)}',
                                  user=c.author.name, user_id=c.author.channelId, country=alpha2, reason=reason)
            try:
                report = process_chat_message(c.author, message_text(c), ignored=ignored)
            except Exception as e:
                eventlog.error('votes', f'Could not process the message {c.message!r} by {c.author.name}: '
                                        f'{type(e).__name__}: {e}', exc=e)
                continue
            if report is not None:
                self.stats.counted[report['vote']['country']['alpha2']] += 1
                self.invalidate_status()
                self.broadcast(report)

    async def periodic_status_report(self):
        from admin import maintenance_status
        while True:
            await asyncio.sleep(self.status_interval)
            try:
                maintenance_status()  # ends a scheduled maintenance whose time is up (removes the switch, logs it)
            except Exception as e:
                eventlog.error('system', f'Could not check maintenance: {type(e).__name__}: {e}', exc=e)
            try:
                self.broadcast_status()
            except Exception as e:
                eventlog.error('system', f'Could not build the status report: {type(e).__name__}: {e}', exc=e)

    async def periodic_minute(self):
        """Once a minute: the chat summary and the machine's health."""
        from health import Health
        self.health = Health(viewers=lambda: len(self.public))
        while True:
            try:
                await asyncio.to_thread(self.health.check)  # vcgencmd may take a moment: not on the event loop
            except Exception as e:
                eventlog.error('health', f'Health check failed: {type(e).__name__}: {e}', exc=e)
            await asyncio.sleep(SUMMARY_EVERY_S)
            text = self.stats.summary()
            if text:
                eventlog.info('votes', text, messages=self.stats.messages, counted=dict(self.stats.counted),
                              ignored=dict(self.stats.ignored))
            self.stats.reset()

    def serve(self):
        # Viewers never send anything: tiny incoming limits keep a misbehaving client from costing memory.
        return websockets.serve(self.handler, self.host, self.port, max_size=4096, max_queue=4)

    async def run(self):
        from admin_api import AdminAPI  # here, not at import: tests build servers without the admin API
        self.admin_api = AdminAPI(self)
        async with self.serve():
            eventlog.info('system', f'WebSocket server listening on ws://{self.host}:{self.port}')
            await asyncio.gather(self.process_chat(), self.periodic_status_report(), self.periodic_minute())
