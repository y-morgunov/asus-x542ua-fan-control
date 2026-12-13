#!/bin/sh
set -eu
test "$(id -u)" = 0 || { echo "Use sudo" >&2; exit 1; }
systemctl disable --now x542-fan.service
if test -e /run/x542-fan/restore-required; then
    echo "Run sudo x542-fan recover and verify cooling before removal." >&2
    exit 1
fi
systemctl disable x542-fan-sleep.service
unlink /etc/systemd/system/x542-fan-sleep.service
unlink /etc/systemd/system/x542-fan.service
unlink /usr/local/bin/x542-fan
systemctl daemon-reload
echo "Kept /etc/x542-fan.json and kernel modules."
