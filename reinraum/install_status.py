"""Root-only installation helpers for the status indicator and boot GPIO defaults."""
import argparse
import os
from pathlib import Path
import re
import shutil

from .common import load_config

BEGIN = "# BEGIN REINRAUM BOOT LED"
END = "# END REINRAUM BOOT LED"


def boot_config(text, led):
    text = re.sub(re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?", "", text, flags=re.S)
    if not led["enabled"]:
        return text
    block = (f"{BEGIN}\n[all]\ngpio={led['green']},{led['blue']}=ip,np\n"
             f"gpio={led['red']}=op,dl\n{END}\n")
    return text.rstrip() + "\n\n" + block


def enable_high_off(text):
    if re.search(r"(?m)^red_drive_high_off\s*=", text):
        return re.sub(r"(?m)^red_drive_high_off\s*=.*$", "red_drive_high_off = true", text)
    return text.replace("[led]\n", "[led]\nred_drive_high_off = true\n", 1)


def replace_file(path, text, preserve=False):
    temporary = path.with_name(path.name + ".reinraum.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    if preserve:
        info = path.stat()
        os.chmod(temporary, info.st_mode & 0o777)
        os.chown(temporary, info.st_uid, info.st_gid)
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--default-red", action="store_true")
    args = parser.parse_args()
    config = Path(args.config)
    if args.default_red:
        replace_file(config, enable_high_off(config.read_text()), preserve=True)
    cfg = load_config(config)
    model_path = Path('/proc/device-tree/model')
    model = model_path.read_text() if model_path.exists() else ""
    firmware = Path('/boot/firmware/config.txt')
    # Firmware GPIO initialization on the currently deployed Pi 3B.
    # The default-red resistor also covers reset while the pin is high impedance.
    if firmware.exists() and ('Raspberry Pi 3' in model or 'Raspberry Pi 4' in model):
        original = firmware.read_text()
        updated = boot_config(original, cfg['led'])
        if original != updated:
            backup = firmware.with_name('config.txt.before-reinraum-led')
            if not backup.exists():
                shutil.copyfile(firmware, backup)
            replace_file(firmware, updated)
            print('Early boot red GPIO defaults installed; effective at the next boot.')
    environment = Path('/etc/reinraum/led.env')
    environment.write_text('REINRAUM_CONFIG=' + str(config) + '\n')
    os.chmod(environment, 0o600)


if __name__ == '__main__':
    main()
