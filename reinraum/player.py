import json
import logging
from pathlib import Path
import socket
import subprocess
import time

from .common import media_files

LOG = logging.getLogger(__name__)


def collection(cfg):
    cache = Path(cfg["cache"])
    try:
        entries = json.loads((cache / "playlist.json").read_text(encoding="utf-8"))
        objects = (cache / "objects").resolve()
        if not isinstance(entries, list):
            raise ValueError("Invalid media manifest")
        files = [str(Path(entry)) for entry in entries
                 if isinstance(entry, str) and Path(entry).resolve().parent == objects
                 and Path(entry).is_file()]
        if files:
            return files
    except (OSError, ValueError, TypeError):
        pass
    return [str(p.resolve()) for p in media_files(cfg["fallback"])]


class Player:
    def __init__(self, cfg, runtime):
        self.cfg = cfg
        self.runtime = Path(runtime)
        self.socket = self.runtime / "mpv.sock"
        self.process = None
        self.files = []
        self.paused = False
        self.sleeping = False

    def command(self, *args):
        # A fresh connection per request avoids stale IPC after an mpv restart.
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(0.5)
            client.connect(str(self.socket))
            client.sendall((json.dumps({"command": args, "request_id": 1}) + "\n").encode())
            buffer = b""
            while True:
                block = client.recv(65536)
                if not block:
                    raise OSError("mpv IPC closed")
                buffer += block
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    result = json.loads(line)
                    if result.get("request_id") == 1:
                        if result.get("error") != "success":
                            raise OSError("mpv: " + result.get("error", "unknown error"))
                        return result.get("data")

    def ensure_running(self):
        if self.process is not None and self.process.poll() is None:
            return
        self.socket.unlink(missing_ok=True)
        args = ["mpv", "--no-config", "--idle=yes", "--force-window=immediate",
                "--fullscreen", "--no-border", "--no-osc", "--osd-level=0",
                "--cursor-autohide=always", "--input-default-bindings=no",
                "--input-vo-keyboard=no", "--input-terminal=no", "--terminal=no",
                "--no-audio-display", "--stop-screensaver=yes", "--hwdec=auto-safe",
                "--loop-playlist=inf", f"--image-display-duration={self.cfg['image_seconds']}",
                "--background-color=#000000", "--mute=" + ("yes" if self.cfg["mute"] else "no"),
                "--input-ipc-server=" + str(self.socket)]
        self.process = subprocess.Popen(args)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise OSError("mpv exited during startup")
            if self.socket.exists():
                try:
                    self.command("get_property", "idle-active")
                    self.files = []
                    self.refresh()
                    self.apply_pause()
                    return
                except OSError:
                    pass
            time.sleep(0.05)
        self.close()
        raise OSError("Timed out waiting for mpv")

    def refresh(self):
        files = collection(self.cfg)
        if files == self.files:
            return
        # Keep the currently playing clip and its position when it still exists.
        current = self.command("get_property", "path") if self.files else None
        if current in files:
            self.command("playlist-clear")  # mpv retains the playing entry
            for path in files:
                if path != current:
                    self.command("loadfile", path, "append")
            # Move the retained entry back to its sorted position.
            self.command("playlist-move", 0, files.index(current))
        elif files:
            self.command("loadfile", files[0], "replace")
            for path in files[1:]:
                self.command("loadfile", path, "append")
        else:
            self.command("stop")
            LOG.warning("No media found; add files to %s", self.cfg["fallback"])
        self.files = files
        self.apply_pause()

    def apply_pause(self):
        self.command("set_property", "pause", self.paused or self.sleeping)

    def step(self, direction):
        count = self.command("get_property", "playlist-count")
        if count:
            index = self.command("get_property", "playlist-pos")
            self.command("set_property", "playlist-pos", ((index or 0) + direction) % count)

    def toggle_pause(self):
        self.paused = not self.paused
        self.apply_pause()

    def close(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
