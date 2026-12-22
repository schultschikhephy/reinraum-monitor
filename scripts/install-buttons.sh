#!/bin/bash
# Add CPS/CEC control to an existing Raspberry Pi OS installation.
set -euo pipefail
if [[ $EUID -ne 0 ]]; then
    echo "Run: sudo bash scripts/install-buttons.sh" >&2
    exit 1
fi
if systemctl is-active --quiet reinraum.service; then
    echo "Full Reinraum controller already runs; configure that service instead." >&2
    exit 1
fi
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || {
    echo "Python 3.11+ is required. No system configuration has changed." >&2
    exit 1
}
project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
apt-get update
apt-get install -y --no-install-recommends python3-gpiozero python3-lgpio v4l-utils sudo
if ! id reinraum >/dev/null 2>&1; then
    useradd --create-home --shell /bin/bash reinraum
fi
for group in video gpio; do
    if getent group "$group" >/dev/null; then
        usermod -aG "$group" reinraum
    fi
done
install -d -m 755 /opt/reinraum /etc/reinraum
cp -R "$project/reinraum" /opt/reinraum/
if [[ ! -e /etc/reinraum/button.toml ]]; then
    install -o root -g reinraum -m 640 "$project/config.example.toml" /etc/reinraum/button.toml
    # Preserve the monitor's existing standby policy during initial button setup.
    sed -i 's/^sleep_after_seconds = 1800 /sleep_after_seconds = 0 /' /etc/reinraum/button.toml
fi
install -m 644 "$project/deploy/reinraum-button.service" /etc/systemd/system/
install -m 440 "$project/deploy/sudoers" /etc/sudoers.d/reinraum
visudo -cf /etc/sudoers.d/reinraum
systemctl daemon-reload
echo "Button service installed, but not started. Existing desktop and login are unchanged."
echo "Verify CPS wiring, then enable [buttons] and [led] in /etc/reinraum/button.toml."
echo "Start with: sudo systemctl enable --now reinraum-button.service"
