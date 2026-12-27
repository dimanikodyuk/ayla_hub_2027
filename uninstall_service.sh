#!/usr/bin/env bash
set -euo pipefail
echo "Видалення лише systemd-сервісу Ayla Hub. Проєкти та data залишаються."
read -r -p "Продовжити? [y/N] " ans
[[ "$ans" == y || "$ans" == Y ]] || exit 0
sudo systemctl disable --now ayla-hub.service
sudo rm -f /etc/systemd/system/ayla-hub.service
sudo systemctl daemon-reload
echo "Перевір окремі правила sudoers: ls /etc/sudoers.d/ayla-hub-*"
echo "Видали лише ті правила, які більше не потрібні."
