"""Independent red/green/blue supervisor; storage logs are read with root privileges."""
import argparse
import json
import logging
import os
from pathlib import Path
import signal
import socket
import subprocess
import threading
import time

from .common import load_config
from .status import HostHealth, StatusState

LOG = logging.getLogger(__name__)


def notify(message):
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return
    if address.startswith("@"):
        address = "\0" + address[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
        client.sendto(message.encode(), address)


def leave_red(cfg):
    if not cfg["led"]["enabled"]:
        return
    for name in ("green", "blue"):
        subprocess.run(["pinctrl", "set", str(cfg["led"][name]), "ip", "np"], check=True, timeout=3)
    subprocess.run(["pinctrl", "set", str(cfg["led"]["red"]), "op", "dl"], check=True, timeout=3)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="/etc/reinraum/button.toml")
    parser.add_argument("--runtime", default="/run/reinraum-led")
    parser.add_argument("--leave-red", action="store_true")
    parser.add_argument("--check-health", action="store_true")
    parser.add_argument("--test-red", type=int, metavar="SECONDS")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.check_health:
        faults, booting = HostHealth().check()
        print(json.dumps({"errors": sorted(faults), "booting": booting}))
        return
    runtime = Path(args.runtime)
    if args.test_red is not None:
        if not 1 <= args.test_red <= 30:
            parser.error("test duration must be 1..30 seconds")
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
            client.sendto(json.dumps({"test_red_seconds": args.test_red}).encode(), str(runtime / "status.sock"))
        return
    cfg = load_config(args.config)
    if args.leave_red:
        leave_red(cfg)
        return
    runtime.mkdir(parents=True, exist_ok=True)
    os.chdir(runtime)
    from .controller import Ring, gpio_chip
    if cfg["led"]["enabled"]:
        from gpiozero import Device
        from gpiozero.pins.lgpio import LGPIOFactory
        Device.pin_factory = LGPIOFactory(chip=gpio_chip())
    ring = Ring(cfg["led"])
    ring.show("red")
    state = StatusState()
    health = HostHealth()
    storage_marker = runtime / "storage-fault"
    if storage_marker.exists():
        health.sticky.add("sd_card_io_error")
    stopped = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stopped.set())
    path = runtime / "status.sock"
    path.unlink(missing_ok=True)
    last_snapshot = None
    next_check = 0
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as server:
        server.bind(str(path))
        os.chmod(path, 0o660)
        server.settimeout(0.5)
        notify("READY=1\nSTATUS=Red: starting health and controller checks")
        try:
            while not stopped.is_set():
                try:
                    state.receive(server.recv(4096), time.monotonic())
                except socket.timeout:
                    pass
                now = time.monotonic()
                if now >= next_check:
                    state.host_errors, state.booting = health.check()
                    if "sd_card_io_error" in state.host_errors and not storage_marker.exists():
                        storage_marker.touch()
                    next_check = now + 5
                snapshot = state.snapshot(time.monotonic())
                ring.show(snapshot["color"])
                if snapshot != last_snapshot:
                    LOG.info("LED status: %s", snapshot)
                    temporary = runtime / "state.tmp"
                    temporary.write_text(json.dumps(snapshot), encoding="utf-8")
                    os.chmod(temporary, 0o644)
                    temporary.replace(runtime / "state.json")
                    last_snapshot = snapshot
                notify("WATCHDOG=1\nSTATUS=" + json.dumps(snapshot))
        finally:
            ring.close()
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
