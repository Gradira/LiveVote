# Multi-day maintenance

- Scheduled maintenance can last up to 31 days (was 7) and end on a given day: `--until "Saturday 17:00 UTC"` (the next
  Saturday), `--until "2026-12-05 17:00 UTC"` or `--for 3d`; the admin panel has a date field next to the UTC time, the
  Discord bot's `until` takes the same formats. Confirmations name both times ("... = Sat 17:00 UTC (in 4 d 2 h)").
  The countdown page is unchanged. 67 backend tests.

# Scheduled maintenance with countdown

- `livevote-admin maintenance on --for 2h | --until 18:30 [--message ...] [--keep-votes]`, the same in the admin panel
  (duration, message, checkbox) and the Discord bot (`duration`, `until`, `message`, `keep_votes`).
- The stream shows `maintenance.html`: logo, countdown, restart time in UTC, optional message, "votes are paused".
- Votes are paused during a scheduled maintenance (ignored, not stored), unless `--keep-votes`; pausing without an end
  time is refused, so votes can't stay off by accident. Plain maintenance (no timer) is unchanged.
- Ends by itself at the set time: `stream.sh` switches back even while the backend is down; the backend removes the
  switch file and logs the end (`actor: timer`). 66 backend tests (4 new).
- The header shows "Last vote: –" when there are no votes (after a database reset it kept the old age).

# Map colours (community poll) and stream fixes

- **Map: grey to white in 5 steps** (poll option C) instead of blue; countries without votes stay visible as dark land
  (the original smooth grey made them disappear into the background). Legend and the vote pulse ring follow.
- **Performance (measured on the YouTube stream with a frame clock, `?framemarker=1`)**: the rank animation no longer
  reads the layout of all 249 rows (positions come from the grid; only the climber and up to 6 passed rows slide),
  points are shown at once instead of counting up at 10 fps, Latest Votes / Events only fill the one new row per vote,
  and map anchors are 4x cheaper. Chromium is started without Raspberry Pi OS's wrapper flags (accessibility tree,
  GPU rasterization). Together 30-40% fewer stalled frames under load; the Pi is still not fully smooth (software
  compositing at 1080p in Xvfb is the remaining limit).
- `stream.sh`: Chromium is forced onto the virtual X display (`--ozone-platform=x11`); started from a Wayland desktop it
  opened its window on the desktop instead and the test recording showed only the banner.
- Page override switch for `stream.sh` (`page.override`) and `livevote-admin stress on|off|status`: staged offline
  stress test on the live stream without interrupting the broadcast; `monitor.py` shows CPU, temperature, throttling and
  encoder speed live.

# Admin tools, maintenance mode, offline simulation

- **Maintenance mode**: while `maintenance.flag` exists, `stream.sh` stops the browser and streams the fallback
  picture (ffmpeg keeps running, YouTube viewers stay connected); the browser restarts within a second after it's
  removed. Switchable from all admin tools, or by creating/deleting the file.
- **Admin tools**, all using one shared layer (`admin.py`): ban (timed or permanent, optionally purging earlier
  votes), unban, purge, user search by name / channel id / channel URL, latest votes incl. uncounted ones, banned
  list, maintenance, and an audit log (`admin.log`) of who did what.
  - `livevote-admin` CLI (linked into `/usr/local/bin` by `install_pi.sh`): goes through the running backend (stream
    updates at once, local token file), or straight to the database when the backend is down.
  - Discord bot (`discord_bot.py`, optional, inside the backend): `/lv` slash commands for the Discord user ids in
    `DISCORD_ADMIN_IDS`, user autocomplete, private replies, confirmation before purging, optional log channel.
  - Admin panel (LiveVoteWeb `admin/`, served at `/admin/`): token login (`ADMIN_TOKENS`, one per person), maintenance
    switch, live status, user search with ban/unban/purge, latest votes (click a name to manage the user), banned
    users, audit log. Works on phones. Caddy adds strict security headers and never caches it.
  - Admin API (`admin_api.py`): WebSocket `/admin/ws` on the backend; 256-bit tokens, 2 s penalty per wrong login.
- **`?simulate=N` on the page**: offline busy-chat simulation (no backend, any database ignored) for capability
  tests, with `&warmup=SECONDS` of history played instantly. Same rules and message format as the backend.
