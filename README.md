# Reinraum Monitor

Always-on slideshow appliance for a Raspberry Pi 3B or Raspberry Pi 5 (4 GB), SD card, Samsung UE55MU6170U, one SCHURTER CPS capacitive switch, and three separate navigation buttons. Targets **Raspberry Pi OS Lite 64-bit, Trixie / Debian 13**, with mpv and a minimal X11 session. No desktop, player controls, or mouse cursor appears during playback.

For the current Pi 3B, select that device in Raspberry Pi Imager and install Raspberry Pi OS Lite (64-bit), based on Trixie. Lite saves the memory used by a full desktop; this installer adds only the display components needed by the player. Enable SSH, set a username and password or SSH key, and configure networking in Imager before writing the card. Flashing erases the selected card, so preserve existing data first. Use 1920×1080 output and start with H.264 MP4 video at 30 fps or lower; decoding and smooth playback must be checked on the actual Pi 3B. The TV's 4K panel does not require the Pi to output 4K. The same image and GPIO header assignments can be used when moving to the Pi 5, but each board's playback performance and CEC adapter still need checking. GPIO controller detection handles both BCM2835 and RP1.

The Pi stays powered when the TV sleeps. **Each CPS tap toggles the TV between standby and wake.** Wake also selects the Pi's HDMI input using HDMI-CEC. The installed CPS has a latching output: both contact transitions represent a new tap. Set `buttons.input_mode = "momentary"` if using a momentary switch, to toggle only on press. Starting the service does not count the current contact level as a tap. The CPS never reboots the Pi, however long it is held. Application/player failures recover the software without rebooting the Pi.

| State | CPS ring |
| --- | --- |
| TV asleep / waiting for input | Green |
| TV active | Blue |
| Starting up, missing controller heartbeat, or detected fault | Red |

The ring retains its reported TV color during touches and ordinary power transitions. A detected error overrides it with red until recovery. Touch/release events never select a color directly.

## Red during boot and errors

GPIO27 (physical pin 13, the existing red wire) is reused; no extra GPIO is required. `reinraum-led.service` owns the RGB pins independently of the TV/button/player process. It starts red and requires a healthy controller heartbeat before showing blue or green. It monitors kernel SD I/O errors, read-only root filesystems, less than 64 MiB free root space, missing controller heartbeats (10 seconds), CEC errors and player errors. An SD I/O error remains latched red for the remainder of that boot, including LED-service restarts. Other faults clear when the corresponding check recovers. Normal offline media fallback does not count as an error.

On the current Pi 3B, the installer also backs up `/boot/firmware/config.txt` to `config.txt.before-reinraum-led` and adds a marked GPIO boot block: release green/blue and pull red LOW. This firmware setting takes effect at the next boot. It requires the firmware to read the boot configuration and is not an instantaneous power-on guarantee. The independent monitor starts early in systemd and uses a process watchdog; it never reboots the Pi.

For default red before software can run, add a **1 kΩ pull-down resistor** between **GPIO27 / physical pin 13** and **GND / physical pin 14**. The red CPS wire stays on pin 13; the resistor goes in parallel from that signal to GND, not in series with the wire. This assumes the standard 3.3 V-compatible CPS LED-control input. Keep both CPS ground leads connected. A fixed GND pin cannot be driven HIGH; do not connect GPIO27 directly to GND.

```text
GPIO27, pin 13 ----+---- CPS red control wire
                  |
                 1 kΩ
                  |
GND, pin 14 ------+
```

Enable this hardware mode with:

```sh
sudo bash scripts/install-buttons.sh --activate --default-red
```

It sets `led.red_drive_high_off = true`. Red is then LOW for ON and driven HIGH at 3.3 V for OFF, drawing about 3.3 mA through the 1 kΩ resistor while off. Shut the Pi down normally and disconnect power before changing header wiring. Without a pull-down resistor, omit `--default-red`: software still provides boot/runtime red once it can run. When moving to the full kiosk configuration, also set `red_drive_high_off = true` in its `[led]` section if the resistor remains installed.

