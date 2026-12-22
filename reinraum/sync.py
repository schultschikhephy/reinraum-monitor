"""Network I/O runs in a separate, bounded systemd job; playback stays local."""
import argparse
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import time

from .common import EXTENSIONS, atomic_json, load_config, media_files

LOG = logging.getLogger(__name__)


def synchronize(cfg, run=subprocess.run):
    network = cfg["network"]
    if not network["source"]:
        return False
    cache = Path(cfg["media"]["cache"])
    cache.mkdir(parents=True, exist_ok=True)
    staging = cache / "staging"
    staging.mkdir(exist_ok=True)
    base = ["rclone", "--config", network["rclone_config"],
            "--contimeout", "10s", "--timeout", "30s", "--retries", "1",
            "--low-level-retries", "1"]
    filters = []
    for ext in sorted(EXTENSIONS):
        filters += ["--include", "*" + ext]
    filters += ["--ignore-case"]
    # Check size before downloading. rclone sync changes only the local staging tree.
    result = run(base + ["size", network["source"], "--json"] + filters,
                 capture_output=True, text=True, timeout=network["timeout_seconds"], check=True)
    size = json.loads(result.stdout)["bytes"]
    if size > network["max_bytes"]:
        raise ValueError("Network media exceeds configured max_bytes")
    # Reserve room for staging plus a complete published copy and 256 MiB headroom.
    if shutil.disk_usage(cache).free < size * 2 + 256 * 1024 * 1024:
        raise ValueError("Insufficient space for a safe media update")
    run(base + ["sync", network["source"], str(staging), "--delete-after",
                "--max-transfer", str(network["max_bytes"]), "--cutoff-mode", "cautious"] + filters,
        timeout=network["timeout_seconds"], check=True)
    files = media_files(staging)
    if not files:
        LOG.warning("Empty remote: keeping last successful collection")
        return False
    # Immutable content-addressed objects protect playback from partial updates.
    objects = cache / "objects"
    objects.mkdir(exist_ok=True)
    entries = []
    for source in files:
        digest = hashlib.sha256()
        with source.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        target = objects / (digest.hexdigest() + source.suffix.lower())
        if not target.exists():
            temporary = objects / (target.name + ".tmp")
            shutil.copyfile(source, temporary)
            with temporary.open("rb+") as handle:
                os.fsync(handle.fileno())
            temporary.replace(target)
        entries.append(str(target))
    manifest = cache / "playlist.json"
    try:
        unchanged = json.loads(manifest.read_text(encoding="utf-8")) == entries
    except (OSError, ValueError):
        unchanged = False
    if not unchanged:
        atomic_json(manifest, entries)
    # Grace period lets the player refresh before old playlist objects disappear.
    wanted = set(entries)
    for old in objects.iterdir():
        if str(old) not in wanted and time.time() - old.stat().st_mtime > 86400:
            old.unlink()
    LOG.info("Published %d local media files", len(entries))
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="/etc/reinraum/config.toml")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        synchronize(load_config(args.config))
    except (OSError, ValueError, subprocess.SubprocessError):
        LOG.exception("Media update failed; keeping published local media")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
