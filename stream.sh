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
# Every setting below can be overridden in .env or the environment.
# The Raspberry Pi 5 has no hardware H.264 encoder, so encoding is done in software (libx264). 1080p30 with
# preset "veryfast" fits on a Pi 5; if --test reports speed < 1.0x, see "Tuning" in README.md.

set -uo pipefail
cd "$(dirname "$0")"

# Read settings from .env WITHOUT executing it: `source .env` ran the file as bash code, so a `$` or backtick in
# e.g. DB_PASSWD was expanded/executed. Only the keys below are read; real environment variables take precedence.
STREAM_KEYS="YT_STREAM_KEY PAGE_URL WIDTH HEIGHT FPS OUTPUT_SIZE X264_PRESET VIDEO_BITRATE AUDIO_BITRATE MUSIC
             MUSIC_VOLUME DISPLAY_NUM RTMP_URL EXTRA_CHROMIUM_FLAGS CHROMIUM BANNER"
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

# bitrate in kbit/s from "4000k", "4.5M" or "4000000"
to_kbit() {
    awk -v v="$1" 'BEGIN { n = v + 0; u = substr(v, length(v));
        if (u == "M" || u == "m") n *= 1000; else if (u != "k" && u != "K" && n > 100000) n /= 1000;
        if (n < 100) exit 1; printf "%d", n }'
}
VIDEO_KBIT="$(to_kbit "$VIDEO_BITRATE")" || { echo "Error: invalid VIDEO_BITRATE '$VIDEO_BITRATE' (e.g. 4000k)" >&2; exit 1; }

TEST_MODE=0
[ "${1:-}" = "--test" ] && TEST_MODE=1

if [ $TEST_MODE = 0 ] && [ -z "${YT_STREAM_KEY:-}" ]; then
    echo "Error: YT_STREAM_KEY is not set in .env (or run ./stream.sh --test)" >&2
    exit 1
fi

for cmd in Xvfb ffmpeg; do
    command -v "$cmd" >/dev/null || { echo "Error: $cmd is not installed (see install_pi.sh)" >&2; exit 1; }
done
# CHROMIUM=/path/to/browser to choose one; Google Chrome works too (handy for testing on a PC)
CHROMIUM="${CHROMIUM:-$(command -v chromium || command -v chromium-browser || command -v google-chrome || true)}"
[ -n "$CHROMIUM" ] || { echo "Error: chromium is not installed (see install_pi.sh)" >&2; exit 1; }

export DISPLAY=":${DISPLAY_NUM}"
PROFILE_DIR="$(mktemp -d /tmp/livevote-chromium.XXXXXX)"
PIDS=()

BROWSER_LOOP=""

