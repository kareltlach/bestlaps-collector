"""
BESTLAPS Native Frameless Transparent Overlay Window (Windows WebView2).
Launches a 100% borderless, always-on-top, transparent, multi-monitor draggable
HUD window powered by native Windows Edge WebView2 (minimal CPU/GPU overhead).

Usage:
  python overlay_window.py --url "http://localhost:5173/?overlay=car_hud&transparent=1" --x 80 --y 80 --w 520 --h 220
"""

import argparse
import ctypes
import os
import sys
import webview


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


def _get_hwnd(title: str) -> int:
    if sys.platform != "win32":
        return 0
    try:
        return int(ctypes.windll.user32.FindWindowW(None, title) or 0)
    except Exception:
        return 0


def _resolve_hwnd(win, title: str) -> int:
    if sys.platform != "win32":
        return 0
    try:
        if win is not None and getattr(win, "native", None) is not None:
            h = int(win.native.Handle.ToInt64())
            if h:
                return h
    except Exception:
        pass
    return _get_hwnd(title)


def _get_window_rect_dict(hwnd: int) -> dict | None:
    if sys.platform != "win32" or not hwnd:
        return None
    try:
        rect = _RECT()
        if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return {
                "x": int(rect.left),
                "y": int(rect.top),
                "width": max(100, int(rect.right - rect.left)),
                "height": max(40, int(rect.bottom - rect.top)),
            }
    except Exception:
        pass
    return None


def _apply_win32_layered(title: str, opacity: float = 0.92) -> None:
    """Apply Win32 WS_EX_LAYERED with both LWA_COLORKEY (#010203) and LWA_ALPHA (opacity)."""
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        hwnd = _get_hwnd(title)
        if not hwnd:
            return
        GWL_EXSTYLE = -20
        WS_EX_LAYERED = 0x00080000
        LWA_COLORKEY = 0x00000001
        LWA_ALPHA = 0x00000002
        alpha_byte = max(25, min(255, int(round(opacity * 255))))
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED)
        # RGB(1, 2, 3) -> COLORREF 0x00BBGGRR = 0x00030201
        user32.SetLayeredWindowAttributes(hwnd, 0x00030201, alpha_byte, LWA_COLORKEY | LWA_ALPHA)
    except Exception:
        pass


def main() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="BESTLAPS Native Overlay Window")
    parser.add_argument("--url", required=True, help="Overlay URL to render")
    parser.add_argument("--title", default="BESTLAPS Overlay", help="Window title")
    parser.add_argument("--x", type=int, default=80, help="Screen X coordinate (supports multi-monitor)")
    parser.add_argument("--y", type=int, default=80, help="Screen Y coordinate (supports multi-monitor)")
    parser.add_argument("--w", type=int, default=520, help="Window width in px")
    parser.add_argument("--h", type=int, default=225, help="Window height in px")
    args = parser.parse_args()

    class OverlayApi:
        def __init__(self, title: str) -> None:
            self._win = None
            self._title = title

        def set_window(self, win) -> None:
            self._win = win

        def move_to(self, x: int, y: int) -> None:
            """Direct, zero-lag Win32 SetWindowPos move across all monitors."""
            if sys.platform != "win32":
                return
            hwnd = _resolve_hwnd(self._win, self._title)
            if not hwnd:
                return
            try:
                # SWP_NOSIZE (0x0001) | SWP_NOZORDER (0x0004) | SWP_NOACTIVATE (0x0010)
                ctypes.windll.user32.SetWindowPos(hwnd, 0, int(x), int(y), 0, 0, 0x0015)
            except Exception:
                try:
                    if self._win is not None:
                        self._win.move(int(x), int(y))
                except Exception:
                    pass

        def start_drag(self) -> dict | None:
            """Trigger native Windows OS drag (SimHub-style WM_NCLBUTTONDOWN HTCAPTION) and return final (x, y)."""
            if sys.platform != "win32":
                return None
            hwnd = _resolve_hwnd(self._win, self._title)
            if not hwnd:
                return None
            result: dict | None = None

            def _do_drag() -> None:
                nonlocal result
                try:
                    user32 = ctypes.windll.user32
                    user32.ReleaseCapture()
                    # WM_NCLBUTTONDOWN (0x00A1), HTCAPTION (2) — blocks until user releases mouse button
                    user32.SendMessageW(hwnd, 0x00A1, 2, 0)
                    result = _get_window_rect_dict(hwnd)
                except Exception:
                    pass

            try:
                import System  # type: ignore

                if self._win is not None and getattr(self._win, "native", None) is not None:
                    self._win.native.Invoke(System.Action(_do_drag))
                    return result or _get_window_rect_dict(hwnd)
            except Exception:
                pass

            _do_drag()
            return result or _get_window_rect_dict(hwnd)

        def start_resize(self) -> dict | None:
            """Trigger native Windows OS bottom-right resize and return final bounds."""
            if sys.platform != "win32":
                return None
            hwnd = _resolve_hwnd(self._win, self._title)
            if not hwnd:
                return None
            result: dict | None = None

            def _do_resize() -> None:
                nonlocal result
                try:
                    user32 = ctypes.windll.user32
                    user32.ReleaseCapture()
                    # WM_NCLBUTTONDOWN (0x00A1), HTBOTTOMRIGHT (17)
                    user32.SendMessageW(hwnd, 0x00A1, 17, 0)
                    result = _get_window_rect_dict(hwnd)
                except Exception:
                    pass

            try:
                import System  # type: ignore

                if self._win is not None and getattr(self._win, "native", None) is not None:
                    self._win.native.Invoke(System.Action(_do_resize))
                    return result or _get_window_rect_dict(hwnd)
            except Exception:
                pass

            _do_resize()
            return result or _get_window_rect_dict(hwnd)

        def set_opacity(self, opacity: float) -> None:
            _apply_win32_layered(self._title, float(opacity))

        def set_bounds(self, x: int, y: int, width: int, height: int) -> None:
            if sys.platform == "win32":
                try:
                    hwnd = _get_hwnd(self._title)
                    if hwnd:
                        ctypes.windll.user32.MoveWindow(
                            hwnd,
                            int(x),
                            int(y),
                            max(180, int(width)),
                            max(48, int(height)),
                            True,
                        )
                except Exception:
                    pass

        def close(self) -> None:
            try:
                if self._win is not None:
                    self._win.destroy()
            finally:
                os._exit(0)

    api = OverlayApi(args.title)
    window = webview.create_window(
        title=args.title,
        url=args.url,
        js_api=api,
        x=args.x,
        y=args.y,
        width=max(100, args.w),
        height=max(40, args.h),
        min_size=(100, 40),
        frameless=True,
        easy_drag=False,
        on_top=True,
        transparent=False,
        resizable=True,
        background_color="#010203",
    )
    api.set_window(window)
    window.events.shown += lambda: _apply_win32_layered(args.title, 0.92)

    # Use native Windows Edge WebView2 (edgechromium) for ultra-low CPU/GPU usage
    webview.start(gui="edgechromium", debug=False)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
