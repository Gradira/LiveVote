"""Interactive admin console (only active when the backend runs in a terminal)."""
import asyncio
import json
import sys
from typing import Callable

from reports import gen_status_report
from models.user import AmbiguousUser, block_user, get_user, purge_user

HELP = """Commands:
  status                  print the full status report
  block <name> [seconds]  block a user (default: permanently); their new votes stop counting
  unblock <name>          remove a block
  purge <name>            remove ALL votes a user has cast so far (spammers); combine with block
  help                    show this help
  quit                    stop the backend
<name> is the display name or, if several users share it, the channel id (UC...)."""


class CLIClient:
    def __init__(self, stop_event: asyncio.Event, on_change: Callable[[], None] = lambda: None):
        self.stop_event = stop_event
        self.on_change = on_change  # called after data changed, e.g. to resync the web page

    async def run(self):
        # Read stdin through the event loop instead of a blocking input() thread, which would keep the process
        # alive after Ctrl+C until Enter is pressed.
        loop = asyncio.get_running_loop()
        lines: asyncio.Queue = asyncio.Queue()
        fd = sys.stdin.fileno()
        loop.add_reader(fd, lambda: lines.put_nowait(sys.stdin.readline()))
        try:
            await self._loop(lines)
        finally:
            loop.remove_reader(fd)

    async def _loop(self, lines: asyncio.Queue):
        print(HELP)
        while not self.stop_event.is_set():
            print('>>> ', end='', flush=True)
            cmd_txt = await lines.get()
            if cmd_txt == '':
                return  # stdin closed: keep the backend running without a console
            parts = cmd_txt.strip().split(maxsplit=1)
            if not parts:
                continue
            cmd, param = parts[0].lower(), (parts[1] if len(parts) > 1 else '')
            if cmd == 'quit':
                print('Shutting down...')
                self.stop_event.set()
                return
            try:
                self.execute(cmd, param)
            except AmbiguousUser as e:
                print(f'Several users are called "{param}", use the channel id instead: {e}')
            except Exception as e:  # a failing command must not kill the console
                print(f'Error: {type(e).__name__}: {e}')

    def execute(self, cmd: str, param: str) -> None:
        if cmd == 'status':
            print(json.dumps(gen_status_report(), indent=2, ensure_ascii=False))
        elif cmd == 'block':
            name, seconds = param, None
            head, _, tail = param.rpartition(' ')
            if head and tail.isdigit():
                name, seconds = head, int(tail)
            if name and block_user(user_name=name, block_duration_seconds=seconds):
                print(f'Blocked {name}' + (f' for {seconds} s.' if seconds else '.'))
                self.on_change()
            else:
                print('Unsuccessful block, or faulty request.')
        elif cmd == 'unblock':
            if param and block_user(user_name=param, block_duration_seconds=False):
                print(f'Unblocked {param}.')
                self.on_change()
            else:
                print('Unsuccessful at reverting user block, or faulty request.')
        elif cmd == 'purge':
            user = get_user(user_name=param) if param else None
            if user is None:
                print('User not found.')
                return
            count = purge_user(user)
            print(f'Removed {count} votes of {user.username} ({user.user_id}).')
            self.on_change()
        elif cmd == 'help':
            print(HELP)
        else:
            print(f'Unknown command: {cmd} (type "help")')
