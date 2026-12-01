"""
The LiveVote log: one searchable file for everything worth knowing when something goes wrong, shown (and searched) in
the admin panel. Every entry is one JSON line:

    {"t": "2026-12-01T16:40:12.345Z", "lvl": "warn", "src": "chat", "msg": "...", "data": {...}}

    t     UTC time with milliseconds
    lvl   info | warn | error
    src   system, chat, votes, stream, web, health, admin, discord (stream.sh writes "stream" lines itself)
    data  optional details (traceback, ids, numbers), shown when an entry is expanded in the panel

Entries also go to stdout, so `journalctl -u livevote-backend` keeps working. The file is rotated at LOG_MAX_MB into
LOG_FILE.1 ... LOG_FILE.<LOG_FILES - 1> (oldest dropped): the log never grows past LOG_MAX_MB * LOG_FILES.

Individual counted votes are NOT logged (they are in the database and the panel's "Latest votes"); a summary per minute
and every vote that was ignored (with the reason) are.
"""
import datetime
import json
import os
import threading
import traceback
from pathlib import Path

import config

LEVELS = ('info', 'warn', 'error')
_lock = threading.Lock()


def log_path() -> Path:
    path = Path(config.LOG_FILE)
    return path if path.is_absolute() else config.BASE_DIR / path


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def write(level: str, source: str, message: str, **data) -> dict:
    """Appends one entry (and prints it). Never raises: logging must not take the backend down."""
    entry = {'t': _now(), 'lvl': level if level in LEVELS else 'info', 'src': source, 'msg': str(message)}
    data = {k: v for k, v in data.items() if v is not None}
    if data:
        entry['data'] = data
    print(f'{entry["lvl"].upper():5} {source}: {message}', flush=True)
    if 'traceback' in data:
        print(data['traceback'], end='', flush=True)
    line = json.dumps(entry, ensure_ascii=False, separators=(',', ':'), default=str) + '\n'
    try:
        with _lock:
            path = log_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, 'a', encoding='utf-8') as f:
                f.write(line)
                size = f.tell()
            if size > config.LOG_MAX_MB * 1024 * 1024:
                _rotate(path)
    except OSError as e:
        print(f'(could not write the log file: {e})', flush=True)
    return entry


def _rotate(path: Path) -> None:
    keep = max(1, config.LOG_FILES)
    for i in range(keep - 1, 0, -1):
        older = path.with_name(f'{path.name}.{i}')
        newer = path if i == 1 else path.with_name(f'{path.name}.{i - 1}')
        if newer.exists():
            os.replace(newer, older)
    if keep == 1:
        path.unlink(missing_ok=True)


def info(source: str, message: str, **data) -> dict:
    return write('info', source, message, **data)


def warn(source: str, message: str, **data) -> dict:
    return write('warn', source, message, **data)


def error(source: str, message: str, exc: BaseException | None = None, **data) -> dict:
    if exc is not None:
        data['traceback'] = ''.join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    return write('error', source, message, **data)


# --- reading ---------------------------------------------------------------------------------------------------------

def _files() -> list[Path]:
    """Newest first."""
    path = log_path()
    return [p for p in [path] + [path.with_name(f'{path.name}.{i}') for i in range(1, max(1, config.LOG_FILES))]
            if p.exists()]


def _lines_newest_first():
    for path in _files():
        try:
            text = path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        yield from reversed(text.splitlines())


def _matches(entry: dict, words: list[str]) -> bool:
    if not words:
        return True
    haystack = ' '.join([entry.get('msg', ''), entry.get('src', ''),
                         json.dumps(entry.get('data', ''), ensure_ascii=False)]).lower()
    return all(w in haystack for w in words)


def search(query: str = '', level: str = '', source: str = '', before: str = '', limit: int = 200) -> dict:
    """
    Entries newest first. `query`: words that must all appear (message, source or details, any case). `level`: the
    minimum level ("warn" = warnings and errors). `source`: one source. `before`: only entries older than this time
    (the "t" of the last entry already shown, for paging). Returns {"entries": [...], "more": bool}.
    """
    limit = max(1, min(int(limit), 1000))
    words = str(query).lower().split()
    allowed = set(LEVELS[LEVELS.index(level):]) if level in LEVELS else set(LEVELS)
    level_marks = [f'"lvl":"{lv}"' for lv in allowed]
    source_mark = f'"src":"{source}"' if source else ''
    out = []
    for line in _lines_newest_first():
        # cheap text checks first: most lines are rejected without parsing JSON
        if before and line[6:30] >= before:
            continue
        if len(allowed) < len(LEVELS) and not any(m in line for m in level_marks):
            continue
        if source_mark and source_mark not in line:
            continue
        if words and not all(w in line.lower() for w in words):
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get('lvl') not in allowed or (source and entry.get('src') != source):
            continue
        if not _matches(entry, words):
            continue
        if len(out) == limit:
            return {'entries': out, 'more': True}
        out.append(entry)
    return {'entries': out, 'more': False}


def counts(hours: float = 24) -> dict:
    """Warnings and errors during the last `hours`, for the panel's summary line."""
    since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=hours)) \
        .isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    result = {'warn': 0, 'error': 0}
    for line in _lines_newest_first():
        if line[6:30] < since:
            break
        if '"lvl":"error"' in line:
            result['error'] += 1
        elif '"lvl":"warn"' in line:
            result['warn'] += 1
    return result
