from typing import Literal

import pycountry

from models import Country, CountryCache
from models.country_names import COUNTRY_NAMES


def display_name(country) -> str:
    """Common short name of a pycountry entry ("Russia" instead of "Russian Federation")."""
    return COUNTRY_NAMES.get(country.alpha_2) or getattr(country, 'common_name', None) or country.name


def seed_countries() -> int:
    """
    Makes sure every ISO 3166 country exists in the database. Only missing countries are processed, so this is
    instant on every start after the first one. Returns the number of countries created.
    """
    existing = {c.alpha2 for c in Country.select(Country.alpha2)}
    missing = [c for c in pycountry.countries if c.alpha_2 not in existing]
    if not missing:
        return 0

    existing_caches = {cc.alpha2 for cc in CountryCache.select(CountryCache.alpha2)}
    with Country._meta.database.atomic():
        for c in missing:
            if c.alpha_2 not in existing_caches:
                CountryCache.create(alpha2=c.alpha_2, votes=0, points=0)
            Country.create(alpha2=c.alpha_2, alpha3=c.alpha_3, name=display_name(c), cache=c.alpha_2)
    return len(missing)


def rank_countries(by: Literal['points', 'votes'] = 'points') -> list[Country]:
    other = 'votes' if by == 'points' else 'points'
    return list(
        Country.select(Country, CountryCache)
        .join(CountryCache)
        .order_by(getattr(CountryCache, by).desc(), getattr(CountryCache, other).desc(), Country.alpha2)
    )
