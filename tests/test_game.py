"""
Run with:  python -m unittest discover -s tests -v
Uses an in-memory SQLite database; no MySQL or network needed.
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

from models import db, Country, CountryCache, User, Vote, Event  # noqa: E402
from models.event import compute_power_milestones  # noqa: E402
from models.user import AmbiguousUser, block_user, get_user, purge_user, rank_users  # noqa: E402
from models.settings import get_setting, set_setting  # noqa: E402
from cache import recalc_cache  # noqa: E402
import config  # noqa: E402
from game import Game, process_chat_message  # noqa: E402
from reports import gen_status_report  # noqa: E402
from vote_parser import parse_vote  # noqa: E402
from chat import ChatReader, message_text  # noqa: E402


def author(n: int = 1, name: str | None = None):
    return SimpleNamespace(channelId=f'UC{n}', name=name or f'User {n} 🇩🇪', channelUrl=f'https://yt/{n}',
                           imageUrl=f'https://img/{n}', isChatModerator=False)


class ParseVoteTest(unittest.TestCase):
    def test_message_starting_with_code_is_a_vote(self):
        # rule: the first two characters, whatever follows (validity of the code is checked by the caller)
        for msg, expected in [('DE', 'DE'), ('de', 'DE'), (' fr ', 'FR'), ('jp12', 'JP'), ('fr132', 'FR'),
                              ('sp1', 'SP'), ('DE lets go', 'DE'), ('de1', 'DE'), ('US!', 'US'),
                              ('Canada', 'CA'), ('no way', 'NO'), ('JP🇯🇵', 'JP'), ('it,', 'IT')]:
            self.assertEqual(parse_vote(msg), expected, msg)

    def test_flag_emojis(self):
        for msg, expected in [('🇩🇪', 'DE'), ('🇩🇪🇩🇪 !!', 'DE'), (' 🇯🇵 ', 'JP'), ('de 🇩🇪', 'DE'),
                              ('🇩🇪🇫🇷', None), ('🇩🇪 is great', None), ('🏳️', None)]:
            self.assertEqual(parse_vote(msg), expected, msg)

    def test_message_text_uses_real_emojis(self):
        # how pytchat delivers a lone flag: a shortcode in .message, the character only in .messageEx
        flag = SimpleNamespace(message=':flag-de:', messageEx=[{'id': '🇩🇪', 'txt': ':flag-de:'}])
        self.assertIsNone(parse_vote(flag.message))  # reading .message would miss the vote
        self.assertEqual(parse_vote(message_text(flag)), 'DE')
        # other emojis (standard or channel emojis) are dropped
        item = SimpleNamespace(message=':grinning_face:jp',
                               messageEx=[{'id': '😀', 'txt': ':grinning_face:'}, 'jp'])
        self.assertEqual(parse_vote(message_text(item)), 'JP')
        self.assertEqual(message_text(SimpleNamespace(message='FR')), 'FR')  # simulator items

    def test_not_votes(self):
        for msg in ['D', '', ' ', '1DE', '!de', 'éé', '😀', ':)']:
            self.assertIsNone(parse_vote(msg), msg)


class MilestoneTest(unittest.TestCase):
    def test_milestones(self):
        self.assertEqual(compute_power_milestones(0, 0.04, 10), [])
        self.assertEqual(compute_power_milestones(0.98, 1.02, 10), [1])
        self.assertEqual(compute_power_milestones(95, 1005, 10), [100, 1000])
        self.assertEqual(compute_power_milestones(0, 1500, 10, minimum=1000), [1000])
        self.assertEqual(compute_power_milestones(1000, 1100, 10, minimum=1000), [])
        self.assertEqual(compute_power_milestones(5, 5, 10), [])


class GameTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.game = Game().__enter__()  # creates tables, seeds countries

    @classmethod
    def tearDownClass(cls):
        cls.game.__exit__(None, None, None)

    def setUp(self):
        Vote.delete().execute()
        Event.delete().execute()
        User.delete().execute()
        CountryCache.update(votes=0, points=0).execute()

    def test_seeded_all_countries(self):
        self.assertGreater(Country.select().count(), 240)
        self.assertEqual(Country.get_by_id('DE').cache.alpha2, 'DE')

    def test_vote_updates_totals(self):
        report = process_chat_message(author(1), 'DE')
        self.assertEqual(report['type'], 'update')
        self.assertEqual(report['vote']['country']['cache'], {'alpha2': 'DE', 'votes': 1, 'points': 100})
        json.dumps(report)  # must be serialisable
        self.assertRegex(report['vote']['timestamp'], r'[+-]\d\d:\d\d$')  # explicit UTC offset for the browser
        user = User.get_by_id('UC1')
        self.assertAlmostEqual(user.leveling, 0.04)
        self.assertEqual(user.total_votes, 1)

    def test_non_votes_are_ignored(self):
        self.assertIsNone(process_chat_message(author(1), 'lol'))  # LO is not a country
        self.assertIsNone(process_chat_message(author(1), 'XX'))
        self.assertIsNone(process_chat_message(author(1), 'sp1'))  # SP is not a country (Spain is ES)
        self.assertEqual(Vote.select().count(), 0)

    def test_points_grow_with_level(self):
        User.create(user_id='UC1', username='a', channel_url='', image_url='', leveling=7.5)
        report = process_chat_message(author(1), 'fr')
        self.assertEqual(report['vote']['points'], 107)

    def test_user_level_and_country_milestones(self):
        User.create(user_id='UC1', username='a', channel_url='', image_url='', leveling=0.99)
        CountryCache.update(points=950).where(CountryCache.alpha2 == 'IT').execute()
        report = process_chat_message(author(1), 'IT')
        types = sorted((e['type'], e['milestone']) for e in report['events'])
        self.assertEqual(types, [('country_points', 1000), ('user_level_up', 1)])

    def test_blocked_user_votes_are_redacted(self):
        process_chat_message(author(1, name='Spammer'), 'DE')
        self.assertTrue(block_user(user_name='Spammer'))
        self.assertIsNone(process_chat_message(author(1, name='Spammer'), 'DE'))
        self.assertEqual(Vote.select().where(Vote.redacted == True).count(), 1)
        self.assertEqual(CountryCache.get_by_id('DE').votes, 1)

    def test_timed_block_and_unblock(self):
        process_chat_message(author(1, name='Temp'), 'DE')
        self.assertTrue(block_user(user_name='Temp', block_duration_seconds=3600))  # used to be ignored
        self.assertIsNotNone(User.get_by_id('UC1').blocked_until)
        self.assertTrue(block_user(user_name='Temp', block_duration_seconds=False))
        self.assertIsNone(User.get_by_id('UC1').blocked_until)

    def test_expired_block_is_lifted(self):
        process_chat_message(author(1), 'DE')
        User.update(blocked_until=datetime.datetime.now() - datetime.timedelta(seconds=1)).execute()
        self.assertEqual(len(rank_users()), 1)  # expired blocks no longer hide users from the ranking
        self.assertIsNotNone(process_chat_message(author(1), 'DE'))
        self.assertIsNone(User.get_by_id('UC1').blocked_until)

    def test_level_ups_are_exact(self):
        process_chat_message(author(1), 'DE')
        for n in range(2, 251):
            report = process_chat_message(author(1), 'DE')
            level = int(User.get_by_id('UC1').leveling)
            self.assertEqual(level, n // 25, f'after {n} votes')
            if n == 250:  # exactly on the 250th vote, not one later
                self.assertIn(('user_level_up', 10), [(e['type'], e['milestone']) for e in report['events']])

    def test_drifted_xp_is_repaired_on_start(self):
        User.create(user_id='UC1', username='a', channel_url='', image_url='', leveling=8.999999999999998)
        Game().__enter__()
        self.assertEqual(User.get_by_id('UC1').leveling, 9.0)

    def test_vote_cooldown(self):
        old = config.VOTE_COOLDOWN
        config.VOTE_COOLDOWN = 10
        try:
            t0 = datetime.datetime(2026, 1, 1, 12, 0, 0)
            self.assertIsNotNone(process_chat_message(author(1), 'DE', t0))
            self.assertIsNone(process_chat_message(author(1), 'DE', t0 + datetime.timedelta(seconds=5)))
            self.assertIsNotNone(process_chat_message(author(2), 'DE', t0 + datetime.timedelta(seconds=5)))
            self.assertIsNotNone(process_chat_message(author(1), 'DE', t0 + datetime.timedelta(seconds=11)))
            self.assertEqual(Vote.select().count(), 3)
        finally:
            config.VOTE_COOLDOWN = old

    def test_latest_ordered_by_id_not_clock(self):
        # end of daylight saving time: the second vote has an earlier local timestamp
        process_chat_message(author(1), 'DE', datetime.datetime(2026, 10, 25, 2, 50))
        process_chat_message(author(2), 'FR', datetime.datetime(2026, 10, 25, 2, 10))
        self.assertEqual(gen_status_report()['latest_votes'][0]['country']['alpha2'], 'FR')

    def test_status_report_query_count_is_constant(self):
        for i in range(25):
            process_chat_message(author(i), ['DE', 'FR', 'IT'][i % 3])
        User.update(leveling=0.99).execute()
        for i in range(25):
            process_chat_message(author(i), 'DE')  # creates level-up events
        queries = []
        original = db.execute_sql
        db.execute_sql = lambda sql, params=None, *a, **k: (queries.append(sql), original(sql, params, *a, **k))[1]
        try:
            report = gen_status_report()
        finally:
            db.execute_sql = original
        self.assertEqual(len(report['latest_votes']), 20)
        self.assertEqual(len(report['latest_events']), 20)
        self.assertLessEqual(len(queries), 6, queries)  # used to be 87 (lazy loading per vote/event)
        level_up = next(e for e in report['latest_events'] if e['type'] == 'user_level_up')
        self.assertIsNone(level_up['country'])
        self.assertEqual(level_up['user']['user_id'][:2], 'UC')

    def test_recent_activity(self):
        now = datetime.datetime.now()
        process_chat_message(author(1), 'DE', now - datetime.timedelta(minutes=45))  # outside the window
        process_chat_message(author(2), 'FR', now - datetime.timedelta(minutes=10))
        process_chat_message(author(3), 'JP', now - datetime.timedelta(minutes=1))
        Vote.update(redacted=True).where(Vote.country == 'FR').execute()
        process_chat_message(author(4), 'IT', now)
        recent = gen_status_report()['recent_activity']
        self.assertEqual([c for _, c in recent], ['JP', 'IT'])  # oldest first, no redacted, 30 min window
        self.assertAlmostEqual(recent[-1][0], now.timestamp(), delta=1)

    def test_purge_user(self):
        for _ in range(3):
            process_chat_message(author(1, name='Spammer'), 'DE')
        process_chat_message(author(2), 'DE')
        self.assertEqual(purge_user(get_user(user_name='Spammer')), 3)
        self.assertEqual(CountryCache.get_by_id('DE').votes, 1)
        self.assertEqual(User.get_by_id('UC1').leveling, 0)
        self.assertEqual([v['user']['user_id'] for v in gen_status_report()['latest_votes']], ['UC2'])

    def test_ambiguous_names(self):
        process_chat_message(author(1, name='Max'), 'DE')
        process_chat_message(author(2, name='Max'), 'DE')
        with self.assertRaises(AmbiguousUser):
            block_user(user_name='Max')
        self.assertTrue(block_user(user_name='UC2'))  # channel id works where a name is expected
        self.assertIsNone(User.get_by_id('UC1').blocked_until)
        self.assertIsNotNone(User.get_by_id('UC2').blocked_until)

    def test_rank_users_top_country(self):
        for msg in ['DE', 'DE', 'FR']:
            process_chat_message(author(1), msg)
        process_chat_message(author(2), 'JP')
        ranking = {u['user_id']: u['top_country'] for u in rank_users()}
        self.assertEqual(ranking, {'UC1': 'DE', 'UC2': 'JP'})

    def test_rank_users_survives_user_without_valid_votes(self):
        User.create(user_id='UC9', username='x', channel_url='', image_url='', leveling=5)
        self.assertIsNone(rank_users()[0]['top_country'])  # used to crash the whole status report

    def test_status_report(self):
        process_chat_message(author(1), 'DE')
        report = gen_status_report()
        json.dumps(report, ensure_ascii=False)
        self.assertEqual(report['country_ranking'][0]['alpha2'], 'DE')
        self.assertEqual(report['latest_votes'][0]['user']['user_id'], 'UC1')

    def test_recalc_cache(self):
        for msg in ['DE', 'DE', 'FR']:
            process_chat_message(author(1), msg)
        CountryCache.update(votes=0, points=0).execute()
        recalc_cache()
        self.assertEqual(CountryCache.get_by_id('DE').votes, 2)
        self.assertEqual(CountryCache.get_by_id('FR').points, 100)

    def test_vote_timestamp_default_is_not_frozen(self):
        self.assertTrue(callable(Vote.timestamp.default))

    def test_settings(self):
        self.assertIsNone(get_setting('missing'))
        set_setting('k', 'v1')
        set_setting('k', 'v2')
        self.assertEqual(get_setting('k'), 'v2')


class SimulatorTest(unittest.TestCase):
    def test_fake_viewers(self):
        import re
        from simulator import viewers
        authors = viewers()
        self.assertEqual(len({a.channelId for a in authors}), len(authors))
        for a in authors:
            self.assertLess(len(a.imageUrl), 255)  # MySQL image_url column is VARCHAR(255)
            self.assertIsNone(re.search(r'%(?![0-9A-F]{2})', a.imageUrl))  # no stray % in the data: URL


class ChatReaderTest(unittest.TestCase):
    def test_duplicate_messages_are_dropped(self):
        reader = ChatReader(None, None, video_id='x')
        reader._seen_order = __import__('collections').deque(maxlen=3)
        items = [SimpleNamespace(id=i) for i in 'abcab']
        self.assertEqual([reader._is_new(i) for i in items], [True, True, True, False, False])
        self.assertTrue(reader._is_new(SimpleNamespace(id='d')))  # evicts 'a'
        self.assertTrue(reader._is_new(SimpleNamespace(id='a')))
        self.assertTrue(reader._is_new(SimpleNamespace(message='no id')))


class WebsocketTest(unittest.TestCase):
    """End to end: a chat message in the queue arrives as an update at a connected WebSocket client."""

    @classmethod
    def setUpClass(cls):
        cls.game = Game().__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.game.__exit__(None, None, None)

    def test_end_to_end(self):
        import websockets
        from web_socket import WebsocketServer

        async def scenario():
            queue = asyncio.Queue()
            server = WebsocketServer(queue, host='127.0.0.1', port=0, status_interval=3600)
            async with server.serve() as srv:
                port = srv.sockets[0].getsockname()[1]
                consumer = asyncio.create_task(server.process_chat())
                async with websockets.connect(f'ws://127.0.0.1:{port}') as ws:
                    status = json.loads(await ws.recv())
                    self.assertEqual(status['type'], 'status')
                    queue.put_nowait(SimpleNamespace(author=author(5), message='lol'))  # not a vote
                    queue.put_nowait(SimpleNamespace(author=author(5), message='NO'))
                    update = json.loads(await asyncio.wait_for(ws.recv(), 5))
                    self.assertEqual(update['vote']['country']['alpha2'], 'NO')
                consumer.cancel()

        asyncio.run(scenario())


    def _run(self, scenario):
        import websockets
        from web_socket import WebsocketServer

        async def main():
            server = WebsocketServer(asyncio.Queue(), host='127.0.0.1', port=0, status_interval=3600, max_public=2)
            async with server.serve() as srv:
                await scenario(server, f"ws://127.0.0.1:{srv.sockets[0].getsockname()[1]}", websockets)
        asyncio.run(main())

    def test_status_is_shared_until_something_changes(self):
        import web_socket
        builds = []
        original = web_socket.gen_status_report
        web_socket.gen_status_report = lambda: (builds.append(1), original())[1]

        async def scenario(server, url, websockets):
            consumer = asyncio.create_task(server.process_chat())
            clients = [await websockets.connect(url) for _ in range(5)]
            for c in clients:
                self.assertEqual(json.loads(await c.recv())['type'], 'status')
            self.assertEqual(len(builds), 1)  # 5 connections, 1 build
            server.queue.put_nowait(SimpleNamespace(author=author(7), message='DE'))
            for c in clients:
                self.assertEqual(json.loads(await asyncio.wait_for(c.recv(), 5))['type'], 'update')
            late = await websockets.connect(url)
            status = json.loads(await late.recv())
            self.assertEqual(len(builds), 2)  # rebuilt after the vote...
            self.assertIn('UC7', [v['user']['user_id'] for v in status['latest_votes']])  # ...and includes it
            for c in clients + [late]:
                await c.close()
            consumer.cancel()
        try:
            self._run(scenario)
        finally:
            web_socket.gen_status_report = original

    def test_public_viewer_limit(self):
        async def scenario(server, url, websockets):
            public = {'CF-Connecting-IP': '203.0.113.7'}
            a = await websockets.connect(url, additional_headers=public)
            b = await websockets.connect(url, additional_headers=public)
            await a.recv(); await b.recv()
            c = await websockets.connect(url, additional_headers=public)  # third public viewer: limit is 2
            with self.assertRaises(websockets.ConnectionClosed) as closed:
                await asyncio.wait_for(c.recv(), 5)
            self.assertEqual(closed.exception.rcvd.code, 1013)
            local = await websockets.connect(url)  # the stream's own browser (no Cloudflare header) still gets in
            self.assertEqual(json.loads(await local.recv())['type'], 'status')
            self.assertEqual((len(server.public), len(server.clients)), (2, 3))
            await a.close()
            await asyncio.sleep(0.1)
            d = await websockets.connect(url, additional_headers=public)  # a free slot is usable again
            self.assertEqual(json.loads(await d.recv())['type'], 'status')
            for x in (b, local, d):
                await x.close()
        self._run(scenario)

    def test_oversized_client_message_is_rejected(self):
        async def scenario(server, url, websockets):
            ws = await websockets.connect(url)
            await ws.recv()
            await ws.send('x' * 10000)  # viewers never send; the server allows at most 4 KB
            with self.assertRaises(websockets.ConnectionClosed) as closed:
                await asyncio.wait_for(ws.recv(), 5)
            self.assertEqual(closed.exception.rcvd.code, 1009)  # "message too big"
            await asyncio.sleep(0.1)
            self.assertEqual(len(server.clients), 0)
        self._run(scenario)


if __name__ == '__main__':
    unittest.main()
