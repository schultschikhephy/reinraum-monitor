import json
import os
from pathlib import Path
import tomllib

EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif",
              ".mp4", ".mkv", ".mov", ".webm", ".m4v", ".avi"}


def load_config(path):
    with open(path, "rb") as handle:
        cfg = tomllib.load(handle)
    b, led, d, m, n = (cfg[key] for key in ("buttons", "led", "display", "media", "network"))
    pins = [b[key] for key in ("power", "next", "previous", "play_pause")]
    if led["enabled"]:
        pins += [led[key] for key in ("red", "green", "blue")]
    if any(type(pin) is not int or not 0 <= pin <= 27 for pin in pins) or len(set(pins)) != len(pins):
        raise ValueError("GPIO assignments must be distinct BCM pins 0..27")
    if b["restart_hold_seconds"] < 7 or b["debounce_seconds"] <= 0:
        raise ValueError("Restart hold must be at least 7 seconds; debounce must be positive")
    if d["short_press"] not in ("toggle", "wake") or d["sleep_after_seconds"] < 0:
        raise ValueError("Invalid display behavior")
    if m["image_seconds"] <= 0 or m["refresh_seconds"] <= 0:
        raise ValueError("Media timings must be positive")
    if n["timeout_seconds"] <= 0 or n["max_bytes"] <= 0:
        raise ValueError("Network limits must be positive")
    for key in ("cache", "fallback"):
        if not Path(m[key]).is_absolute():
            raise ValueError("Media directories must be absolute")
    if Path(m["cache"]).resolve() == Path(m["fallback"]).resolve():
        raise ValueError("Cache and fallback directories must differ")
    return cfg


def media_files(root):
    root = Path(root)
    return sorted((p for p in root.rglob("*") if p.is_file() and not p.is_symlink()
                   and p.suffix.lower() in EXTENSIONS), key=lambda p: str(p).casefold())


def atomic_json(path, data):
    path = Path(path)
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(data, handle)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
