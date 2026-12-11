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
import time
import webview


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_long),
        ("y", ctypes.c_long),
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


GWL_EXSTYLE = -20
GWLP_WNDPROC = -4
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
LWA_COLORKEY = 0x00000001
LWA_ALPHA = 0x00000002
SWP_FRAMECHANGED_FLAGS = 0x0027  # SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED
WM_NCHITTEST = 0x0084
WM_EXITSIZEMOVE = 0x0232
HTCAPTION = 2


def compute_ex_style(base_style: int, click_through: bool) -> int:
    """Compute Win32 GWL_EXSTYLE with WS_EX_LAYERED always set and WS_EX_TRANSPARENT toggled."""
    style = int(base_style) | WS_EX_LAYERED
    if click_through:
        style |= WS_EX_TRANSPARENT
    else:
        style &= ~WS_EX_TRANSPARENT
    return style


def resolve_nchittest_result(click_through: bool, in_drag_region: bool) -> int | None:
    """Return HTCAPTION (2) when unlocked in drag region so Windows DWM moves the window natively."""
    if not click_through and in_drag_region:
        return HTCAPTION
    return None


def _apply_win32_layered(title: str, opacity: float = 0.92, click_through: bool = False, hwnd: int = 0) -> None:
    """Apply Win32 WS_EX_LAYERED + WS_EX_TRANSPARENT toggle + SWP_FRAMECHANGED."""
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        target_hwnd = hwnd or _get_hwnd(title)
        if not target_hwnd:
            return
        alpha_byte = max(25, min(255, int(round(opacity * 255))))
        cur_style = user32.GetWindowLongW(target_hwnd, GWL_EXSTYLE)
        next_style = compute_ex_style(cur_style, click_through)
        user32.SetWindowLongW(target_hwnd, GWL_EXSTYLE, next_style)
        # RGB(1, 2, 3) -> COLORREF 0x00BBGGRR = 0x00030201
        user32.SetLayeredWindowAttributes(target_hwnd, 0x00030201, alpha_byte, LWA_COLORKEY | LWA_ALPHA)
        user32.SetWindowPos(target_hwnd, 0, 0, 0, 0, 0, SWP_FRAMECHANGED_FLAGS)
    except Exception:
        pass


