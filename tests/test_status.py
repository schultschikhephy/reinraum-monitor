import json
from pathlib import Path
from types import SimpleNamespace
import subprocess
import unittest
from unittest.mock import Mock, patch

from reinraum.controller import Ring
from reinraum.install_status import boot_config, enable_high_off
from reinraum.status import HostHealth, SocketRing, StatusState, filesystem_faults, storage_fault


class StatusTests(unittest.TestCase):
    def test_boot_stays_red_until_system_boot_is_complete(self):
        state = StatusState()
        state.receive(b'{"color":"green","errors":[]}', 1)
        self.assertEqual(state.snapshot(1)["color"], "red")
        state.booting = False
        self.assertEqual(state.snapshot(1)["color"], "green")

    def test_lost_controller_heartbeat_turns_red_and_recovers(self):
        state = StatusState()
        state.booting = False
        state.receive(b'{"color":"blue"}', 1)
        self.assertEqual(state.snapshot(5)["color"], "blue")
        self.assertIn("controller_heartbeat_missing", state.snapshot(12)["errors"])
        self.assertEqual(state.snapshot(12)["color"], "red")
        state.receive(b'{"color":"blue"}', 13)
        self.assertEqual(state.snapshot(13)["color"], "blue")

    def test_sd_error_overrides_tv_and_cec_recovery(self):
        state = StatusState()
        state.booting = False
        state.host_errors = {"sd_card_io_error"}
        state.receive(b'{"color":"blue","errors":["cec_error"]}', 1)
        state.receive(b'{"color":"green","errors":[]}', 2)
        self.assertEqual(state.snapshot(2), {"color": "red", "errors": ["sd_card_io_error"]})

    def test_cec_fault_red_then_normal_report_recovers(self):
        state = StatusState()
        state.booting = False
        state.receive(b'{"color":"blue","errors":["cec_error"]}', 1)
        self.assertEqual(state.snapshot(1)["color"], "red")
        state.receive(b'{"color":"green","errors":[]}', 2)
        self.assertEqual(state.snapshot(2)["color"], "green")

    def test_bad_packet_does_not_refresh_heartbeat_or_hide_fault(self):
        state = StatusState()
        for packet in (b'bad', b'[]', b'{"color":"yellow"}', b'{"color":"blue","errors":"bad"}'):
            self.assertFalse(state.receive(packet, 1))
        self.assertIsNone(state.last_heartbeat)
        self.assertEqual(state.snapshot(1)["color"], "red")

    def test_red_indicator_test_expires_without_changing_normal_state(self):
        state = StatusState()
        state.booting = False
        state.receive(b'{"color":"green"}', 1)
        state.receive(b'{"test_red_seconds":5}', 1)
        self.assertEqual(state.snapshot(2)["color"], "red")
        self.assertEqual(state.snapshot(7)["color"], "green")

    def test_readonly_and_low_space(self):
        readonly = SimpleNamespace(f_flag=1, f_bavail=100, f_frsize=4096)
        full = SimpleNamespace(f_flag=0, f_bavail=0, f_frsize=4096)
        self.assertEqual(filesystem_faults(readonly, 1), {"root_filesystem_read_only"})
        self.assertEqual(filesystem_faults(full, 1), {"root_filesystem_low_space"})

    def test_sd_io_patterns_exclude_wifi_and_normal_card_discovery(self):
        for message in ("mmc0: Timeout waiting for hardware interrupt", "I/O error, dev mmcblk0, sector 10",
                        "EXT4-fs error (device mmcblk0p2): corrupt block"):
            self.assertTrue(storage_fault(message), message)
        self.assertFalse(storage_fault("mmc1: SDIO timeout"))
        self.assertFalse(storage_fault("mmcblk0: mmc0:1234 SK32G 29.7 GiB"))

    def test_kernel_sd_fault_is_sticky_and_cursor_avoids_rechecking_all_logs(self):
        records = [json.dumps({"MESSAGE": "I/O error, dev mmcblk0, sector 10"}) + '\n-- cursor: abc\n', '-- cursor: def\n']
        def run(args, **kwargs):
            return subprocess.CompletedProcess(args, 0, stdout=records.pop(0) if args[0] == 'journalctl' else 'running\n')
        health = HostHealth(run=run)
        healthy_stats = SimpleNamespace(f_flag=0, f_bavail=1000000, f_frsize=4096)
        with patch('reinraum.status.os.statvfs', return_value=healthy_stats, create=True):
            first, booting = health.check()
            self.assertFalse(booting)
            self.assertIn('sd_card_io_error', first)
            self.assertEqual(health.cursor, 'abc')
            second, _ = health.check()
            self.assertIn('sd_card_io_error', second)
            self.assertEqual(health.cursor, 'def')

    def test_existing_firmware_settings_preserved_and_update_is_idempotent(self):
        led = {'enabled': True, 'red': 27, 'green': 22, 'blue': 23}
        original = '[pi5]\ndtoverlay=nospi10\n[all]\narm_64bit=1\n'
        changed = boot_config(original, led)
        self.assertIn(original.strip(), changed)
        self.assertIn('gpio=27=op,dl', changed)
        self.assertEqual(boot_config(changed, led), changed)
        self.assertNotIn('gpio=27=op,dl', boot_config(changed, dict(led, enabled=False)))

    def test_default_red_flag_changes_only_led_option(self):
        original = '[led]\nenabled = true\nred_drive_high_off = false # optional\n[display]\nwake_on_start = true\n'
        updated = enable_high_off(original)
        self.assertIn('red_drive_high_off = true', updated)
        self.assertIn('[display]\nwake_on_start = true', updated)
        self.assertEqual(enable_high_off(updated), updated)

    def test_pull_down_mode_drives_red_high_to_turn_it_off(self):
        ring = Ring.__new__(Ring)
        ring.pins = [Mock(), Mock(), Mock()]
        ring.active = set()
        ring.red_drive_high_off = True
        ring.show('red')
        ring.show('blue')
        self.assertEqual(ring.pins[0].output_with_state.call_args_list[-1].args, (1,))
        self.assertEqual(ring.active, {2})

    def test_socket_client_sends_periodic_heartbeats_for_unchanged_color(self):
        ring = SocketRing('/example/status.sock')
        with patch('reinraum.status.socket.socket') as factory, patch('reinraum.status.socket.AF_UNIX', 1, create=True), patch('reinraum.status.time.monotonic', side_effect=[1, 1.1, 2.1]):
            ring.show('blue')
            ring.show('blue')
            ring.show('blue')
            self.assertEqual(factory.return_value.__enter__.return_value.sendto.call_count, 2)


if __name__ == '__main__':
    unittest.main()
