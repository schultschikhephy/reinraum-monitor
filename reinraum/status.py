"""LED status transport and fault policy. No GPIO access in this module."""
import json
import os
import re
import socket
import subprocess
import time


class SocketRing:
    def __init__(self, path):
        self.path = path
        self.last_packet = None
        self.last_sent = 0
        self.errors = []

    def show(self, color):
        packet = json.dumps({"color": color, "errors": sorted(self.errors)}).encode()
        now = time.monotonic()
        if packet == self.last_packet and now - self.last_sent < 1:
            return
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
            client.settimeout(0.2)
            client.sendto(packet, self.path)
        self.last_sent, self.last_packet = now, packet

    def close(self):
        self.errors = ["controller_stopped"]
        try:
            self.show("red")
        except OSError:
            pass


class StatusState:
    def __init__(self, heartbeat_seconds=10):
        self.heartbeat_seconds = heartbeat_seconds
        self.last_heartbeat = None
        self.color = "red"
        self.app_errors = set()
        self.host_errors = set()
        self.booting = True
        self.test_until = 0

    def receive(self, data, now):
        try:
            message = json.loads(data)
        except (ValueError, TypeError, UnicodeError):
            return False
        if not isinstance(message, dict):
            return False
        if set(message) == {"test_red_seconds"}:
            duration = message["test_red_seconds"]
            if type(duration) not in (int, float) or not 1 <= duration <= 30:
                return False
            self.test_until = now + duration
            return True
        errors = message.get("errors", [])
        if message.get("color") not in ("red", "green", "blue") or not isinstance(errors, list):
            return False
        if len(errors) > 20 or any(not isinstance(error, str) or len(error) > 100 for error in errors):
            return False
        self.color = message["color"]
        self.app_errors = set(errors)
        self.last_heartbeat = now
        return True

    def snapshot(self, now):
        errors = set(self.host_errors) | self.app_errors
        if self.booting:
            errors.add("booting")
        if self.last_heartbeat is None or now - self.last_heartbeat > self.heartbeat_seconds:
            errors.add("controller_heartbeat_missing")
        if now < self.test_until:
            errors.add("indicator_test")
        return {"color": "red" if errors else self.color, "errors": sorted(errors)}


def storage_fault(message, device="mmcblk0", host="mmc0"):
    relevant = re.search(r"\b" + re.escape(device) + r"(?:p\d+)?\b", message)
    relevant = relevant or re.search(r"\b" + re.escape(host) + r"\b", message)
    return bool(relevant and re.search(r"\b(error|errors|timeout|timed out|failed|failure|corrupt|CRC)\b", message, re.I))


def filesystem_faults(stats, minimum_free):
    faults = set()
    if stats.f_flag & getattr(os, "ST_RDONLY", 1):
        faults.add("root_filesystem_read_only")
    if stats.f_bavail * stats.f_frsize < minimum_free:
        faults.add("root_filesystem_low_space")
    return faults


class HostHealth:
    def __init__(self, minimum_free=64 * 1024 * 1024, run=subprocess.run):
        self.minimum_free = minimum_free
        self.run = run
        self.cursor = None
        self.sticky = set()
        self.device = "mmcblk0"
        self.host = "mmc0"

    def check(self):
        faults = set(self.sticky)
        try:
            faults |= filesystem_faults(os.statvfs("/"), self.minimum_free)
        except OSError:
            faults.add("root_filesystem_check_failed")
        try:
            args = ["journalctl", "-k", "-b", "--no-pager", "--output=json", "--show-cursor"]
            args += ["--after-cursor", self.cursor] if self.cursor else ["-n", "2000"]
            result = self.run(args, capture_output=True, text=True, timeout=3, check=True)
            for line in result.stdout.splitlines():
                if line.startswith("-- cursor: "):
                    self.cursor = line.removeprefix("-- cursor: ")
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if storage_fault(str(record.get("MESSAGE", "")), self.device, self.host):
                    self.sticky.add("sd_card_io_error")
            faults |= self.sticky
        except (OSError, subprocess.SubprocessError):
            self.cursor = None
            faults.add("kernel_log_check_failed")
        try:
            result = self.run(["systemctl", "is-system-running"], capture_output=True, text=True, timeout=2)
            booting = result.stdout.strip() not in ("running", "degraded")
        except (OSError, subprocess.SubprocessError):
            booting = True
            faults.add("boot_state_check_failed")
        return faults, booting
