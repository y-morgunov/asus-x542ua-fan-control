"""Simulated EC only. No privileges or ACPI access needed."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import fan


class Fake:
    def __init__(self):
        self.data = fan.FACTORY.copy()
        self.writes = []
        self.read = self.data.__getitem__
        self.sample = lambda: (43, 2900)
        self.check_rotation = lambda: None

    def write(self, address, value):
        self.writes.append((address, value))
        self.data[address] = value


class Tests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.mark = Path(folder.name) / "pending"
        self.hw = Fake()

    def start(self):
        fan.run(self.hw, self.mark, "silent", fan.curve("silent", {}))

    def test_live_switch(self):
        path = self.mark.parent / "profile"
        seen = []
        def change(message):
            seen.append(message)
            if len(seen) == 1:
                fan.select_profile(path, "high")
            else:
                raise InterruptedError()
        with patch("fan.STATE", path.parent), patch("fan.CONFIG", path.parent / "config"), \
             patch("fan.time.sleep"), patch("fan.notify", side_effect=change):
            with self.assertRaises(InterruptedError):
                fan.run(self.hw, self.mark, "silent", fan.PROFILES["silent"], path)
        self.assertIn("STATUS=high:", seen[-1])
        self.assertEqual([v for a,v in self.hw.writes if a == fan.SPEED], [20,60,74])
        self.assertEqual(self.hw.data, fan.FACTORY)

    def test_reject_live_invalid(self):
        path = self.mark.parent / "profile"
        config = path.parent / "config"
        config.write_text('{"high":[1,2,3,4]}')
        with patch("fan.STATE", path.parent), patch("fan.CONFIG", config):
            fan.select_profile(path, "silent")
            with self.assertRaises(RuntimeError):
                fan.select_profile(path, "high")
            self.assertEqual(path.read_text(), "silent")

    def test_boundaries(self):
        temps = (54, 55, 59, 63, 65, 68, 69)
        for name, expected in (("silent", [20]*6 + [None]),
                               ("balanced", [40,48,56,68,None,None,None]),
                               ("high", [60,65,70,74,None,None,None])):
            self.assertEqual([fan.goal(t, fan.PROFILES[name], name) for t in temps], expected)

    def test_threshold_order(self):
        write = self.hw.write
        def checked(a, v):
            write(a, v)
            for base in fan.TABLES:
                row = [self.hw.read(base+i) for i in range(8)]
                self.assertEqual(row, sorted(set(row)))
        self.hw.write = checked
        active = None
        for profile in ("silent", "balanced", "high", "silent"):
            active = fan.thresholds(self.hw, profile, active)
            self.assertEqual(self.hw.read(0x537), 69 if profile == "silent" else 65)
        self.mark.touch()
        fan.restore(self.hw, self.mark)
        self.assertEqual(self.hw.data, fan.FACTORY)

    def test_tach_margin(self):
        self.hw.sample = lambda: (43, 930)
        with patch("fan.notify", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            self.start()
        self.assertIn((fan.SPEED, 22), self.hw.writes)

    def test_reject_invalid(self):
        for v in ([0]*4, [19]*4, [22, 30, 39, 75], [22], [39, 30, 39, 52]):
            with self.assertRaises(RuntimeError):
                fan.curve("silent", {"silent": v})
        with self.assertRaises(RuntimeError):
            fan.Hardware().write(0x700, 0)

    def test_mismatch(self):
        self.hw.data[0x597] = 1
        with self.assertRaises(RuntimeError):
            self.start()
        self.assertFalse(self.hw.writes)

    def test_warm(self):
        self.hw.sample = lambda: (55, 3100)
        with self.assertRaises(RuntimeError):
            self.start()
        self.assertFalse(self.hw.writes)

    @patch("fan.notify", side_effect=OSError("watchdog"))
    def test_watchdog(self, notify):
        with self.assertRaises(OSError):
            self.start()
        self.assertIn((fan.SPEED, 20), self.hw.writes)
        self.assertFalse(self.mark.exists())
        self.assertEqual(self.hw.data, fan.FACTORY)

    def test_interrupted_write(self):
        write = self.hw.write

        def fail_once(address, value):
            if len(self.hw.writes) == 3:
                self.hw.write = write
                raise OSError("ACPI")
            write(address, value)

        self.hw.write = fail_once
        with self.assertRaises(OSError):
            self.start()
        self.assertEqual(self.hw.data, fan.FACTORY)
        self.assertFalse(self.mark.exists())

    @patch("fan.time.sleep")
    def test_failed_restore(self, sleep):
        self.mark.touch()
        self.hw.write = lambda *_: (_ for _ in ()).throw(OSError("EC busy"))
        with self.assertRaises(RuntimeError):
            fan.restore(self.hw, self.mark)
        self.assertTrue(self.mark.exists())

    def test_zero_tach(self):
        hw = fan.Hardware()
        hw.rpm = lambda: 0
        hw.read = lambda _: 40
        with patch("fan.hwmon", return_value=self.mark.parent):
            (self.mark.parent / "temp1_input").write_text("40000")
            with self.assertRaisesRegex(RuntimeError, "Outside limits"):
                hw.sample()

    def sleep_cycle(self, state):
        with patch("fan.STATE", self.mark.parent), patch("fan.MARK", self.mark), \
             patch("fan.subprocess.run") as run:
            run.return_value.stdout = state
            fan.sleep_transition("prepare-sleep")
            self.assertTrue((fan.STATE / "sleeping").exists())
            fan.sleep_transition("resume")
            self.assertFalse((fan.STATE / "sleeping").exists())
            return [c.args[0] for c in run.call_args_list[1:]]

    def test_resume_previous_profile(self):
        self.assertEqual(self.sleep_cycle("active"), [
            ["systemctl", "stop", fan.UNIT],
            ["systemctl", "--no-block", "start", fan.UNIT]])

    def test_sleep_keeps_factory(self):
        for state in ("inactive", "failed"):
            self.assertEqual(self.sleep_cycle(state), [])

    def test_sleep_requires_recovery(self):
        self.mark.touch()
        with self.assertRaisesRegex(RuntimeError, "recovery incomplete"):
            self.sleep_cycle("active")
        self.assertFalse((self.mark.parent / "sleeping").exists())

    def test_legacy_conflict(self):
        with patch("fan.os.geteuid", return_value=0), patch("fan.platform_check"), \
             patch("fan.STATE", self.mark.parent), patch("fan.legacy_active", return_value=True), \
             patch("fan.sys.argv", ["fan", "silent"]):
            with self.assertRaisesRegex(RuntimeError, "x542-quiet"):
                fan.main()


if __name__ == "__main__":
    unittest.main()
