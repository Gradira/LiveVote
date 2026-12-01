"""
Admin tools: admin.py (shared actions), admin_api.py (panel/CLI API), admin_cli.py and the Discord bot's commands.
Run with:  python -m unittest discover -s tests -v
"""
import asyncio
import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ['DB_ENGINE'] = 'sqlite'
os.environ['SQLITE_PATH'] = ':memory:'
os.environ['LOG_FILE'] = os.path.join(tempfile.mkdtemp(), 'livevote.log')  # never the real log
# nor the real maintenance switch (on the Pi a running maintenance would pause every test vote)
os.environ['MAINTENANCE_FILE'] = os.path.join(tempfile.mkdtemp(), 'maintenance.flag')
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import admin  # noqa: E402
import admin_api  # noqa: E402
import config  # noqa: E402
from game import Game, process_chat_message  # noqa: E402
from models import CountryCache, Event, User, Vote  # noqa: E402


def author(n: int, name: str | None = None):
    return SimpleNamespace(channelId=f'UC{n:022d}', name=name or f'Viewer {n}', channelUrl='',
                           imageUrl=f'https://img/{n}', isChatModerator=False)


class AdminTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.game = Game().__enter__()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.saved = (config.ADMIN_LOG, config.MAINTENANCE_FILE, admin_api.CLI_TOKEN_FILE)
        config.ADMIN_LOG = str(Path(cls.tmp.name) / 'admin.log')
        config.MAINTENANCE_FILE = str(Path(cls.tmp.name) / 'maintenance.flag')
        admin_api.CLI_TOKEN_FILE = Path(cls.tmp.name) / 'cli_token'

    @classmethod
    def tearDownClass(cls):
        config.ADMIN_LOG, config.MAINTENANCE_FILE, admin_api.CLI_TOKEN_FILE = cls.saved
        cls.tmp.cleanup()
        cls.game.__exit__(None, None, None)

    def setUp(self):
        Vote.delete().execute()
        Event.delete().execute()
        User.delete().execute()
        CountryCache.update(votes=0, points=0).execute()
        Path(config.ADMIN_LOG).unlink(missing_ok=True)
        Path(config.MAINTENANCE_FILE).unlink(missing_ok=True)
        for i in range(1, 4):
            process_chat_message(author(i), 'DE')
        process_chat_message(author(4, 'Twin'), 'FR')
        process_chat_message(author(5, 'Twin'), 'FR')


class DurationTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(admin.parse_duration('30m'), 1800)
        self.assertEqual(admin.parse_duration('2h'), 7200)
        self.assertEqual(admin.parse_duration('7D'), 604800)
        self.assertEqual(admin.parse_duration('1w'), 604800)
        self.assertEqual(admin.parse_duration('90'), 90)
        for perm in (None, '', 'perm', 'permanent', 'forever'):
            self.assertIsNone(admin.parse_duration(perm))
        for bad in ('5x', '-1h', '0', 'soon'):
            with self.assertRaises(admin.AdminError):
                admin.parse_duration(bad)

    def test_format(self):
        self.assertEqual(admin.format_duration(None), 'permanently')
        self.assertEqual(admin.format_duration(86400), 'for 1 day')
        self.assertEqual(admin.format_duration(7200), 'for 2 hours')
        self.assertEqual(admin.format_duration(90), 'for 90 seconds')

    def test_tokens(self):
        long = 'a' * 30
        self.assertEqual(admin.parse_tokens(f'alice:{long}, bob:short, :{long}, carol:{long}b'),
                         {long: 'alice', long + 'b': 'carol'})
        self.assertEqual(admin.parse_tokens(''), {})


class UserLookupTest(AdminTestCase):
    def test_find_by_name_part_id_and_url(self):
        self.assertEqual([u['username'] for u in admin.find_users('viewer 2')], ['Viewer 2'])
        self.assertEqual(len(admin.find_users('VIEWER')), 3)
        uid = author(3).channelId
        self.assertEqual(admin.find_users(uid)[0]['username'], 'Viewer 3')
        self.assertEqual(admin.find_users(f'https://www.youtube.com/channel/{uid}?x=1')[0]['username'], 'Viewer 3')
        self.assertEqual(admin.find_users(''), [])

    def test_resolve(self):
        self.assertEqual(admin.resolve_user('viewer 1').username, 'Viewer 1')  # case-insensitive, exact
        with self.assertRaisesRegex(admin.AdminError, 'Several users'):
            admin.resolve_user('Twin')
        self.assertEqual(admin.resolve_user(author(5).channelId).username, 'Twin')  # the id disambiguates
        with self.assertRaisesRegex(admin.AdminError, 'Did you mean'):
            admin.resolve_user('Viewer')  # only a part of names: suggestions, no guess
        with self.assertRaisesRegex(admin.AdminError, 'has voted yet'):
            admin.resolve_user('UC' + '9' * 22)


