"""Button timing is independent of TV commands and all network operations."""
import argparse
import logging
import os
from pathlib import Path
import queue
import re
import signal
import subprocess
import threading
import time

from .common import load_config
from .player import Player

LOG = logging.getLogger(__name__)


class PowerGesture:
    def __init__(self, hold_seconds=7.0, initially_pressed=False):
        self.hold_seconds = hold_seconds
        self.armed = not initially_pressed
        self.started = None
        self.fired = False

    def edge(self, pressed, now):
        if not self.armed:
            if not pressed:
                self.armed = True
            return None
        if pressed:
            if self.started is None:
                self.started = now
                self.fired = False
            return None
        if self.started is None:
            return None
        elapsed = now - self.started
        self.started = None
        if self.fired:
            return None
        if elapsed >= self.hold_seconds:
            self.fired = True
            return "restart"
        return "short"

    def tick(self, now):
        if self.started is not None and not self.fired and now - self.started >= self.hold_seconds:
            self.fired = True
            return "restart"
        return None


def parse_power_status(output):
    match = re.search(r"pwr-state:\s*(on|standby)\s*\(0x0[01]\)", output, re.IGNORECASE)
    return None if match is None else match.group(1).lower() == "on"


def check_cec_result(output, args):
    # cec-ctl may return exit status 0 even when the kernel could not transmit.
    failures = ("Tx, Timeout", "Tx, Not Acknowledged", "Tx, Arbitration Lost",
                "Tx, Low Drive", "Tx, Error", "Max Retries", "Adapter is unconfigured")
    if any(failure.lower() in output.lower() for failure in failures):
        raise OSError("CEC transmission failed: " + output.strip())
    if "--playback" in args and "Not Allocated" in output:
        raise OSError("CEC could not allocate a playback address; check display CEC settings and cable")
    return output


class Television:
    def __init__(self, cfg, events):
        self.cfg = cfg
        self.events = events
        self.requests = queue.Queue()
        self.reported = None
        threading.Thread(target=self.worker, daemon=True, name="cec").start()

    def request(self, awake):
        self.requests.put(awake)

    def call(self, *args):
        result = subprocess.run(["cec-ctl", "--device", self.cfg["cec_device"], *args],
                                capture_output=True, text=True, timeout=4, check=True)
        return check_cec_result(result.stdout + result.stderr, args)

    def worker(self):
        poll_after = 0
        while True:
            try:
                awake = self.requests.get(timeout=5)
            except queue.Empty:
                if time.monotonic() >= poll_after:
                    try:
                        awake = parse_power_status(self.call("--to", "0", "--give-device-power-status"))
                        if awake is not None and awake != self.reported and self.requests.empty():
                            self.reported = awake
                            self.events.put(("tv_awake" if awake else "tv_sleep", time.monotonic()))
                    except (OSError, subprocess.SubprocessError):
                        LOG.debug("TV power status unavailable")
                continue
            # Coalesce pending commands: the most recent user intent wins.
            while not self.requests.empty():
                awake = self.requests.get_nowait()
            for attempt in range(3):
                try:
                    self.call("--playback", "--osd-name", "Reinraum",
                              "--cec-version-" + self.cfg["cec_version"])
                    if awake is None:  # configure/query only; preserve monitor power at startup
                        break
                    self.call("--to", "0", "--image-view-on" if awake else "--standby")
                    if awake:
                        physical = self.cfg["cec_physical_address"]
                        if not physical:
                            output = self.call("--skip-info", "--physical-address")
                            match = re.search(r"\b[0-9a-fA-F](?:\.[0-9a-fA-F]){3}\b", output)
                            physical = match.group(0) if match else ""
                        if physical and physical.lower() != "f.f.f.f":
                            self.call("--to", "0", "--active-source", "phys-addr=" + physical)
                    LOG.info("TV %s command sent", "wake" if awake else "standby")
                    self.reported = awake
                    break
                except (OSError, subprocess.SubprocessError):
                    LOG.warning("CEC attempt %d failed", attempt + 1, exc_info=True)
                    if not self.requests.empty():
                        break
                    time.sleep(1)
            # Give the TV time to finish its transition before trusting a status reply.
            poll_after = time.monotonic() + 10


