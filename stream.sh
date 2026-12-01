#!/bin/bash
#
# Streams the LiveVote page to YouTube.
#
#   Xvfb (virtual 1920x1080 screen)  ->  Chromium in kiosk mode showing the page
#   ffmpeg: x11grab the screen + loop music.mp3  ->  H.264/AAC  ->  RTMP (YouTube)
#
# Usage:
#   ./stream.sh          stream to YouTube (needs YT_STREAM_KEY in .env), restarts pieces that die
#   ./stream.sh --test   encode 60 s (TEST_SECONDS=n for another length) into stream_test.flv instead and report whether the Pi keeps up
#
# Maintenance mode: while the file MAINTENANCE_FILE (default: maintenance.flag next to this script) exists, the browser
# is stopped and the stream shows the fallback picture; ffmpeg keeps streaming, so YouTube sees no interruption. The
# browser starts again within a second after the file is removed. A scheduled maintenance (with an end time) shows the
# countdown page maintenance.html instead of the picture, and ends by itself at that time. Switch it with `livevote-admin maintenance on|off`,
# the Discord bot or the admin panel (or simply create/delete the file).
#
# Page override: while the file PAGE_OVERRIDE_FILE (default: page.override) holds a local URL, the browser shows that
# page instead of PAGE_URL, e.g. the offline stress test (`livevote-admin stress ...`). Like maintenance mode it only
# restarts the browser, so the YouTube broadcast keeps running. Only 127.0.0.1 / localhost addresses are accepted.
#
# Every setting below can be overridden in .env or the environment.
# The Raspberry Pi 5 has no hardware H.264 encoder, so encoding is done in software (libx264). 1080p30 with
# preset "veryfast" fits on a Pi 5; if --test reports speed < 1.0x, see "Tuning" in README.md.

set -uo pipefail
cd "$(dirname "$0")" || exit 1

# Read settings from .env WITHOUT executing it: `source .env` ran the file as bash code, so a `$` or backtick in
# e.g. DB_PASSWD was expanded/executed. Only the keys below are read; real environment variables take precedence.
STREAM_KEYS="YT_STREAM_KEY PAGE_URL WIDTH HEIGHT FPS OUTPUT_SIZE X264_PRESET VIDEO_BITRATE AUDIO_BITRATE MUSIC
             MUSIC_VOLUME DISPLAY_NUM RTMP_URL EXTRA_CHROMIUM_FLAGS CHROMIUM BANNER MAINTENANCE_FILE PAGE_OVERRIDE_FILE
             LOG_FILE"
