# LiveVote

A 24/7 YouTube livestream where viewers vote for countries through the live chat. Typing a country code such as `DE`
in the chat gives that country points; the stream shows a live leaderboard of all 249 countries, a world map shaded by
points, top users, the latest votes and milestone events.

The project has two parts:

| Repository | Role |
|---|---|
| **LiveVote** (this folder) | Python backend: reads the YouTube chat, stores votes in a database, pushes updates over a WebSocket. It also holds the streaming scripts. |
| **LiveVoteWeb** (sibling folder `../LiveVoteWeb`) | Static web page (HTML/CSS/JS) that displays the game. It is rendered in a browser and captured as the video of the stream. |

## How it works

```
 YouTube live chat
        │  pytchat (polling, background thread)
        ▼
 ┌──────────────── LiveVote backend (main.py) ────────────────┐
 │ chat.py ─► queue ─► game.py: parse vote, update totals,    │
 │                     create milestone events ──► database   │
 │ web_socket.py: ws://127.0.0.1:6789                         │
 │   "status" (full state, on connect + every 60 s)           │
 │   "update" (one vote + its events)                         │
 └──────────────────────────────┬─────────────────────────────┘
                                ▼
 LiveVoteWeb page (http://127.0.0.1:8080, served by server.sh)
                                │ shown by Chromium in kiosk mode on a virtual
                                ▼ screen (Xvfb), all started by stream.sh
 ffmpeg: grab screen + music.mp3 ─► H.264/AAC ─► RTMP ─► YouTube
```

The stream reads its own chat: viewers watch the page, vote in the chat, and see the result a few seconds later.

### Game rules

- **Vote:** any chat message that *starts* with a valid 2-letter ISO country code votes for that country,
  in any case, whatever follows: `DE`, `de`, `jp12`, `fr132`, `DE lets go`. Viewers often append characters,
  e.g. to send the same vote several times in a row. Two letters that aren't a country code (`sp1`,
  `lol`) are ignored. Note this also counts ordinary chat: "no way" votes for Norway, "Canada" for CA.
- **Flag votes:** a message that is just a flag emoji (or the same flag repeated) votes for that country: `🇩🇪`,
  `🇯🇵🇯🇵!`. Two different flags are ambiguous and don't count.
- **Anti-spam (optional):** with `VOTE_COOLDOWN=5`, a user's votes count at most once every 5 seconds.
- **Points:** each vote is worth `100 + level` points for the country.
- **XP / level:** every vote gives the voter 0.04 XP (`leveling`); the integer part is the level (25 votes = level 1).
- **Events:** a user reaching level 1, 10, 100, … and a country reaching 1,000, 10,000, … points create an event
  that appears in "Latest Events".
- **Blocking:** votes of blocked users are stored but marked `redacted` and don't count.

### Code map

| File | Purpose |
|---|---|
| `main.py` | Entry point: starts the chat reader, WebSocket server and admin console |
| `config.py` | All settings, read from `.env` |
| `chat.py` | YouTube chat reader (pytchat on a background thread). `python chat.py <video id>` prints a chat |
| `vote_parser.py` | Turns a chat message into a country code (`parse_vote`: 2 letters + anything, or flag emoji) |
| `game.py` | Game rules: `Game` (database setup), `process_chat_message`, `register_vote` (cooldown, points, XP) |
| `reports.py` | The JSON sent to the page: `gen_status_report`, `gen_vote_report` |
| `simulator.py` | Fake chat for `--simulate` (weighted countries, generated avatars) |
| `web_socket.py` | WebSocket server and broadcasting |
| `export_stats.py` | Nightly CSV statistics export + Google Drive upload |
| `cli.py` | Admin console (`status`, `block`, `unblock`, `quit`) |
| `cache.py` | Rebuilds the per-country totals (`CountryCache`) from all votes, run on every start |
| `models/` | Database models (peewee) and queries |
| `migrate.py` | Upgrades an existing database (idempotent) |
| `reset_db.py` | Deletes all data (asks for confirmation) |
| `stream.sh` | Xvfb + Chromium + ffmpeg → YouTube |
| `install_pi.sh`, `deploy/` | Raspberry Pi setup and systemd services |
| `requirements.txt` / `requirements.lock` | allowed dependency ranges / exact tested versions (the Pi installs from the lock file) |
| `tests/` | Unit and end-to-end tests |

Database tables: `country` and `countrycache` (seeded with all ISO countries on first start), `user`, `vote`,
`event`, `setting`.

