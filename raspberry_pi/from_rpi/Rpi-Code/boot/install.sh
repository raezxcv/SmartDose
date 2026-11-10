#!/bin/bash
set -euo pipefail

boot_dir=/home/admin/smartpill/camera/boot
if [[ $(id -u) -ne 0 ]]; then
    echo "Run with sudo: sudo bash $boot_dir/install.sh" >&2
    exit 1
fi

test -x /home/admin/smartpill/camera/venv/bin/python
test -f /home/admin/smartpill/camera/service_account_key.json
install -m 644 "$boot_dir/smartpill.service" /etc/systemd/system/smartpill.service
systemctl daemon-reload
systemctl enable --now smartpill.service

# The dashboard can be configured separately from the camera service.
if [[ -f "$boot_dir/dashboard.json" ]]; then
    install -d -o admin -g admin /home/admin/.config/autostart
    install -o admin -g admin -m 644 "$boot_dir/smartpill-dashboard.desktop" \
        /home/admin/.config/autostart/smartpill-dashboard.desktop
fi
systemctl --no-pager status smartpill.service
