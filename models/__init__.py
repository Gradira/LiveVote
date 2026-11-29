"""
Database connection and ORM models (peewee).

Tables:
    CountryCache  running vote/point totals per country (derived from Vote, see cache.recalc_cache)
    Country       static country info (ISO alpha-2/alpha-3, display name)
    User          YouTube chat authors with their XP ("leveling") and totals
    Vote          one row per accepted chat message
    Event         milestones (user level-ups, country point milestones)
    Setting       generic key/value store
"""
import datetime
import json
from typing import Any

from peewee import *
from playhouse.shortcuts import ReconnectMixin, model_to_dict as _model_to_dict

import config


class ReconnectMySQLDatabase(ReconnectMixin, MySQLDatabase):
    """MySQL closes idle connections (wait_timeout); reconnect transparently instead of crashing mid-stream."""


def _make_database() -> Database:
    if config.DB_ENGINE == 'sqlite':
        return SqliteDatabase(config.SQLITE_PATH, pragmas={
            'journal_mode': 'wal',  # readers don't block the writer
            'synchronous': 'normal',  # safe with WAL, far fewer fsyncs (SD cards!)
            'foreign_keys': 1,
            'cache_size': -16 * 1024,  # 16 MiB page cache
        })
    if config.DB_ENGINE == 'mysql':
        return ReconnectMySQLDatabase(
            config.DB_NAME,
            user=config.DB_USER,
            password=config.DB_PASSWD,
            host=config.DB_HOST,
            port=config.DB_PORT,
            charset='utf8mb4',  # usernames contain emojis
            use_unicode=True,
        )
    raise ValueError(f'Unsupported DB_ENGINE {config.DB_ENGINE!r} (use "mysql" or "sqlite")')


db = _make_database()


def to_dict(model: Model | dict | list | tuple) -> Any:
    """
    Recursively converts models (and containers of models) into JSON-serialisable values.
    Datetimes become ISO-8601 strings *with* UTC offset so the browser parses them unambiguously.
    """

    def convert(value: Any):
        if isinstance(value, datetime.datetime):
            return value.astimezone().isoformat()  # naive values are local time
        elif isinstance(value, dict):
            return {k: convert(v) for k, v in value.items()}
        elif isinstance(value, (list, tuple)):
            return [convert(v) for v in value]
        elif isinstance(value, Model):
            return convert(_model_to_dict(value, recurse=True))
        return value

    return convert(model)


class BaseModel(Model):
    class Meta:
        database = db
        table_settings = ['DEFAULT CHARSET=utf8mb4', 'COLLATE=utf8mb4_unicode_ci'] if config.DB_ENGINE == 'mysql' else []

    def __iter__(self):
        yield from to_dict(self).items()

    def to_json(self, *args, **kwargs):
        return json.dumps(dict(self), *args, **kwargs)


class Setting(BaseModel):
    key = CharField(primary_key=True)
    value = TextField()


class CountryCache(BaseModel):
    alpha2 = CharField(primary_key=True)
    votes = BigIntegerField(default=0)  # 64 bit: MySQL INT ends at 2.1 billion
    points = BigIntegerField(default=0)


class User(BaseModel):
    user_id = CharField(primary_key=True)  # YouTube channel id
    channel_url = CharField()
    username = CharField()
    image_url = CharField()
    # Kept as CharField for compatibility with existing MySQL schemas (column is VARCHAR there).
    is_mod = CharField(default=False)

    leveling = FloatField(default=0)  # XP, the integer part is the displayed level
    total_votes = FloatField(default=0)
    total_points = FloatField(default=0)
    blocked_until = DateTimeField(default=None, null=True)
    latest_vote = DateTimeField(default=None, null=True)


class Country(BaseModel):
    alpha2 = CharField(primary_key=True)
    alpha3 = CharField(unique=True)
    name = CharField()
    cache = ForeignKeyField(CountryCache, backref='countries', on_delete='CASCADE', unique=True)


class Event(BaseModel):
    event_id = AutoField()
    type = CharField()  # "user_level_up" | "country_points" | "country_votes"
    user = ForeignKeyField(User, null=True, backref="events")
    country = ForeignKeyField(Country, null=True, backref="events", on_delete="CASCADE")
    milestone = BigIntegerField()  # country milestones pass 2^31 at 10 billion points
    timestamp = DateTimeField(default=datetime.datetime.now)


class Vote(BaseModel):
    vote_id = AutoField()
    user = ForeignKeyField(User, backref="votes")
    country = ForeignKeyField(Country, backref="votes", on_delete="CASCADE")
    vote_count = IntegerField(default=1)
    points = IntegerField(default=0)
    xp_gain = FloatField(default=0.04)
    redacted = BooleanField(default=False)
    timestamp = DateTimeField(default=datetime.datetime.now)  # callable, not a frozen import-time value

    class Meta:
        indexes = (
            (('user', 'country', 'timestamp'), False),
        )


ALL_MODELS = [Setting, CountryCache, Country, User, Event, Vote]