class ActionsTest(AdminTestCase):
    def test_ban_stops_counting_and_unban_restores(self):
        result = admin.ban('Viewer 1', '2h', reason='spam', actor='tester')
        self.assertTrue(result['banned'])
        self.assertFalse(result['permanent'])
        self.assertIn('for 2 hours', result['message'])
        self.assertIsNone(process_chat_message(author(1), 'DE'))  # not counted
        self.assertEqual(CountryCache.get_by_id('DE').votes, 3)
        self.assertEqual([u['username'] for u in admin.banned_users()], ['Viewer 1'])

        admin.unban('Viewer 1', actor='tester')
        self.assertIsNotNone(process_chat_message(author(1), 'DE'))
        self.assertEqual(CountryCache.get_by_id('DE').votes, 4)
        self.assertEqual(admin.banned_users(), [])

    def test_permanent_ban_with_purge(self):
        result = admin.ban('Viewer 2', None, purge=True, actor='tester')
        self.assertTrue(result['permanent'])
        self.assertEqual(result['purged_votes'], 1)
        self.assertEqual(CountryCache.get_by_id('DE').votes, 2)

    def test_expired_ban(self):
        admin.ban('Viewer 3', '1h', actor='tester')
        user = User.get_by_id(author(3).channelId)
        user.blocked_until = datetime.datetime.now() - datetime.timedelta(seconds=1)
        user.save()
        self.assertFalse(admin.user_info(user)['banned'])
        self.assertIsNotNone(process_chat_message(author(3), 'DE'))

    def test_purge_keeps_user_unbanned(self):
        result = admin.purge('Viewer 1', actor='tester')
        self.assertEqual(result['purged_votes'], 1)
        self.assertFalse(result['banned'])
        self.assertEqual(CountryCache.get_by_id('DE').points, 200)

    def test_audit_log(self):
        admin.ban('Viewer 1', '1d', reason='spam', actor='discord:mod')
        admin.unban('Viewer 1', actor='panel:alice')
        log = admin.recent_actions()
        self.assertEqual([e['action'] for e in log], ['unban', 'ban'])  # newest first
        self.assertEqual(log[1]['actor'], 'discord:mod')
        self.assertEqual(log[1]['reason'], 'spam')
        self.assertEqual(log[1]['duration'], 'for 1 day')

    def test_maintenance_file(self):
        self.assertFalse(admin.maintenance_status()['maintenance'])
        result = admin.set_maintenance(True, actor='cli', reason='update')
        self.assertTrue(result['maintenance'])
        flag = json.loads(Path(config.MAINTENANCE_FILE).read_text())
        self.assertEqual((flag['by'], flag['reason']), ('cli', 'update'))
        self.assertIn('updated', admin.set_maintenance(True, actor='cli')['message'])  # on again = change settings
        admin.set_maintenance(False, actor='cli')
        self.assertFalse(Path(config.MAINTENANCE_FILE).exists())
        self.assertEqual([e['action'] for e in admin.recent_actions()], ['maintenance_off', 'maintenance_on', 'maintenance_on'])


class FakeServer:
    def __init__(self):
        self.clients, self.public, self.resyncs = set(), set(), 0

    def broadcast_status(self):
        self.resyncs += 1


