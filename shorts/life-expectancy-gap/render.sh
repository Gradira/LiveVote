#!/bin/bash
# Renders short.html (+ data.json) to short.mp4: 1080x1920, 30 fps, music from ../../music.mp3 if present.
# Uses its own virtual screen (:97), so it can run next to the stream.
set -euo pipefail
cd "$(dirname "$0")"
DUR="${DUR:-34}"       # length of the finished Short in seconds
DISPLAY_NUM=97
TMP="$(mktemp -d)"
trap 'kill $XVFB $CHROME 2>/dev/null || true; sleep 1; rm -rf "$TMP" 2>/dev/null || true' EXIT

# page with the data embedded (file:// pages can't fetch data.json)
python3 -c "import sys; d=open('data.json').read(); s=open('short.html').read(); open('short.build.html','w').write(s.replace('/*DATA*/null', d))"

Xvfb ":$DISPLAY_NUM" -screen 0 1080x1920x24 -nolisten tcp >/dev/null 2>&1 & XVFB=$!
sleep 1
CHROME_BIN="$(command -v chromium || command -v chromium-browser || command -v google-chrome)"
DISPLAY=":$DISPLAY_NUM" "$CHROME_BIN" --kiosk --app="file://$PWD/short.build.html" --window-position=0,0 \
    --window-size=1080,1920 --force-device-scale-factor=1 --user-data-dir="$TMP/profile" --no-first-run \
    --no-default-browser-check --allow-file-access-from-files --disable-gpu --hide-scrollbars \
    --disable-features=Translate >/dev/null 2>&1 & CHROME=$!

# record generously, then cut from the first non-black frame
ffmpeg -v error -f x11grab -draw_mouse 0 -framerate 30 -video_size 1080x1920 -i ":$DISPLAY_NUM.0" \
    -t "$((DUR + 10))" -c:v libx264 -preset veryfast -crf 10 -pix_fmt yuv420p "$TMP/raw.mp4"
# first frame that shows the hook: dark background (low average brightness) with bright text (high maximum).
# Before that the recording shows Chrome's empty white window and/or the black page while it loads.
START=$(ffmpeg -i "$TMP/raw.mp4" -vf "signalstats,metadata=print:file=-" -an -f null - 2>/dev/null | python3 -c '
import sys
frames, cur = [], None
for line in sys.stdin:
    if "pts_time:" in line:
        cur = {"t": float(line.split("pts_time:")[1])}; frames.append(cur)
    elif cur is not None and "=" in line:
        k, v = line.strip().split("=", 1); cur[k.rsplit(".", 1)[-1]] = float(v)
ok = [f.get("YAVG", 255) < 70 and f.get("YMAX", 0) > 200 for f in frames]
print(next((frames[i]["t"] for i in range(len(ok) - 2) if ok[i] and ok[i + 1] and ok[i + 2]), 0))
')
echo "animation starts at ${START:-0} s of the recording"

MUSIC=../../music.mp3
if [ -f "$MUSIC" ]; then
    AUDIO=(-stream_loop -1 -i "$MUSIC" -filter_complex "[1:a]volume=0.35,afade=t=in:d=0.5,afade=t=out:st=$((DUR - 2)):d=2[a]" -map 0:v -map "[a]" -c:a aac -b:a 192k)
else
    AUDIO=(-map 0:v)
fi
ffmpeg -v error -y -ss "${START:-0}" -i "$TMP/raw.mp4" "${AUDIO[@]}" -t "$DUR" \
    -c:v libx264 -preset slow -crf 18 -profile:v high -pix_fmt yuv420p -r 30 -movflags +faststart short.mp4
rm -f short.build.html
echo "done: $PWD/short.mp4"
