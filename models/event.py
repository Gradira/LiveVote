from peewee import JOIN

from models import Country, CountryCache, Event, User


def get_latest_events(limit: int = 20) -> list[Event]:
    """Newest first (by id, see get_latest_votes), with user/country/cache joined (both are optional)."""
    return list(
        Event.select(Event, User, Country, CountryCache)
        .join(User, JOIN.LEFT_OUTER).switch(Event)
        .join(Country, JOIN.LEFT_OUTER).join(CountryCache, JOIN.LEFT_OUTER)
        .order_by(Event.event_id.desc())
        .limit(limit)
    )


def compute_power_milestones(old_value: float, new_value: float, base: int, minimum: int = 1) -> list[int]:
    """
    All powers of `base` (>= minimum) crossed when going from old_value to new_value.
    Example: (95, 1005, base=10) -> [100, 1000]
    """
    milestones: list[int] = []
    if new_value <= old_value:
        return milestones
    p = 0
    while base ** p <= old_value or base ** p < minimum:
        p += 1
    while base ** p <= new_value:
        milestones.append(base ** p)
        p += 1
    return milestones
