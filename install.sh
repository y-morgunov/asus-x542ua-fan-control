#!/bin/sh
set -eu
cd "$(dirname "$0")"
test "$(id -u)" = 0 || { echo "Use sudo" >&2; exit 1; }
python3 -I -c 'import sys; sys.path.insert(0,"."); import fan; fan.platform_check()'
if systemctl is-active --quiet x542-fan.service || test -e /run/x542-fan/restore-required; then
    echo "Stop x542-fan and verify recovery first" >&2
    exit 1
fi
install -D -m755 fan.py /usr/local/bin/x542-fan
install -m644 x542-fan.service x542-fan-sleep.service /etc/systemd/system/
if ! test -e /etc/x542-fan.json; then
    install -m644 x542-fan.json /etc/x542-fan.json
fi
systemctl daemon-reload
systemctl enable x542-fan-sleep.service
echo "Installed. No profile started or enabled."