A pull-down covers a high-impedance/reset GPIO. It cannot detect a frozen machine that leaves GPIO27 actively HIGH. A complete failure before firmware/Linux can execute is not detectable by software; the resistor provides a default indication, not an SD diagnosis. An independent hardware watchdog/MCU is needed for a guarantee covering a frozen CPU or a stuck output. Confirm the default-red behavior physically before relying on it. If testing with the SD card removed, power down normally before removing it and disconnect power before reinserting it; do not corrupt the card to test this feature.

Inspect the current reason for red, or safely exercise the indicator without an SD fault:

```sh
cat /run/reinraum-led/state.json
journalctl -u reinraum-led.service -n 50
sudo env PYTHONPATH=/opt/reinraum python3 -m reinraum.status_led --test-red 5
```

The test returns to the real status after five seconds. Runtime state and heartbeat files live in `/run` (RAM), not on the SD card. The status socket accepts only the root/service group; it does not expose a network listener.

The default TV standby timer is **30 minutes without button activity**. Set `sleep_after_seconds = 0` to disable it. Video playback and image changes do not reset this timer. TV standby pauses playback; waking resumes it and preserves a manually paused state. The first navigation-button press while asleep wakes the TV without skipping media. CEC power status is polled to detect TV-remote sleep/wake and update the ring. Failed CEC transmission does not stop GPIO input handling.

## Wiring: verify the supply first

Your supplied wiring is the CPS wiring alone. **The brown wire on physical pin 1 (3.3 V) conflicts with the standard CPS datasheet's 5–28 V supply specification.** Confirm the complete CPS part number before powering this circuit. For the standard 5–28 V CPS, use the specified supply (a suitable 5 V source can be used after checking that variant); its isolated white contact pair connects GND to the pulled-up GPIO17 input. Never apply the supply voltage to a GPIO input. The LED leads are control inputs, not bare LEDs or extra button signals.

| CPS wire | Physical Pi pin supplied | BCM / function |
| --- | --- | --- |
| Brown | 1 | Supplied as 3.3 V; **needs supply correction/part-number verification** |
| Black | 6 | GND |
| White 1 | 9 | GND / one side of isolated switch contact |
| White 2 | 11 | GPIO17 / other side of contact |
| Red | 13 | GPIO27 / red LED control |
| Green | 15 | GPIO22 / green LED control |
| Blue | 16 | GPIO23 / blue LED control |
| Second black (wire 8) | 14 (free GND pin) | LED-control ground shown in the eight-wire CPS diagram; connect to Pi GND |

The software sinks LED-control lines to GND for ON and releases them to high impedance for OFF, following the CPS diagram. GPIO access and ring control are initially disabled in the example configuration pending the electrical check. Software remains usable as a local slideshow in that state. The default latching input mode matches the tested CPS; the legacy hold-to-reboot feature has been removed.

Connect both black ground leads on the standard eight-wire variant. One belongs to the supply section and the other is shown on the LED-control side. If the Pi holds green LOW and blue released while the TV is in standby but the ring changes only when touched, verify this second ground connection and the exact CPS variant before altering GPIO assignments.

The following are proposed connections for the three additional, normally-open dry-contact buttons. Connect each button between its GPIO and GND; software enables internal 3.3 V pull-ups. These pins do not overlap the CPS ring.

| Button | BCM GPIO | Physical pin | Other contact |
| --- | --- | --- | --- |
| NEXT | 5 | 29 | GND, e.g. pin 30 |
| PREVIOUS | 6 | 31 | GND |
| PLAY/PAUSE | 13 | 33 | GND |

NEXT/PREVIOUS wrap at the end/start of the playlist. PLAY/PAUSE pauses both videos and timed images. All GPIO numbers in the configuration are **BCM**, not physical header pin numbers.

## Installation on the Pi

To keep an existing Raspberry Pi OS installation and start with only the CPS button, use the smaller installer instead:

```sh
sudo bash scripts/install-buttons.sh
sudo nano /etc/reinraum/button.toml
```

It requires Python 3.11+ and installs GPIO Zero, lgpio and the CEC tools. It leaves the desktop, console login and media setup alone. After verifying the CPS supply/contact wiring, set `enabled = true` in `[buttons]` and `[led]`, check `cec_device`, then run:

```sh
sudo systemctl enable --now reinraum-button.service
journalctl -u reinraum-button.service -f
```

