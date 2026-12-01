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
import json

import websockets

import config
from chat import message_text
from game import process_chat_message
from reports import gen_status_report


SERVER_BUSY = 1013  # WebSocket close code "try again later", the page waits longer before reconnecting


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
        self._logged_public = 0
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
            await websocket.close(SERVER_BUSY, 'too many viewers, try again later')
            return
        self.clients.add(websocket)
        if public:
            self.public.add(websocket)  # counted, logged once per status interval (see periodic_status_report)
        else:
            print(f'Local client connected ({len(self.clients) - len(self.public)} local)')
        try:
            await websocket.send(self.status_message())
            await websocket.wait_closed()
        finally:
            self.clients.discard(websocket)
            self.public.discard(websocket)
            if not public:
                print(f'Local client disconnected ({len(self.clients) - len(self.public)} local)')

    async def process_chat(self):
        """Consumes chat messages one at a time (keeps DB writes strictly ordered)."""
        while True:
            c = await self.queue.get()
            try:
                report = process_chat_message(c.author, message_text(c))
            except Exception as e:
                print(f'Error while processing message {c.message!r} by {c.author.name}: {type(e).__name__}: {e}')
                continue
            if report is not None:
                print(f'Vote: {c.author.name} -> {report["vote"]["country"]["alpha2"]}')
                self.invalidate_status()
                self.broadcast(report)

    async def periodic_status_report(self):
        from admin import maintenance_status
        while True:
            await asyncio.sleep(self.status_interval)
            try:
                maintenance_status()  # ends a scheduled maintenance whose time is up (removes the switch, logs it)
            except Exception as e:
                print(f'Error while checking maintenance: {type(e).__name__}: {e}')
            try:
                self.broadcast_status()
            except Exception as e:
                print(f'Error while building status report: {type(e).__name__}: {e}')
            if len(self.public) != self._logged_public:
                self._logged_public = len(self.public)
                print(f'Public viewers: {self._logged_public}')

    def serve(self):
        # Viewers never send anything: tiny incoming limits keep a misbehaving client from costing memory.
        return websockets.serve(self.handler, self.host, self.port, max_size=4096, max_queue=4)

    async def run(self):
        from admin_api import AdminAPI  # here, not at import: tests build servers without the admin API
        self.admin_api = AdminAPI(self)
        async with self.serve():
            print(f'WebSocket server listening on ws://{self.host}:{self.port}')
            await asyncio.gather(self.process_chat(), self.periodic_status_report())
