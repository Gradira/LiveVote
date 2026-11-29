"""
Brings an existing database up to the current schema. Safe to run any number of times.

    python migrate.py

- creates missing tables
- adds the `user.blocked_until` column if an old schema lacks it
- MySQL only: widens country totals and milestones to BIGINT (INT overflows at 2.1 billion)
- MySQL only: converts database and tables to utf8mb4 (emoji usernames)
"""
from peewee import DateTimeField
from playhouse.migrate import MySQLMigrator, SqliteMigrator, migrate

import config
from models import db, ALL_MODELS, CountryCache, Event, User


def main() -> None:
    db.connect(reuse_if_open=True)
    migrator = MySQLMigrator(db) if config.DB_ENGINE == 'mysql' else SqliteMigrator(db)

    db.create_tables(ALL_MODELS, safe=True)

    user_columns = {c.name for c in db.get_columns(User._meta.table_name)}
    if 'blocked_until' not in user_columns:
        print('Adding user.blocked_until')
        migrate(migrator.add_column(User._meta.table_name, 'blocked_until', DateTimeField(null=True)))

    if config.DB_ENGINE == 'mysql':
        for model, columns in ((CountryCache, ('votes', 'points')), (Event, ('milestone',))):
            table = model._meta.table_name
            types = {c.name: c.data_type.lower() for c in db.get_columns(table)}
            for column in columns:
                if not types.get(column, '').startswith('bigint'):
                    print(f'Widening {table}.{column} to BIGINT')
                    db.execute_sql(f'ALTER TABLE `{table}` MODIFY `{column}` BIGINT NOT NULL'
                                   + (' DEFAULT 0' if model is CountryCache else ''))

        print('Converting to utf8mb4')
        db.execute_sql(f'ALTER DATABASE `{config.DB_NAME}` CHARACTER SET = utf8mb4 COLLATE = utf8mb4_unicode_ci')
        for model in ALL_MODELS:
            db.execute_sql(f'ALTER TABLE `{model._meta.table_name}` '
                           f'CONVERT TO CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci')

    db.close()
    print('Migration done.')


if __name__ == '__main__':
    main()
