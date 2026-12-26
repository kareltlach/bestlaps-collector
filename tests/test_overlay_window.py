import os
import sys

COLLECTOR_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if COLLECTOR_DIR not in sys.path:
    sys.path.insert(0, COLLECTOR_DIR)

import unittest
from overlay_window import (
    HTCAPTION,
    WS_EX_LAYERED,
    WS_EX_TRANSPARENT,
    compute_drag_target,
    compute_ex_style,
    resolve_nchittest_result,
)


class TestOverlayWindowDrag(unittest.TestCase):
    def test_ex_style_removes_ws_ex_transparent_in_edit_mode_and_restores_when_locked(self):
        base = WS_EX_LAYERED | WS_EX_TRANSPARENT
        edit_style = compute_ex_style(base, click_through=False)
        self.assertTrue(bool(edit_style & WS_EX_LAYERED))
        self.assertFalse(bool(edit_style & WS_EX_TRANSPARENT))

        locked_style = compute_ex_style(edit_style, click_through=True)
        self.assertTrue(bool(locked_style & WS_EX_LAYERED))
        self.assertTrue(bool(locked_style & WS_EX_TRANSPARENT))

    def test_wm_nchittest_returns_htcaption_only_when_unlocked_in_drag_region(self):
        self.assertEqual(resolve_nchittest_result(click_through=False, in_drag_region=True), HTCAPTION)
        self.assertIsNone(resolve_nchittest_result(click_through=True, in_drag_region=True))
        self.assertIsNone(resolve_nchittest_result(click_through=False, in_drag_region=False))

    def test_multi_monitor_negative_coordinates(self):
        nx, ny = compute_drag_target(cursor_x=-1200, cursor_y=-140, offset_x=220, offset_y=40)
        self.assertEqual((nx, ny), (-1420, -180))

    def test_multi_monitor_right_monitor_coordinates(self):
        nx, ny = compute_drag_target(cursor_x=2600, cursor_y=540, offset_x=100, offset_y=40)
        self.assertEqual((nx, ny), (2500, 500))


if __name__ == "__main__":
    unittest.main()