- New dependency: `discord.py` (pinned with its dependencies in `requirements.lock`; `audioop-lts` on Python 3.13).
- Tests: 20 backend tests for the admin tools (actions, API incl. a real WebSocket login, CLI, bot commands with
  simulated Discord interactions), 5 page tests for the simulation (incl. feeding it through the page's state code).

# Layout fixes

- Heading: the Gradira logo is the vector graphic `media/logo.svg` instead of the 𝒢 character (which depended on the
  font); the gaps before and after "by" are equal.
- Ranks in one column: the points rank and the vote rank (in brackets) are fixed-width, centred columns with digits of
  equal width; medals replace 1-3 as in Top Users. Top Users ranks are centred too.
- ▲n / NEW is a chip on the flag's corner instead of text after the rank (it shifted everything behind it).
- The floating "+100" sits over the flag on a dark pill (it covered the vote count on the right).
- Top Users: rank and level badge are centred on the row (they sat on the text baseline: badge ~4 px too high).
- Latest Events: names no longer fade out when they fit. The name column was only as wide as the text, so the fade
  always covered the last letters; the row is now a flex line where the name fills the rest of the width.
- Header: a gap after "Total:" (it sat in a fixed 20% column narrower than the word).

# Smooth scrolling column

- **The scrolling 4th column (rank 61+) moved unevenly on the stream.** At 40 px/s and 30 fps it moved 1.33 px per
  frame, so Chromium drew it at positions .0, .33 and .67 of a pixel: the steps had different sizes and the text was
  resampled differently in each frame, its sharpness pulsing 10 times a second. Measured in a recording: per-frame
  shift 1.2 / 1.4 / 1.3 px in a repeating pattern, the text never pixel-aligned. With `?fps=N` (the stream) the column
  now moves by exactly 1 whole pixel per frame (30 px/s at 30 fps): 299 of 300 frames moved exactly 1 px, the text is
  pixel-aligned in every frame. Normal browsers (no `?fps`) keep the time-based 40 px/s.

# Celebrations and leaderboard styling

- **Milestones by tier**, with confetti in the country's own flag colours (read from the flag SVG):
  1,000 pt: small burst from the country's row · 10,000 pt: burst from the country on the map + ticker ·
  100,000 pt and more: confetti rain over the whole stage + banner + ticker. Level 10 / 100 users: burst from their
  Top Users row.
- **New #1**: a crown drops onto the row, the flag is shown big over the map ("NEW LEADER") with confetti, and the
  ticker announces it at once (interrupting other announcements). The big show at most once a minute, so two
  countries trading #1 don't flood the stream; the crown always drops.
- **Vote impact**: the flag of the voted row bumps and the gained points float up ("+100"), travelling with the row.
- **Podium**: top 3 rows get a gold / silver / bronze bar, tint and name colour; a light sweep crosses the leader's
  row every 12 s.
- **Inactive countries** (0 points) recede further: 32% opacity and grey flags.
- **Level badges** in Top Users: colour by tier (bronze 5, silver 10, gold 25, diamond 50, legend 100) and a thin bar
  showing the progress to the next level.
- `?debug=1` adds console shortcuts to preview the rare celebrations (`lv.leader`, `lv.milestone`, `lv.level`).
- `stream.sh --test` takes `TEST_SECONDS=n` for other lengths than 60 s.
- Cost: measured through the real stream pipeline (2 × 60 s each, 3 votes/s) the same CPU as before within noise
  (~106% vs ~109% of one core on the PC, mostly the video encoder); real-time speed throughout. All effects are
  transform/opacity animations or short, rare confetti bursts on a canvas sized to the burst.

# Map targets and event avatars

- **Flag flights, pulse rings and map avatars now aim at the main body of the country.** They used the centre of the
  bounding box, which overseas territories (France, USA, Norway, Denmark...) pulled into the sea and concave shapes
  (Chile, Croatia, Vietnam...) put outside the country: 37 countries missed. New `js/anchor.js` samples each country
  on a grid, takes its largest connected area and the point deepest inside it (or its centroid when that is nearly as
  deep). All countries with land on the map now land inside it. The anchors are computed in idle slices after the map
  loads (about 2 s of work on a PC), so no vote stalls an animation. Tests in `tests/anchor.test.js`.
- The flying flag is now positioned by its centre, so it lands exactly on the target whatever its size.
- **Latest Events shows the user's avatar for level milestones**, in the same place as in Latest Votes.

# Refactor

No feature changes; same behaviour on the stream (checked with the real pipeline).

- Backend: `game.py` split into `vote_parser.py` (message → country), `reports.py` (JSON for the page) and
  `simulator.py` (`--simulate`). `Game` is a context manager; unused helpers, `errors.py` and dead model functions
  removed. Simulator tests added (40 tests).
- Page: the four big scripts (`utility.js`, `render.js`, `effects.js`, `websocket.js`) replaced by 15 ES modules in
  `js/` with one job each; state handling is separated from drawing and is unit-tested (`npm test`, 14 tests).
- Caddy also hides `tests/` and `package.json`.

# Statistics export

- New `export_stats.py`: daily, weekly (Sunday to Saturday), monthly and yearly rankings as CSV files, in the same
  format as the "ChatVoteCombo Country" exports (`country, code, rank-point, total-point, day-point, rank-vote,
  total-vote, day-vote`; ranks by total, ties share a rank). Written to `exports/`, uploaded to a public Google
  Drive folder with rclone. Runs nightly via `livevote-export.timer` (catches up after downtime); only completed
  periods, existing files are kept. 7 tests with multi-week test data.

# Replay review fixes

Found by recording 60 s replays of the real pipeline (3 simulated votes/s) and analysing them (scene-change and
freeze detection, frame sequences):

- **Flag flights landed in the wrong place** when the map camera switched region mid-flight. No flight starts within
  1.3 s of a switch, and flights/pulse rings still on their way fade out at the switch.
- **The how-to text was almost never visible:** at 3 votes/s, overtake announcements followed each other back to
  back for a whole minute. Overtakes are now announced at most every 15 s (the latest one), the how-to text gets at
  least 6 s after every announcement, and the ticker announces country milestones from 10,000 points (1,000 points
  takes only 10 votes; those stay in "Latest Events").
- **Rank changes overlapped text:** rows changing column slid across the leaderboard over other rows, and the strong
  overshoot made even short moves overlap neighbours. Rows changing column now fade in at their new place; slides
  within a column use a gentle overshoot.
- **Error page instead of banner:** if the web server wasn't reachable when Chromium (re)started, kiosk mode showed
  "site can't be reached" forever. `stream.sh` now starts Chromium only once the page answers; until then the stream
  shows the banner (tested: banner while the server is down, page once it is up).
- **Avatars missing in the stream browser:** an avatar that failed to load once (fresh browser profile, network
  hiccup) stayed hidden forever, because later votes reuse the same URL. Failed avatars are retried with backoff
  (3 s, 10 s, 30 s, 2 min, then every 5 min), including those on the map.

# Adaptive stream and 24/7 fallback

- **Fallback picture restored:** `banner.png` is the background of the virtual screen again. When the browser
  crashes or restarts, the stream shows the banner instead of black (tested: Chromium killed mid-stream → banner
  within 0.7 s, page back after the restart, recording uninterrupted). Uses ImageMagick (`display -window root`);
  feh, which the original used, silently does nothing on a bare Xvfb without a window manager (tested). The
  installer now installs `imagemagick`. `BANNER=` in `.env` selects another picture.
- **Stale lists:** "Latest Votes" hides votes older than 6 hours and "Latest Events" events older than 24 hours,
  re-checked every minute. Empty lists (also Top Users on a fresh install) show an invitation instead of staying
  blank.
- **Quiet mode:** after 10 minutes without a vote, or before the first one, the ticker shows "It's quiet right now:
  be the first to vote!" with a short pulse every 20 s (no endless animation, which would keep the browser
  drawing every frame).
