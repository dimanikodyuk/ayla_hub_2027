#!/usr/bin/env bash
# Explicit one-time grant for rebooting only this Hub service from its web UI.
set -euo pipefail
if [[ $EUID -eq 0 ]]; then
  echo "Запускай від користувача Hub (pi), без sudo."; exit 1
fi
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
DIR="$(pwd -P)"
USER_NAME="$(id -un)"
UNIT=ayla-hub-2027.service
[[ "$USER_NAME" =~ ^[A-Za-z0-9_-]+$ ]] || exit 1
command -v systemctl >/dev/null && command -v sudo >/dev/null || { echo "Потрібні systemd і sudo"; exit 1; }
OWNER="$(systemctl show "$UNIT" -p User --value)"
WD="$(systemctl show "$UNIT" -p WorkingDirectory --value)"
FRAGMENT="$(systemctl show "$UNIT" -p FragmentPath --value)"
if [[ "$OWNER" != "$USER_NAME" || ! -d "$WD" || "$(realpath -e "$WD")" != "$DIR" || "$FRAGMENT" != "/etc/systemd/system/$UNIT" || ! -f "$FRAGMENT" || -w "$FRAGMENT" || "$(stat -c '%u' "$FRAGMENT")" != 0 ]]; then
  echo "Відмовлено: unit має належати цьому проєкту та користувачу $USER_NAME, конфігурація — root-owned."
  exit 1
fi
echo "Буде дозволено лише /usr/bin/systemctl --no-block restart $UNIT"
echo "Старий ayla-hub.service, stop/disable, інші служби та права root не надаються."
read -r -p "Дозволити перезапуск Hub із вебу? [y/N] " ANSWER
if [[ "$ANSWER" != y && "$ANSWER" != Y ]]; then echo "Скасовано."; exit 0; fi
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
printf '%s ALL=(root) NOPASSWD: /usr/bin/systemctl --no-block restart %s\n' "$USER_NAME" "$UNIT" > "$TMP"
sudo visudo -cf "$TMP"
HASH="$(printf '%s:%s' "$USER_NAME" "$UNIT" | sha256sum | cut -c1-16)"
TARGET="/etc/sudoers.d/ayla-hub-self-restart-$HASH"
sudo install -o root -g root -m 0440 "$TMP" "$TARGET"
sudo -n -l /usr/bin/systemctl --no-block restart "$UNIT" >/dev/null
echo "Дозвіл встановлено. Відкрий Налаштування → Керування Hub."
echo "Скасування дозволу: sudo rm $TARGET"