This mode uses GPIO17 for the contact; the independent LED service owns the three ring-control GPIOs. It configures CEC and queries the monitor at startup without sending wake or standby. Its initial standby timer is disabled, so the monitor's existing sleep policy remains in effect. Each tap toggles TV power, and there is no reboot action. The separate navigation pins and mpv are unused. Test one tap to enter standby and wait for the ring to turn green, then another to wake and return to blue. Stopping `reinraum-button.service` makes the independent indicator red. The LED service is enabled separately for early boot and remains available if the controller fails.

If the CPS wiring is already verified, `sudo bash scripts/install-buttons.sh --activate` performs the setup, enables the button and ring in the configuration, and starts the boot service in one step. It does not reboot the Pi. Already installed GPIO and CEC dependencies are reused.

For a complete slideshow appliance on a fresh Lite installation:

1. Flash Raspberry Pi OS Lite 64-bit Trixie to the SD card. In Raspberry Pi Imager, create an administrator account, configure networking and enable SSH. Keep that account separate from the dedicated `reinraum` playback account created below.
2. Connect the Pi's HDMI0 port to the TV with a CEC-capable cable. Enable HDMI-CEC / Anynet+ in the TV settings. Keep the Pi on an independent, permanent power supply; do not power it from the TV's USB port.
3. Copy this project to the Pi. From the project directory, run:

   ```sh
   sudo bash scripts/install.sh
   sudo nano /etc/reinraum/config.toml
   ```

4. After confirming the exact CPS variant and wiring, set `enabled = true` in `[buttons]` and `[led]`. The extra buttons can be fitted later; unconnected inputs remain inactive. Leave `[network].source = ""` until your share exists.
5. Add your local fallback images/videos to `/var/lib/reinraum/fallback/`, then reboot once manually to enter the kiosk session:

   ```sh
   sudo cp /path/to/your/images/*.jpg /var/lib/reinraum/fallback/
   sudo systemctl reboot
   ```

The installer installs the required packages, creates a dedicated unprivileged user, configures tty1 autologin and X startup, and enables a background sync timer. No reboot permission is granted; the project's exact legacy sudo rule is removed during upgrades. It also configures logind to ignore the Pi's normal power-key events. The Pi's physical power circuitry can still cut power on a sufficiently long hardware-button press; this software controls the separate CPS switch. The installer does not reboot the Pi itself. Re-running it preserves configuration and existing media, and replaces the kiosk launch files.

The bundled local welcome PNG makes the first boot useful without a network. Delete `00-welcome.png` from the installed fallback folder after adding your own media. Media plays in alphabetical path order, with still images shown for 10 seconds by default; videos play to the end. Common image/video extensions are supported; actual decoding depends on mpv and the codec. For initial deployment use 1920×1080 images and H.264 MP4 video, then test your actual files on the Pi before relying on 4K or other codecs. A black background preserves aspect ratio. Audio is muted by default.

## Add the network share later

The project uses **rclone's SMB backend**, so a stalled CIFS mount cannot block playback or GPIO handling. No network mount or boot-time network wait is required. Other rclone backends can also be used.

Configure the remote on the Pi, so credentials never need to be placed in this repository or chat:

```sh
sudo rclone config --config /etc/reinraum/rclone.conf
sudo chown reinraum:reinraum /etc/reinraum/rclone.conf
sudo chmod 600 /etc/reinraum/rclone.conf
```

Create a remote named `media`, choose `smb`, and enter server, username, password and optional domain. Use a server account with read-only access to the media share. Then edit `/etc/reinraum/config.toml`:

```toml
[network]
source = "media:share-name/folder"
rclone_config = "/etc/reinraum/rclone.conf"
timeout_seconds = 300
max_bytes = 8000000000
```

Edit the existing `[network]` table rather than adding a second table. For a share `//server/slideshow`, with `server` configured in the `media` remote, the source is `media:slideshow`. Check connectivity and request the first copy:

```sh
sudo -u reinraum rclone lsf media:slideshow --config /etc/reinraum/rclone.conf
sudo systemctl start reinraum-sync.service
journalctl -u reinraum-sync.service -n 50
```

