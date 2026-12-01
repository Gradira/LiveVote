"""
Central configuration, read once from the environment / `.env` file.

See `.env.example` for every supported key.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / '.env')


def _get(key: str, default: str | None = None) -> str | None:
    value = os.environ.get(key)
    return value if value not in (None, '') else default


# --- Database -------------------------------------------------------------
# 'mysql' (MySQL / MariaDB) or 'sqlite'. SQLite needs no server and is the
# lightest option on a Raspberry Pi; MySQL is the original setup.
DB_ENGINE = (_get('DB_ENGINE', 'mysql' if _get('DB_HOST') else 'sqlite')).lower()
DB_NAME = _get('DB_NAME', 'livevote')
DB_USER = _get('DB_USER')
DB_PASSWD = _get('DB_PASSWD')
DB_HOST = _get('DB_HOST', 'localhost')
DB_PORT = int(_get('DB_PORT', '3306'))
SQLITE_PATH = _get('SQLITE_PATH', str(BASE_DIR / 'livevote.db'))

# --- YouTube --------------------------------------------------------------
YT_VIDEO_ID = _get('YT_VIDEO_ID')  # id of the livestream whose chat is read
# Alternatively your channel ("UC..." id or "@handle"): the current live stream is looked up automatically, so a new
# broadcast (e.g. after the encoder reconnected) is followed without editing .env. Takes precedence over YT_VIDEO_ID.
YT_CHANNEL = _get('YT_CHANNEL')

# --- Game -----------------------------------------------------------------
VOTE_COOLDOWN = float(_get('VOTE_COOLDOWN', '0'))  # min. seconds between counted votes of one user (0 = off)

# --- WebSocket server (talks to the LiveVoteWeb page) ----------------------
WS_HOST = _get('WS_HOST', '127.0.0.1')
WS_PORT = int(_get('WS_PORT', '6789'))
STATUS_INTERVAL = float(_get('STATUS_INTERVAL', '60'))  # seconds between full resyncs
# --- Statistics export (export_stats.py) -----------------------------------
EXPORT_DIR = _get('EXPORT_DIR', str(BASE_DIR / 'exports'))
EXPORT_RCLONE_REMOTE = _get('EXPORT_RCLONE_REMOTE')  # e.g. "gdrive:LiveVote Stats"; empty = local files only

# Public viewers through the Cloudflare tunnel at most; the stream's own browser is always let in.
MAX_PUBLIC_VIEWERS = int(_get('MAX_PUBLIC_VIEWERS', '1000'))

# --- Admin tools (admin.py: livevote-admin CLI, Discord bot, admin panel) ----
# Admin panel logins, "name:token" pairs separated by commas; create a token with `livevote-admin new-token`.
# The name shows up in the audit log. Empty = the admin panel can't log in (CLI and bot still work).
ADMIN_TOKENS = _get('ADMIN_TOKENS', '')
# The log shown in the admin panel (eventlog.py), shared with stream.sh (same .env key). Rotated at LOG_MAX_MB, at most
# LOG_FILES files are kept (5 x 5 MB: months of normal operation).
LOG_FILE = _get('LOG_FILE', 'logs/livevote.log')
LOG_MAX_MB = float(_get('LOG_MAX_MB', '5'))
LOG_FILES = int(_get('LOG_FILES', '5'))
ADMIN_LOG = _get('ADMIN_LOG', 'admin.log')                    # audit log, one JSON line per action
MAINTENANCE_FILE = _get('MAINTENANCE_FILE', 'maintenance.flag')  # must match stream.sh (same .env key)
PAGE_OVERRIDE_FILE = _get('PAGE_OVERRIDE_FILE', 'page.override')   # stream.sh shows this local URL instead (stress test)
PAGE_URL = _get('PAGE_URL', 'http://127.0.0.1:8080/')             # the page stream.sh shows (same .env key)
# Discord bot (optional, runs inside the backend): bot token, the user ids allowed to use it, and the server whose
# slash commands should appear at once (without it, Discord takes up to an hour to show new commands everywhere).
DISCORD_TOKEN = _get('DISCORD_TOKEN')
DISCORD_ADMIN_IDS = {int(x) for x in (_get('DISCORD_ADMIN_IDS', '') or '').replace(' ', '').split(',') if x.isdigit()}
DISCORD_GUILD_ID = int(_get('DISCORD_GUILD_ID', '0') or 0)
DISCORD_LOG_CHANNEL_ID = int(_get('DISCORD_LOG_CHANNEL_ID', '0') or 0)  # optional: post every admin action here
