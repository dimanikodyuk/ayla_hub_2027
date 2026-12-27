#!/usr/bin/env bash
set -euo pipefail
if [[ $EUID -eq 0 ]]; then
  echo "Запускай від звичайного користувача (pi), без sudo."; exit 1
fi
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
DIR="$(pwd -P)"
USER_NAME="$(id -un)"
ROOT="${HOME}"
PORT="${AYLA_HUB_PORT:-8200}"
UNIT="ayla-hub-2027.service"
HOST="${AYLA_HUB_HOST:-0.0.0.0}"
[[ "$PORT" =~ ^[0-9]+$ ]] && (( PORT>0 && PORT<=65535 )) || { echo "Некоректний порт"; exit 1; }
[[ "$HOST" == "0.0.0.0" || "$HOST" == "127.0.0.1" ]] || { echo "HOST: 0.0.0.0 або 127.0.0.1"; exit 1; }
[[ "$DIR" =~ ^/[A-Za-z0-9_./-]+$ && "$USER_NAME" =~ ^[a-zA-Z0-9_-]+$ ]] || { echo "Потрібен шлях без пробілів і спецсимволів, наприклад /home/pi/ayla_hub"; exit 1; }
python3 -c 'import sys; assert sys.version_info >= (3,10), "Python 3.10+ required"'
if ! command -v systemctl >/dev/null || ! command -v sudo >/dev/null; then echo "Потрібні systemd та sudo"; exit 1; fi
if [[ -f "/etc/systemd/system/$UNIT" ]]; then
  EXISTING="$(systemctl show "$UNIT" -p WorkingDirectory --value)"
  DROPINS="$(systemctl show "$UNIT" -p DropInPaths --value)"
  if [[ "$EXISTING" != "$DIR" || -n "$DROPINS" ]]; then
    echo "Конфлікт: $UNIT уже належить іншій папці або має drop-in. Нічого не змінено."; exit 1
  fi
fi
if [[ ! -f "$DIR/data/config.json" ]]; then
  umask 077
  python3 hub.py --configure --root "$ROOT"
fi
chmod 700 "$DIR/data"
# The Hub runs only as the installing user, not as root.
tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
cat > "$tmp" <<EOF
[Unit]
Description=Ayla Hub 2027 - local project manager
After=network.target

[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$DIR
ExecStart=/usr/bin/python3 $DIR/hub.py --host $HOST --port $PORT
Restart=on-failure
RestartSec=5
UMask=0077
Environment=PYTHONUNBUFFERED=1
# NoNewPrivileges is intentionally not enabled: explicit sudoers grants
# are required for systemctl actions on individually approved services.
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
# The explicitly approved root helper archives local unit files.
sudo install -m 0644 "$tmp" "/etc/systemd/system/$UNIT"
sudo systemctl daemon-reload
sudo systemctl enable "$UNIT"
sudo systemctl restart "$UNIT"
sleep 2
sudo systemctl --no-pager --full status ayla-hub-2027.service || {
  echo "Hub не стартував: sudo journalctl -u ayla-hub-2027.service -n 50 --no-pager"; exit 1;
}
echo
echo "Готово. Веб: http://$(hostname -I | awk '{print $1}'):$PORT"
echo "Якщо HOST=127.0.0.1, використовуй SSH-тунель. Не відкривай порт в інтернет."