cleanup() {
    trap - EXIT INT TERM
    echo "Stopping..."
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
        echo "Error: display $DISPLAY is in use by process $owner (another stream.sh?). Set DISPLAY_NUM." >&2
        exit 1
    fi
    echo "Removing stale X lock of display $DISPLAY"
    rm -f "$LOCK" "$SOCKET"
fi

Xvfb "$DISPLAY" -screen 0 "${WIDTH}x${HEIGHT}x24" -nolisten tcp -ac &
XVFB_PID=$!
PIDS+=($XVFB_PID)
for _ in $(seq 50); do [ -S "$SOCKET" ] && break; kill -0 $XVFB_PID 2>/dev/null || break; sleep 0.1; done
if ! [ -S "$SOCKET" ] || ! kill -0 $XVFB_PID 2>/dev/null; then
    echo "Error: Xvfb did not start" >&2
    exit 1
fi

# Without its screen nothing can recover: if Xvfb dies, stop everything (systemd then restarts the whole pipeline).
(
    while kill -0 $XVFB_PID 2>/dev/null; do sleep 5; done
    echo "Xvfb died, stopping the stream (systemd restarts it)" >&2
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
    echo "Note: no fallback picture ($BANNER missing or imagemagick not installed): the screen is black while the browser restarts."
fi

# --- 2. browser ----------------------------------------------------------------------------------------------------
echo "Waiting for the page at $PAGE_URL ..."
for _ in $(seq 60); do curl -sf -o /dev/null "$PAGE_URL" && break; sleep 1; done

SEP='?'; [[ "$PAGE_URL" == *\?* ]] && SEP='&'
(
    # On Ctrl+C / stop the signal also hits Chromium: leave instead of "restarting" it during shutdown
    trap 'exit 0' INT TERM
    exec 2>/dev/null  # no bash "Killed" notices with Chromium's whole command line when it crashes
    while true; do
        # Only start the browser when the page answers: Chromium shows its "site can't be reached" page forever if
        # the web server is down at that moment (no retry in kiosk mode). Meanwhile the stream shows the banner.
        waited=0
        until curl -sf -o /dev/null --max-time 5 "$PAGE_URL"; do
            [ $waited = 0 ] && echo "Page not reachable at $PAGE_URL, showing the fallback picture until it is..."
            waited=1
            sleep 3
        done
        [ $waited = 1 ] && echo "Page reachable again, starting the browser"
        # fresh profile on every start: no "restore pages?" prompt or half-written state after a crash
        rm -rf "$PROFILE_DIR" && mkdir -p "$PROFILE_DIR"
        # --disable-gpu: there is no GPU inside Xvfb; Chromium's plain software compositor is cheaper than emulating
        # a GPU (SwiftShader). The background/occlusion flags stop Chromium from throttling an "invisible" window.
        # shellcheck disable=SC2086
        "$CHROMIUM" \
            --kiosk --app="${PAGE_URL}${SEP}fps=${FPS}" \
            --window-position=0,0 --window-size="${WIDTH},${HEIGHT}" --force-device-scale-factor=1 \
            --user-data-dir="$PROFILE_DIR" \
            --no-first-run --no-default-browser-check --noerrdialogs --disable-infobars --disable-session-crashed-bubble \
            --disable-features=Translate,MediaRouter --disable-component-update --password-store=basic \
            --disable-gpu --hide-scrollbars \
            --disable-background-timer-throttling --disable-renderer-backgrounding \
            --disable-backgrounding-occluded-windows \
            $EXTRA_CHROMIUM_FLAGS \
            >/dev/null 2>&1 &
        wait $!
        echo "Chromium exited, restarting in 2 seconds..."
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
    echo "No $MUSIC found, streaming silence (YouTube requires an audio track)."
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

FFMPEG_PID=""

# ffmpeg runs in the background and the script waits with the `wait` builtin: a trapped signal (Ctrl+C, kill)
# interrupts `wait` at once, whereas a foreground ffmpeg would postpone the signal until ffmpeg ends on its own
# (in live mode: never). -nostdin: a background ffmpeg must not read the terminal.
run_ffmpeg() {
    ffmpeg -nostdin -hide_banner -loglevel warning -stats \
        -thread_queue_size 1024 -f x11grab -draw_mouse 0 -framerate "$FPS" \
        -video_size "${WIDTH}x${HEIGHT}" -i "${DISPLAY}.0+0,0" \
        "${AUDIO_IN[@]}" \
        -map 0:v -map 1:a \
        -vf "$VFILTER" \
        -c:v libx264 -preset "$X264_PRESET" -profile:v high \
        -b:v "${VIDEO_KBIT}k" -maxrate "${VIDEO_KBIT}k" -bufsize "$(( VIDEO_KBIT * 2 ))k" \
        -g $(( FPS * 2 )) -keyint_min "$FPS" \
        -af "aresample=async=1,volume=${MUSIC_VOLUME}" -c:a aac -b:a "$AUDIO_BITRATE" -ar 44100 -ac 2 \
        "${OUT[@]}" &
    FFMPEG_PID=$!
    wait "$FFMPEG_PID"
}

if [ $TEST_MODE = 1 ]; then
    echo "Test: encoding ${TEST_SECONDS:-60} s to stream_test.flv. Watch 'speed=': it must stay at ~1.0x for a stable stream."
    run_ffmpeg
    echo "Done. Check stream_test.flv for smoothness (e.g. with mpv/vlc)."
    exit 0
fi

echo "Streaming ${WIDTH}x${HEIGHT}@${FPS} (${OUTPUT_SIZE:-native}) to YouTube..."
while true; do
    run_ffmpeg
    echo "ffmpeg exited, restarting stream in 2 seconds..."
    sleep 2
done