The first attempt runs about 20 seconds after boot; subsequent attempts run 60 seconds after the previous attempt completes. Each transfer has a configured timeout, and the complete job has a 15-minute systemd limit. Playback never waits for it. Downloads go to a local staging directory; a complete successful collection is published with an atomic playlist update and immutable media objects. Changes are picked up within about five seconds. An unchanged currently playing clip is retained; if removed or replaced, playback starts the updated collection.

Offline behavior is **last successful local network collection → supplied local fallback if no usable cached collection exists**. Partial downloads and empty/failed remote updates never replace a good collection. An intentionally empty share therefore does not clear the display. Keep your fallback files locally even after adding the network.

Allow SD space for staging, published media and recent old versions. A conservative preflight requires twice the remote collection size plus 256 MiB of free space, in addition to existing cache files. `max_bytes` caps the collection and each update's transfer allowance; lower it for a small SD card. Old unreferenced objects become eligible for removal after 24 hours, during a successful sync. If the disk is full, updates fail while playback retains its current media. Unchanged successful syncs do not rewrite the manifest or cached objects. Credentials are stored in the dedicated config file with mode 600; rclone password obscuring is not encryption.

## Verify the hardware

Check CEC before enabling automatic standby, with the TV initially on:

```sh
cec-ctl --list-devices
sudo -u reinraum cec-ctl --device /dev/cec0 --playback --cec-version-1.4 -S
sudo -u reinraum cec-ctl --device /dev/cec0 --to 0 --standby
sudo -u reinraum cec-ctl --device /dev/cec0 --to 0 --image-view-on
```

Use the adapter corresponding to the connected HDMI port; change `display.cec_device` if needed. The application queries its physical address to announce the active HDMI source, or you can set `cec_physical_address` explicitly to the address reported by `cec-ctl`. Check both waking from standby and switching back from another TV input. If CEC fails, check Anynet+, adapter selection, cable, `/dev/cec*` permissions and whether `cec-ctl` reports the invalid physical address `f.f.f.f`. CEC compatibility and wake after booting with the TV asleep need testing on this actual TV; they cannot be established from a Windows development machine.

For acceptance, test boot with the network disconnected, several complete media loops, pause/resume of a still image and video, NEXT/PREVIOUS wraparound, TV standby/wake and the ring states. Verify that one tap turns the TV off and the next wakes it. A long touch must never reboot the Pi. Disconnect/reconnect the network during playback and an update; playback should continue and a later successful update should appear. Verify that killing mpv recovers the player without rebooting the Pi. Set a short standby timeout temporarily to test automatic sleep.

Logs and service state:

```sh
journalctl -u reinraum.service -f
systemctl status reinraum.service
systemctl status reinraum-sync.timer
journalctl -u reinraum-sync.service -n 100
```

The controller runs as `reinraum.service` independently of the graphical login. GPIO timing and CEC are available even if X11 cannot start with the TV initially asleep. The player reconnects when the display session becomes available. After changing playback/button/display settings, run `sudo systemctl restart reinraum.service`. Network settings are re-read by each sync job. The cursor is suppressed by Xorg itself and mpv; normal boot messages may appear before X starts. Disable TV auto power-off settings if you want the application's standby timer to be the only sleep policy. These components do not configure an OS reboot watchdog or automatic update reboots; external power loss, kernel faults, administrator actions and hardware power controls are outside the CPS policy.

## Development checks

```sh
python -m unittest discover -s tests -v
python -m compileall -q reinraum scripts
bash -n scripts/install.sh
bash -n scripts/xsession.sh
bash -n deploy/bash_profile
```

The automated checks exercise latching/momentary input handling, CEC standby/wake commands, LED fault isolation, navigation, pause behavior, cache publication and failure recovery. GPIO, CEC and network actions are mocked; no reboot command exists in the controller. Real GPIO, X11/codec performance, boot behavior and Samsung CEC still require the Pi hardware.

Reference documentation: [SCHURTER CPS datasheet and connection diagrams](https://www.schurter.com/en/datasheet/typ_CPS.pdf), [cec-ctl manual](https://manpages.debian.org/testing/v4l-utils/cec-ctl.1.en.html), [mpv manual](https://mpv.io/manual/stable/), [rclone SMB setup](https://rclone.org/smb/), [GPIO Zero Pi 5 / lgpio support](https://gpiozero.readthedocs.io/en/stable/api_pins.html).
