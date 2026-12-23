import json
import os
import queue
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from reinraum.common import load_config
from reinraum.controller import Hardware, TouchGesture, Television, Ring, check_cec_result, gpio_chip, main as controller_main, parse_power_status, prepare_mode
from reinraum.player import Player, collection
from reinraum.sync import synchronize

ROOT = Path(__file__).resolve().parents[1]


class GestureTests(unittest.TestCase):

    def test_latching_contact_toggles_on_each_change_without_boot_action(self):
        gesture = TouchGesture(initially_pressed=True)
        self.assertIsNone(gesture.edge(True, 0))
        self.assertEqual(gesture.edge(False, 1), "toggle")
        self.assertIsNone(gesture.edge(False, 20))
        self.assertEqual(gesture.edge(True, 21), "toggle")

    def test_momentary_contact_toggles_once_per_touch(self):
        gesture = TouchGesture(mode="momentary")
        self.assertEqual(gesture.edge(True, 0), "toggle")
        self.assertIsNone(gesture.edge(False, 2))

    def test_led_failure_does_not_prevent_touch_event_or_invoke_commands(self):
        hardware = Hardware.__new__(Hardware)
        hardware.events = queue.Queue()
        hardware.led_retry_at = 0
        hardware.errors = set()
        hardware.last_main_tick = 0
        hardware.ring = Mock()
        hardware.ring.show.side_effect = RuntimeError("GPIO busy")
        with patch("reinraum.controller.subprocess.run") as command, self.assertLogs(level="ERROR"):
            hardware.feedback("blue")
            hardware.act("toggle")
            command.assert_not_called()
        self.assertEqual(hardware.events.get_nowait()[0], "power_toggle")

    def test_toggle_on_tv_sends_standby_and_reports_green_state(self):
        tv = Television.__new__(Television)
        tv.configured = True
        tv.events = queue.Queue()
        tv.assumed_awake = True
        tv.reported = None
        tv.call = Mock(side_effect=["pwr-state: on (0x00)", "Tx, OK", "pwr-state: standby (0x01)"])
        tv.apply_request("toggle")
        tv.call.assert_any_call("--to", "0", "--standby")
        self.assertEqual(tv.events.get_nowait()[0], "cec_pending")
        self.assertEqual(tv.events.get_nowait()[0], "tv_sleep")

    def test_toggle_standby_tv_sends_wake_and_selects_hdmi(self):
        tv = Television.__new__(Television)
        tv.configured = True
        tv.events = queue.Queue()
        tv.assumed_awake = False
        tv.reported = None
        tv.cfg = {"cec_physical_address": "1.0.0.0"}
        tv.call = Mock(side_effect=["pwr-state: standby (0x01)", "Tx, OK", "Tx, OK", "pwr-state: on (0x00)"])
        tv.apply_request("toggle")
        tv.call.assert_any_call("--to", "0", "--image-view-on")
        tv.call.assert_any_call("--to", "0", "--active-source", "phys-addr=1.0.0.0")
        self.assertEqual(tv.events.get_nowait()[0], "cec_pending")
        self.assertEqual(tv.events.get_nowait()[0], "tv_awake")

    def test_button_only_mode_does_not_claim_navigation_pins(self):
        cfg = {"buttons": {"enabled": True, "navigation_enabled": True}}
        self.assertFalse(prepare_mode(cfg, True)["buttons"]["navigation_enabled"])










    def test_unchanged_ring_color_does_not_reclaim_gpio(self):
        ring = Ring.__new__(Ring)
        ring.pins = [Mock(), Mock(), Mock()]
        ring.active = set()
        ring.show("blue")
        ring.show("blue")
        ring.show("blue")
        ring.pins[2].output_with_state.assert_called_once_with(0)

    def test_failed_worker_is_reported_for_service_recovery(self):
        h = Hardware.__new__(Hardware)
        h.failure = None
        h.run_worker = Mock(side_effect=RuntimeError("driver failure"))
        with self.assertLogs(level="ERROR"):
            h.worker()
        with self.assertRaises(RuntimeError):
            h.check_health()

    def test_cec_power_response(self):
        self.assertTrue(parse_power_status("REPORT_POWER_STATUS (0x90): pwr-state: on (0x00)"))
        self.assertFalse(parse_power_status("pwr-state: standby (0x01)"))
        self.assertIsNone(parse_power_status("Tx, Not Acknowledged"))
        self.assertIsNone(parse_power_status("pwr-state: to-on (0x02)"))

    def test_cec_zero_exit_status_transmit_failures_are_reported(self):
        for result in ("Tx, Timeout, Max Retries", "Tx, Not Acknowledged", "Adapter is unconfigured"):
            with self.assertRaises(OSError):
                check_cec_result(result, ("--image-view-on",))
        with self.assertRaises(OSError):
            check_cec_result("Logical Address : Not Allocated", ("--playback",))
        self.assertEqual(check_cec_result("Tx, OK", ("--image-view-on",)), "Tx, OK")

    def test_rp1_gpiochip_detected_across_kernel_numbering(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for number in (0, 4):
                chip = root / ("gpiochip" + str(number))
                chip.mkdir()
                (chip / "label").write_text("pinctrl-rp1\n")
                self.assertEqual(gpio_chip(root), number)
                (chip / "label").unlink()
                chip.rmdir()
            with self.assertRaises(OSError):
                gpio_chip(root, root / "absent-devices")

    def test_pi3b_gpiochip_detected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            chip = root / "gpiochip0"
            chip.mkdir()
            (chip / "label").write_text("pinctrl-bcm2835\n")
            self.assertEqual(gpio_chip(root), 0)

    def test_gpio_device_labels_used_when_kernel_has_no_sysfs_gpio(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "gpiochip0").touch()
            api = Mock()
            api.error = RuntimeError
            api.gpiochip_open.return_value = 42
            api.gpio_get_chip_info.return_value = [0, 54, "gpiochip0", "pinctrl-bcm2835"]
            self.assertEqual(gpio_chip(root / "absent", root, api), 0)
            api.gpiochip_close.assert_called_once_with(42)


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        # Materialize host-native absolute paths so these tests also run on Windows.
        config = (ROOT / "config.example.toml").read_text(encoding="utf-8")
        config = config.replace("/var/lib/reinraum/fallback", (self.root / "fallback").as_posix())
        config = config.replace("/var/lib/reinraum/cache", (self.root / "cache").as_posix())
        local_config = self.root / "config.toml"
        local_config.write_text(config, encoding="utf-8")
        self.cfg = load_config(local_config)
        self.cfg["network"]["source"] = "media:share/folder"
        self.fallback = self.root / "fallback"
        self.fallback.mkdir()
        (self.fallback / "offline.png").write_bytes(b"fallback")

    def remote(self, content):
        def run(args, **kwargs):
            if "size" in args:
                return subprocess.CompletedProcess(args, 0, stdout=json.dumps({"bytes": len(content)}))
            staging = Path(self.cfg["media"]["cache"]) / "staging"
            (staging / "remote.MP4").write_bytes(content)
            return subprocess.CompletedProcess(args, 0)
        return run

    def test_button_only_service_never_starts_player_or_changes_power_on_start(self):
        original_directory = os.getcwd()
        self.addCleanup(os.chdir, original_directory)
        with patch("sys.argv", ["controller", "--buttons-only"]), \
             patch("reinraum.controller.load_config", return_value=self.cfg), \
             patch("reinraum.controller.Hardware"), \
             patch("reinraum.controller.Television") as television, \
             patch("reinraum.controller.Player") as player, \
             patch("reinraum.controller.signal.signal"), \
             patch("reinraum.controller.threading.Event") as event, \
             patch.dict("os.environ", {"REINRAUM_RUNTIME": str(self.root / "runtime")}):
            event.return_value.is_set.side_effect = [False, True]
            controller_main()
            player.assert_not_called()
            television.return_value.request.assert_called_once_with(None)

    def test_standby_color_persists_through_touch_and_cec_delay(self):
        original_directory = os.getcwd()
        self.addCleanup(os.chdir, original_directory)
        with patch("sys.argv", ["controller", "--buttons-only"]), \
             patch("reinraum.controller.load_config", return_value=self.cfg), \
             patch("reinraum.controller.Hardware") as hardware, \
             patch("reinraum.controller.Television") as television, \
             patch("reinraum.controller.signal.signal"), \
             patch("reinraum.controller.threading.Event") as event, \
             patch.dict("os.environ", {"REINRAUM_RUNTIME": str(self.root / "runtime")}):
            def start_tv(cfg, events):
                for action in ("tv_sleep", "power_toggle", "cec_pending", "cec_failed"):
                    events.put((action, 0))
                return Mock()
            television.side_effect = start_tv
            event.return_value.is_set.side_effect = [False, True]
            controller_main()
            self.assertEqual(hardware.return_value.color, "green")

    def test_gpio_check_uses_writable_runtime_without_cec_or_player(self):
        original_directory = os.getcwd()
        self.addCleanup(os.chdir, original_directory)
        runtime = self.root / "runtime"
        with patch("sys.argv", ["controller", "--buttons-only", "--check-hardware"]), \
             patch("reinraum.controller.load_config", return_value=self.cfg), \
             patch("reinraum.controller.Hardware") as hardware, \
             patch("reinraum.controller.Television") as television, \
             patch("reinraum.controller.Player") as player, \
             patch("reinraum.controller.signal.signal"), \
             patch.dict("os.environ", {"REINRAUM_RUNTIME": str(runtime)}):
            hardware.side_effect = lambda *args: Mock() if Path.cwd() == runtime else self.fail("GPIO opened outside runtime directory")
            controller_main()
            television.assert_not_called()
            player.assert_not_called()

    def test_first_boot_uses_fallback(self):
        self.assertEqual(collection(self.cfg["media"]), [str((self.fallback / "offline.png").resolve())])

    def test_disabled_remote_does_not_run_network(self):
        self.cfg["network"]["source"] = ""
        with patch("subprocess.run") as run:
            self.assertFalse(synchronize(self.cfg, run=run))
            run.assert_not_called()

    def test_successful_sync_publishes_immutable_media(self):
        synchronize(self.cfg, self.remote(b"first"))
        first = collection(self.cfg["media"])
        self.assertEqual(Path(first[0]).read_bytes(), b"first")
        synchronize(self.cfg, self.remote(b"second"))
        second = collection(self.cfg["media"])
        self.assertNotEqual(first, second)
        self.assertEqual(Path(first[0]).read_bytes(), b"first")
        self.assertEqual(Path(second[0]).read_bytes(), b"second")

    def test_failed_update_keeps_published_collection(self):
        synchronize(self.cfg, self.remote(b"first"))
        first = collection(self.cfg["media"])
        def broken(args, **kwargs):
            if "size" in args:
                return subprocess.CompletedProcess(args, 0, stdout='{"bytes": 10}')
            raise subprocess.TimeoutExpired(args, 30)
        with self.assertRaises(subprocess.TimeoutExpired):
            synchronize(self.cfg, broken)
        self.assertEqual(collection(self.cfg["media"]), first)

    def test_empty_share_keeps_published_collection(self):
        synchronize(self.cfg, self.remote(b"first"))
        first = collection(self.cfg["media"])
        (self.root / "cache" / "staging" / "remote.MP4").unlink()
        def empty(args, **kwargs):
            return subprocess.CompletedProcess(args, 0, stdout='{"bytes": 0}')
        self.assertFalse(synchronize(self.cfg, empty))
        self.assertEqual(collection(self.cfg["media"]), first)

    def test_collection_size_limit_prevents_download(self):
        self.cfg["network"]["max_bytes"] = 1
        with self.assertRaises(ValueError):
            synchronize(self.cfg, self.remote(b"too big"))
        self.assertFalse((self.root / "cache" / "playlist.json").exists())

    def test_low_disk_space_preserves_fallback(self):
        with patch("reinraum.sync.shutil.disk_usage") as usage:
            usage.return_value.free = 1
            with self.assertRaises(ValueError):
                synchronize(self.cfg, self.remote(b"media"))
        self.assertIn("offline.png", collection(self.cfg["media"])[0])

    def test_invalid_or_untrusted_manifest_uses_fallback(self):
        cache = self.root / "cache"
        cache.mkdir()
        for manifest in ('{"not": "a list"}', '[null, 123]', '["/etc/passwd"]', '{broken'):
            (cache / "playlist.json").write_text(manifest)
            self.assertIn("offline.png", collection(self.cfg["media"])[0])

    def test_pause_survives_sleep_and_wake(self):
        p = Player(self.cfg["media"], self.root)
        with patch.object(p, "command") as command:
            p.toggle_pause()
            p.sleeping = True
            p.apply_pause()
            p.sleeping = False
            p.apply_pause()
            command.assert_called_with("set_property", "pause", True)
            p.toggle_pause()
            command.assert_called_with("set_property", "pause", False)

    def test_navigation_wraps_both_directions(self):
        p = Player(self.cfg["media"], self.root)
        with patch.object(p, "command", side_effect=[3, 0, None]) as command:
            p.step(-1)
            command.assert_called_with("set_property", "playlist-pos", 2)
        with patch.object(p, "command", side_effect=[3, 2, None]) as command:
            p.step(1)
            command.assert_called_with("set_property", "playlist-pos", 0)

    def test_unchanged_sync_avoids_manifest_write(self):
        synchronize(self.cfg, self.remote(b"same"))
        with patch("reinraum.sync.atomic_json") as write:
            synchronize(self.cfg, self.remote(b"same"))
            write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