load_env() {
    [ -f .env ] || return 0
    local line key value
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        [[ "$line" =~ ^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)[[:space:]]*=[[:space:]]*(.*)$ ]] || continue
        key="${BASH_REMATCH[2]}"
        value="${BASH_REMATCH[3]}"
        [[ " ${STREAM_KEYS//$'\n'/ } " == *" $key "* ]] || continue
        if [[ "$value" =~ ^\"(.*)\"[[:space:]]*(#.*)?$ ]] || [[ "$value" =~ ^\'(.*)\'[[:space:]]*(#.*)?$ ]]; then
            value="${BASH_REMATCH[1]}"
        else
            value="${value%%[[:space:]]#*}"                # inline comment
            value="${value%"${value##*[![:space:]]}"}"     # trailing whitespace
        fi
        [ -z "${!key+x}" ] && export "$key=$value"
    done < .env
}
load_env

PAGE_URL="${PAGE_URL:-http://127.0.0.1:8080/}"
WIDTH="${WIDTH:-1920}"
HEIGHT="${HEIGHT:-1080}"
FPS="${FPS:-30}"
OUTPUT_SIZE="${OUTPUT_SIZE:-}"            # e.g. 1280x720 to downscale before encoding (much cheaper)
X264_PRESET="${X264_PRESET:-veryfast}"
VIDEO_BITRATE="${VIDEO_BITRATE:-4000k}"
AUDIO_BITRATE="${AUDIO_BITRATE:-128k}"
MUSIC="${MUSIC:-music.mp3}"
BANNER="${BANNER:-banner.png}"
MUSIC_VOLUME="${MUSIC_VOLUME:-1.0}"
DISPLAY_NUM="${DISPLAY_NUM:-99}"
RTMP_URL="${RTMP_URL:-rtmp://a.rtmp.youtube.com/live2}"
EXTRA_CHROMIUM_FLAGS="${EXTRA_CHROMIUM_FLAGS:-}"
MAINTENANCE_FILE="${MAINTENANCE_FILE:-maintenance.flag}"   # relative paths: relative to this directory
PAGE_OVERRIDE_FILE="${PAGE_OVERRIDE_FILE:-page.override}"
LOG_FILE="${LOG_FILE:-logs/livevote.log}"

# log LEVEL MESSAGE: prints the message (journal) and appends it to the backend's log file (eventlog.py), shown in the
# admin panel. Same JSON layout as eventlog.py writes it; the backend rotates the file.
mkdir -p "$(dirname "$LOG_FILE")" 2>/dev/null
log() {
    local level="$1" msg
    shift
    msg="$*"
    echo "$msg"  # stdout: the browser loop silences its stderr
    msg="${msg//\\/\\\\}"
    msg="${msg//\"/\\\"}"
    msg="${msg//[$'\001'-$'\037']/}"
    # bash built-ins only, no `date` or `tr`: on `systemctl stop` the stop signal also hits every child process, which
    # would cut the "Stream stopping" line short. (EPOCHREALTIME uses the locale's decimal separator, "," in German.)
    local now="$EPOCHREALTIME" ts
    TZ=UTC printf -v ts '%(%Y-%m-%dT%H:%M:%S)T' "${now%[.,]*}"
    printf '{"t":"%s.%sZ","lvl":"%s","src":"stream","msg":"%s"}\n' "$ts" "${now: -6:3}" "$level" "$msg" \
        >> "$LOG_FILE" 2>/dev/null
}

# ffmpeg's live fps/speed for monitor.py: one tiny file in RAM, overwritten twice a second (no SD card writes)
PROGRESS_FILE="/dev/shm/livevote-ffmpeg-progress"

# bitrate in kbit/s from "4000k", "4.5M" or "4000000"
to_kbit() {
    awk -v v="$1" 'BEGIN { n = v + 0; u = substr(v, length(v));
        if (u == "M" || u == "m") n *= 1000; else if (u != "k" && u != "K" && n > 100000) n /= 1000;
        if (n < 100) exit 1; printf "%d", n }'
}
VIDEO_KBIT="$(to_kbit "$VIDEO_BITRATE")" || { log error "Not streaming: invalid VIDEO_BITRATE '$VIDEO_BITRATE' (e.g. 4000k)"; exit 1; }

TEST_MODE=0
[ "${1:-}" = "--test" ] && TEST_MODE=1

if [ $TEST_MODE = 0 ] && [ -z "${YT_STREAM_KEY:-}" ]; then
    log error "Not streaming: YT_STREAM_KEY is not set in .env (or run ./stream.sh --test)"
    exit 1
fi

for cmd in Xvfb ffmpeg; do
    command -v "$cmd" >/dev/null || { log error "Not streaming: $cmd is not installed (see install_pi.sh)"; exit 1; }
done
# CHROMIUM=/path/to/browser to choose one; Google Chrome works too (handy for testing on a PC).
# On Debian / Raspberry Pi OS the chromium program itself is used, not the /usr/bin/chromium wrapper: the wrapper adds
# the flags in /etc/chromium.d, among them --force-renderer-accessibility (keeps an accessibility tree in sync with
# every change of the constantly animating page) and GPU rasterization settings that don't apply inside Xvfb.
CHROMIUM="${CHROMIUM:-$( [ -x /usr/lib/chromium/chromium ] && echo /usr/lib/chromium/chromium ||
    command -v chromium || command -v chromium-browser || command -v google-chrome || true)}"
