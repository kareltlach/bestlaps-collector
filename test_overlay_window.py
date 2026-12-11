import unittest
from overlay_window import compute_drag_target


class TestOverlayWindowDrag(unittest.TestCase):
    def test_multi_monitor_negative_coordinates(self):
        # Monitor to the left/above primary monitor (negative screen X/Y)
        nx, ny = compute_drag_target(cursor_x=-1200, cursor_y=-140, offset_x=220, offset_y=40)
        self.assertEqual((nx, ny), (-1420, -180))

    def test_multi_monitor_right_monitor_coordinates(self):
        nx, ny = compute_drag_target(cursor_x=2600, cursor_y=540, offset_x=100, offset_y=40)
        self.assertEqual((nx, ny), (2500, 500))


if __name__ == "__main__":
    unittest.main()