- **No medals without points:** on a fresh install 🥇🥈🥉 went to Andorra, UAE and Afghanistan by alphabet.
- **Avatars in Latest Votes.**
- **Vote bursts:** the page redraws at most 4 times per second (every vote still counts and pops up); the activity
  meter redraws at most once per second. Measured at 20 votes/s: about −11% browser CPU (42.1 → 37.6 CPU-s per
  streamed minute, two runs each, some spread between runs).
- Bash no longer writes "Killed" notices with Chromium's whole command line to the log when Chromium crashes.

# Graphics and viewer experience

New on the page (layout unchanged on every screen size, it is only scaled):

- **Ticker bar** at the bottom: how to vote; announcements for top-10 overtakes, point milestones and level-ups from
  level 10 (with confetti); activity meter with votes per minute, a 30-minute sparkline and the hottest countries.
  The backend now sends the last 30 minutes of votes with every status, so the meter survives page reloads.
- **Vote pop-ups** (avatar, flag, name, points) in the map corner; the flag flies to its country and a pulse ring marks
  it. Rate limited to about 2 per second, however busy the chat is.
- **Map**: 5 validated colour steps (one blue hue, every step ≥ 2:1 contrast against the background) plus a gray for
  "no votes", with a legend; the camera alternates the world view with the regions votes currently come from.