[ -n "$CHROMIUM" ] || { log error "Not streaming: chromium is not installed (see install_pi.sh)"; exit 1; }

export DISPLAY=":${DISPLAY_NUM}"
# Chromium must draw into Xvfb: started from a desktop session it otherwise picks Wayland and opens its window there
unset WAYLAND_DISPLAY
PROFILE_DIR="$(mktemp -d /tmp/livevote-chromium.XXXXXX)"
PIDS=()
FFMPEG_PID=""  # set before the cleanup trap: an early exit (e.g. display in use) must not trip `set -u`

BROWSER_LOOP=""

cleanup() {
    trap - EXIT INT TERM
    log info "Stream stopping"
    # 1. The browser restart loop first, with SIGKILL: bash postpones a trapped SIGTERM until the running Chromium
    #    exits, so a TERMed loop could outlive this script and keep relaunching Chromium (observed in testing).
    #    (disown first: otherwise bash prints a "Killed" notice with the loop's whole source code)
    if [ -n "$BROWSER_LOOP" ]; then disown "$BROWSER_LOOP" 2>/dev/null; kill -9 "$BROWSER_LOOP" 2>/dev/null; fi
    # 2. This run's Chromium processes, found by their unique profile directory (helpers aren't direct children)
    pkill -TERM -f -- "--user-data-dir=$PROFILE_DIR" 2>/dev/null
    for _ in 1 2 3 4 5 6; do pgrep -f -- "--user-data-dir=$PROFILE_DIR" >/dev/null || break; sleep 0.5; done
    pkill -KILL -f -- "--user-data-dir=$PROFILE_DIR" 2>/dev/null
    # 3. ffmpeg (let it finish the file/stream cleanly), then everything else (Xvfb, its watchdog)
    if [ -n "$FFMPEG_PID" ] && kill -0 "$FFMPEG_PID" 2>/dev/null; then
        kill -INT "$FFMPEG_PID" 2>/dev/null
        for _ in 1 2 3 4 5 6; do kill -0 "$FFMPEG_PID" 2>/dev/null || break; sleep 0.5; done
        kill -KILL "$FFMPEG_PID" 2>/dev/null
    fi
    for pid in "${PIDS[@]}"; do kill "$pid" 2>/dev/null; pkill -P "$pid" 2>/dev/null; done
    pkill -P $$ 2>/dev/null
    wait 2>/dev/null
    rm -rf "$PROFILE_DIR"
    rm -f "$PROGRESS_FILE"
}
trap cleanup EXIT
trap 'exit 0' INT TERM

# --- 1. virtual screen -------------------------------------------------------------------------------------------
# A crashed Xvfb leaves its lock file and socket behind: the new Xvfb would refuse to start, and the socket check
# below would wrongly report success. Remove them if their owner is gone.
LOCK="/tmp/.X${DISPLAY_NUM}-lock"
SOCKET="/tmp/.X11-unix/X${DISPLAY_NUM}"
if [ -f "$LOCK" ]; then
    owner="$(tr -cd '0-9' < "$LOCK")"
    if [ -n "$owner" ] && [ -d "/proc/$owner" ]; then
        log error "Not streaming: display $DISPLAY is in use by process $owner (another stream.sh?). Set DISPLAY_NUM."
        exit 1
    fi
    log info "Removing stale X lock of display $DISPLAY"
    rm -f "$LOCK" "$SOCKET"
fi

Xvfb "$DISPLAY" -screen 0 "${WIDTH}x${HEIGHT}x24" -nolisten tcp -ac &
XVFB_PID=$!
PIDS+=("$XVFB_PID")
for _ in $(seq 50); do [ -S "$SOCKET" ] && break; kill -0 $XVFB_PID 2>/dev/null || break; sleep 0.1; done
if ! [ -S "$SOCKET" ] || ! kill -0 $XVFB_PID 2>/dev/null; then
    log error "Not streaming: Xvfb (the virtual screen) did not start"
    exit 1
fi

