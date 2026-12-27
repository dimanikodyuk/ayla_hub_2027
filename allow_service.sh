#!/usr/bin/env bash
# Explicit per-unit permissions; grant only the selected project's service.
set -euo pipefail
if [[ $EUID -eq 0 ]]; then echo "Запускай без sudo від користувача Hub."; exit 1; fi
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
[[ $# -eq 1 ]] || { echo "Використання: ./allow_service.sh ayla-rsi-hunter або ./allow_service.sh --all"; exit 1; }
USER_NAME="$(id -un)"
[[ "$USER_NAME" =~ ^[A-Za-z0-9_-]+$ ]] || exit 1
HOME_DIR="$(realpath -e "$HOME")"
eligible() {
  local unit="$1" fragment owner wd mode
  [[ "$unit" =~ ^[A-Za-z0-9][A-Za-z0-9_.@-]*\.service$ && "$unit" != ayla-hub.service && "$unit" != ayla-hub-2027.service ]] || return 1
  fragment="$(systemctl show "$unit" -p FragmentPath --value 2>/dev/null)" || return 1
  owner="$(systemctl show "$unit" -p User --value 2>/dev/null)" || return 1
  wd="$(systemctl show "$unit" -p WorkingDirectory --value 2>/dev/null)" || return 1
  [[ "$owner" == "$USER_NAME" && "$fragment" == /etc/systemd/system/* && -f "$fragment" && ! -w "$fragment" && "$(stat -c '%u' "$fragment")" == 0 && -n "$wd" && -d "$wd" ]] || return 1
  wd="$(realpath -e "$wd")" || return 1
  [[ "$wd" == "$HOME_DIR/"* && "$wd" != "$HOME_DIR/ayla_hub" && "$wd" != "$HOME_DIR/ayla_hub_2027" ]]
}
UNITS=()
if [[ "$1" == --all ]]; then
  while read -r unit _; do
    if eligible "$unit"; then UNITS+=("$unit"); fi
  done < <(systemctl list-unit-files --type=service --no-legend --no-pager)
else
  UNIT="$1"; [[ "$UNIT" == *.service ]] || UNIT+=".service"
  if ! eligible "$UNIT"; then echo "Відмовлено: сервіс має бути локальним unit-файлом під /etc/systemd/system, User=$USER_NAME та WorkingDirectory у $HOME_DIR."; exit 1; fi
  UNITS+=("$UNIT")
fi
(( ${#UNITS[@]} > 0 )) || { echo "Доступних сервісів не знайдено"; exit 0; }
echo "Дозволи тільки для таких сервісів користувача $USER_NAME:"
printf '  %s\n' "${UNITS[@]}"
echo "Кожен дозвіл — точний start/stop/restart/enable/disable та захищений helper архівування unit."
read -r -p "Підтвердити дозволи? [y/N] " ans
[[ "$ans" == y || "$ans" == Y ]] || exit 0
sudo install -o root -g root -m 0755 remove_unit.sh /usr/local/sbin/ayla-hub-2027-remove-unit
TMP="$(mktemp)"; trap 'rm -f "$TMP"' EXIT
for UNIT in "${UNITS[@]}"; do
  if ! eligible "$UNIT"; then echo "Пропущено $UNIT (змінилася конфігурація)"; continue; fi
  HASH="$(printf '%s' "$USER_NAME:$UNIT" | sha256sum | cut -c1-16)"
  printf '%s ALL=(root) NOPASSWD: /usr/bin/systemctl start %s, /usr/bin/systemctl stop %s, /usr/bin/systemctl restart %s, /usr/bin/systemctl enable %s, /usr/bin/systemctl disable %s, /usr/local/sbin/ayla-hub-2027-remove-unit %s\n' "$USER_NAME" "$UNIT" "$UNIT" "$UNIT" "$UNIT" "$UNIT" "$UNIT" >"$TMP"
  sudo visudo -cf "$TMP"
  sudo install -o root -g root -m 0440 "$TMP" "/etc/sudoers.d/ayla-hub-$HASH"
  echo "Дозволено $UNIT; скасування: sudo rm /etc/sudoers.d/ayla-hub-$HASH"
done