- **Leaderboard**: ▲n (or "new") next to a country that just climbed; countries without points are dimmed; a vote for
  a country hidden in the scrolling column scrolls it into view (with a cooldown).
- **Top Users** show avatars. `--simulate` viewers get generated avatars (no network needed).
- `?debug=1` overlay: frame rate, render time per update, long tasks, DOM size, JS heap.

Performance, measured on the real pipeline (Xvfb + Chrome + ffmpeg, 5 simulated votes/s, CPU time of the pipeline's
own processes; repeated, interleaved runs):

- Each vote cost about 70 ms of browser CPU, mostly per-frame style/layout/paint from the counting animation and
  colour transitions, not the map (tested: quantising the map colours alone changed nothing measurable).
- CSS containment on rows: −12%. Counter text updates at 10 fps instead of 30, glow without colour transition.
- Rejected after measuring: a compositor "pop" animation of the number (+8%), Chrome's emulated GPU path instead of
  `--disable-gpu` (much worse under load), simplifying the map SVG (the curves are already compact: −1% segments).
- **Net result:** the complete new page with all features above uses about 2.5% more browser CPU than the original
  page (38.0 vs 37.1 CPU-seconds per streamed minute, two interleaved runs each; encoder and backend unchanged; all
  runs real time, 1800/1800 frames). The optimisations paid for the new features.

`stream.sh` shutdown (found while benchmarking):

- **A Chromium restart loop could outlive the script** and keep relaunching Chromium on the same display: bash
  postpones a trapped SIGTERM until the running Chromium exits. Cleanup now kills the loop with SIGKILL and this run's
  Chromium processes by their unique profile directory.
- **`kill <pid>` did not stop a live stream**: the script waited for ffmpeg in the foreground, which postpones the
  signal until ffmpeg ends (never, when streaming). ffmpeg now runs as a waited background job; SIGTERM stops
  everything in about a second and the recording is finalised. Verified: SIGTERM, Ctrl+C and normal end leave no
  processes behind.

# First Pi install

- **Startup crashed on a fresh install** (`TypeError: first argument must be string or compiled pattern` in
  `country_converter`). The Pi installed the newest pandas (3.1.1), which `country_converter` 1.3.2, its latest
  release, doesn't support (reproduced). `country_converter` was only used to look up common country names
  ("Russia" instead of "Russian Federation") when seeding. Those 249 names are now a static table
  (`models/country_names.py`, generated with the same tool), so `country_converter`, pandas and numpy are no longer
  needed at all.
- **Fresh installs now use exact, tested versions** (`requirements.lock`) instead of whatever is newest on install
  day. The lock file was produced from a clean install of `requirements.txt` that passed the test suite and a live
  chat read.

# Vote rule restored

The first pass wrongly treated "any message *starting* with a country code is a vote" as a bug and tightened it,
so `jp12` or `fr132` stopped counting. That rule is the intended game design and is back: the first two characters
decide (`DE`, `jp12`, `DE lets go`), plus flag-only messages (`🇩🇪`). Verified
on a live stream (`jp12` counted for Japan).

# Second pass: robustness audit

Every item below was reproduced or measured before it was fixed, and each has a test (`tests/test_game.py`) or a
recorded check.

Votes and game logic:
- **Flag votes never reached the parser.** pytchat writes every emoji as a shortcode into the message text,
  including standard ones (verified on a live chat: 🐾 arrives as `:paw_prints:`). Messages are now parsed from
  pytchat's `messageEx`: flags are kept, other emojis ignored, and a message that is just a flag emoji (`🇩🇪`)
  counts as a vote.
