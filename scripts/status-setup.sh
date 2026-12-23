#!/bin/bash
# Sourced by the installers after the Python package and configuration exist.
stop_status_clients() {
    for unit in reinraum-button.service reinraum.service reinraum-led.service; do
        if systemctl cat "$unit" >/dev/null 2>&1; then
            systemctl stop "$unit"
        fi
    done
}

setup_status() {
    local status_configuration=$1
    local default_red_option=${2:-false}
    install -m 644 "$project/deploy/reinraum-led.service" /etc/systemd/system/
    if $default_red_option; then
        PYTHONPATH=/opt/reinraum python3 -m reinraum.install_status --config "$status_configuration" --default-red
    else
        PYTHONPATH=/opt/reinraum python3 -m reinraum.install_status --config "$status_configuration"
    fi
    systemctl daemon-reload
    systemctl enable reinraum-led.service
}