class Ring:
    def __init__(self, cfg):
        self.pins = []
        self.active = set()
        if cfg["enabled"]:
            from gpiozero import Device
            # CPS LED control: sink LOW for ON; high impedance for OFF.
            for name in ("red", "green", "blue"):
                pin = Device.pin_factory.pin(cfg[name])
                if pin.function != "input":
                    pin.function = "input"
                if pin.pull != "floating":
                    pin.pull = "floating"
                self.pins.append(pin)

    def show(self, color):
        wanted = {"green": {1}, "blue": {2}, "red": {0}, "yellow": {0, 1}}.get(color, set())
        for i, pin in enumerate(self.pins):
            if (i in wanted) == (i in self.active):
                continue
            if i in wanted:
                # Set output latch low before enabling output to avoid driving HIGH.
                pin.output_with_state(0)
                self.active.add(i)
            else:
                pin.function = "input"
                self.active.discard(i)
                if pin.pull != "floating":
                    pin.pull = "floating"

    def close(self):
        try:
            self.show("off")
        except Exception:
            LOG.exception("Could not turn off CPS ring during cleanup")
        for pin in self.pins:
            try:
                pin.close()
            except Exception:
                LOG.exception("Could not release CPS ring GPIO during cleanup")


def ring_color(sleeping, held, rebooting=False):
    if rebooting:
        return "red"
    if held >= 5:
        return "red" if int((held - 5) * 4) % 2 == 0 else "off"
    return "green" if sleeping else "blue"


def gpio_chip(sys_root=Path("/sys/bus/gpio/devices"), dev_root=Path("/dev"), chip_api=None):
    # Pi 5 kernels have numbered RP1 as both gpiochip4 and gpiochip0.
    # Inspect the controller label rather than relying on a gpiozero version's default.
    for label in sorted(sys_root.glob("gpiochip*/label")):
        if label.read_text().strip() in {"pinctrl-rp1", "pinctrl-bcm2835"}:
            return int(label.parent.name.removeprefix("gpiochip"))
    # Current Pi OS kernels may expose the GPIO character devices without sysfs labels.
    devices = sorted(dev_root.glob("gpiochip*"))
    if devices:
        if chip_api is None:
            import lgpio as chip_api
        for device in devices:
            number = device.name.removeprefix("gpiochip")
            if not number.isdigit():
                continue
            handle = None
            try:
                handle = chip_api.gpiochip_open(int(number))
                if chip_api.gpio_get_chip_info(handle)[-1] in {"pinctrl-rp1", "pinctrl-bcm2835"}:
                    return int(number)
            except (OSError, chip_api.error):
                continue
            finally:
                if handle is not None:
                    chip_api.gpiochip_close(handle)
    raise OSError("Supported GPIO controller not found; expected Pi 3B (BCM2835) or Pi 5 (RP1)")


class Hardware:
    """Dedicated timing thread: a stalled/crashed player cannot delay a reboot hold."""
    def __init__(self, cfg, events):
        self.cfg = cfg
        self.events = events
        self.edges = queue.Queue()
        self.stop = threading.Event()
        self.sleeping = not cfg["display"]["wake_on_start"]
        self.rebooting = False
        self.buttons = []
        self.ring = None
        self.led_retry_at = 0
        self.failure = None
        self.gesture = PowerGesture(cfg["buttons"]["restart_hold_seconds"])
        if cfg["buttons"]["enabled"] or cfg["led"]["enabled"]:
            from gpiozero import Button, Device
            from gpiozero.pins.lgpio import LGPIOFactory
            Device.pin_factory = LGPIOFactory(chip=gpio_chip())
            self.ring = Ring(cfg["led"])
            if cfg["buttons"]["enabled"]:
                actions = ("power", "next", "previous", "play_pause") if cfg["buttons"].get("navigation_enabled", True) else ("power",)
                for action in actions:
                    button = Button(cfg["buttons"][action], pull_up=True,
                                    bounce_time=cfg["buttons"]["debounce_seconds"])
                    self.buttons.append(button)
                    if action == "power":
                        self.gesture = PowerGesture(cfg["buttons"]["restart_hold_seconds"], button.is_pressed)
                        button.when_pressed = lambda: self.edges.put((True, time.monotonic()))
                        button.when_released = lambda: self.edges.put((False, time.monotonic()))
                    else:
                        button.when_pressed = lambda action=action: self.events.put((action, time.monotonic()))
        self.thread = threading.Thread(target=self.worker, daemon=True, name="hardware")
        self.thread.start()

    @property
    def holding(self):
        return self.gesture.started is not None

    def act(self, action):
        if action == "short" and not self.rebooting:
            LOG.info("CPS short press; requesting monitor wake")
            self.events.put(("power_short", time.monotonic()))
        elif action == "restart" and not self.rebooting:
            self.rebooting = True
            self.feedback("red")
            LOG.warning("Continuous power-button hold reached restart threshold")
            try:
                subprocess.run(["sudo", "-n", "/usr/bin/systemctl", "reboot"], check=True, timeout=5)
            except (OSError, subprocess.SubprocessError):
                LOG.exception("Restart failed; release and hold again to retry")
                self.rebooting = False

    def feedback(self, color):
        now = time.monotonic()
        if self.ring is None or now < self.led_retry_at:
            return
        try:
            self.ring.show(color)
        except Exception:
            # LED drivers must never interrupt power-button timing or reboot handling.
            LOG.exception("CPS illumination failed; button handling continues")
            self.led_retry_at = now + 5

    def check_health(self):
        if self.failure is not None:
            raise RuntimeError("GPIO timing worker failed") from self.failure

    def worker(self):
        try:
            self.run_worker()
        except Exception as error:
            self.failure = error
            LOG.exception("GPIO timing worker stopped; service will recover")

    def run_worker(self):
        while not self.stop.is_set():
            while True:
                try:
                    pressed, timestamp = self.edges.get_nowait()
                except queue.Empty:
                    break
                LOG.info("CPS %s", "pressed" if pressed else "released")
                self.act(self.gesture.edge(pressed, timestamp))
            now = time.monotonic()
            self.act(self.gesture.tick(now))
            held = 0 if self.gesture.started is None else now - self.gesture.started
            self.feedback(ring_color(self.sleeping, held, self.rebooting))
            self.stop.wait(0.02)

    def close(self):
        self.stop.set()
        self.thread.join(timeout=6)
        for button in self.buttons:
            button.close()
        if self.ring:
            self.ring.close()


