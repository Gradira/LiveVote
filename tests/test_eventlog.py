"""Tests for the log (eventlog.py), the chat summary and the health warnings."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ['DB_ENGINE'] = 'sqlite'
os.environ['SQLITE_PATH'] = ':memory:'
os.environ['LOG_FILE'] = os.path.join(tempfile.mkdtemp(), 'livevote.log')  # never the real log
# nor the real maintenance switch (on the Pi a running maintenance would pause every test vote)
os.environ['MAINTENANCE_FILE'] = os.path.join(tempfile.mkdtemp(), 'maintenance.flag')
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
import eventlog  # noqa: E402
import health  # noqa: E402
from web_socket import VoteStats  # noqa: E402


class LogTestCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        patcher = mock.patch.object(config, 'LOG_FILE', os.path.join(self.dir, 'livevote.log'))
        patcher.start()
        self.addCleanup(patcher.stop)
        self._print = mock.patch('builtins.print')
        self._print.start()
        self.addCleanup(self._print.stop)

    def messages(self, **kwargs):
        return [e['msg'] for e in eventlog.search(**kwargs)['entries']]


class EventLogTest(LogTestCase):
    def test_write_and_search(self):
        eventlog.info('chat', 'Connecting to the live chat of video abc')
        eventlog.warn('stream', 'Browser exited unexpectedly (killed by SIGSEGV)')
        eventlog.error('votes', 'Could not process the message', user='Zoë')
        eventlog.info('votes', 'Ignored vote by Max for DE: user is banned', user_id='UC123')

        self.assertEqual(self.messages()[0], 'Ignored vote by Max for DE: user is banned')  # newest first
        self.assertEqual(len(self.messages()), 4)
        self.assertEqual(self.messages(level='warn'),
                         ['Could not process the message', 'Browser exited unexpectedly (killed by SIGSEGV)'])
        self.assertEqual(self.messages(level='error'), ['Could not process the message'])
        self.assertEqual(self.messages(source='chat'), ['Connecting to the live chat of video abc'])
        self.assertEqual(self.messages(query='BROWSER sigsegv'), ['Browser exited unexpectedly (killed by SIGSEGV)'])
        self.assertEqual(self.messages(query='uc123'), ['Ignored vote by Max for DE: user is banned'])  # details
        self.assertEqual(self.messages(query='zoë'), ['Could not process the message'])
        self.assertEqual(self.messages(query='browser chat'), [])  # all words must match

    def test_traceback_is_kept(self):
        try:
            raise ValueError('boom')
        except ValueError as e:
            eventlog.error('system', 'Backend crashed', exc=e)
        entry = eventlog.search()['entries'][0]
        self.assertIn('ValueError: boom', entry['data']['traceback'])

    def test_paging(self):
        for i in range(5):
            with mock.patch.object(eventlog, '_now', return_value=f'2026-12-01T10:00:0{i}.000Z'):
                eventlog.info('system', f'entry {i}')
        first = eventlog.search(limit=2)
        self.assertEqual([e['msg'] for e in first['entries']], ['entry 4', 'entry 3'])
        self.assertTrue(first['more'])
        second = eventlog.search(limit=2, before=first['entries'][-1]['t'])
        self.assertEqual([e['msg'] for e in second['entries']], ['entry 2', 'entry 1'])
        last = eventlog.search(limit=2, before=second['entries'][-1]['t'])
        self.assertEqual([e['msg'] for e in last['entries']], ['entry 0'])
        self.assertFalse(last['more'])

    def test_rotation_keeps_the_size_bounded_and_stays_searchable(self):
        with mock.patch.object(config, 'LOG_MAX_MB', 0.001), mock.patch.object(config, 'LOG_FILES', 3):
            for i in range(200):
                eventlog.info('system', f'entry {i:03} ' + 'x' * 50)
            files = sorted(Path(self.dir).iterdir())
            self.assertEqual([f.name for f in files], ['livevote.log', 'livevote.log.1', 'livevote.log.2'])
            self.assertTrue(all(f.stat().st_size < 1200 for f in files))
            found = self.messages(limit=1000)
            self.assertTrue(found[0].startswith('entry 199'))
            self.assertEqual(found, sorted(found, reverse=True))  # newest first across files

    def test_lines_written_by_stream_sh_and_broken_lines(self):
        with open(config.LOG_FILE, 'a', encoding='utf-8') as f:
            f.write('{"t":"2026-12-01T10:00:00.000Z","lvl":"warn","src":"stream","msg":"ffmpeg: \\"x\\" back\\\\slash"}\n')
            f.write('not json at all\n{"t": broken\n')
        self.assertEqual(self.messages(source='stream'), ['ffmpeg: "x" back\\slash'])

    def test_counts(self):
        with mock.patch.object(eventlog, '_now', return_value='2020-01-01T00:00:00.000Z'):
            eventlog.error('system', 'long ago')
        eventlog.warn('chat', 'a')
        eventlog.warn('chat', 'b')
        eventlog.error('stream', 'c')
        eventlog.info('chat', 'd')
        self.assertEqual(eventlog.counts(24), {'warn': 2, 'error': 1})

    def test_unwritable_log_does_not_raise(self):
        with mock.patch.object(config, 'LOG_FILE', '/proc/nope/livevote.log'):
            eventlog.info('system', 'still fine')


class VoteStatsTest(unittest.TestCase):
    def test_summary(self):
        stats = VoteStats()
        self.assertIsNone(stats.summary())
        stats.messages = 12
        stats.counted.update(['DE', 'DE', 'US'])
        stats.ignored.update(['banned', 'banned'])
        self.assertEqual(stats.summary(),
                         'Last minute: 12 chat messages, 3 votes counted (DE 2, US 1), 2 ignored: user is banned')


class HealthTest(LogTestCase):
    def check(self, h, sample, now, temp=60.0, flags=()):
        with mock.patch.object(health, 'encoder_sample', return_value=sample), \
                mock.patch.object(health.time, 'time', return_value=now), \
                mock.patch.object(health, 'temperature', return_value=temp), \
                mock.patch.object(health, 'throttle_flags', return_value=list(flags)):
            return h.check()

    def test_warnings(self):
        h = health.Health(viewers=lambda: 7)
        self.check(h, None, 1000)                                       # stream not running yet
        self.check(h, (0, 0.0, 1060), 1060)                             # started
        latest = self.check(h, (1800, 60.0, 1120), 1120)                # 30 fps, 1.00x
        self.assertEqual((latest['fps'], latest['speed'], latest['viewers']), (30.0, 1.0, 7))
        self.check(h, (3300, 110.0, 1180), 1180, temp=82)               # 25 fps, 0.83x, hot
        self.check(h, (5100, 170.0, 1240), 1240, flags=['throttled'])  # keeps up again
        self.check(h, (5100, 170.0, 1240), 1300)                        # no progress any more: stopped
        log = [e['msg'] for e in reversed(eventlog.search()['entries'])]
        self.assertEqual(log[0], 'Stream encoder is stopped')
        self.assertTrue(log[1].startswith('Health: encoder stopped'))   # the first 15-minute line
        self.assertEqual(log[2:], [
            'Stream encoder is running again',
            'Stream encoder too slow: 0.83x real time (frames are dropped, viewers may buffer)',
            'Raspberry Pi is hot: 82 °C (throttles at 85 °C)',
            'Stream encoder keeps up again (1.00x)',
            'Temperature back to 60 °C',
            'Raspberry Pi is throttling: throttled',
            'Stream encoder stopped (no progress from ffmpeg): the stream is down or restarting',
            'Raspberry Pi no longer throttles',
        ])


class IgnoredVotesTest(unittest.TestCase):
    """process_chat_message reports why a vote didn't count."""

    @classmethod
    def setUpClass(cls):
        from game import Game
        cls.game = Game().__enter__()

    def test_reasons(self):
        import datetime
        from types import SimpleNamespace
        from game import process_chat_message
        from models import User
        author = SimpleNamespace(name='Spammer', channelId='UCspam', channelUrl='', imageUrl='', isChatModerator=False)
        reasons = []
        report = lambda: process_chat_message(author, 'DE', ignored=lambda r, c: reasons.append((r, c)))  # noqa: E731
        self.assertIsNotNone(report())
        User.update(blocked_until=datetime.datetime.now() + datetime.timedelta(days=1)).where(
            User.user_id == 'UCspam').execute()
        self.assertIsNone(report())
        with mock.patch.object(config, 'VOTE_COOLDOWN', 60):
            User.update(blocked_until=None).where(User.user_id == 'UCspam').execute()
            self.assertIsNone(report())
        with mock.patch('game.votes_paused', return_value=True):
            self.assertIsNone(report())
        self.assertIsNone(process_chat_message(author, 'hello', ignored=lambda r, c: reasons.append((r, c))))
        self.assertEqual(reasons, [('banned', 'DE'), ('cooldown', 'DE'), ('paused', 'DE')])


if __name__ == '__main__':
    unittest.main()