## Quick start (any Linux machine, no YouTube needed)

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env          # defaults to SQLite, nothing else to set up
```

Terminal 1, backend with 3 fake votes per second (writes to a throwaway `demo.db`):

```bash
DB_ENGINE=sqlite SQLITE_PATH=demo.db .venv/bin/python main.py --simulate 3
```

Terminal 2, the page:

```bash
../LiveVoteWeb/server.sh
```

Then open <http://127.0.0.1:8080>. Run the tests with:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## Running on a Raspberry Pi 5

1. Put both folders next to each other on the Pi, e.g. `~/LiveVote` and `~/LiveVoteWeb`.
2. Run the installer. It installs ffmpeg, Xvfb, Chromium and fonts, creates the venv, and installs and enables the
   systemd services:

   ```bash
   ./install_pi.sh
   ```

   Add `--mariadb` to also install a local MariaDB server.
3. Edit `.env`: `YT_CHANNEL` (your channel id `UC…` or `@handle`; the backend finds the current live stream by
   itself), `YT_STREAM_KEY` (YouTube Studio → Go live → Stream key), and the database settings.
4. If you're bringing an existing MySQL/MariaDB database, upgrade it once (this widens the point counters to
   BIGINT and sets the utf8mb4 charset):

   ```bash
   .venv/bin/python migrate.py
   ```

5. Check that the Pi can encode in real time. This runs the full pipeline but writes 60 s to `stream_test.flv`
   instead of going to YouTube; the `speed=` value must stay at about `1.0x`:

   ```bash
   ./stream.sh --test
   ```

6. Start everything:

   ```bash
   sudo systemctl start livevote-backend livevote-web livevote-stream
   ```

   Logs:

   ```bash
   journalctl -fu livevote-stream
   ```

The three services start on boot and restart automatically. The page reconnects to the backend by itself, so the
backend can be restarted while the stream keeps running.

`banner.png` (1920×1080) is the fallback picture: it is the background of the virtual screen, so whenever the browser
isn't showing (crash, restart, startup) the stream shows the banner instead of a black screen and never stops.
Replace the file to change it (`BANNER=` in `.env` for another path).

Put a `music.mp3` next to `stream.sh` for background music (it's looped). Without one the stream carries silence,
because YouTube expects an audio track.

Use active cooling: the Pi 5 throttles when it gets hot, and a 24/7 software encoder keeps it busy.

### Tuning

The Pi 5 has **no hardware H.264 encoder** (the Pi 3/4 had one), so the video is encoded in software by libx264.
Set any of these in `.env` if `./stream.sh --test` reports a speed below 1.0x, or if the stream buffers. They're
ordered from cheapest to most visible:

| Setting | Default | Effect |
|---|---|---|
| `X264_PRESET` | `veryfast` | `superfast` / `ultrafast` cost less CPU but need more bitrate for the same quality |
| `OUTPUT_SIZE` | *(native 1920x1080)* | `1280x720` roughly halves encoding cost; the page still renders at 1080p and is downscaled |
| `FPS` | `30` | `25` or `24` (the page's animations follow automatically) |
| `VIDEO_BITRATE` | `4000k` | YouTube recommends 3000–6000k for 1080p30; the page is mostly static, so 3000k is usually fine. Value must end in `k`. |

Other settings: `PAGE_URL`, `BANNER`, `MUSIC`, `MUSIC_VOLUME`, `AUDIO_BITRATE`, `DISPLAY_NUM`, `RTMP_URL`,
`EXTRA_CHROMIUM_FLAGS`. `stream.sh` reads only these keys (and `YT_STREAM_KEY`) from `.env`, as plain values; it
never executes the file. Environment variables override `.env`.

## Public website (Cloudflare Tunnel)

The page can be published from the same Pi without revealing your home IP address and without opening any port on
your router. `cloudflared` keeps an outgoing connection to Cloudflare; visitors reach the site through Cloudflare,
which also provides HTTPS, caching and DDoS protection. (Cloudflare decrypts the traffic in transit, which is fine
for a public page.)

```
visitor ──https──► Cloudflare ══tunnel══► cloudflared (Pi) ──► Caddy 127.0.0.1:8080 ──┬─ page files
                                                                                       └─ /ws ─► backend :6789
