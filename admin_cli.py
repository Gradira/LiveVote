"""
livevote-admin: command line admin tool (run it on the machine with the backend, e.g. the Pi).

    livevote-admin status                       stream/maintenance state, votes, viewers
    livevote-admin maintenance on|off|status    stream maintenance mode (fallback picture instead of the page)
    livevote-admin maintenance on --for 2h --message "Back with new features!"
                                                scheduled: countdown on the stream, votes paused, ends by itself
                                                (or --until "Saturday 17:00 UTC"; --keep-votes to keep counting)
    livevote-admin find <name or channel id>    search users
    livevote-admin latest [N]                   the N newest votes (also uncounted ones of banned users)
    livevote-admin ban <user> [duration]        e.g. ban "Some Name" 7d --purge --reason spam  (no duration: permanent)
    livevote-admin unban <user>
    livevote-admin purge <user>                 remove the effect of all votes the user cast so far
    livevote-admin banned                       currently banned users
    livevote-admin log [N]                      the N newest admin actions (who did what)
    livevote-admin new-token <name>             a login for the admin panel (add the printed line to .env)
    livevote-admin stress on [2,5,10,20,40] [--step 180]   offline stress test on the stream; stress off / status

<user> is a display name, a channel id (UC...) or a channel URL. Durations: 30m, 2h, 7d, 1w, perm.

While the backend runs, commands go through its admin API, so the stream shows changes at once. When it doesn't run,
they're applied to the database directly (the stream shows them after the next start); maintenance works either way.
"""
import argparse
import json
import sys

import admin
import config

RESET, BOLD, DIM, RED, GREEN, YELLOW = ('\033[0m', '\033[1m', '\033[2m', '\033[31m', '\033[32m', '\033[33m') \
    if sys.stdout.isatty() else ('',) * 6


class Backend:
    """The running backend's admin API, or None when it can't be reached."""

    def __init__(self, ws):
        self.ws = ws
        self.next_id = 0

    @classmethod
    def connect(cls):
        from admin_api import CLI_TOKEN_FILE
        try:
            token = CLI_TOKEN_FILE.read_text().strip()
        except OSError:
            return None
        try:
            from websockets.sync.client import connect
            host = '127.0.0.1' if config.WS_HOST in ('0.0.0.0', '') else config.WS_HOST
            ws = connect(f'ws://{host}:{config.WS_PORT}/admin/ws', open_timeout=3, close_timeout=1)
            ws.send(json.dumps({'auth': token}))
            reply = json.loads(ws.recv(timeout=5))
        except Exception:
            return None  # backend not running (or an old token from before its restart)
        return cls(ws) if reply.get('ok') else None

    def call(self, cmd: str, **params):
        self.next_id += 1
        self.ws.send(json.dumps({'id': self.next_id, 'cmd': cmd, **params}))
        reply = json.loads(self.ws.recv(timeout=30))
        if not reply.get('ok'):
            raise admin.AdminError(reply.get('error', 'failed'))
        return reply['result']


def direct(cmd: str, **p):
    """The same commands without the backend: straight to the database / maintenance file."""
    from models import db
    from admin_api import latest_votes, status_summary
    actor = 'cli'  # deliberately not the system user name: the log is shown in the panel and on Discord
    db.connect(reuse_if_open=True)
    if cmd == 'status':
        return status_summary(None)
    if cmd == 'search':
        return admin.find_users(p['query'])
    if cmd == 'latest':
        return latest_votes(p['limit'])
    if cmd == 'banned':
        return admin.banned_users()
    if cmd == 'log':
        return admin.recent_actions(p['limit'])
    if cmd == 'ban':
        return admin.ban(p['user'], p['duration'], p['purge'], p['reason'], actor)
    if cmd == 'unban':
        return admin.unban(p['user'], actor)
    if cmd == 'purge':
        return admin.purge(p['user'], actor)
    if cmd == 'maintenance':
        return admin.maintenance_command(p['state'], actor, p.get('reason') or '', p.get('until'), p.get('for'),
                                         p.get('message') or '', p.get('pause_votes'))
    raise admin.AdminError(f'unknown command {cmd}')