- **Level-ups came one vote late.** XP is a float incremented by 0.04, which drifts (8.9999999 instead of 9): from
  level 9 on, 542 of 1,000 level-ups happened a vote late, with one point too few per vote. XP is now rounded, and
  already drifted values are repaired on startup.
- **Integer overflow in MySQL:** country points and milestones were 32-bit `INT` (the 10-billion milestone
  already overflows). They're now BIGINT (`migrate.py` converts existing tables).
- "Latest votes/events" were ordered by local wall-clock time, which scrambles for an hour when daylight saving
  time ends. They're now ordered by id.
- Optional anti-spam `VOTE_COOLDOWN`.

Backend:
- **The status report ran 87 queries** (lazy loading of user/country/totals for each of the 20 latest votes and
  events), every 60 s and on every page connect, blocking the server meanwhile. Now 5 queries.
- **Stuck on a dead broadcast:** with a fixed video id the chat reader kept polling an ended broadcast forever.
  YouTube starts a new broadcast (new id) when the stream was interrupted for too long. `YT_CHANNEL` looks up the
  current live stream before every reconnect.
- Chat messages are de-duplicated by message id (a precaution so that a reconnect can never count a message twice;
  replay on reconnect wasn't observed in a test).
- Messages that aren't a country ("ok", "lol") are rejected without a database query.
- Admin console: `block` by display name silently picked one of several users with the same name; it now asks
  for the channel id. New `purge` command removes a spammer's past votes. Moderation changes are pushed to the page
  immediately, and a failing command no longer kills the console.
- The backend service waits for NTP time sync (the Pi has no battery-backed clock).

Web page:
- **A silently dead connection was never noticed** (hung backend, half-open TCP), and the stream showed frozen
  data forever. The page now reconnects after 150 s without data (the backend sends at least every 60 s).
- Rank animations jumped when two votes arrived within a few frames: the leftover transform of the first animation
  was measured as layout.
- A field moving up from deep in the scrolling column flew across the whole screen; the distance is now capped.
- Overlapping counter animations ended each other's green glow early.
- Map avatars were 5× larger when the map zoomed to a region, covering neighbouring countries. They now keep a
  constant on-screen size and are round.

Stream script:
- **`stream.sh` executed `.env` as bash code** (`source .env`): a `$`, backtick or `$(...)` in e.g. the database
  password was expanded or executed (verified). Only the stream settings are now read, as plain values.
- **ffmpeg hung forever when the RTMP server stopped responding** (verified against a stalled server: no exit
  after 30 s), so the restart loop never ran and the stream stayed offline. Now `-rw_timeout` makes it exit after
  15 s.
- A stale `/tmp/.X99-lock` left by a crash made Xvfb refuse to start, while the socket check reported success.
  Stale locks are removed now, and a live one owned by another process is reported.
- If Xvfb died, Chromium and ffmpeg restarted in a loop forever without a screen. Now the script exits and systemd
  restarts the whole pipeline.
- `VIDEO_BITRATE=4M` crashed the bitrate arithmetic; `4000k`, `4.5M` and `4000000` are all accepted now.
- Chromium starts with a fresh profile on every restart, and the looped music is resampled across the loop seam.

# 2026 revival: what changed

The project was abandoned because a Raspberry Pi 3 couldn't render and encode the stream. This is the clean-up for a
Raspberry Pi 5 (16 GB). Database schemas stay compatible: an existing MySQL database keeps working (run
`migrate.py` once for the BIGINT counters and utf8mb4).

## Performance (stream rendering)

- **The whole page was wrapped in an `<svg><foreignObject>`** to scale it. Chromium can't composite or partially
  repaint foreignObject content, so every animation frame re-rasterized the entire 1920×1080 page in software.
  The page is now a plain 1920×1080 element, scaled with a CSS transform only when the window has a different size
  (never on the stream).
- **The map leaked DOM nodes:** every update appended another avatar `<image>` per country (all 249 countries on
  every 60 s resync), so the page got slower the longer it ran. Now there is at most one avatar per country,
  updated in place.
- **Renders only what changed:** previously every status report rewrote and animated all 249 countries, and
  `animateCounter` ran twice per country. The vote rank was recomputed with a full sort *per country*
  (O(n² log n)). Rank changes now animate in a single measure → move → animate pass (FLIP) instead of two forced
  layouts per moved row.
- **Animations are capped at the stream frame rate** (`?fps=30`): the auto-scroll and counters no longer draw 60
  frames per second for a 30 fps stream.
- **Encoder:** 60 fps → 30 fps; `-pix_fmt yuv420p` (without it x264 encoded **4:4:4**, about twice the work and a
  "High 4:4:4 Predictive" profile); keyframe every 2 s instead of every 0.83 s; `-draw_mouse 0` instead of moving
  the cursor away with xdotool; no ALSA capture, which fails on a headless Pi.
- **Browser:** Chromium kiosk instead of Firefox + Selenium (the bundled geckodriver/chromedriver were x86 binaries,
  unusable on ARM), with software compositing and background throttling disabled.
- **Backend:** the chat reader (blocking HTTP) ran inside the asyncio loop and froze the WebSocket server on every
  poll; it now runs on its own thread. Startup no longer runs country name conversion plus ~500 queries for all 249
  countries on every start (8 s on a desktop PC before any DB time, several times that on a Pi); it now runs only
  for missing countries, batched (0.1 s). The top users' favourite countries are fetched in 1 query instead of 20.
  SQLite is available as a zero-setup option (WAL mode, gentle on SD cards).

## Bugs fixed

Backend:
- `main.py`: the admin console never started (`asyncio.run` blocks, then `create_task` ran outside any loop).
- `Game.__enter__` seeded countries *before* creating tables, which crashed on an empty database.
- `Vote.timestamp` default was `datetime.now()` evaluated once at import time.
- `get_top_users`: `is_null() or now > blocked_until` used Python `or`, so users whose block had expired never
  showed up in the ranking.
- `rank_users` crashed the entire status report (blank page) for a user with only redacted votes.
- `block <name> <seconds>` silently didn't block (only "permanent" worked); the CLI couldn't pass a duration.
- `get_setting` caught `Setting.table_exists()` instead of `DoesNotExist`.
- MySQL drops idle connections after `wait_timeout`, which used to kill a long-running stream ("server has gone
  away"); the backend reconnects now.
- `recalc_cache` counted rows instead of summing `vote_count`.
- `migrate.py` used the SQLite migrator on MySQL; `setup_db.py` referenced `your_table_name`.
- The YouTube video id was hardcoded in two files; it's now `YT_VIDEO_ID` in `.env`.
- Ctrl+C hung until Enter was pressed (blocking `input()` thread).

Web page:
- No reconnect: a backend restart left the stream on an error screen until someone reloaded the browser. It now
  reconnects with backoff and keeps showing the last state, with a small "reconnecting" badge.
- Vote ranks were garbage (`b.votes` instead of `b.cache.votes` → NaN comparisons).
- The user ranking sort comparator returned an object (`return a`).
- `loopMapViewbox` ran before the map SVG had loaded (crash, depending on timing).
- `renderMapUpdate` called `getBBox()` before its null check, and pointed avatars at `cached_media/user_images`,
  which nothing populated. It now uses the YouTube avatar URL.
- The map shade was NaN while all countries had 0 points.
- The top users list only refreshed once a minute; it now updates with every vote.
- Timestamps were sent without a timezone, so "Last vote: x ago" was wrong whenever the browser and backend were in
  different time zones.
- `font.css` was an unfilled Google Fonts template (invalid CSS); Noto fonts are now installed on the Pi instead.
- Many accidental global variables, `innerHTML` used for plain text.

## Removed

From LiveVote (still in git history): `stream.py` (Selenium), `messages.py` (replaced by `python chat.py <id>`),
`setup_db.py`, `alter.txt` (both merged into `migrate.py`), `dependecy.sh` (replaced by `install_pi.sh`), tracked
`__pycache__` files. Dependencies `numpy`, `requests`, `yt-dlp` and `countryinfo` were unused.

From LiveVoteWeb: `font.css`.

Untracked local files were **not** deleted, only added to `.gitignore`. These are leftovers you may want to delete
yourself: `a.py`, `a.png`, `output.mp4`, `chromedriver`, `geckodriver`, `hidden_cursor`, `videos/`, `off_topic/`
(1.7 GB, unrelated experiments) in LiveVote; `capture.py`, `index_old.html`, `out.mp4`, `videos/`, `cached_media/`
in LiveVoteWeb.