class AdminApiTest(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.saved_tokens = config.ADMIN_TOKENS
        config.ADMIN_TOKENS = 'alice:' + 'x' * 32
        self.server = FakeServer()
        self.api = admin_api.AdminAPI(self.server)

    def tearDown(self):
        config.ADMIN_TOKENS = self.saved_tokens

    def call(self, cmd, name='alice', **params):
        return self.api.execute(json.dumps({'id': 7, 'cmd': cmd, **params}), name)

    def test_tokens(self):
        self.assertEqual(self.api._check_token('x' * 32), 'alice')
        self.assertEqual(self.api._check_token(admin_api.CLI_TOKEN_FILE.read_text()), 'cli')
        self.assertIsNone(self.api._check_token('x' * 31))
        self.assertIsNone(self.api._check_token(''))
        self.assertEqual(oct(admin_api.CLI_TOKEN_FILE.stat().st_mode & 0o777), '0o600')

    def test_commands_and_resync(self):
        reply = self.call('ban', user='Viewer 1', duration='7d')
        self.assertTrue(reply['ok'])
        self.assertEqual(reply['id'], 7)
        self.assertEqual(self.server.resyncs, 1)  # the stream is updated at once
        self.assertEqual(admin.recent_actions()[0]['actor'], 'panel:alice')
        self.assertTrue(self.call('search', query='viewer')['ok'])
        self.assertEqual(self.call('status')['result']['banned'], 1)
        latest = self.call('latest', limit=3)['result']
        self.assertEqual(len(latest), 3)
        self.assertEqual(self.server.resyncs, 1)  # read-only commands don't resync

    def test_errors(self):
        self.assertEqual(self.call('ban', user='Twin')['ok'], False)
        self.assertIn('unknown command', self.call('reboot')['error'])
        self.assertEqual(self.api.execute('not json', 'alice'), {'ok': False, 'error': 'invalid message'})
        self.assertEqual(self.server.resyncs, 0)

    def test_cli_actor(self):
        self.call('maintenance', name='cli', state='on')
        self.assertEqual(admin.maintenance_status()['by'], 'cli')

    def test_end_to_end_over_websocket(self):
        """Real server on a free port: wrong token is rejected, right token can ban."""
        import websockets
        from web_socket import WebsocketServer

        async def scenario():
            server = WebsocketServer(asyncio.Queue(), port=0)
            server.admin_api = self.api
            async with server.serve() as ws_server:
                port = ws_server.sockets[0].getsockname()[1]
                url = f'ws://127.0.0.1:{port}/admin/ws'
                async with websockets.connect(url) as ws:
                    await ws.send(json.dumps({'auth': 'wrong-token-' + 'y' * 20}))
                    with self.assertRaises(websockets.ConnectionClosed):
                        await asyncio.wait_for(ws.recv(), 5)
                    self.assertEqual(ws.close_code, admin_api.POLICY_VIOLATION)
                async with websockets.connect(url) as ws:
                    await ws.send(json.dumps({'auth': 'x' * 32}))
                    self.assertTrue(json.loads(await ws.recv())['ok'])
                    await ws.send(json.dumps({'id': 1, 'cmd': 'ban', 'user': 'Viewer 2'}))
                    reply = json.loads(await ws.recv())
                    self.assertTrue(reply['ok'], reply)
                    self.assertTrue(reply['result']['permanent'])

        saved_delay = admin_api.FAILED_AUTH_DELAY_S
        admin_api.FAILED_AUTH_DELAY_S = 0.05
        try:
            asyncio.run(scenario())
        finally:
            admin_api.FAILED_AUTH_DELAY_S = saved_delay


class CliTest(AdminTestCase):
    def test_direct_mode(self):
        """Without a running backend the CLI works on the database directly."""
        import admin_cli
        import contextlib
        import io
        admin_cli.Backend.connect = classmethod(lambda cls: None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(admin_cli.main(['ban', 'Viewer 1', '1d', '--reason', 'spam']), 0)
            self.assertEqual(admin_cli.main(['maintenance', 'on']), 0)
            self.assertEqual(admin_cli.main(['--json', 'banned']), 0)
        self.assertIn('Banned Viewer 1 for 1 day', out.getvalue())
        self.assertTrue(admin.maintenance_status()['maintenance'])
        self.assertEqual(admin.recent_actions()[0]['actor'], 'cli')
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(admin_cli.main(['ban', 'Twin']), 1)       # ambiguous name
            self.assertEqual(admin_cli.main(['ban', 'Viewer 2', '5x']), 1)  # bad duration


@unittest.skipUnless(__import__('importlib').util.find_spec('discord'), 'discord.py not installed')
class DiscordBotTest(AdminTestCase):
    """The slash command handlers, called with a fake interaction (no connection to Discord)."""

    class Response:
        def __init__(self):
            self.sent = []

        async def send_message(self, content=None, **kwargs):
            self.sent.append((content, kwargs))

        async def edit_message(self, **kwargs):
            self.sent.append((kwargs.get('content'), kwargs))

    def interaction(self, user_id):
        import discord
        return SimpleNamespace(user=SimpleNamespace(id=user_id, name='mod', mention='@mod'),
                               type=discord.InteractionType.application_command, response=self.Response())

    def setUp(self):
        super().setUp()
        import discord_bot
        self.saved_ids = (config.DISCORD_ADMIN_IDS, config.DISCORD_LOG_CHANNEL_ID)
        config.DISCORD_ADMIN_IDS = {111}
        config.DISCORD_LOG_CHANNEL_ID = 0  # never post to a real channel from a test (.env may have one)
        self.server = FakeServer()
        self.bot = discord_bot.AdminBot(self.server)
        group = self.bot.tree.get_commands()[0]
        self.cmd = {c.name: c.callback for c in group.commands}

    def tearDown(self):
        config.DISCORD_ADMIN_IDS, config.DISCORD_LOG_CHANNEL_ID = self.saved_ids

    def test_only_trusted_users(self):
        stranger = self.interaction(222)
        self.assertFalse(asyncio.run(self.bot._trusted(stranger)))
        self.assertIn('not allowed', stranger.response.sent[0][0])
        self.assertTrue(asyncio.run(self.bot._trusted(self.interaction(111))))

    def test_ban_and_unban(self):
        it = self.interaction(111)
        asyncio.run(self.cmd['ban'](it, 'Viewer 1', '7d', False, 'spam'))
        _, kwargs = it.response.sent[0]
        self.assertTrue(kwargs['ephemeral'])
        self.assertIn('Banned Viewer 1 for 1 week', kwargs['embed'].title)
        self.assertEqual(self.server.resyncs, 1)
        self.assertEqual(admin.recent_actions()[0]['actor'], 'discord:mod')
        it = self.interaction(111)
        asyncio.run(self.cmd['ban'](it, 'Twin', None, False, None))
        self.assertIn('Several users', it.response.sent[0][0])
        it = self.interaction(111)
        asyncio.run(self.cmd['unban'](it, 'Viewer 1'))
        self.assertIn('Unbanned', it.response.sent[0][1]['embed'].title)

    def test_maintenance_and_status(self):
        on = SimpleNamespace(value='on')
        asyncio.run(self.cmd['maintenance'](self.interaction(111), on, reason='update'))
        self.assertTrue(admin.maintenance_status()['maintenance'])
        it = self.interaction(111)
        asyncio.run(self.cmd['status'](it))
        self.assertIn('maintenance', it.response.sent[0][1]['embed'].fields[0].value)


if __name__ == '__main__':
    unittest.main()


class StressTest(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.saved_override = config.PAGE_OVERRIDE_FILE
        config.PAGE_OVERRIDE_FILE = str(Path(self.tmp.name) / 'page.override')

    def tearDown(self):
        config.PAGE_OVERRIDE_FILE = self.saved_override

    def test_on_off(self):
        self.assertFalse(admin.stress_status()['stress'])
        result = admin.set_stress(True, [2, 5.5], step_s=60, warmup_s=0, actor='cli')
        url = Path(config.PAGE_OVERRIDE_FILE).read_text().strip()
        self.assertEqual(url, config.PAGE_URL + '?simulate=2,5.5&step=60&warmup=0')
        self.assertTrue(result['stress'])
        self.assertIn('2 → 5.5 votes/s', result['message'])
        admin.set_stress(False, actor='cli')
        self.assertFalse(Path(config.PAGE_OVERRIDE_FILE).exists())
        self.assertEqual([e['action'] for e in admin.recent_actions()], ['stress_off', 'stress_on'])

    def test_bad_rates(self):
        for rates in ([], [0], [600]):
            with self.assertRaises(admin.AdminError):
                admin.stress_url(rates)


class ScheduledMaintenanceTest(AdminTestCase):
    def test_parse_until(self):
        now = datetime.datetime.now().astimezone()
        two_hours = admin.parse_until(None, '2h')
        self.assertAlmostEqual((two_hours - now).total_seconds(), 7200, delta=5)
        clock = admin.parse_until((now + datetime.timedelta(minutes=10)).strftime('%H:%M'))
        self.assertTrue(datetime.timedelta(minutes=8) < clock - now <= datetime.timedelta(minutes=10))
        past = (now - datetime.timedelta(minutes=10)).strftime('%H:%M')  # already passed today: tomorrow
        self.assertGreater(admin.parse_until(past) - now, datetime.timedelta(hours=23))
        self.assertIsNone(admin.parse_until(None, None))
        utc_now = datetime.datetime.now(datetime.timezone.utc)
        target = (utc_now + datetime.timedelta(minutes=30)).strftime('%H:%M')
        for text in (f'{target} UTC', f'{target}Z', f'{target} utc'):
            end = admin.parse_until(text).astimezone(datetime.timezone.utc)
            self.assertEqual(end.strftime('%H:%M'), target)   # the clock time is read as UTC, whatever the Pi's zone
            self.assertTrue(datetime.timedelta(minutes=28) < end - utc_now <= datetime.timedelta(minutes=30))
        self.assertEqual(admin.parse_until(None, '10d') - now > datetime.timedelta(days=9), True)  # multi-day

    def test_weekdays_and_dates(self):
        utc_now = datetime.datetime.now(datetime.timezone.utc)
        for days_ahead in (2, 4, 6):
            target = utc_now + datetime.timedelta(days=days_ahead)
            for text in (f'{target:%A} 17:00 UTC', f'{target:%a} 17:00 UTC', f'{target:%Y-%m-%d} 17:00 UTC',
                         f'{target:%Y-%m-%d}T17:00Z'):
                end = admin.parse_until(text).astimezone(datetime.timezone.utc)
                self.assertEqual((end.date(), end.hour, end.minute), (target.date(), 17, 0), text)
        # today's weekday with a time that has passed means next week
        passed = (utc_now - datetime.timedelta(minutes=5))
        end = admin.parse_until(f'{passed:%A %H:%M} UTC').astimezone(datetime.timezone.utc)
        self.assertGreater(end - utc_now, datetime.timedelta(days=6, hours=23))
        for bad in (('soon', None), (None, 'perm'), (None, '40d'), ('Funday 17:00', None), ('2000-01-01T00:00', None)):
            with self.assertRaises(admin.AdminError):
                admin.parse_until(*bad)

    def test_votes_paused_and_countdown_query(self):
        result = admin.maintenance_command('on', 'cli', for_='1h', public_message='Back with new features! 🎉')
        self.assertTrue(result['votes_paused'])
        self.assertIn('countdown', result['message'])
        flag = json.loads(Path(config.MAINTENANCE_FILE).read_text())
        self.assertIn('until=', flag['page_query'])
        self.assertIn('message=Back+with+new+features', flag['page_query'])
        self.assertNotIn('"', flag['page_query'])  # stream.sh copies it with a plain text match
        votes_before = Vote.select().count()
        self.assertIsNone(process_chat_message(author(1), 'DE'))
        self.assertEqual(Vote.select().count(), votes_before)  # not counted, not stored
        admin.maintenance_command('off', 'cli')
        self.assertIsNotNone(process_chat_message(author(1), 'DE'))

    def test_keep_votes_and_plain_maintenance(self):
        admin.maintenance_command('on', 'cli', for_='30m', pause_votes=False)
        self.assertFalse(admin.maintenance_status()['votes_paused'])
        self.assertIn('paused=0', json.loads(Path(config.MAINTENANCE_FILE).read_text())['page_query'])
        self.assertIsNotNone(process_chat_message(author(1), 'DE'))
        admin.maintenance_command('on', 'cli')  # without a timer: banner, votes keep counting, no countdown
        status = admin.maintenance_status()
        self.assertTrue(status['maintenance'])
        self.assertFalse(status['votes_paused'])
        self.assertIsNone(status['until'])
        with self.assertRaisesRegex(admin.AdminError, 'end time'):
            admin.maintenance_command('on', 'cli', pause_votes=True)

    def test_ends_by_itself(self):
        admin.maintenance_command('on', 'cli', for_='1h')
        flag = json.loads(Path(config.MAINTENANCE_FILE).read_text())
        flag['until'] = (datetime.datetime.now().astimezone() - datetime.timedelta(seconds=1)).isoformat()
        Path(config.MAINTENANCE_FILE).write_text(json.dumps(flag))
        self.assertFalse(admin.votes_paused())
        self.assertFalse(Path(config.MAINTENANCE_FILE).exists())
        self.assertEqual(admin.recent_actions()[0]['actor'], 'timer')
        self.assertIsNotNone(process_chat_message(author(1), 'DE'))