# --- output ----------------------------------------------------------------------------------------------------------

def user_line(u: dict) -> str:
    if u['banned']:
        state = f'{RED}BANNED {"permanently" if u["permanent"] else "until " + u["banned_until"][:16]}{RESET}'
    else:
        state = ''
    return (f'{BOLD}{u["username"]}{RESET}  {DIM}{u["user_id"]}{RESET}  '
            f'Lv {u["level"]}, {u["votes"]} votes  {state}').rstrip()


def maintenance_line(m: dict) -> str:
    if not m['maintenance']:
        return f'Maintenance: {GREEN}off{RESET}'
    line = f'Maintenance: {YELLOW}ON{RESET} since {m.get("since")} by {m.get("by")}'
    if m.get('until'):
        left = m.get('seconds_left') or 0
        days = f'{left // 86400} d ' if left >= 86400 else ''
        line += f', ends {m["until"][:16].replace("T", " ")} (in {days}{left % 86400 // 3600} h {left % 3600 // 60} min)'
    line += ', votes paused' if m.get('votes_paused') else ', votes counting'
    if m.get('public_message'):
        line += f'\n  shown on stream: {m["public_message"]}'
    return line


def show(cmd: str, result) -> None:
    if isinstance(result, dict) and 'message' in result:
        print(f'{GREEN}{result["message"]}{RESET}')
        if 'username' in result:
            print('  ' + user_line(result))
        return
    if cmd == 'status':
        m = result
        print(maintenance_line(m))
        print(f'Counted votes: {m["votes"]}, users: {m["users"]}, banned: {m["banned"]}')
        if m.get('viewers_local') is not None:
            print(f'Viewers: {m["viewers_local"]} local (stream), {m["viewers_public"]} public')
    elif cmd == 'maintenance':
        print(maintenance_line(result))
    elif cmd in ('search', 'banned'):
        if not result:
            print('No users found.' if cmd == 'search' else 'Nobody is banned.')
        for u in result:
            print(user_line(u))
    elif cmd == 'latest':
        for v in result:
            mark = '' if v['counted'] else f'  {RED}(not counted){RESET}'
            print(f'{DIM}{v["time"][11:]}{RESET}  {v["country"]}  {v["user"]["username"]}  '
                  f'{DIM}{v["user"]["user_id"]}{RESET}{mark}')
    elif cmd == 'log':
        if not result:
            print('No admin actions yet.')
        for e in result:
            details = ', '.join(f'{k}={v}' for k, v in e.items() if k not in ('time', 'actor', 'action') and v)
            print(f'{DIM}{e["time"]}{RESET}  {e["actor"]}  {BOLD}{e["action"]}{RESET}  {details}')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog='livevote-admin', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--json', action='store_true', help='print raw JSON')
    sub = parser.add_subparsers(dest='cmd', required=True, metavar='command')
    sub.add_parser('status', help='stream/maintenance state, votes, viewers')
    m = sub.add_parser('maintenance', help='stream maintenance mode')
    m.add_argument('state', choices=['on', 'off', 'status'])
    m.add_argument('--reason', default='', help='kept in the admin log')
    when = m.add_mutually_exclusive_group()
    when.add_argument('--for', dest='for_', metavar='DURATION', help='scheduled maintenance: 30m, 2h, 1d')
    when.add_argument('--until', metavar='TIME',
                      help='scheduled maintenance until a fixed time: "17:00 UTC", "Saturday 17:00 UTC", '
                           '"2026-12-05 17:00 UTC" (without UTC: Pi time); at most 31 days')
    m.add_argument('--message', default='', help='shown on the countdown page')
    m.add_argument('--keep-votes', action='store_true', help='keep counting votes during a scheduled maintenance')
    f = sub.add_parser('find', help='search users')
    f.add_argument('query')
    lt = sub.add_parser('latest', help='newest votes')
    lt.add_argument('limit', nargs='?', type=int, default=20)
    b = sub.add_parser('ban', help='ban a user')
    b.add_argument('user')
    b.add_argument('duration', nargs='?', default=None, help='30m, 2h, 7d, 1w, perm (default: permanent)')
    b.add_argument('--purge', action='store_true', help='also remove the votes they cast so far')
    b.add_argument('--reason', default='')
    for name, text in (('unban', 'lift a ban'), ('purge', 'remove all votes of a user so far')):
        sub.add_parser(name, help=text).add_argument('user')
    sub.add_parser('banned', help='currently banned users')
    lg = sub.add_parser('log', help='newest admin actions')
    lg.add_argument('limit', nargs='?', type=int, default=30)
    st = sub.add_parser('stress', help='offline busy-chat stress test on the stream')
    st.add_argument('state', choices=['on', 'off', 'status'])
    st.add_argument('rates', nargs='?', default=','.join(map(str, admin.STRESS_RATES)),
                    help='votes per second per stage, e.g. 2,5,10,20,40')
    st.add_argument('--step', type=int, default=180, help='seconds per stage (default 180)')
    st.add_argument('--warmup', type=int, default=600, help='seconds of history played instantly (default 600)')
    t = sub.add_parser('new-token', help='create an admin panel login')
    t.add_argument('name')
    args = parser.parse_args(argv)

    if args.cmd == 'new-token':
        if not args.name.replace('-', '').replace('_', '').isalnum():
            print('Use a simple name (letters, digits, - and _).', file=sys.stderr)
            return 2
        print(f'Add this to ADMIN_TOKENS in .env (comma-separated with existing ones) and restart the backend:\n'
              f'  {args.name}:{admin.new_token()}\n'
              f'The part after the colon is the password for the admin panel. Keep it secret.')
        return 0

    if args.cmd == 'stress':  # a local file switch for stream.sh, like maintenance: no backend needed
        try:
            if args.state == 'status':
                s = admin.stress_status()
                print(f'Stress test: {YELLOW}ON{RESET}  {s["url"]}' if s['stress'] else f'Stress test: {GREEN}off{RESET}')
            else:
                rates = [float(r) for r in args.rates.split(',') if r.strip()]
                result = admin.set_stress(args.state == 'on', rates, args.step, args.warmup, actor='cli')
                print(f'{GREEN}{result["message"]}{RESET}')
        except (admin.AdminError, ValueError) as e:
            print(f'{RED}{e}{RESET}', file=sys.stderr)
            return 1
        return 0

    cmd = {'find': 'search'}.get(args.cmd, args.cmd)
    params = {'search': lambda: {'query': args.query}, 'latest': lambda: {'limit': args.limit},
              'log': lambda: {'limit': args.limit}, 'unban': lambda: {'user': args.user},
              'purge': lambda: {'user': args.user},
              'ban': lambda: {'user': args.user, 'duration': args.duration, 'purge': args.purge, 'reason': args.reason},
              'maintenance': lambda: {'state': args.state, 'reason': args.reason, 'until': args.until, 'for': args.for_,
                                      'message': args.message,
                                      'pause_votes': False if args.keep_votes else None}}.get(cmd, dict)()
    try:
        admin.parse_duration(params.get('duration'))  # fail early, before connecting anywhere
        backend = Backend.connect()
        if backend:
            result = backend.call(cmd, **params)
        else:
            if cmd in ('ban', 'unban', 'purge'):
                print(f'{DIM}(backend not running: applied to the database directly){RESET}')
            result = direct(cmd, **params)
    except admin.AdminError as e:
        print(f'{RED}{e}{RESET}', file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        show(cmd, result)
    return 0


if __name__ == '__main__':
    sys.exit(main())