stream's Chromium ─────────────────────────────────────────► Caddy 127.0.0.1:8080 (same page, same /ws)
```

Requirements: a free Cloudflare account and a domain whose DNS is managed by Cloudflare. The Pi needs outgoing
port 7844 (open on normal home connections).

**Capacity.** Visitors' browsers render the page themselves; the Pi only sends data. Measured per viewer: ~360 bytes
per vote plus a 17 KB status report per minute, i.e. ~11 kbit/s at 3 votes/s: 100 viewers ≈ 1.1 Mbit/s,
1,000 ≈ 11 Mbit/s of upload, on top of ~4.5 Mbit/s for the YouTube stream. Your upload bandwidth is the limit, not
the Pi. The map and flags (~2.5 MB per new visitor) are cached by Cloudflare (Caddy sends cache headers), so they
don't cost upload after the first visitor. Public viewers are capped at `MAX_PUBLIC_VIEWERS` (default 1000; extra
visitors see "Too many viewers" and retry automatically); the stream's own browser is always let in. The status
report is built once and shared, so a wave of reconnecting viewers doesn't slow down vote processing.

**Setup** (once, on the Pi; replace `live.example.com` with your hostname):

1. Install cloudflared from Cloudflare's package repository:

   ```bash
   sudo mkdir -p --mode=0755 /usr/share/keyrings
   curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg | sudo tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null
   echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main" | sudo tee /etc/apt/sources.list.d/cloudflared.list
   sudo apt-get update && sudo apt-get install cloudflared
   ```

2. Log in (prints a link: open it on any computer, pick your domain), create the tunnel and its DNS record:

   ```bash
   cloudflared tunnel login
   cloudflared tunnel create livevote
   cloudflared tunnel route dns livevote live.example.com
   ```

3. Create the config from the template and fill in the tunnel UUID (shown by `cloudflared tunnel list`), your user
   name and hostname:

   ```bash
   cp ~/LiveVote/deploy/cloudflared-config.yml ~/.cloudflared/config.yml && nano ~/.cloudflared/config.yml
   ```

4. Test it in the foreground (with `livevote-web` and `livevote-backend` running), open `https://live.example.com`:

   ```bash
   cloudflared tunnel ingress validate && cloudflared tunnel run livevote
   ```

   The page should load and show live data. If it stays on "Connecting…", the WebSocket (`/ws`) isn't getting
   through; check `journalctl -u livevote-web`.

5. Run it permanently as a service (the `--config` path matters: under `sudo` the default would be `/root`):

   ```bash
   sudo cloudflared --config /home/$USER/.cloudflared/config.yml service install
   sudo systemctl enable --now cloudflared
   ```

The backend logs the number of public viewers once a minute (`journalctl -u livevote-backend`).

## Statistics export (CSV, Google Drive)

Every night at 00:10 (`livevote-export.timer`) `export_stats.py` writes the rankings of all completed periods to
`exports/`, one CSV per period, and uploads new files to a Google Drive folder:

```
exports/daily/2026-11-29.csv                  one day
exports/weekly/2026-11-29_2026-12-05.csv      Sunday to Saturday
exports/monthly/2026-11-01_2026-11-30.csv
exports/yearly/2026-01-01_2026-12-31.csv
```

Columns: `country, code, rank-point, total-point, day-point, rank-vote, total-vote, day-vote` (weekly/monthly/yearly:
`week-`/`month-`/`year-`). "total" is everything up to the end of the period, "day"/"week"/... the period itself;
ranks are by total, equal totals share a rank; all countries, sorted by code. The first period of each kind starts at
the first day with votes. Existing files aren't rewritten (`--rebuild` does), so the timer only adds new ones; if the
Pi was off at 00:10, the export runs after the next boot and catches up.

Run it by hand: `.venv/bin/python export_stats.py` (`--no-upload` for local files only, `--until 2026-11-30`).