def compute_drag_target(cursor_x: int, cursor_y: int, offset_x: int, offset_y: int) -> tuple[int, int]:
    """Pure coordinate helper supporting multi-monitor setups including negative X/Y coordinates."""
    return int(cursor_x - offset_x), int(cursor_y - offset_y)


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
            self._opacity = 0.92
            self._click_through = False
            self._wndproc_ref = None
            self._orig_wndproc = None
            self._hooked_hwnd = 0

        def set_window(self, win) -> None:
            self._win = win

        def install_wndproc_hook(self) -> None:
            """Install native Win32 WndProc hook for WM_NCHITTEST -> HTCAPTION and WM_EXITSIZEMOVE."""
            if sys.platform != "win32" or self._hooked_hwnd:
                return
            hwnd = _resolve_hwnd(self._win, self._title)
            if not hwnd:
                return
            try:
                user32 = ctypes.windll.user32
                WNDPROC = ctypes.WINFUNCTYPE(
                    ctypes.c_ssize_t,
                    ctypes.c_void_p,
                    ctypes.c_uint,
                    ctypes.c_size_t,
                    ctypes.c_ssize_t,
                )
                set_wnd_ptr = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
                call_wnd_proc = user32.CallWindowProcW
                call_wnd_proc.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                    ctypes.c_uint,
                    ctypes.c_size_t,
                    ctypes.c_ssize_t,
                ]
                call_wnd_proc.restype = ctypes.c_ssize_t

                def _custom_wndproc(h, msg, wparam, lparam):
                    if msg == WM_NCHITTEST and not self._click_through:
                        # Map top 28px solid edit bar (excluding right-side Lock/Close buttons) to HTCAPTION
                        rect = _RECT()
                        if user32.GetWindowRect(h, ctypes.byref(rect)):
                            sx = ctypes.c_short(lparam & 0xFFFF).value
                            sy = ctypes.c_short((lparam >> 16) & 0xFFFF).value
                            rel_y = sy - rect.top
                            rel_x = sx - rect.left
                            win_w = max(1, rect.right - rect.left)
                            hit = resolve_nchittest_result(
                                self._click_through,
                                0 <= rel_y <= 28 and 0 <= rel_x <= (win_w - 96),
                            )
                            if hit is not None:
                                return hit
                    elif msg == WM_EXITSIZEMOVE:
                        bounds = _get_window_rect_dict(int(h))
                        if bounds and self._win is not None:
                            try:
                                self._win.evaluate_js(
                                    f"window.__bestlapsOnNativeMove && window.__bestlapsOnNativeMove({bounds['x']}, {bounds['y']}, {bounds['width']}, {bounds['height']})"
                                )
                            except Exception:
                                pass
                    return call_wnd_proc(self._orig_wndproc, h, msg, wparam, lparam)

                self._wndproc_ref = WNDPROC(_custom_wndproc)
                set_wnd_ptr.restype = ctypes.c_void_p
                self._orig_wndproc = set_wnd_ptr(
                    ctypes.c_void_p(hwnd),
                    GWLP_WNDPROC,
                    ctypes.cast(self._wndproc_ref, ctypes.c_void_p),
                )
                self._hooked_hwnd = hwnd
            except Exception:
                pass

        def set_click_through(self, enabled: bool) -> bool:
            """Toggle Win32 WS_EX_TRANSPARENT click-through (ON when locked, OFF in edit/drag mode)."""
            self._click_through = bool(enabled)
            hwnd = _resolve_hwnd(self._win, self._title)
            _apply_win32_layered(self._title, self._opacity, self._click_through, hwnd=hwnd)
            return self._click_through

        def move_window(self, x: int, y: int) -> dict:
            """Official pywebview thread-safe move() on WinForms UI thread across all monitors."""
            nx, ny = int(round(x)), int(round(y))
            if self._win is not None:
                try:
                    self._win.move(nx, ny)
                    return {"x": int(self._win.x), "y": int(self._win.y)}
                except Exception:
                    pass
            if sys.platform == "win32":
                hwnd = _resolve_hwnd(self._win, self._title)
                if hwnd:
                    try:
                        ctypes.windll.user32.SetWindowPos(hwnd, 0, nx, ny, 0, 0, 0x0015)
                    except Exception:
                        pass
            return {"x": nx, "y": ny}

        def get_position(self) -> dict:
            if self._win is not None:
                try:
                    return {"x": int(self._win.x), "y": int(self._win.y)}
                except Exception:
                    pass
            return {"x": 0, "y": 0}

        def move_to(self, x: int, y: int) -> None:
            """Alias for move_window() using pywebview's native window.move(x, y)."""
            self.move_window(x, y)

        def start_drag(self) -> dict | None:
            """
            120Hz native Win32 GetCursorPos + GetAsyncKeyState(VK_LBUTTON) drag loop.
            Bypasses WebView2 child HWND capture conflicts and works seamlessly across
            all monitors (including negative X/Y coordinates) with zero DPI drift.
            """
            if sys.platform != "win32" or self._click_through:
                return None
            hwnd = _resolve_hwnd(self._win, self._title)
            if not hwnd:
                return None
            try:
                user32 = ctypes.windll.user32
                start_pt = _POINT()
                rect = _RECT()
                if not user32.GetCursorPos(ctypes.byref(start_pt)):
                    return _get_window_rect_dict(hwnd)
                if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    return None
                offset_x = start_pt.x - rect.left
                offset_y = start_pt.y - rect.top
                VK_LBUTTON = 0x01
                SWP_FLAGS = 0x0015  # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
                last_x, last_y = rect.left, rect.top

                # Follow physical OS cursor at 120Hz until left mouse button is released
                while (user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000) != 0:
                    cur_pt = _POINT()
                    if user32.GetCursorPos(ctypes.byref(cur_pt)):
                        nx, ny = compute_drag_target(cur_pt.x, cur_pt.y, offset_x, offset_y)
                        if nx != last_x or ny != last_y:
                            user32.SetWindowPos(hwnd, 0, nx, ny, 0, 0, SWP_FLAGS)
                            last_x, last_y = nx, ny
                    time.sleep(0.008)

                return _get_window_rect_dict(hwnd)
            except Exception:
                return _get_window_rect_dict(hwnd)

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
            self._opacity = float(opacity)
            _apply_win32_layered(self._title, self._opacity, self._click_through)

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
    def _on_shown() -> None:
        _apply_win32_layered(args.title, 0.92, False)

    window.events.shown += _on_shown

    # Use native Windows Edge WebView2 (edgechromium) for ultra-low CPU/GPU usage
    webview.start(gui="edgechromium", debug=False)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
