"""
LiveVote backend: reads the YouTube live chat, counts country votes and pushes updates to the LiveVoteWeb page.

    python main.py            # with admin console when run in a terminal
    python main.py --no-cli   # e.g. under systemd
    DB_ENGINE=sqlite SQLITE_PATH=demo.db python main.py --simulate 3   # fake votes, no YouTube needed
"""
import argparse
import asyncio
import signal
import sys
import threading

import config
import eventlog
from chat import ChatReader
from cli import CLIClient
from game import Game
from simulator import simulate_chat
from web_socket import WebsocketServer


async def run(use_cli: bool, simulate: float = 0) -> None:
    loop = asyncio.get_running_loop()
    # an exception nobody awaited (e.g. in a background task) would otherwise only be printed when garbage-collected
    loop.set_exception_handler(lambda _loop, ctx: eventlog.error(
        'system', f'Unhandled error: {ctx.get("message")}', exc=ctx.get('exception')))
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    queue: asyncio.Queue = asyncio.Queue()
    reader = None
    if simulate:
        pass  # fake votes instead of the real chat
    elif config.YT_CHANNEL or config.YT_VIDEO_ID:
        reader = ChatReader(loop, queue, video_id=config.YT_VIDEO_ID, channel=config.YT_CHANNEL)
        reader.start()
    else:
        eventlog.warn('system', 'Neither YT_CHANNEL nor YT_VIDEO_ID is set: the live chat is not read (page still works)')

    server = WebsocketServer(queue)
    tasks = [asyncio.create_task(server.run())]
    if use_cli:
        tasks.append(asyncio.create_task(CLIClient(stop, on_change=server.broadcast_status).run()))
    if simulate:
        tasks.append(asyncio.create_task(simulate_chat(queue, simulate)))
    if config.DISCORD_TOKEN:
        try:
            from discord_bot import run_bot
            tasks.append(asyncio.create_task(run_bot(server)))
        except ImportError:
            eventlog.warn('system', 'DISCORD_TOKEN is set but discord.py is not installed (pip install -r requirements.lock)')
    stopper = asyncio.create_task(stop.wait())

    # Stop when asked to, or when the server crashes (a finished CLI just means stdin closed).
    done, _ = await asyncio.wait([tasks[0], stopper], return_when=asyncio.FIRST_COMPLETED)

    eventlog.info('system', 'Backend stopping')
    if reader:
        reader.stop()
    for t in tasks + [stopper]:
        t.cancel()
    await asyncio.gather(*tasks, stopper, return_exceptions=True)
    if tasks[0] in done and not tasks[0].cancelled() and tasks[0].exception():
        raise tasks[0].exception()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--no-cli', action='store_true', help='disable the interactive admin console')
    parser.add_argument('--simulate', type=float, metavar='VOTES_PER_SEC', default=0,
                        help='ignore YouTube and generate fake votes (use with a throwaway DB, e.g. '
                             'DB_ENGINE=sqlite SQLITE_PATH=demo.db)')
    args = parser.parse_args()

    threading.excepthook = lambda a: eventlog.error(
        'system', f'Error in thread {a.thread.name if a.thread else "?"}: {a.exc_type.__name__}: {a.exc_value}',
        exc=a.exc_value)
    source = (f'channel {config.YT_CHANNEL}' if config.YT_CHANNEL else f'video {config.YT_VIDEO_ID}'
              if config.YT_VIDEO_ID else 'no chat')
    eventlog.info('system', f'Backend starting (chat: {"simulated" if args.simulate else source}, Discord bot: '
                            f'{"on" if config.DISCORD_TOKEN else "off"})')
    try:
        with Game():
            asyncio.run(run(use_cli=not args.no_cli and sys.stdin.isatty(), simulate=args.simulate))
    except Exception as e:
        eventlog.error('system', f'Backend crashed: {type(e).__name__}: {e}', exc=e)
        raise


if __name__ == '__main__':
    main()
