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
