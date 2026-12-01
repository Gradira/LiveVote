"""
Reads the YouTube live chat with pytchat.

pytchat's API is blocking (HTTP polling), so it runs on its own thread and hands messages to the asyncio event loop
through a queue. Previously it ran directly inside the event loop and froze the WebSocket server on every poll.

If a channel is configured (YT_CHANNEL), the id of its current live stream is looked up before every (re)connect, so
a new broadcast is followed automatically. With a fixed YT_VIDEO_ID the reader is stuck once that broadcast ends.
"""
import asyncio
import collections
import re
import threading
import urllib.request

import pytchat

import eventlog
from vote_parser import FLAG_RE

_CANONICAL_RE = re.compile(r'<link rel="canonical" href="https://www\.youtube\.com/watch\?v=([\w-]{11})"')


def message_text(item) -> str:
    """
    The text of a chat item for vote parsing. pytchat writes every emoji as a shortcode into `message`, even
    standard ones ("jp 🇯🇵" arrives as "jp :flag-jp:"-like text), which looks like extra words. The real
    characters are in `messageEx`: flags are kept, all other emojis become spaces.
    """
    parts = getattr(item, 'messageEx', None)
    if not parts:
        return item.message
    out = []
    for part in parts:
        if isinstance(part, str):
            out.append(part)
        else:
            emoji = str(part.get('id', ''))
            out.append(emoji if FLAG_RE.fullmatch(emoji) else ' ')
    return ''.join(out)


def resolve_live_video_id(channel: str, timeout: float = 15) -> str | None:
    """
    Video id of the channel's current (or next scheduled) live stream, None if there is none.
    `channel` is a channel id ("UC...") or handle ("@name").
    """
    path = channel if channel.startswith('@') else f'channel/{channel}'
    request = urllib.request.Request(f'https://www.youtube.com/{path}/live', headers={
        'User-Agent': 'Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36',
        'Accept-Language': 'en',
        'Cookie': 'SOCS=CAI',  # skips the EU cookie consent page (= "reject all")
    })
    with urllib.request.urlopen(request, timeout=timeout) as response:
        html = response.read().decode('utf-8', 'replace')
    match = _CANONICAL_RE.search(html)
    return match.group(1) if match else None


class ChatReader:
    def __init__(self, loop: asyncio.AbstractEventLoop, queue: asyncio.Queue, video_id: str | None = None,
                 channel: str | None = None, poll_interval: float = 1.0):
        if not video_id and not channel:
            raise ValueError('video_id or channel required')
        self.video_id = video_id
        self.channel = channel
        self.loop = loop
        self.queue = queue
        self.poll_interval = poll_interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name='chat-reader', daemon=True)
        # ids of recently forwarded messages: a message must never be counted twice, e.g. if a new chat session
        # delivers recent history again after a reconnect
        self._seen_order = collections.deque(maxlen=20000)
        self._seen = set()
        self._connected_to = None  # logged once per video, not on every routine reconnect
        self.reconnects = 0

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _is_new(self, item) -> bool:
        msg_id = getattr(item, 'id', None)
        if not msg_id:
            return True
        if msg_id in self._seen:
            return False
        if len(self._seen_order) == self._seen_order.maxlen:
            self._seen.discard(self._seen_order[0])
        self._seen_order.append(msg_id)
        self._seen.add(msg_id)
        return True

    def _current_video_id(self) -> str | None:
        if not self.channel:
            return self.video_id
        try:
            video_id = resolve_live_video_id(self.channel)
        except Exception as e:
            eventlog.warn('chat', f'Could not look up the live stream of {self.channel}: {type(e).__name__}: {e}')
            return self.video_id
        if video_id and video_id != self.video_id:
            eventlog.info('chat', f'Following live stream {video_id} of channel {self.channel}', video_id=video_id)
            self.video_id = video_id
        return video_id or self.video_id

    def _run(self) -> None:
        offline = False
        while not self._stop.is_set():
            chat = None
            video_id = self._current_video_id()
            if not video_id:
                if not offline:  # once, not every 30 seconds
                    eventlog.warn('chat', f'No live stream on channel {self.channel}: votes can\'t be read. '
                                          f'Checking every 30 seconds...')
                    offline = True
                self._stop.wait(30)
                continue
            offline = False
            try:
                if video_id != self._connected_to:
                    eventlog.info('chat', f'Connecting to the live chat of video {video_id}', video_id=video_id)
                    self._connected_to = video_id
                # interruptable=False: pytchat would otherwise install a SIGINT handler, which only works on the main thread
                chat = pytchat.create(video_id=video_id, interruptable=False)
                while chat.is_alive() and not self._stop.is_set():
                    for item in chat.get().sync_items():
                        if self._is_new(item):
                            self.loop.call_soon_threadsafe(self.queue.put_nowait, item)
                    self._stop.wait(self.poll_interval)
                if not self._stop.is_set():
                    reason = ''
                    try:
                        chat.raise_for_status()
                    except Exception as e:
                        reason = f' ({type(e).__name__}: {e})'
                    # YouTube drops the chat connection many times a day; reconnecting is routine
                    self.reconnects += 1
                    eventlog.info('chat', f'Live chat connection dropped{reason}, reconnecting in 5 seconds',
                                  video_id=video_id)
                    self._stop.wait(5)
            except Exception as e:
                eventlog.warn('chat', f'Live chat error: {type(e).__name__}: {e}. Reconnecting in 10 seconds',
                              video_id=video_id)
                self._stop.wait(10)
            finally:
                if chat is not None:
                    try:
                        chat.terminate()
                    except Exception:
                        pass


if __name__ == '__main__':
    # Debug helper: print the chat of a stream, e.g. `python chat.py <video id>` or `python chat.py @channel`
    import sys

    async def _main(target: str):
        queue: asyncio.Queue = asyncio.Queue()
        loop = asyncio.get_running_loop()
        if target.startswith(('@', 'UC')) and len(target) != 11:
            ChatReader(loop, queue, channel=target).start()
        else:
            ChatReader(loop, queue, video_id=target).start()
        while True:
            c = await queue.get()
            print(f'{c.datetime} {c.author.name}: {c.message}   -> parsed as {message_text(c)!r}')

    try:
        asyncio.run(_main(sys.argv[1]))
    except KeyboardInterrupt:
        pass
