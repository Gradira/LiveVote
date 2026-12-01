"""
Statistics export: one CSV per country ranking and period, in the format of the "ChatVoteCombo Country" exports.

    exports/daily/2026-11-29.csv
    exports/weekly/2026-11-29_2026-12-05.csv     weeks run Sunday to Saturday
    exports/monthly/2026-11-01_2026-11-30.csv
    exports/yearly/2026-01-01_2026-12-31.csv

Columns (daily; weekly/monthly/yearly use week-/month-/year- instead of day-):
    country, code, rank-point, total-point, day-point, rank-vote, total-vote, day-vote
"total" is everything up to the end of the period, "day" only the period itself; ranks are by total, equal totals
share a rank. All countries, sorted by code. The first period of each kind starts at the first day with votes.

Only completed periods are written (yesterday and earlier), and only files that don't exist yet (--rebuild rewrites
all). Afterwards new files are uploaded with rclone if EXPORT_RCLONE_REMOTE is set (see README "Statistics export").

    python export_stats.py                  # normal run (systemd timer, nightly)
    python export_stats.py --rebuild        # rewrite every file
    python export_stats.py --until 2026-11-30 --no-upload
"""
import argparse
import csv
import datetime
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path

from peewee import fn

import config
import eventlog
from models import db, ALL_MODELS, Country, Vote

PERIOD_NAMES = {'daily': 'day', 'weekly': 'week', 'monthly': 'month', 'yearly': 'year'}


def load_daily_sums() -> dict[datetime.date, dict[str, list[int]]]:
    """{date: {alpha2: [points, votes]}} for all valid votes, by local calendar day."""
    day = fn.DATE(Vote.timestamp)
    rows = (Vote.select(day.alias('day'), Vote.country, fn.SUM(Vote.points), fn.SUM(Vote.vote_count))
            .where(Vote.redacted == False)
            .group_by(day, Vote.country)
            .tuples())
    sums: dict = defaultdict(dict)
    for d, alpha2, points, votes in rows:
        if isinstance(d, datetime.datetime):  # peewee may convert DATE() back into a datetime
            date = d.date()
        elif isinstance(d, datetime.date):
            date = d
        else:
            date = datetime.date.fromisoformat(str(d)[:10])
        sums[date][alpha2] = [int(points or 0), int(votes or 0)]
    return dict(sums)


def periods(first: datetime.date, until: datetime.date):
    """Yields (kind, start, end) for every completed period between the first day with votes and `until`."""
    d = first
    while d <= until:
        yield 'daily', d, d
        d += datetime.timedelta(days=1)

    # weeks: Sunday to Saturday (Python weekday: Monday=0 .. Sunday=6)
    start = first
    while True:
        end = start + datetime.timedelta(days=(5 - start.weekday()) % 7)
        if end > until:
            break
        yield 'weekly', start, end
        start = end + datetime.timedelta(days=1)

    start = first
    while True:
        nxt = (start.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
        end = nxt - datetime.timedelta(days=1)
        if end > until:
            break
        yield 'monthly', start, end
        start = nxt

    start = first
    while True:
        end = datetime.date(start.year, 12, 31)
        if end > until:
            break
        yield 'yearly', start, end
        start = datetime.date(start.year + 1, 1, 1)


def competition_ranks(values: dict[str, int]) -> dict[str, int]:
    """1 + number of countries with a strictly higher value (equal values share a rank)."""
    ordered = sorted(values.values(), reverse=True)
    first_index = {}
    for i, v in enumerate(ordered):
        first_index.setdefault(v, i + 1)
    return {k: first_index[v] for k, v in values.items()}


def build_rows(countries, sums, start, end):
    total_p, total_v, per_p, per_v = defaultdict(int), defaultdict(int), defaultdict(int), defaultdict(int)
    for date, by_country in sums.items():
        if date > end:
            continue
        for alpha2, (p, v) in by_country.items():
            total_p[alpha2] += p
            total_v[alpha2] += v
            if date >= start:
                per_p[alpha2] += p
                per_v[alpha2] += v
    codes = [c.alpha2 for c in countries]
    rank_p = competition_ranks({c: total_p[c] for c in codes})
    rank_v = competition_ranks({c: total_v[c] for c in codes})
    return [[c.name, c.alpha2, rank_p[c.alpha2], total_p[c.alpha2], per_p[c.alpha2],
             rank_v[c.alpha2], total_v[c.alpha2], per_v[c.alpha2]] for c in countries]


def file_name(kind: str, start: datetime.date, end: datetime.date) -> str:
    return f'{start.isoformat()}.csv' if kind == 'daily' else f'{start.isoformat()}_{end.isoformat()}.csv'


def export(out_dir: Path, until: datetime.date, rebuild: bool = False) -> list[Path]:
    sums = load_daily_sums()
    if not sums:
        print('No votes yet, nothing to export.')
        return []
    countries = list(Country.select().order_by(Country.alpha2))
    written = []
    for kind, start, end in periods(min(sums), until):
        path = out_dir / kind / file_name(kind, start, end)
        if path.exists() and not rebuild:
            continue
        p = PERIOD_NAMES[kind]
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp')
        with open(tmp, 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['country', 'code', 'rank-point', 'total-point', f'{p}-point',
                        'rank-vote', 'total-vote', f'{p}-vote'])
            w.writerows(build_rows(countries, sums, start, end))
        tmp.replace(path)  # never leave a half-written file for the upload
        written.append(path)
    eventlog.info('export', f'Statistics: exported {len(written)} file(s) to {out_dir}')
    return written


def upload(out_dir: Path, remote: str) -> bool:
    """Copies new/changed CSVs to the rclone remote (e.g. "gdrive:LiveVote Stats"). Existing files are skipped."""
    if not shutil.which('rclone'):
        eventlog.warn('export', 'Statistics: rclone is not installed, skipping the upload')
        return False
    result = subprocess.run(['rclone', 'copy', str(out_dir), remote, '--include', '*/*.csv', '--retries', '5'],
                            capture_output=True, text=True, timeout=1800)
    if result.returncode != 0:
        eventlog.warn('export', f'Statistics: upload to {remote} failed: {result.stderr.strip()[-500:]}')
        return False
    eventlog.info('export', f'Statistics: uploaded to {remote}')
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', default=config.EXPORT_DIR, help='output folder (default: EXPORT_DIR, "exports")')
    parser.add_argument('--until', type=datetime.date.fromisoformat,
                        default=datetime.date.today() - datetime.timedelta(days=1),
                        help='last day to include (default: yesterday, the last complete day)')
    parser.add_argument('--rebuild', action='store_true', help='rewrite existing files')
    parser.add_argument('--no-upload', action='store_true', help='only write the local files')
    args = parser.parse_args()

    out_dir = Path(args.out)
    db.connect(reuse_if_open=True)
    db.create_tables(ALL_MODELS, safe=True)  # the timer may run before the backend ever started
    try:
        export(out_dir, args.until, args.rebuild)
    finally:
        db.close()
    if config.EXPORT_RCLONE_REMOTE and not args.no_upload:
        return 0 if upload(out_dir, config.EXPORT_RCLONE_REMOTE) else 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
