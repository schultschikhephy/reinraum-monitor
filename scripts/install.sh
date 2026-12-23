#!/bin/bash
# Run from this checkout on Raspberry Pi OS Lite 64-bit (Trixie).
set -euo pipefail
if [[ $EUID -ne 0 ]]; then
    echo "Run: sudo bash scripts/install.sh" >&2
    exit 1
fi
source /etc/os-release
if [[ ${VERSION_ID%%.*} -lt 13 || $(dpkg --print-architecture) != arm64 ]]; then
    echo "This installer targets Raspberry Pi OS Lite Trixie (Debian 13), arm64." >&2
    exit 1
fi
if systemctl is-active --quiet display-manager; then
    echo "Use a Lite installation; an active desktop display manager owns the display." >&2
    exit 1
fi
project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
source "$project/scripts/status-setup.sh"
apt-get update
apt-get install -y --no-install-recommends python3 python3-gpiozero python3-lgpio \
    mpv xserver-xorg xserver-xorg-legacy x11-xserver-utils xinit \
    v4l-utils rclone sudo dbus-user-session
if ! id reinraum >/dev/null 2>&1; then
    useradd --create-home --shell /bin/bash reinraum
fi
for group in video render audio input gpio; do
    if getent group "$group" >/dev/null; then
        usermod -aG "$group" reinraum
    fi
done
install -d -m 755 /opt/reinraum /opt/reinraum/reinraum /etc/reinraum
install -d -o reinraum -g reinraum -m 755 /var/lib/reinraum \
    /var/lib/reinraum/fallback /var/lib/reinraum/cache
install -m 644 "$project"/reinraum/*.py /opt/reinraum/reinraum/
runuser -u reinraum -- /usr/bin/python3 -c "import sys; sys.path.insert(0, '/opt/reinraum'); import reinraum.controller"
install -m 755 "$project/scripts/xsession.sh" /opt/reinraum/xsession.sh
# Preserve existing settings and local media on subsequent installs.
if [[ ! -e /etc/reinraum/config.toml ]]; then
    install -o root -g reinraum -m 640 "$project/config.example.toml" /etc/reinraum/config.toml
fi
if [[ ! -e /etc/reinraum/rclone.conf ]]; then
    install -o reinraum -g reinraum -m 600 /dev/null /etc/reinraum/rclone.conf
fi
if [[ ! -e /var/lib/reinraum/fallback/00-welcome.png ]]; then
    install -o reinraum -g reinraum -m 644 "$project/assets/welcome.png" \
        /var/lib/reinraum/fallback/00-welcome.png
fi
# Session runs as the dedicated user on its controlling VT (Xorg rootless).
install -o reinraum -g reinraum -m 644 "$project/deploy/bash_profile" /home/reinraum/.bash_profile
install -d /etc/systemd/system/getty@tty1.service.d
install -m 644 "$project/deploy/autologin.conf" /etc/systemd/system/getty@tty1.service.d/reinraum.conf
install -m 644 "$project/deploy/reinraum.service" "$project/deploy/reinraum-sync.service" "$project/deploy/reinraum-sync.timer" \
    /etc/systemd/system/
if [[ -f /etc/sudoers.d/reinraum ]] && [[ $(cat /etc/sudoers.d/reinraum) == 'reinraum ALL=(root) NOPASSWD: /usr/bin/systemctl reboot' ]]; then
    rm -- /etc/sudoers.d/reinraum
fi
# Pi 5's hardware power key must not suspend/shut down this always-on appliance.
install -d /etc/systemd/logind.conf.d
install -m 644 "$project/deploy/logind.conf" /etc/systemd/logind.conf.d/reinraum.conf
setup_status /etc/reinraum/config.toml
if [[ -f /etc/systemd/system/reinraum-button.service ]]; then
    systemctl disable --now reinraum-button.service
fi
systemctl enable getty@tty1.service reinraum.service reinraum-sync.timer
systemctl start reinraum-sync.timer
echo "Installed. Check /etc/reinraum/config.toml and CPS wiring, then reboot manually."
echo "Installer does not reboot or interrupt the current console session."