**Google Drive setup** (once). The upload uses [rclone](https://rclone.org/drive/). Google's sign-in needs a browser,
so configure rclone on your PC and copy the config to the Pi:

1. On the PC: `sudo apt install rclone`, then `rclone config`: `n` (new remote), name `gdrive`, storage `drive`,
   leave client id/secret empty, scope `drive.file` (rclone can only see files it created itself), leave the rest
   at the defaults, answer `y` to "auto config" and sign in to Google in the browser that opens.
2. Create the folder and make it public ("anyone with the link can view"); this prints the link to share:

   ```bash
   rclone mkdir "gdrive:LiveVote Stats" && rclone link "gdrive:LiveVote Stats"
   ```

3. Copy the config to the Pi (replace `<user>` with your user name on the Pi) and tell LiveVote the folder:

   ```bash
   ssh <user>@raspberrypi mkdir -p .config/rclone && scp ~/.config/rclone/rclone.conf <user>@raspberrypi:~/.config/rclone/
   ```

   In the Pi's `.env`: `EXPORT_RCLONE_REMOTE="gdrive:LiveVote Stats"`

4. Test on the Pi: `.venv/bin/python export_stats.py` should end with `Uploaded to gdrive:LiveVote Stats`.
   Timer status: `systemctl list-timers livevote-export.timer`, logs: `journalctl -u livevote-export`.

The subfolders (`daily`, `weekly`, ...) are created by the upload and inherit the folder's public sharing.

## Configuration (`.env`)

See `.env.example`. Never commit `.env`; it holds the stream key and the database password.

| Key | Default | |
|---|---|---|
| `DB_ENGINE` | `mysql` if `DB_HOST` is set, else `sqlite` | `sqlite` needs no server (recommended on a single Pi); `mysql` for MySQL/MariaDB |
| `SQLITE_PATH` | `livevote.db` | |
| `DB_NAME`, `DB_USER`, `DB_PASSWD`, `DB_HOST`, `DB_PORT` | | MySQL connection |
| `YT_CHANNEL` | | your channel (`UC…` id or `@handle`); the current live stream is looked up before every chat (re)connect, so a new broadcast is followed automatically. **Recommended for 24/7.** |
| `YT_VIDEO_ID` | | fixed livestream id, used if `YT_CHANNEL` is empty or the lookup fails. Without either, the backend runs but receives no votes. **Required for unlisted streams:** the channel lookup only finds public ones. Private streams don't work at all (their chat can't be read). |
| `VOTE_COOLDOWN` | `0` | minimum seconds between counted votes of one user; `0` = off |
| `YT_STREAM_KEY` | | used by `stream.sh` |
| `WS_HOST`, `WS_PORT` | `127.0.0.1`, `6789` | use `WS_HOST=0.0.0.0` to open the page from another machine |
| `EXPORT_DIR` | `exports` | where `export_stats.py` writes the CSVs |
| `EXPORT_RCLONE_REMOTE` | | rclone destination for the upload, e.g. `gdrive:LiveVote Stats`; empty = local files only |
| `MAX_PUBLIC_VIEWERS` | `1000` | maximum simultaneous visitors of the public website; the stream's own browser is always let in |
| `STATUS_INTERVAL` | `60` | seconds between full resyncs to the page. Keep it well below 150: the page treats 150 s without data as a dead connection and reconnects |

The page connects to `ws://<host it was loaded from>:6789`. Override that with `?ws=ws://host:port` in the page URL.

## Administration

When you start `main.py` by hand in a terminal, it opens an admin console:

```
status                  full status report as JSON
block <name> [seconds]  block a user (default: permanently); their new votes stop counting
unblock <name>
purge <name>            remove ALL votes the user cast so far (spammers); combine with block
quit
```

`<name>` is the display name. Display names aren't unique: if several users share one, the console lists their
channel ids, and you use the id (`UC…`) instead. Block, unblock and purge update the stream immediately.

Under systemd there is no console. To use it, stop the service and run
`.venv/bin/python main.py` in a terminal (for example inside `tmux`).

## Troubleshooting

- **The page says "Connecting…" forever:** the backend isn't running, or `WS_HOST`/the port doesn't match.
  Check with `journalctl -u livevote-backend`.
- **No votes arrive:** if the stream is unlisted, `YT_CHANNEL` can't find it; set `YT_VIDEO_ID`. A private
  stream's chat can't be read at all. With `YT_VIDEO_ID`, check that it's still the current broadcast: YouTube starts a new one
  (new id) when the stream was interrupted for too long. `YT_CHANNEL` avoids this. Test chat reading with
  `.venv/bin/python chat.py @yourchannel` (or a video id); it prints every message and how it was parsed.
- **Emojis or flags render as boxes:** `sudo apt install fonts-noto-color-emoji fonts-noto-core`.
- **`MySQL server has gone away`:** handled now: the backend reconnects automatically.
- **Stream stays offline after an internet outage:** shouldn't happen anymore: ffmpeg gives up on a stalled RTMP
  connection after 15 s and the script reconnects. If Xvfb itself dies, `stream.sh` exits and systemd restarts it.

See [CHANGES.md](CHANGES.md) for what was fixed when the project was revived in 2026.