def prepare_mode(cfg, buttons_only):
    if buttons_only:
        cfg["buttons"]["navigation_enabled"] = False
    return cfg


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="/etc/reinraum/config.toml")
    parser.add_argument("--buttons-only", action="store_true", help="Control CPS and CEC without starting a media player")
    parser.add_argument("--check-hardware", action="store_true", help="Open and close configured GPIO devices without CEC or reboot actions")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = prepare_mode(load_config(args.config), args.buttons_only)
    runtime = Path(os.environ.get("REINRAUM_RUNTIME", str(Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "reinraum")))
    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    # lgpio creates its notification FIFO relative to the process working directory.
    # /opt/reinraum is deliberately read-only to the service account.
    os.chdir(runtime)
    events = queue.Queue()
    stopped = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stopped.set())
    hardware = Hardware(cfg, events)
    if args.check_hardware:
        hardware.close()
        LOG.info("Configured GPIO devices opened and closed successfully")
        return
    player = None if args.buttons_only else Player(cfg["media"], runtime)
    tv = Television(cfg["display"], events)
    sleeping = not cfg["display"]["wake_on_start"]
    if player:
        player.sleeping = sleeping
    tv.request(None if args.buttons_only else not sleeping)
    last_activity = time.monotonic()
    next_refresh = 0

    def display(awake):
        nonlocal sleeping
        sleeping = not awake
        hardware.sleeping = sleeping
        if player:
            player.sleeping = sleeping
        tv.request(awake)
        # Wake commands must reach the TV even if X/mpv are not available yet.
        if player and player.process is not None and player.process.poll() is None:
            player.apply_pause()

    try:
        while not stopped.is_set():
            hardware.check_health()
            try:
                now = time.monotonic()
                while True:
                    try:
                        action, timestamp = events.get_nowait()
                    except queue.Empty:
                        break
                    if action in ("tv_awake", "tv_sleep"):
                        sleeping = action == "tv_sleep"
                        hardware.sleeping = sleeping
                        if player:
                            player.sleeping = sleeping
                        if player and player.process is not None and player.process.poll() is None:
                            player.apply_pause()
                        if not sleeping:
                            last_activity = now
                        continue
                    last_activity = now
                    if action == "power_short":
                        display(True if cfg["display"]["short_press"] == "wake" else sleeping)
                    elif player:
                        if sleeping:
                            display(True)  # first navigation press wakes without skipping
                        elif action == "play_pause":
                            player.toggle_pause()
                        else:
                            player.step(1 if action == "next" else -1)
                idle = cfg["display"]["sleep_after_seconds"]
                if idle and not sleeping and now - last_activity >= idle and not hardware.holding:
                    display(False)
                if player:
                    player.ensure_running()
                if player and now >= next_refresh:
                    player.refresh()
                    next_refresh = now + cfg["media"]["refresh_seconds"]
            except OSError:
                LOG.exception("Player communication failed; recovering application")
                if player:
                    player.close()
                stopped.wait(1)
            stopped.wait(0.02)
    finally:
        if player:
            player.close()
        hardware.close()


if __name__ == "__main__":
    main()
