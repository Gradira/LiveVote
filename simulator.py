"""
Fake chat votes for testing the page and stream performance without YouTube (main.py --simulate N).
"""
import asyncio
import colorsys
import random
from types import SimpleNamespace
from urllib.parse import quote

# common countries, the first ones more often (weight 1/rank)
COUNTRIES = ['DE', 'US', 'FR', 'GB', 'JP', 'BR', 'IN', 'IT', 'ES', 'CA', 'PL', 'NL', 'SE', 'TR', 'MX', 'AU', 'KR',
             'AR', 'UA', 'NO', 'AT', 'CH', 'BE', 'FI', 'ZA', 'EG', 'NG', 'ID', 'PH', 'VN', 'TH', 'CN', 'RU', 'PT']
WEIGHTS = [1 / (i + 1) for i in range(len(COUNTRIES))]
VIEWERS = 40


def avatar(i: int) -> str:
    """
    Generated locally (no network): coloured circle with the viewer number, as a data: URL. Kept below 255
    characters, the length of the image_url column in MySQL.
    """
    r, g, b = (round(v * 255) for v in colorsys.hls_to_rgb(i * 47 % 360 / 360, 0.45, 0.65))
    svg = (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'><circle cx='32' cy='32' r='32' "
           f"fill='#{r:02x}{g:02x}{b:02x}'/><text x='32' y='43' font-size='28' text-anchor='middle' "
           f"fill='white'>{i}</text></svg>")
    return 'data:image/svg+xml,' + quote(svg, safe="/:=' ")


def viewers() -> list[SimpleNamespace]:
    """Fake pytchat authors."""
    return [SimpleNamespace(channelId=f'SIM{i:03d}', name=f'Simulated viewer {i}', channelUrl='',
                            imageUrl=avatar(i), isChatModerator=False)
            for i in range(VIEWERS)]


async def simulate_chat(queue: asyncio.Queue, votes_per_second: float) -> None:
    """Puts fake chat items (like pytchat's) into the queue, at random intervals averaging `votes_per_second`."""
    authors = viewers()
    print(f'Simulating {votes_per_second} votes/s')
    while True:
        await asyncio.sleep(random.expovariate(votes_per_second))
        code = random.choices(COUNTRIES, WEIGHTS)[0]
        queue.put_nowait(SimpleNamespace(author=random.choice(authors), message=random.choice([code, code.lower()])))