# Without its screen nothing can recover: if Xvfb dies, stop everything (systemd then restarts the whole pipeline).
(
    while kill -0 $XVFB_PID 2>/dev/null; do sleep 5; done
    log error "Xvfb (the virtual screen) died, stopping the stream (systemd restarts it)"
    kill -TERM $$
) &
PIDS+=($!)

# --- 1b. fallback picture ---------------------------------------------------------------------------------------------
# banner.png is the background of the virtual screen. The browser window covers it while it runs; whenever the
# browser isn't showing (crash, restart, startup) ffmpeg captures the banner instead of a black screen, so the stream
# never shows a broken picture.
# ImageMagick's `display -window root` works on a bare Xvfb; feh silently does nothing without a window manager (tested).
if [ -f "$BANNER" ] && command -v display >/dev/null; then
    # (display exits with 1 even when it set the picture, so its exit code is ignored)
    display -window root -resize "${WIDTH}x${HEIGHT}!" "$BANNER" || true
    echo "Fallback picture: $BANNER"
else
    log warn "No fallback picture ($BANNER missing or imagemagick not installed): the stream is black while the browser restarts"
fi

# --- 2. browser ----------------------------------------------------------------------------------------------------
echo "Waiting for the page at $PAGE_URL ..."
for _ in $(seq 60); do curl -sf -o /dev/null "$PAGE_URL" && break; sleep 1; done

