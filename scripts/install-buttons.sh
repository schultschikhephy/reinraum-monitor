#!/bin/bash
# Add CPS/CEC control to an existing Raspberry Pi OS installation.
set -euo pipefail
activate=false
default_red=false
for option in "$@"; do
    case "$option" in
        --activate) activate=true ;;
        --default-red) default_red=true ;;
        *) echo "Usage: sudo bash scripts/install-buttons.sh [--activate] [--default-red]" >&2; exit 1 ;;
    esac
done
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
source "$project/scripts/status-setup.sh"
if ! python3 -c 'import gpiozero, lgpio' || ! command -v cec-ctl >/dev/null || ! command -v sudo >/dev/null; then
    apt-get update
    apt-get install -y --no-install-recommends python3-gpiozero python3-lgpio v4l-utils sudo
fi
if ! id reinraum >/dev/null 2>&1; then
    useradd --create-home --shell /bin/bash reinraum
fi
for group in video gpio; do
    if getent group "$group" >/dev/null; then
        usermod -aG "$group" reinraum
    fi
done
install -d -m 755 /opt/reinraum /opt/reinraum/reinraum /etc/reinraum
# Uploads can arrive with mode 0700/0600. The service account needs read access.
install -m 644 "$project"/reinraum/*.py /opt/reinraum/reinraum/
runuser -u reinraum -- /usr/bin/python3 -c "import sys; sys.path.insert(0, '/opt/reinraum'); import reinraum.controller"
if [[ ! -e /etc/reinraum/button.toml ]]; then
    install -o root -g reinraum -m 640 "$project/config.example.toml" /etc/reinraum/button.toml
    # Preserve the monitor's existing standby policy during initial button setup.
    sed -i 's/^sleep_after_seconds = 1800 /sleep_after_seconds = 0 /' /etc/reinraum/button.toml
fi
install -m 644 "$project/deploy/reinraum-button.service" /etc/systemd/system/
# Remove only this project's obsolete, exact reboot authorization.
if [[ -f /etc/sudoers.d/reinraum ]] && [[ $(cat /etc/sudoers.d/reinraum) == 'reinraum ALL=(root) NOPASSWD: /usr/bin/systemctl reboot' ]]; then
    rm -- /etc/sudoers.d/reinraum
fi
systemctl daemon-reload
if $activate; then
    stop_status_clients
    # Explicit opt-in for a CPS whose wiring has already been checked.
    sed -i '/^\[buttons\]/,/^\[/s/^enabled = false/enabled = true/' /etc/reinraum/button.toml
    sed -i '/^\[led\]/,/^\[/s/^enabled = false/enabled = true/' /etc/reinraum/button.toml
    setup_status /etc/reinraum/button.toml "$default_red"
    install -d -o reinraum -g reinraum -m 700 /run/reinraum
    # This check runs before the LED supervisor claims the three LED pins.
    runuser -u reinraum -- env PYTHONPATH=/opt/reinraum REINRAUM_RUNTIME=/run/reinraum REINRAUM_LED_SOCKET= \
        /usr/bin/python3 -m reinraum.controller --buttons-only --check-hardware --config /etc/reinraum/button.toml
    systemctl start reinraum-led.service
    systemctl enable reinraum-button.service
    systemctl restart reinraum-button.service
    echo "CPS/CEC service enabled and started. No reboot was requested."
    exit 0
fi
setup_status /etc/reinraum/button.toml "$default_red"
echo "Button service installed, but not started. Existing desktop and login are unchanged."
echo "Verify CPS wiring, then enable [buttons] and [led] in /etc/reinraum/button.toml."
echo "Start with: sudo systemctl enable --now reinraum-button.service"
