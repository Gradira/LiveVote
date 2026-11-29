"""Deletes ALL LiveVote data (users, votes, events) and recreates empty tables. Asks for confirmation."""
import sys

import config
from models import db, ALL_MODELS

if __name__ == '__main__':
    target = config.SQLITE_PATH if config.DB_ENGINE == 'sqlite' else f'{config.DB_NAME}@{config.DB_HOST}'
    if '--yes' not in sys.argv:
        answer = input(f'This permanently deletes all votes, users and events in {config.DB_ENGINE} database '
                       f'"{target}". Type "reset" to continue: ')
        if answer.strip() != 'reset':
            print('Aborted.')
            sys.exit(1)
    db.connect()
    db.drop_tables(ALL_MODELS, safe=True)
    db.create_tables(ALL_MODELS)
    db.close()
    print('Database reset. Countries are re-seeded on the next backend start.')