(
    # On Ctrl+C / stop the signal also hits Chromium: leave instead of "restarting" it during shutdown
    trap 'exit 0' INT TERM
    exec 2>/dev/null  # no bash "Killed" notices with Chromium's whole command line when it crashes
    # off | banner | countdown. A scheduled maintenance whose end has passed counts as off (the backend removes the file
    # and logs the end; if the backend is down, the stream still switches back on time).
    maintenance_state() {
        [ -f "$MAINTENANCE_FILE" ] || { echo off; return; }
        local until
        until="$(grep -o '"until": *"[^"]*"' "$MAINTENANCE_FILE" | sed 's/.*: *"//; s/"$//')"
        [ -z "$until" ] && { echo banner; return; }
        if [ "$(date +%s)" -ge "$(date -d "$until" +%s 2>/dev/null || echo 0)" ]; then
            echo off
            return
        fi
        echo countdown
    }
    # the page to show: the countdown during a scheduled maintenance, else the override file's local URL, else PAGE_URL
    page_url() {
        local url=""
        if [ "$(maintenance_state)" = countdown ]; then
            local base="${PAGE_URL%%\?*}"
            echo "${base%/*}/maintenance.html?$(grep -o '"page_query": *"[^"]*"' "$MAINTENANCE_FILE" | sed 's/.*: *"//; s/"$//')"
            return
        fi
        [ -s "$PAGE_OVERRIDE_FILE" ] && url="$(head -n 1 "$PAGE_OVERRIDE_FILE" | tr -d '\r\n ')"
        case "$url" in
            http://127.0.0.1[:/]*|http://localhost[:/]*) echo "$url" ;;
            *) echo "$PAGE_URL" ;;
        esac
    }
    stop_browser() {
        pkill -TERM -f -- "--user-data-dir=$PROFILE_DIR"
        for _ in 1 2 3 4 5 6; do pgrep -f -- "--user-data-dir=$PROFILE_DIR" >/dev/null || return 0; sleep 0.5; done
        pkill -KILL -f -- "--user-data-dir=$PROFILE_DIR"
    }
    while true; do
        if [ "$(maintenance_state)" = banner ]; then
            log info "Maintenance mode: browser stopped, streaming the fallback picture"
            while [ "$(maintenance_state)" = banner ]; do sleep 1; done
            log info "Maintenance mode ended, starting the browser"
        fi
        # Only start the browser when the page answers: Chromium shows its "site can't be reached" page forever if
        # the web server is down at that moment (no retry in kiosk mode). Meanwhile the stream shows the banner.
        url="$(page_url)"
        if [ "$url" != "$PAGE_URL" ]; then log info "Showing $url"; else log info "Showing the live page"; fi
        waited=0
        until [ "$(maintenance_state)" = banner ] || [ "$(page_url)" != "$url" ] || curl -sf -o /dev/null --max-time 5 "$url"; do
            [ $waited = 0 ] && log warn "Page not reachable at $url (web server down?), showing the fallback picture until it is"
            waited=1
            sleep 3
        done
        [ "$(maintenance_state)" = banner ] || [ "$(page_url)" != "$url" ] && continue
        [ $waited = 1 ] && log info "Page reachable again, starting the browser"
        sep='?'; [[ "$url" == *\?* ]] && sep='&'
        # fresh profile on every start: no "restore pages?" prompt or half-written state after a crash
        rm -rf "$PROFILE_DIR" && mkdir -p "$PROFILE_DIR"
        # --disable-gpu: there is no GPU inside Xvfb; Chromium's plain software compositor is cheaper than emulating
        # a GPU (SwiftShader). The background/occlusion flags stop Chromium from throttling an "invisible" window.
        # shellcheck disable=SC2086
        "$CHROMIUM" \
            --kiosk --app="${url}${sep}fps=${FPS}" \
            --window-position=0,0 --window-size="${WIDTH},${HEIGHT}" --force-device-scale-factor=1 \
            --user-data-dir="$PROFILE_DIR" \
            --no-first-run --no-default-browser-check --noerrdialogs --disable-infobars --disable-session-crashed-bubble \
            --disable-features=Translate,MediaRouter --disable-component-update --password-store=basic \
            --disable-gpu --hide-scrollbars --ozone-platform=x11 \
            --disable-background-timer-throttling --disable-renderer-backgrounding \
            --disable-backgrounding-occluded-windows \
            $EXTRA_CHROMIUM_FLAGS \
            >/dev/null 2>&1 &
        browser=$!
        # wait for Chromium to exit, checking every second for maintenance mode or a different page
        while kill -0 "$browser" 2>/dev/null; do
            if [ "$(maintenance_state)" = banner ] || [ "$(page_url)" != "$url" ]; then
                stop_browser
                break
            fi
            sleep 1
        done
        wait "$browser" 2>/dev/null
        code=$?
        [ "$(maintenance_state)" = banner ] || [ "$(page_url)" != "$url" ] && continue
        how="code $code"
        [ "$code" -gt 128 ] && how="killed by SIG$(kill -l $((code - 128)) 2>/dev/null || echo $((code - 128)))"
        log warn "Browser exited unexpectedly ($how), restarting in 2 seconds (the stream shows the fallback picture)"
        sleep 2
    done
) &
BROWSER_LOOP=$!
PIDS+=($!)
sleep 5  # let the page connect and render once

# --- 3. encoder ----------------------------------------------------------------------------------------------------
if [ -f "$MUSIC" ]; then
    AUDIO_IN=(-thread_queue_size 1024 -stream_loop -1 -re -i "$MUSIC")
else
    log warn "No $MUSIC found, streaming silence (YouTube requires an audio track)"
    AUDIO_IN=(-f lavfi -i "anullsrc=channel_layout=stereo:sample_rate=44100")
fi

VFILTER="format=yuv420p"   # x11grab delivers RGB; without this x264 encodes 4:4:4 (twice the work, odd profile)
[ -n "$OUTPUT_SIZE" ] && VFILTER="scale=${OUTPUT_SIZE/x/:}:flags=bilinear,${VFILTER}"

if [ $TEST_MODE = 1 ]; then
    OUT=(-t "${TEST_SECONDS:-60}" -y -f flv stream_test.flv)
else
    # -rw_timeout: without it ffmpeg hangs forever when the RTMP server stops answering mid-stream, and the restart
    # loop below never runs (verified against a stalled server: hung indefinitely vs. exit after the timeout)
    OUT=(-rw_timeout 15000000 -flvflags no_duration_filesize -f flv "${RTMP_URL}/${YT_STREAM_KEY}")
fi


# ffmpeg runs in the background and the script waits with the `wait` builtin: a trapped signal (Ctrl+C, kill)
# interrupts `wait` at once, whereas a foreground ffmpeg would postpone the signal until ffmpeg ends on its own
# (in live mode: never). -nostdin: a background ffmpeg must not read the terminal.
# Keeps only the latest values of ffmpeg's -progress output (key=value lines, a block every ~0.5 s).
progress_writer() {
    local key value frame="" out=""
    while IFS='=' read -r key value; do
        case "$key" in
            frame) frame="$value" ;;
            out_time_us) out="$value" ;;
            progress) printf 'frame=%s out_us=%s at_ms=%s\n' "$frame" "$out" "$(date +%s%3N)" > "$PROGRESS_FILE" 2>/dev/null ;;
        esac
    done
}

