#!/usr/bin/env bash
# Grant narrowly scoped systemctl operations for a single existing non-root service.
set -euo pipefail
if [[ $EUID -eq 0 ]]; then echo "Запускай без sudo від користувача Hub."; exit 1; fi
[[ $# -eq 1 ]] || { echo "Використання: ./allow_service.sh ayla-rsi-hunter.service"; exit 1; }
UNIT="$1"
USER_NAME="$(id -un)"
[[ "$UNIT" =~ ^[A-Za-z0-9][A-Za-z0-9_.@-]*\.service$ && "$UNIT" != ayla-hub.service ]] || { echo "Некоректний сервіс"; exit 1; }
[[ "$USER_NAME" =~ ^[A-Za-z0-9_-]+$ ]] || exit 1
FRAGMENT="$(systemctl show "$UNIT" -p FragmentPath --value)"
OWNER="$(systemctl show "$UNIT" -p User --value)"
WORKDIR="$(systemctl show "$UNIT" -p WorkingDirectory --value)"
[[ "$OWNER" == "$USER_NAME" ]] || { echo "Відмовлено: User сервісу має бути $USER_NAME, не root."; exit 1; }
[[ -n "$FRAGMENT" && -f "$FRAGMENT" && "$(stat -c '%u' "$FRAGMENT")" == 0 ]] || { echo "Unit-файл має існувати і належати root."; exit 1; }
[[ "$WORKDIR" == "$HOME/"* && -d "$WORKDIR" ]] || { echo "WorkingDirectory має бути всередині $HOME."; exit 1; }
# Disallow user-writable unit sources and reject ambiguous names containing syntax.
[[ ! -w "$FRAGMENT" ]] || { echo "Відмовлено: unit-файл доступний користувачу для запису."; exit 1; }
echo "Сервіс: $UNIT"
echo "User: $OWNER; WorkingDirectory: $WORKDIR; Unit: $FRAGMENT"
read -r -p "Дозволити Hub start/stop/restart/enable/disable лише цього сервісу? [y/N] " ans
[[ "$ans" == y || "$ans" == Y ]] || exit 0
HASH="$(printf '%s' "$USER_NAME:$UNIT" | sha256sum | cut -c1-16)"
TMP="$(mktemp)"; trap 'rm -f "$TMP"' EXIT
printf '%s ALL=(root) NOPASSWD: /usr/bin/systemctl start %s, /usr/bin/systemctl stop %s, /usr/bin/systemctl restart %s, /usr/bin/systemctl enable %s, /usr/bin/systemctl disable %s\n' "$USER_NAME" "$UNIT" "$UNIT" "$UNIT" "$UNIT" "$UNIT" >"$TMP"
sudo visudo -cf "$TMP"
sudo install -o root -g root -m 0440 "$TMP" "/etc/sudoers.d/ayla-hub-$HASH"
echo "Доступ дозволено. Для скасування: sudo rm /etc/sudoers.d/ayla-hub-$HASH"
