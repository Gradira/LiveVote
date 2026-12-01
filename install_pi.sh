#!/bin/bash
#
# One-time setup on a Raspberry Pi (tested target: Pi 5, Raspberry Pi OS Bookworm/Trixie 64-bit, Lite or Desktop).
# Expects LiveVoteWeb next to this folder (override with WEB_DIR=/path/to/LiveVoteWeb).
#
#   ./install_pi.sh             install packages, Python venv and systemd services
#   ./install_pi.sh --mariadb   additionally install a local MariaDB server
set -euo pipefail
cd "$(dirname "$0")"
BACKEND_DIR="$(pwd)"
WEB_DIR="$(cd "${WEB_DIR:-../LiveVoteWeb}" && pwd)"

echo "== System packages"
sudo apt-get update
sudo apt-get install -y python3-venv python3-dev ffmpeg xvfb imagemagick rclone curl caddy \
    fonts-noto-core fonts-noto-color-emoji
# The caddy package starts its own default site on port 80; LiveVote runs Caddy through livevote-web instead.
sudo systemctl disable --now caddy 2>/dev/null || true
sudo apt-get install -y chromium || sudo apt-get install -y chromium-browser
if [ "${1:-}" = "--mariadb" ]; then
    sudo apt-get install -y mariadb-server
fi

echo "== Python environment"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.lock  # exact tested versions, see the file

if [ ! -f .env ]; then
    cp .env.example .env
    echo "Created .env from .env.example - edit it (YT_VIDEO_ID, YT_STREAM_KEY, database)."
fi

echo "== Admin tool"
chmod +x livevote-admin
sudo ln -sf "$BACKEND_DIR/livevote-admin" /usr/local/bin/livevote-admin
echo "livevote-admin installed (try: livevote-admin status)"

echo "== Web server config"
sudo mkdir -p /etc/livevote
sed -e "s|@WEB_DIR@|$WEB_DIR|g" deploy/Caddyfile | sudo tee /etc/livevote/Caddyfile >/dev/null
caddy validate --config /etc/livevote/Caddyfile --adapter caddyfile >/dev/null && echo "Caddyfile OK"

echo "== systemd services"
for unit in deploy/livevote-*.service deploy/livevote-*.timer; do
    sed -e "s|@USER@|$USER|g" -e "s|@BACKEND_DIR@|$BACKEND_DIR|g" -e "s|@WEB_DIR@|$WEB_DIR|g" "$unit" \
        | sudo tee "/etc/systemd/system/$(basename "$unit")" >/dev/null
done
sudo systemctl daemon-reload
sudo systemctl enable livevote-backend livevote-web livevote-stream
sudo systemctl enable --now livevote-export.timer

cat <<MSG

Done. Next steps:
  1. edit $BACKEND_DIR/.env
  2. (existing MySQL/MariaDB data) .venv/bin/python migrate.py
  3. ./stream.sh --test             # check the Pi keeps up (speed ~1.0x)
  4. sudo systemctl start livevote-backend livevote-web livevote-stream
     journalctl -fu livevote-stream # logs
  5. (optional) public website: see "Public website" in README.md
  6. (optional) admin panel login / Discord bot: see "Admin tools" in README.md
MSG
