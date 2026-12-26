import os
import sys

COLLECTOR_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if COLLECTOR_DIR not in sys.path:
    sys.path.insert(0, COLLECTOR_DIR)

import unittest

from input_device_detector import LapInputDeviceTracker, classify_hid_device


class TestInputDeviceDetector(unittest.TestCase):
    def test_simagic_wheel_with_sporadic_mouse_clicks_never_becomes_mouse(self):
        # Even when Windows WinMM returns generic "Microsoft PC-joystick driver", VID/PID identifies Simagic
        simagic = classify_hid_device(raw_name="Microsoft PC-joystick driver", vid=0x0483, pid=0x0522)
        self.assertEqual(simagic.device_type, "wheel")
        self.assertEqual(simagic.device_brand, "Simagic")
        self.assertEqual(simagic.device_model, "Alpha")
        self.assertEqual(simagic.device_label, "Volante · Simagic Alpha")

        # Named Simagic Alpha Mini with sporadic mouse/keyboard clicks during the lap
        simagic_mini = classify_hid_device(raw_name="Simagic Alpha Mini", vid=0x0483, pid=0x0522)
        tracker = LapInputDeviceTracker()
        tracker.record_activity(simagic_mini, weight=15)
        tracker.record_activity(classify_hid_device(raw_name="Mouse"), weight=3)
        tracker.record_activity(classify_hid_device(raw_name="Keyboard"), weight=2)

        resolved = tracker.resolve_lap_device(connected_devices=[simagic_mini], distinct_steers=240, binary_pedal_ratio=0.9)
        self.assertEqual(resolved.device_type, "wheel")
        self.assertEqual(resolved.device_brand, "Simagic")
        self.assertEqual(resolved.device_model, "Alpha Mini")
        self.assertNotIn("Mouse", resolved.device_label)

    def test_other_wheel_brands_preserve_brand_and_model(self):
        moza = classify_hid_device(raw_name="MOZA R9 Base", vid=0x346E, pid=0x0002)
        self.assertEqual(moza.device_type, "wheel")
        self.assertEqual(moza.device_brand, "Moza")
        self.assertIn("R9", moza.device_model)

        g29 = classify_hid_device(raw_name="Logitech G29 Driving Force Racing Wheel", vid=0x046D, pid=0xC24F)
        self.assertEqual(g29.device_type, "wheel")
        self.assertEqual(g29.device_brand, "Logitech")
        self.assertIn("G29", g29.device_model)

    def test_per_lap_isolation_gamepad_then_mouse_keyboard(self):
        tracker = LapInputDeviceTracker()
        xbox = classify_hid_device(raw_name="Xbox Series X|S Controller", vid=0x045E, pid=0x0B12)

        # Lap 1: Gamepad + sporadic mouse click -> Gamepad
        tracker.record_activity(xbox, weight=10)
        tracker.record_activity(classify_hid_device(raw_name="Mouse"), weight=2)
        lap1_dev = tracker.resolve_lap_device(connected_devices=[xbox])
        self.assertEqual(lap1_dev.device_type, "gamepad")
        self.assertEqual(lap1_dev.device_brand, "Xbox")

        # Lap 2: Reset for new lap, only Keyboard / Mouse used -> Mouse / Teclado
        tracker.reset_lap()
        tracker.record_activity(classify_hid_device(raw_name="Keyboard"), weight=25)
        lap2_dev = tracker.resolve_lap_device(connected_devices=[], distinct_steers=15, binary_pedal_ratio=0.95)
        self.assertEqual(lap2_dev.device_type, "keyboard_mouse")
        self.assertEqual(lap2_dev.device_label, "Mouse / Teclado")


if __name__ == "__main__":
    unittest.main()