# ffmpeg's warnings and errors into the log. A message that repeats (the same apart from numbers) is logged once a
# minute with a count, so a stuck warning can't flood the log.
ffmpeg_messages() {
    local line key last="" repeats=0 since=0
    while IFS= read -r line; do
        line="${line%$'\r'}"
        [ -z "$line" ] && continue
        # harmless on every start: x11grab only delivers frames once encoding runs
        [[ "$line" == *"not enough frames to estimate rate"* ]] && continue
        key="${line//[0-9]/#}"
        if [ "$key" = "$last" ] && [ $((SECONDS - since)) -lt 60 ]; then
            repeats=$((repeats + 1))
            continue
        fi
        [ $repeats -gt 0 ] && log warn "ffmpeg: the previous message repeated $repeats more times"
        log warn "ffmpeg: $line"
        last="$key"; since=$SECONDS; repeats=0
    done
    [ $repeats -gt 0 ] && log warn "ffmpeg: the previous message repeated $repeats more times"
}

run_ffmpeg() {
    # -nostats: the progress line goes to progress_writer only (with -stats it ended up in the journal as one
    # unreadable line of tens of kilobytes every few minutes); warnings and errors go to the log via ffmpeg_messages
    local stats=(-nostats)
    # --test: the live progress line on the terminal (watch speed=), nothing in the log
    [ $TEST_MODE = 1 ] && stats=(-stats)
    ffmpeg -nostdin -hide_banner -loglevel warning "${stats[@]}" -progress pipe:1 \
        -thread_queue_size 1024 -f x11grab -draw_mouse 0 -framerate "$FPS" \
        -video_size "${WIDTH}x${HEIGHT}" -i "${DISPLAY}.0+0,0" \
        "${AUDIO_IN[@]}" \
        -map 0:v -map 1:a \
        -vf "$VFILTER" \
        -c:v libx264 -preset "$X264_PRESET" -profile:v high \
        -b:v "${VIDEO_KBIT}k" -maxrate "${VIDEO_KBIT}k" -bufsize "$(( VIDEO_KBIT * 2 ))k" \
        -g $(( FPS * 2 )) -keyint_min "$FPS" \
        -af "aresample=async=1,volume=${MUSIC_VOLUME}" -c:a aac -b:a "$AUDIO_BITRATE" -ar 44100 -ac 2 \
        "${OUT[@]}" > >(progress_writer) 2> >(if [ $TEST_MODE = 1 ]; then cat >&2; else ffmpeg_messages; fi) &
    FFMPEG_PID=$!
    wait "$FFMPEG_PID"
}

if [ $TEST_MODE = 1 ]; then
    echo "Test: encoding ${TEST_SECONDS:-60} s to stream_test.flv. Watch 'speed=': it must stay at ~1.0x for a stable stream."
    run_ffmpeg
    echo "Done. Check stream_test.flv for smoothness (e.g. with mpv/vlc)."
    exit 0
fi

log info "Streaming ${WIDTH}x${HEIGHT}@${FPS} (${OUTPUT_SIZE:-native}, $X264_PRESET, $VIDEO_BITRATE) to YouTube"
while true; do
    run_ffmpeg
    code=$?
    log warn "ffmpeg exited (code $code), restarting the encoder in 2 seconds: YouTube sees a short interruption"
    sleep 2
done
