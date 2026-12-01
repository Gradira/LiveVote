<div align="center">

<img src="docs/images/icon.svg" width="96" alt="Gradira">

# LiveVote

**A 24/7 YouTube livestream where the chat votes for countries, live.**

Type a country code like `DE` in the chat, watch your country climb the leaderboard of all 249 countries,
see your vote fly onto the world map, level up, and celebrate milestones together.

[![Live website](https://img.shields.io/badge/live-live.gradira.net-eda100)](https://live.gradira.net) [![YouTube](https://img.shields.io/badge/YouTube-@Gradira-FF0000?logo=youtube&logoColor=white)](https://www.youtube.com/@Gradira) ![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white) ![Raspberry Pi](https://img.shields.io/badge/runs%20on-Raspberry%20Pi%205-A22846?logo=raspberrypi&logoColor=white)

</div>

<p align="center">
  <img src="docs/images/stream.jpg" alt="The LiveVote stream: leaderboard of 249 countries, world map, top users, latest votes and events">
  <br><sub>The stream as viewers see it (1920 × 1080, demo data)</sub>
</p>

## Highlights

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/images/map.gif" alt="Votes flying onto the world map">
      <br><b>🗺️ Every vote lands on the map</b><br>
      Pop-ups show who voted, their flag flies into the country, and the camera follows where the chat is busiest.
    </td>
    <td width="50%" valign="top">
      <img src="docs/images/new-leader.jpg" alt="New leader announcement">
      <br><b>👑 Races and new leaders</b><br>
      Overtakes are announced in the ticker; a new #1 gets a crown, its flag over the map and confetti in its colours.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/images/milestone.jpg" alt="100,000 points milestone with confetti">
      <br><b>🎉 Milestones</b><br>
      1,000 / 10,000 / 100,000 points and user levels, celebrated by size, up to confetti over the whole stream.
    </td>
    <td width="50%" valign="top">
      <img src="docs/images/countdown.jpg" alt="Maintenance countdown">
      <br><b>⏳ Scheduled maintenance</b><br>
      A countdown on the stream (up to 31 days, e.g. until a launch), votes paused, switches back by itself.
    </td>
  </tr>
</table>

<p align="center">
  <img src="docs/images/admin-panel.jpg" alt="LiveVote admin panel" width="900">
  <br><b>🛡️ Moderation from anywhere</b>: web admin panel, Discord bot for trusted moderators, and a command line tool.
  Ban, unban or purge spammers, start maintenance, see the audit log.
</p>

**Also inside:** levels and top users with avatars · flag-emoji votes · anti-spam cooldown · a 24/7 stream from a
single Raspberry Pi 5 with a fallback picture if anything crashes · public website through a Cloudflare tunnel ·
nightly CSV statistics to Google Drive · a stress-test mode and frame-drop measurement for the stream.

## How it works

LiveVote is two repositories:

| Repository | Role |
|---|---|
| **[LiveVote](https://github.com/Gradira/LiveVote)** (this one) | Python backend: reads the YouTube chat, counts votes in a database, pushes updates over a WebSocket. Also the streaming scripts, admin tools and Raspberry Pi setup. |
| **[LiveVoteWeb](https://github.com/Gradira/LiveVoteWeb)** | The page (HTML / CSS / JS) that shows the game. A browser renders it and that picture becomes the video of the stream; the same page is the public website. |

```mermaid
flowchart LR
    chat["💬 YouTube live chat"] -->|pytchat| backend["⚙️ LiveVote backend<br/>Python · SQLite"]
    backend -->|WebSocket| page["🖥️ LiveVoteWeb page"]
    page --> chromium["Chromium on a<br/>virtual screen (Xvfb)"]
    chromium --> ffmpeg["ffmpeg<br/>H.264 + music"]
    ffmpeg -->|RTMP| yt["📺 YouTube stream"]
    yt -. viewers vote .-> chat
    page -. same page .-> web["🌐 live.gradira.net"]
    admin["🛡️ Admin tools<br/>CLI · Discord · web panel"] --> backend
```

The stream reads its own chat: viewers watch the page, vote in the chat, and see the result a few seconds later.

**Documentation:** [Game rules](#game-rules) · [Code map](#code-map) · [Quick start](#quick-start-any-linux-machine-no-youtube-needed) ·
[Raspberry Pi 5](#running-on-a-raspberry-pi-5) · [Public website](#public-website-cloudflare-tunnel) ·
[Statistics export](#statistics-export-csv-google-drive) · [Configuration](#configuration-env) ·
[Admin tools](#admin-tools) · [Troubleshooting](#troubleshooting)

## Game rules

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

## Code map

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
| `admin.py` | Admin actions shared by all admin tools: find users, ban/unban/purge, maintenance mode, audit log |
| `admin_api.py` | Admin API for the panel and the CLI (WebSocket `/admin/ws`, token login) |
| `admin_cli.py`, `livevote-admin` | Command line admin tool (see "Admin tools") |
| `discord_bot.py` | Optional Discord bot for trusted moderators (`/lv …` slash commands) |
| `cli.py` | Interactive console when `main.py` runs in a terminal (`status`, `block`, `unblock`, `purge`, `quit`) |
| `cache.py` | Rebuilds the per-country totals (`CountryCache`) from all votes, run on every start |
| `models/` | Database models (peewee) and queries |
| `migrate.py` | Upgrades an existing database (idempotent) |
| `reset_db.py` | Deletes all data (asks for confirmation) |
| `stream.sh` | Xvfb + Chromium + ffmpeg → YouTube |
| `monitor.py` | Live load monitor for the streaming machine: CPU, Chromium, ffmpeg, encoder speed, temperature, throttling |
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
| `ADMIN_TOKENS` | | admin panel logins, `name:token` pairs separated by commas (`livevote-admin new-token <name>`) |
| `ADMIN_LOG` | `admin.log` | audit log of admin actions (one JSON line each) |
| `LOG_FILE` | `logs/livevote.log` | the log shown in the admin panel (backend and `stream.sh`), see [Logs](#logs) |
| `LOG_MAX_MB`, `LOG_FILES` | `5`, `5` | rotation: a new file every 5 MB, 5 files kept |
| `MAINTENANCE_FILE` | `maintenance.flag` | the maintenance switch; read by `stream.sh` and the admin tools |
| `PAGE_URL` | `http://127.0.0.1:8080/` | the page `stream.sh` shows (also the base for the countdown page) |
| `PAGE_OVERRIDE_FILE` | `page.override` | switch file: while it holds a local URL, `stream.sh` shows that page instead (`livevote-admin stress`) |
| `DISCORD_TOKEN`, `DISCORD_ADMIN_IDS`, `DISCORD_GUILD_ID`, `DISCORD_LOG_CHANNEL_ID` | | Discord bot, see "Admin tools" |

The page connects to `ws://<host it was loaded from>:6789`. Override that with `?ws=ws://host:port` in the page URL.

## Admin tools

Three ways to moderate, all doing the same things through `admin.py`:

| | where | for |
|---|---|---|
| `livevote-admin` | a terminal on the Pi (ssh) | you; works even when the backend is down |
| Discord bot | your Discord server, `/lv …` | trusted moderators, from anywhere |
| Admin panel | `https://<your site>/admin/` | you and moderators, from a browser or phone |

What they can do:

- **Ban / unban** a chat user: their votes are still stored but stop counting (for a time like `2h`, `7d`, or
  permanently). Optionally **purge**: also remove the effect of every vote they cast so far (points come off the
  countries, their level resets). Users are found by display name, channel id (`UC…`) or channel URL; if several
  users share a name, the tools list their channel ids.
- **Maintenance mode**: the stream stops showing the page and shows the fallback picture (`banner.png`) until you end
  it. ffmpeg keeps streaming, so YouTube viewers stay connected. Use it when you work on the Pi or the page.
- **Look around**: latest votes (also the uncounted ones of banned users, the quickest way to spot a spammer),
  banned users, status, and the **audit log** of every admin action with who did it (`admin.log`).

Bans and purges show on the stream immediately (the backend resyncs the page). Maintenance takes effect within a
second.

### Maintenance mode

```bash
livevote-admin maintenance on --reason "updating the page"
livevote-admin maintenance off
```

**Scheduled maintenance** for longer work: the stream shows a countdown page (logo, time left, restart time in UTC,
your message), votes are paused (not counted and not stored), and at the end time everything switches back by itself:

```bash
livevote-admin maintenance on --for 2h --message "Back with new features!"
livevote-admin maintenance on --until 18:30            # Pi time; tomorrow if 18:30 has passed
livevote-admin maintenance on --until "Saturday 17:00 UTC"   # the next Saturday; or "2026-12-05 17:00 UTC"
livevote-admin maintenance on --for 30m --keep-votes   # countdown, but votes keep counting
```

Running `maintenance on` again changes the settings (e.g. a new end time); `maintenance off` ends it early. The same
options are in the admin panel (duration, message, "keep counting votes") and the Discord bot
(`/lv maintenance on duration:2h message:...`). At most 31 days; the countdown shows the days on a line above the time ("4 Days", then "02:01:51").

The switch is the file `maintenance.flag` next to `stream.sh` (`MAINTENANCE_FILE`): while it exists, `stream.sh`
stops the browser (or, when it holds an end time, shows `maintenance.html` with the countdown); when it's removed or the
end time has passed, the browser shows the page again. The end works even while the backend is down; the backend
removes the file and logs the end (`actor: timer`) within a minute. So even without any tool, `touch maintenance.flag` /
`rm maintenance.flag` in the LiveVote folder does the same.

### Command line: `livevote-admin`

Installed by `install_pi.sh` (a link in `/usr/local/bin`). Run it as the user that runs the backend.

```bash
livevote-admin status
livevote-admin find "part of a name"
livevote-admin latest 30
livevote-admin ban "Some Name" 7d --reason spam     # no duration = permanent
livevote-admin ban UCxxxxxxxxxxxxxxxxxxxxxx --purge  # channel id; --purge also removes their earlier votes
livevote-admin unban "Some Name"
livevote-admin purge "Some Name"
livevote-admin banned
livevote-admin log
```

While the backend runs, the CLI talks to it (it logs in with a token the backend writes to `.admin_cli_token` at
every start, readable only by your user), so the stream updates at once. When the backend is stopped, the CLI changes
the database directly and says so.

### Discord bot

The bot runs inside the backend (no extra service) and only answers the Discord users you list.

1. https://discord.com/developers/applications → **New Application** → **Bot** → **Reset Token**, copy it into
   `.env` as `DISCORD_TOKEN`. The bot needs no privileged intents.
2. **OAuth2 → URL Generator**: scopes `bot` and `applications.commands`, no permissions needed (add *Send Messages* if
   you use a log channel). Open the generated URL and add the bot to your server.
3. In Discord: *Settings → Advanced → Developer Mode* on. Right-click each trusted moderator → *Copy User ID*; put
   them into `DISCORD_ADMIN_IDS` (comma-separated). Right-click your server → *Copy Server ID* → `DISCORD_GUILD_ID`
   (commands then appear at once; without it, Discord can take up to an hour). Optional: a channel id as
   `DISCORD_LOG_CHANNEL_ID`, and every action is posted there.
4. `sudo systemctl restart livevote-backend`; the log shows `Discord bot online as …`.

Commands (replies are only visible to whoever used them; the user field autocompletes from the database):
`/lv ban user [duration] [purge] [reason]`, `/lv unban`, `/lv purge` (asks for confirmation), `/lv find`,
`/lv latest`, `/lv banned`, `/lv maintenance on|off|status`, `/lv status`, `/lv log`. Everyone else gets
"not allowed". To remove a moderator, delete their id and restart the backend.

### Admin panel

A page at `/admin/` of the website (files in LiveVoteWeb `admin/`), served by the same Caddy; its API is the
backend's `/admin/ws`.

1. `livevote-admin new-token alice` prints a line like `alice:Xy3…`. Add it to `ADMIN_TOKENS` in `.env`
   (comma-separated for several people), then `sudo systemctl restart livevote-backend`.
2. Open `https://<your site>/admin/` and log in with the part after the colon. Give each person their own token: the
   name shows up in the audit log, and removing their entry (plus a backend restart) locks them out.

Tokens are 256-bit random strings; every wrong login costs 2 seconds and closes the connection. The panel sends no
referrer, can't be embedded in other sites and isn't cached. For an extra lock in front of it, Cloudflare Zero Trust
(free) can require a login for `/admin*` before anyone even reaches the page (Access → Applications → Self-hosted,
path `admin`).

Local test: start the backend, `../LiveVoteWeb/server.sh`, open `http://127.0.0.1:8080/admin/` (the panel finds the
backend on port 6789 by itself).

### Console

When you start `main.py` by hand in a terminal, it also opens the old interactive console (`status`,
`block <name> [seconds]`, `unblock`, `purge`, `quit`). Under systemd there is no console; use `livevote-admin`.

## Logs

Everything worth knowing when something goes wrong ends up in one log, `logs/livevote.log`, written by the backend
and `stream.sh`. Search and filter it in the admin panel (**Log** card: words, level, source; live updates; click an
entry for its details and tracebacks). It is rotated at 5 MB and keeps 5 files.

| Source | What is logged |
|---|---|
| `stream` | stream start/stop, maintenance and page switches, browser crashes (with the signal), ffmpeg warnings and restarts |
| `health` | every 15 min: encoder fps and speed, temperature, load, memory, disk, viewers; at once: encoder too slow or stopped, Pi hot or throttling, disk full |
| `chat` | following a stream, connection drops and errors, no live stream on the channel |
| `votes` | a summary per minute (chat messages, counted votes by country, ignored votes) and every ignored vote with its reason (banned, cooldown, paused) |
| `web` | the stream page connecting, the website being full |
| `admin`, `discord` | panel logins (and wrong tokens), every admin action, Discord bot problems |
| `system`, `export` | backend start/stop and crashes, unexpected errors with traceback, the statistics export |

Single counted votes are not logged (they are in the database and under *Latest votes*). Everything is still printed
to the journal as well: `journalctl -u livevote-backend -u livevote-stream`.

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
