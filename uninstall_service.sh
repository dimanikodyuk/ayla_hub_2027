#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
[[ "$(systemctl show ayla-hub-2027.service -p WorkingDirectory --value)" == "$(pwd -P)" ]] || { echo "Unit належить іншій папці або відсутній"; exit 1; }
echo "Видалення лише systemd-сервісу Ayla Hub 2027. Проєкти та data залишаються."
read -r -p "Продовжити? [y/N] " ans
[[ "$ans" == y || "$ans" == Y ]] || exit 0
sudo systemctl disable --now ayla-hub-2027.service
sudo rm -f /etc/systemd/system/ayla-hub-2027.service
sudo systemctl daemon-reload
echo "Перевір окремі правила sudoers: ls /etc/sudoers.d/ayla-hub-*"
echo "Видали лише ті правила, які більше не потрібні."
