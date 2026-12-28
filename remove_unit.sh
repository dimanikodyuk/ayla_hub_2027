#!/usr/bin/env bash
# Installed root-owned as /usr/local/sbin/ayla-hub-2027-remove-unit.
# Must never grant sudo permission to a user-writable copy of this script.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077
[[ $EUID -eq 0 && -n "${SUDO_USER:-}" && "$SUDO_USER" != root && $# -eq 1 ]] || exit 1
UNIT="$1"
[[ "$UNIT" =~ ^[A-Za-z0-9][A-Za-z0-9_.@-]*\.service$ && "$UNIT" != ayla-hub.service && "$UNIT" != ayla-hub-2027.service ]] || { echo "Сервіс заборонено"; exit 1; }
FILE="/etc/systemd/system/$UNIT"
[[ -f "$FILE" && ! -L "$FILE" && "$(stat -c '%u' "$FILE")" == 0 ]] || { echo "Лише звичайний локальний root-owned unit у /etc/systemd/system"; exit 1; }
MODE="$(stat -c '%a' "$FILE")"
(( (8#$MODE & 0022) == 0 )) || { echo "Небезпечні права на unit-файл"; exit 1; }
[[ "$(systemctl show "$UNIT" -p FragmentPath --value)" == "$FILE" ]] || { echo "Unit-файл не збігається"; exit 1; }
[[ "$(systemctl show "$UNIT" -p User --value)" == "$SUDO_USER" ]] || { echo "Сервіс не належить користувачу Hub"; exit 1; }
HOME_DIR="$(getent passwd "$SUDO_USER" | cut -d: -f6)"
[[ -n "$HOME_DIR" ]] || exit 1
HOME_DIR="$(realpath -e "$HOME_DIR")"
WD="$(systemctl show "$UNIT" -p WorkingDirectory --value)"
[[ -n "$WD" ]] || exit 1
WD="$(realpath -e "$WD")"
[[ "$WD" == "$HOME_DIR/"* && "$WD" != "$HOME_DIR/ayla_hub" && "$WD" != "$HOME_DIR/ayla_hub_2027" ]] || { echo "Робоча папка не дозволена"; exit 1; }
[[ "$(systemctl show "$UNIT" -p ActiveState --value)" == inactive && "$(systemctl show "$UNIT" -p UnitFileState --value)" == disabled ]] || { echo "Спочатку Stop та Disable"; exit 1; }
[[ -z "$(systemctl show "$UNIT" -p DropInPaths --value)" ]] || { echo "Unit має drop-in конфігурацію: видаляй вручну через SSH"; exit 1; }
ARCHIVE=/var/backups/ayla-hub-2027-units
install -d -m 0700 -o root -g root "$ARCHIVE"
DEST="$(mktemp -d "$ARCHIVE/$UNIT.XXXXXXXX")"
cp -p -- "$FILE" "$DEST/$UNIT"
rm -- "$FILE"
if ! systemctl daemon-reload; then
  cp -p -- "$DEST/$UNIT" "$FILE"
  systemctl daemon-reload || true
  echo "Не вдалося перезавантажити systemd; unit відновлено"
  exit 1
fi
echo "Unit видалено, копія: $DEST/$UNIT"
