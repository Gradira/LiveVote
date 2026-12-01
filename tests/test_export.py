"""Run with: python -m unittest discover -s tests -v  (in-memory SQLite, no network)"""
import csv
import datetime
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ['DB_ENGINE'] = 'sqlite'
os.environ['SQLITE_PATH'] = ':memory:'
os.environ['LOG_FILE'] = os.path.join(tempfile.mkdtemp(), 'livevote.log')  # never the real log
# nor the real maintenance switch (on the Pi a running maintenance would pause every test vote)
os.environ['MAINTENANCE_FILE'] = os.path.join(tempfile.mkdtemp(), 'maintenance.flag')
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import export_stats  # noqa: E402
from game import Game, process_chat_message  # noqa: E402
from models import Vote  # noqa: E402


def vote(code, day, user=1, hour=12):
    a = SimpleNamespace(channelId=f'UC{user}', name=f'u{user}', channelUrl='', imageUrl='', isChatModerator=False)
    process_chat_message(a, code, datetime.datetime.fromisoformat(day) + datetime.timedelta(hours=hour))


def read(path):
    with open(path, newline='', encoding='utf-8') as f:
        rows = list(csv.reader(f))
    return rows[0], {r[1]: r for r in rows[1:]}


class ExportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.game = Game().__enter__()
        # Thu 2026-01-29 .. Tue 2026-03-03 (users 1..3 stay at level 0 -> 100 points per vote)
        vote('DE', '2026-01-29', 1); vote('DE', '2026-01-29', 2); vote('FR', '2026-01-29', 3)
        vote('FR', '2026-01-30', 1)
        vote('JP', '2026-02-01', 2)                      # Sunday: first day of the second week
        vote('DE', '2026-02-15', 3); vote('FR', '2026-02-15', 1, hour=23)
        vote('IT', '2026-03-02', 2)
        vote('IT', '2026-03-03', 2)                      # after --until: must not appear anywhere
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name)
        cls.written = export_stats.export(cls.out, until=datetime.date(2026, 3, 2))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()
        cls.game.__exit__(None, None, None)

    def names(self, kind):
        return sorted(p.name for p in (self.out / kind).glob('*.csv'))

    def test_files_and_periods(self):
        self.assertEqual(len(self.names('daily')), 33)  # 2026-01-29 .. 2026-03-02, empty days included
        self.assertEqual(self.names('daily')[0], '2026-01-29.csv')
        weekly = self.names('weekly')
        self.assertEqual(weekly[:2], ['2026-01-29_2026-01-31.csv', '2026-02-01_2026-02-07.csv'])  # Sun..Sat
        self.assertEqual(weekly[-1], '2026-02-22_2026-02-28.csv')  # week of 1-7 March not complete yet
        self.assertEqual(self.names('monthly'), ['2026-01-29_2026-01-31.csv', '2026-02-01_2026-02-28.csv'])
        self.assertEqual(self.names('yearly'), [])

    def test_daily_content(self):
        header, rows = read(self.out / 'daily' / '2026-01-29.csv')
        self.assertEqual(header, ['country', 'code', 'rank-point', 'total-point', 'day-point',
                                  'rank-vote', 'total-vote', 'day-vote'])
        self.assertGreater(len(rows), 240)  # all countries
        self.assertEqual(rows['DE'][2:], ['1', '200', '200', '1', '2', '2'])
        self.assertEqual(rows['FR'][2:], ['2', '100', '100', '2', '1', '1'])
        self.assertEqual(rows['JP'][2:5], ['3', '0', '0'])   # every country without points shares rank 3
        self.assertEqual(rows['AD'][2], '3')

    def test_totals_accumulate_and_ranks_tie(self):
        _, rows = read(self.out / 'daily' / '2026-02-15.csv')
        self.assertEqual(rows['DE'][3:5], ['300', '100'])    # total 300, that day 100
        self.assertEqual(rows['FR'][3:5], ['300', '100'])
        self.assertEqual((rows['DE'][2], rows['FR'][2]), ('1', '1'))  # equal totals share rank 1
        self.assertEqual(rows['JP'][2], '3')

    def test_weekly_and_monthly(self):
        header, rows = read(self.out / 'weekly' / '2026-02-01_2026-02-07.csv')
        self.assertEqual(header[4], 'week-point')
        self.assertEqual(rows['JP'][3:5], ['100', '100'])
        self.assertEqual(rows['DE'][3:5], ['200', '0'])      # total includes January, the week doesn't
        header, rows = read(self.out / 'monthly' / '2026-02-01_2026-02-28.csv')
        self.assertEqual(header[4], 'month-point')
        self.assertEqual(rows['FR'][3:8], ['300', '100', '1', '3', '1'])
        self.assertEqual(rows['IT'][3], '0')                 # March votes aren't in February's file

    def test_existing_files_are_kept(self):
        target = self.out / 'daily' / '2026-01-29.csv'
        target.write_text('kept')
        self.assertEqual(export_stats.export(self.out, until=datetime.date(2026, 3, 2)), [])
        self.assertEqual(target.read_text(), 'kept')
        export_stats.export(self.out, until=datetime.date(2026, 3, 2), rebuild=True)
        self.assertTrue(target.read_text().startswith('country,code'))

    def test_redacted_votes_are_excluded(self):
        Vote.update(redacted=True).where(Vote.country == 'JP').execute()
        try:
            with tempfile.TemporaryDirectory() as d:
                export_stats.export(Path(d), until=datetime.date(2026, 3, 2))
                _, rows = read(Path(d) / 'daily' / '2026-02-01.csv')
                self.assertEqual(rows['JP'][3], '0')
        finally:
            Vote.update(redacted=False).where(Vote.country == 'JP').execute()

    def test_upload_command(self):
        with mock.patch('shutil.which', return_value='/usr/bin/rclone'), \
             mock.patch('subprocess.run', return_value=SimpleNamespace(returncode=0, stderr='')) as run:
            self.assertTrue(export_stats.upload(self.out, 'gdrive:LiveVote Stats'))
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[:4], ['rclone', 'copy', str(self.out), 'gdrive:LiveVote Stats'])
        with mock.patch('shutil.which', return_value=None):
            self.assertFalse(export_stats.upload(self.out, 'gdrive:x'))  # no rclone: skipped, no crash


if __name__ == '__main__':
    unittest.main()
