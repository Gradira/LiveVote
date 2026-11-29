"""
The two messages the backend sends to the LiveVoteWeb page (see web_socket.py).
"""
from playhouse.shortcuts import model_to_dict

from models import Event, Vote, to_dict
from models.country import rank_countries
from models.event import get_latest_events
from models.user import rank_users
from models.vote import get_latest_votes, get_recent_activity


def gen_status_report() -> dict:
    """Full state for (re)initialising a page."""
    return to_dict({
        'type': 'status',
        'country_ranking': rank_countries(),
        'user_ranking': rank_users(),
        'latest_votes': get_latest_votes(),
        'latest_events': get_latest_events(),
        'recent_activity': get_recent_activity(),  # [[unix_time, alpha2], ...], last 30 minutes
    })


def gen_vote_report(vote: Vote, events: list[Event] | None = None) -> dict:
    """Incremental update after a single vote, with the updated country totals and user stats nested in `vote`."""
    return to_dict({
        'type': 'update',
        'vote': model_to_dict(vote),
        'events': [model_to_dict(event) for event in events or []],
    })
