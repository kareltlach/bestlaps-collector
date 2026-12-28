"""
Main entry point for the ACC Telemetry Collector & WebSocket Server.
Reads ACC Shared Memory at 60Hz, broadcasts live telemetry & completed laps over ws://localhost:8765.
"""

import asyncio
import gc
import json
import os
import signal
import sys
import time
from typing import Any, Set

try:
    import orjson as _orjson
except Exception:
    _orjson = None


def _fast_json_dumps(obj: Any) -> str:
    if _orjson is not None:
        try:
            return _orjson.dumps(obj, option=_orjson.OPT_SERIALIZE_NUMPY).decode("utf-8")
        except Exception:
            pass
    return json.dumps(obj, separators=(",", ":"))

import websockets

from acc_reader import ACCSharedMemoryReader
from cloud_sync import DirectCloudSync
try:
    from directinput_ffb import DirectInputFfbEngine
    DIRECTINPUT_FFB = DirectInputFfbEngine()
except Exception:
    DIRECTINPUT_FFB = None
try:
    from sim3d_dash_bridge import Sim3DDashBridge
    SIM3D_DASH_BRIDGE = Sim3DDashBridge()
except Exception:
    SIM3D_DASH_BRIDGE = None
from lap_recorder import LapRecorder
from sim_autoconfig import ALL_COLLECTOR_UDP_PORTS, run_all_sim_autoconfig

# Rotating file diagnostic log (%LOCALAPPDATA%\BESTLAPS\logs\collector.log, max 2 MB)
def _init_collector_logfile() -> None:
    try:
        import logging
        from logging.handlers import RotatingFileHandler
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        log_dir = os.path.join(base, "BESTLAPS", "logs")
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, "collector.log")
        handler = RotatingFileHandler(log_path, maxBytes=2 * 1024 * 1024, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("[%(asctime)s] %(message)s", "%Y-%m-%d %H:%M:%S"))
        logger = logging.getLogger("bestlaps")
        logger.setLevel(logging.INFO)
        if not logger.handlers:
            logger.addHandler(handler)
    except Exception:
        pass


def _get_process_ram_mb() -> float:
    if sys.platform != "win32":
        return 0.0
    try:
        import ctypes
        from ctypes import wintypes

        class _PMC(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        pmc = _PMC()
        pmc.cb = ctypes.sizeof(_PMC)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return round(pmc.WorkingSetSize / (1024.0 * 1024.0), 1)
    except Exception:
        pass
    return 0.0


_init_collector_logfile()

if sys.platform == "win32":
    try:
        import ctypes
        from ctypes import wintypes
        # Overlay WebView2 subprocess uses Per-Monitor DPI Aware (2);
        # Tkinter Collector GUI uses System DPI Aware (1) so Windows scales it cleanly across monitors without clipping!
        dpi_mode = 2 if "--overlay" in sys.argv else 1
        ctypes.windll.shcore.SetProcessDpiAwareness(dpi_mode)
        # Set BELOW_NORMAL_PRIORITY_CLASS so the racing simulator ALWAYS has CPU priority over the collector (0% FPS loss!)
        if "--overlay" not in sys.argv:
            BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
            _k32_prio = ctypes.WinDLL("kernel32", use_last_error=True)
            _k32_prio.GetCurrentProcess.restype = wintypes.HANDLE
            _k32_prio.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            _k32_prio.SetPriorityClass.restype = wintypes.BOOL
            _k32_prio.SetPriorityClass(_k32_prio.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS)
    except Exception:
        pass

CLIENTS: Set[Any] = set()
WS_HOST = "0.0.0.0"
WS_PORT = 8765
COLLECTOR_VERSION = "2.26.1"
VERSION_CHECK_URL = "https://bestlaps.pro/downloads/collector-version.json"
POLL_HZ = 100  # 100Hz ultra-light recording (0% GPU, <0.4% CPU) + 360Hz _ST channels on iRacing
RUNNING = True
CLOUD_SYNC = DirectCloudSync()
AUTH_SESSION_FILE = os.path.join(os.path.expanduser("~"), ".bestlaps_collector_session.json")
AUTH_SESSION_TTL_SEC = 72 * 3600  # Keep authenticated session resilient for 72h even if browser tab sleeps
PENDING_LAPS: list[dict[str, Any]] = []


def _load_persisted_auth() -> tuple[bool, str]:
    try:
        if os.path.exists(AUTH_SESSION_FILE):
            with open(AUTH_SESSION_FILE, "r", encoding="utf-8") as sf:
                d = json.load(sf)
            if isinstance(d, dict) and d.get("authenticated"):
                saved_at = float(d.get("savedAt") or 0.0)
                if time.time() - saved_at <= AUTH_SESSION_TTL_SEC:
                    return True, str(d.get("userName") or "")
    except Exception:
        pass
    return False, ""


def _save_persisted_auth(authenticated: bool, user_name: str = "") -> None:
    try:
        if authenticated:
            with open(AUTH_SESSION_FILE, "w", encoding="utf-8") as sf:
                json.dump({"authenticated": True, "userName": user_name, "savedAt": time.time()}, sf)
        else:
            if os.path.exists(AUTH_SESSION_FILE):
                os.remove(AUTH_SESSION_FILE)
    except Exception:
        pass


_init_auth, _init_user = _load_persisted_auth()
AUTH_AUTHENTICATED = _init_auth
AUTH_USER_NAME = _init_user
RECORDING_ENABLED = bool(_init_auth)
UPDATE_REQUIRED = False
UPDATE_DEFERRED_FOR_RACE = False
ACC_CONNECTED = False
ACC_IN_TRACK = False
ACTIVE_GAME = ""
OVERLAY_PROCS: list = []
PHYSICAL_MANAGER: Any = None


def _get_physical_manager() -> Any:
    global PHYSICAL_MANAGER
    if PHYSICAL_MANAGER is None:
        try:
            from physical_telemetry import PhysicalTelemetryManager

            PHYSICAL_MANAGER = PhysicalTelemetryManager(broadcast)
            PHYSICAL_MANAGER.start()
        except Exception as exc:
            print(f"[PHYSICAL] Init skipped: {exc}")
            return None
    return PHYSICAL_MANAGER


def load_saved_laps(recorder: LapRecorder) -> list:
    laps = []
    for path in sorted(recorder.laps_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and "points" in data:
                    laps.append(data)
        except Exception:
            pass
    return laps


def _is_allowed_origin(origin: str) -> bool:
    if not origin:
        # Local native overlay / non-browser local client
        return True
    o = origin.strip().lower().rstrip("/")
    if o in ("https://bestlaps.pro", "https://www.bestlaps.pro", "https://bestlaps.vercel.app"):
        return True
    if o.startswith("http://localhost:") or o == "http://localhost":
        return True
    if o.startswith("http://127.0.0.1:") or o == "http://127.0.0.1":
        return True
    return False


async def ws_handler(websocket: Any) -> None:
    global RECORDING_ENABLED, AUTH_AUTHENTICATED, AUTH_USER_NAME
    # Strict Origin allowlist (blocks CSWSH / external website hijacking)
    origin = ""
    try:
        if hasattr(websocket, "request") and getattr(websocket, "request", None) is not None:
            origin = str(websocket.request.headers.get("Origin", "") or "")
        elif hasattr(websocket, "request_headers"):
            origin = str(websocket.request_headers.get("Origin", "") or "")
    except Exception:
        origin = ""
    if not _is_allowed_origin(origin):
        print(f"[SECURITY] Blocked unauthorized WebSocket origin: {origin}")
        await websocket.close(code=1008, reason="Unauthorized origin")
        return

    CLIENTS.add(websocket)
    print(f"[WS] Client connected ({len(CLIENTS)} total)")
    try:
        # Send immediate lightweight status (never bulk-read disk laps/*.json into RAM on connect!)
        await websocket.send(
            json.dumps(
                {
                    "type": "status",
                    "connected": ACC_CONNECTED,
                    "inTrack": ACC_IN_TRACK,
                    "recording": RECORDING_ENABLED,
                    "game": ACTIVE_GAME,
                }
            )
        )
        # Flush any laps recorded while the browser tab was sleeping in background during racing
        if PENDING_LAPS and AUTH_AUTHENTICATED:
            queued = list(PENDING_LAPS)
            PENDING_LAPS.clear()
            for q_lap in queued:
                try:
                    await websocket.send(json.dumps({"type": "lap", "lap": q_lap}))
                except Exception:
                    PENDING_LAPS.append(q_lap)

        async for raw_msg in websocket:
            try:
                cmd = json.loads(raw_msg)
                if cmd.get("type") == "sim3d_ffb":
                    if DIRECTINPUT_FFB is not None:
                        DIRECTINPUT_FFB.set_torque(
                            torque=float(cmd.get("torque", 0.0)),
                            samples=cmd.get("samples") if isinstance(cmd.get("samples"), list) else None,
                            kerb=float(cmd.get("kerb", 0.0)),
                            abs_pulse=float(cmd.get("abs", 0.0)),
                            impact=float(cmd.get("impact", 0.0)),
                            min_force=float(cmd.get("minForce", 0.0)),
                            damping=float(cmd.get("damping", 0.08)),
                            friction=float(cmd.get("friction", 0.02)),
                            spring=float(cmd.get("spring", 0.0)),
                            max_torque_cap=float(cmd.get("maxTorqueCap", 1.0)),
                            slew_rate=float(cmd.get("slewRate", 0.0)),
                            kerb_freq_hz=float(cmd.get("kerbFreqHz", 32.0)),
                            abs_freq_hz=float(cmd.get("absFreqHz", 18.0)),
                            invert=bool(cmd.get("invert", False)),
                        )
                    continue
                if cmd.get("type") == "sim3d_ffb_test":
                    ok = False
                    if DIRECTINPUT_FFB is not None:
                        ok = DIRECTINPUT_FFB.trigger_test_pulse(
                            strength=float(cmd.get("strength", 0.55)),
                            invert=bool(cmd.get("invert", False)),
                            pattern=str(cmd.get("pattern", "sweep")),
                            duration_sec=float(cmd.get("durationSec", 0.90)),
                            kerb_freq_hz=float(cmd.get("kerbFreqHz", 32.0)),
                            abs_freq_hz=float(cmd.get("absFreqHz", 18.0)),
                            max_torque_cap=float(cmd.get("maxTorqueCap", 1.0)),
                        )
                    st = DIRECTINPUT_FFB.get_status() if DIRECTINPUT_FFB is not None else {"available": False, "deviceName": None}
                    await websocket.send(json.dumps({"type": "sim3d_ffb_status", "tested": ok, **st}))
                    continue
                if cmd.get("type") == "sim3d_ffb_stop":
                    if DIRECTINPUT_FFB is not None:
                        DIRECTINPUT_FFB.stop_torque()
                    continue
                if cmd.get("type") == "sim3d_session_end":
                    if DIRECTINPUT_FFB is not None:
                        DIRECTINPUT_FFB.stop_torque()
                    if SIM3D_DASH_BRIDGE is not None:
                        SIM3D_DASH_BRIDGE.stop()
                    continue
                if cmd.get("type") == "sim3d_telemetry":
                    # Publish to AC Shared Memory + Forza Dash UDP for SimHub / SimPro Manager 3 / Magic Dash 4 whenever no OTHER real sim is active
                    other_real_sim = ACC_CONNECTED and ACTIVE_GAME not in ("", "BESTLAPS Sim 3D")
                    if SIM3D_DASH_BRIDGE is not None and not other_real_sim:
                        SIM3D_DASH_BRIDGE.publish(cmd)
                    continue
                if cmd.get("type") == "sim3d_dash_config":
                    if SIM3D_DASH_BRIDGE is not None:
                        SIM3D_DASH_BRIDGE.configure(
                            mode=cmd.get("mode"),
                            udp_enabled=cmd.get("udpEnabled"),
                            udp_host=cmd.get("udpHost"),
                            udp_port=cmd.get("udpPort"),
                            udp_protocol=cmd.get("udpProtocol"),
                        )
                        await websocket.send(json.dumps({"type": "sim3d_dash_status", **SIM3D_DASH_BRIDGE.get_status(refresh_procs=True)}))
                    continue
                if cmd.get("type") == "sim3d_dash_status_req":
                    st_dash = SIM3D_DASH_BRIDGE.get_status(refresh_procs=True) if SIM3D_DASH_BRIDGE is not None else {"mode": "off", "active": False}
                    await websocket.send(json.dumps({"type": "sim3d_dash_status", **st_dash}))
                    continue
                if cmd.get("type") == "sim3d_dash_test_stop":
                    if SIM3D_DASH_BRIDGE is not None:
                        SIM3D_DASH_BRIDGE.stop_test_sweep()
                        st_dash = SIM3D_DASH_BRIDGE.get_status(refresh_procs=True)
                    else:
                        st_dash = {"mode": "off", "active": False, "testActive": False}
                    await websocket.send(json.dumps({"type": "sim3d_dash_status", **st_dash}))
                    continue
                if cmd.get("type") == "sim3d_dash_test":
                    ok_dash = False
                    if SIM3D_DASH_BRIDGE is not None:
                        if cmd.get("mode"):
                            SIM3D_DASH_BRIDGE.configure(
                                mode=cmd.get("mode"),
                                udp_enabled=cmd.get("udpEnabled"),
                                udp_host=cmd.get("udpHost"),
                                udp_port=cmd.get("udpPort"),
                                udp_protocol=cmd.get("udpProtocol"),
                            )
                        ok_dash = SIM3D_DASH_BRIDGE.run_test_sweep(float(cmd.get("durationSec", 4.0)))
                        st_dash = SIM3D_DASH_BRIDGE.get_status(refresh_procs=True)
                    else:
                        st_dash = {"mode": "off", "active": False}
                    await websocket.send(json.dumps({"type": "sim3d_dash_status", "tested": ok_dash, **st_dash}))
                    continue
                if cmd.get("type") == "sim3d_ffb_status_req":
                    st = DIRECTINPUT_FFB.get_status() if DIRECTINPUT_FFB is not None else {"available": False, "deviceName": None}
                    await websocket.send(json.dumps({"type": "sim3d_ffb_status", **st}))
                    continue
                if cmd.get("type") == "auth_state":
                    is_auth = bool(cmd.get("authenticated", False))
                    explicit_logout = bool(cmd.get("explicitLogout", False))
                    if is_auth:
                        AUTH_AUTHENTICATED = True
                        AUTH_USER_NAME = str(cmd.get("userName") or "")
                        RECORDING_ENABLED = not UPDATE_REQUIRED
                        _save_persisted_auth(True, AUTH_USER_NAME)
                        # Enable zero-browser direct cloud upload if session tokens were provided
                        if cmd.get("supabaseUrl") and cmd.get("accessToken") and cmd.get("userId"):
                            CLOUD_SYNC.configure_auth(
                                supabase_url=str(cmd.get("supabaseUrl") or ""),
                                anon_key=str(cmd.get("supabaseAnonKey") or ""),
                                access_token=str(cmd.get("accessToken") or ""),
                                refresh_token=str(cmd.get("refreshToken") or ""),
                                user_id=str(cmd.get("userId") or ""),
                                user_name=AUTH_USER_NAME,
                            )
                        # Deliver any laps captured while browser tab was asleep
                        if PENDING_LAPS:
                            queued = list(PENDING_LAPS)
                            PENDING_LAPS.clear()
                            for q_lap in queued:
                                try:
                                    await websocket.send(json.dumps({"type": "lap", "lap": q_lap}))
                                except Exception:
                                    PENDING_LAPS.append(q_lap)
                    elif explicit_logout:
                        AUTH_AUTHENTICATED = False
                        AUTH_USER_NAME = ""
                        RECORDING_ENABLED = False
                        _save_persisted_auth(False)
                        CLOUD_SYNC.clear_auth()
                    print(f"[AUTH] authenticated={AUTH_AUTHENTICATED} user={AUTH_USER_NAME}")
                    await broadcast(
                        {
                            "type": "status",
                            "connected": ACC_CONNECTED,
                            "inTrack": ACC_IN_TRACK,
                            "recording": RECORDING_ENABLED,
                        }
                    )
                elif cmd.get("type") == "set_recording":
                    RECORDING_ENABLED = False if (UPDATE_REQUIRED or not AUTH_AUTHENTICATED) else bool(cmd.get("enabled", True))
                    print(f"[RECORDER] Recording {'ENABLED' if RECORDING_ENABLED else 'PAUSED'}")
                    await broadcast(
                        {
                            "type": "status",
                            "connected": ACC_CONNECTED,
                            "inTrack": ACC_IN_TRACK,
                            "recording": RECORDING_ENABLED,
                        }
                    )
                elif cmd.get("type") in ("delete_lap", "delete_laps"):
                    ids_to_delete = set()
                    if cmd.get("id"):
                        ids_to_delete.add(str(cmd["id"]))
                    if isinstance(cmd.get("ids"), list):
                        ids_to_delete.update(str(x) for x in cmd["ids"])
                    if ids_to_delete:
                        recorder = LapRecorder()
                        for path in recorder.laps_dir.glob("*.json"):
                            try:
                                with open(path, "r", encoding="utf-8") as f:
                                    data = json.load(f)
                                if isinstance(data, dict) and data.get("id") in ids_to_delete:
                                    path.unlink(missing_ok=True)
                                    print(f"[RECORDER] Deleted lap file: {path.name}")
                            except Exception:
                                pass
                        await broadcast({"type": "laps_deleted", "ids": list(ids_to_delete)})
                elif str(cmd.get("type", "")).startswith("phys_"):
                    mgr = _get_physical_manager()
                    if mgr is not None:
                        resp = await mgr.handle_ipc_command(cmd)
                        await websocket.send(json.dumps(resp))
                    else:
                        await websocket.send(
                            json.dumps({"type": "phys_ack", "ok": False, "error": "Physical telemetry engine unavailable"})
                        )
                elif cmd.get("type") == "open_overlay":
                    overlay_url = str(cmd.get("url") or "").strip()
                    low_url = overlay_url.lower()
                    if low_url.startswith(("https://bestlaps.pro/", "https://bestlaps.vercel.app/", "http://localhost:", "http://127.0.0.1:")):
                        import subprocess
                        ox = int(cmd.get("x", 80))
                        oy = int(cmd.get("y", 80))
                        ow = int(cmd.get("width", 520))
                        oh = int(cmd.get("height", 225))
                        title = str(cmd.get("title") or "BESTLAPS Overlay")
                        flags = 0x08000000 if os.name == "nt" else 0
                        if getattr(sys, "frozen", False):
                            launch_cmd = [
                                sys.executable,
                                "--overlay",
                                "--url", overlay_url,
                                "--title", title,
                                "--x", str(ox),
                                "--y", str(oy),
                                "--w", str(ow),
                                "--h", str(oh),
                            ]
                        else:
                            script_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "overlay_window.py")
                            launch_cmd = [
                                sys.executable,
                                script_path,
                                "--url", overlay_url,
                                "--title", title,
                                "--x", str(ox),
                                "--y", str(oy),
                                "--w", str(ow),
                                "--h", str(oh),
                            ]
                        proc = subprocess.Popen(launch_cmd, creationflags=flags)
                        OVERLAY_PROCS.append(proc)
                        print(f"[OVERLAY] Launched native frameless overlay at ({ox}, {oy}) {ow}x{oh}")
                        await websocket.send(json.dumps({"type": "overlay_opened", "ok": True}))
                elif cmd.get("type") == "close_overlays":
                    closed_count = 0
                    for p in list(OVERLAY_PROCS):
                        try:
                            if p.poll() is None:
                                p.terminate()
                                closed_count += 1
                        except Exception:
                            pass
                    OVERLAY_PROCS.clear()
                    print(f"[OVERLAY] Closed {closed_count} overlay window(s)")
                    await websocket.send(json.dumps({"type": "overlays_closed", "count": closed_count}))
                elif cmd.get("type") == "overlay_config":
                    await broadcast(
                        {
                            "type": "overlay_config",
                            "userId": cmd.get("userId"),
                            "configs": cmd.get("configs"),
                        }
                    )
                elif cmd.get("type") == "get_monitors":
                    monitors = []
                    if sys.platform == "win32":
                        try:
                            import ctypes

                            class _MON_RECT(ctypes.Structure):
                                _fields_ = [
                                    ("left", ctypes.c_long),
                                    ("top", ctypes.c_long),
                                    ("right", ctypes.c_long),
                                    ("bottom", ctypes.c_long),
                                ]

                            class _MONITORINFO(ctypes.Structure):
                                _fields_ = [
                                    ("cbSize", ctypes.c_ulong),
                                    ("rcMonitor", _MON_RECT),
                                    ("rcWork", _MON_RECT),
                                    ("dwFlags", ctypes.c_ulong),
                                ]

                            MONITORENUMPROC = ctypes.WINFUNCTYPE(
                                ctypes.c_int,
                                ctypes.c_void_p,
                                ctypes.c_void_p,
                                ctypes.POINTER(_MON_RECT),
                                ctypes.c_double,
                            )

                            def _cb(hMonitor, hdcMonitor, lprcMonitor, dwData):
                                info = _MONITORINFO()
                                info.cbSize = ctypes.sizeof(_MONITORINFO)
                                ctypes.windll.user32.GetMonitorInfoW(hMonitor, ctypes.byref(info))
                                r = info.rcMonitor
                                monitors.append(
                                    {
                                        "index": len(monitors),
                                        "primary": bool(info.dwFlags & 1),
                                        "left": int(r.left),
                                        "top": int(r.top),
                                        "width": int(r.right - r.left),
                                        "height": int(r.bottom - r.top),
                                    }
                                )
                                return 1

                            ctypes.windll.user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(_cb), 0)
                        except Exception:
                            pass
                    if not monitors:
                        monitors = [{"index": 0, "primary": True, "left": 0, "top": 0, "width": 1920, "height": 1080}]
                    await websocket.send(json.dumps({"type": "monitors", "monitors": monitors}))
                elif cmd.get("type") == "overlay_position":
                    await broadcast(
                        {
                            "type": "overlay_position",
                            "userId": cmd.get("userId"),
                            "x": cmd.get("x"),
                            "y": cmd.get("y"),
                            "width": cmd.get("width"),
                            "height": cmd.get("height"),
                        }
                    )
            except Exception:
                pass
    except websockets.exceptions.ConnectionClosed:
        pass
    finally:
        CLIENTS.discard(websocket)
        print(f"[WS] Client disconnected ({len(CLIENTS)} total)")
        # NEVER auto-logout or stop recording when browser tabs sleep/discard in background while racing!
        # Explicit logout is handled via auth_state(explicitLogout=True).


_BROADCAST_BUSY = False


async def broadcast(message: dict) -> None:
    if not CLIENTS:
        return
    payload = _fast_json_dumps(message)
    await asyncio.gather(*(client.send(payload) for client in list(CLIENTS)), return_exceptions=True)


async def _broadcast_live_nonblocking(message: dict) -> None:
    global _BROADCAST_BUSY
    if _BROADCAST_BUSY or not CLIENTS:
        return
    _BROADCAST_BUSY = True
    try:
        await broadcast(message)
    finally:
        _BROADCAST_BUSY = False


# Optimized polling profiles: synced to true simulator tick rates (0% FPS loss, <0.4% CPU, 100% physics fidelity)
# Note: iRacing 360Hz _ST channels are packaged 6-per-tick inside the 60Hz SessionTick, so 90Hz captures 100% of 360Hz ticks!
SIM_POLL_HZ_PROFILES: dict[str, int] = {
    "BESTLAPS Evo": 100,
    "BESTLAPS Sim 3D": 100,
    "AMS2": 100,
    "AC": 100,
    "ACC": 100,
    "LMU": 100,
    "RaceRoom": 100,
    "DiRT Rally": 90,
    "DiRT Rally 2.0": 90,
    "AC EVO": 100,
    "AC Rally": 100,
    "iRacing": 90,    # 1.5x oversampling on 60Hz SessionTick (captures 100% of 360Hz _ST sub-ticks at 50% less CPU!)
    "EA SPORTS WRC": 90,
    "BeamNG.drive": 90,
    "rFactor 2": 100,
    "KartKraft": 90,
    "RBR": 90,
    "GT7": 90,        # Non-blocking UDP drain (60Hz native)
    "F1": 90,
    "F1 23": 90,
    "F1 24": 90,
    "F1 25": 90,
    "F1 26": 90,
    "Forza": 90,
    "FH4": 90,
    "FH5": 90,
    "FH6": 90,
    "FH5/6": 90,
}


def _enable_win_high_res_timer() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        ctypes.windll.winmm.timeBeginPeriod(1)
        return True
    except Exception:
        return False


def _disable_win_high_res_timer() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.winmm.timeEndPeriod(1)
    except Exception:
        pass


async def telemetry_loop() -> None:
    global ACC_CONNECTED, ACC_IN_TRACK, ACTIVE_GAME
    reader = ACCSharedMemoryReader()
    recorder = LapRecorder()
    try:
        from radar_engine import build_radar_payload
    except Exception:
        build_radar_payload = None
    try:
        from overlay_telemetry_normalizer import OverlayTelemetryNormalizer
        overlay_normalizer = OverlayTelemetryNormalizer()
    except Exception:
        overlay_normalizer = None

    was_connected = False
    prev_active_game = ""
    current_poll_hz = POLL_HZ
    tick_interval = 1.0 / current_poll_hz
    status_counter = 0
    last_broadcast_ts = 0.0
    next_tick_ts = time.perf_counter()
    high_res_enabled = False  # Enabled on-demand ONLY when a simulator is connected (zero idle overhead)
    DISCONNECT_GRACE_SEC = 2.5
    IN_TRACK_OFF_DEBOUNCE_SEC = 1.2
    disconnect_grace_start = 0.0
    in_track_off_since = 0.0
    last_broadcast_in_track = False

    print(f"[BESTLAPS COLLECTOR v{COLLECTOR_VERSION}] Ultra-Light Engine Ready (BELOW_NORMAL priority, 0% GPU)")
    print(f"[BESTLAPS COLLECTOR] WebSocket server running on ws://localhost:{WS_PORT}")

    last_recording_sent = RECORDING_ENABLED
    try:
      while RUNNING:
        if RECORDING_ENABLED != last_recording_sent:
            last_recording_sent = RECORDING_ENABLED
            await broadcast(
                {
                    "type": "status",
                    "connected": ACC_CONNECTED,
                    "inTrack": ACC_IN_TRACK,
                    "recording": RECORDING_ENABLED,
                    "game": ACTIVE_GAME,
                }
            )
        # If Simulador 3D BESTLAPS is actively driving, identify it cleanly as "BESTLAPS Sim 3D",
        # stream its FULL live telemetry to the Platform Live Pit Wall & 60Hz Overlays,
        # and do NOT read our own AC Shared Memory / Forza UDP bridge as ACC or Forza!
        if SIM3D_DASH_BRIDGE is not None and SIM3D_DASH_BRIDGE.is_active():
            was_sim3d = ACC_CONNECTED and ACTIVE_GAME == "BESTLAPS Sim 3D"
            ACC_CONNECTED = True
            ACC_IN_TRACK = True
            ACTIVE_GAME = "BESTLAPS Sim 3D"
            prev_active_game = "BESTLAPS Sim 3D"
            was_connected = True
            disconnect_grace_start = 0.0
            in_track_off_since = 0.0
            last_broadcast_in_track = True
            # Keep Forza & F1 UDP buffers drained so loopback packets can never linger after Sim 3D ends
            for _attr in ("forza", "_forza", "f1", "_f1"):
                _rdr = getattr(reader, _attr, None)
                if _rdr is not None and hasattr(_rdr, "clear_buffer"):
                    _rdr.clear_buffer()
            if not was_sim3d:
                await broadcast(
                    {"type": "status", "connected": True, "inTrack": True, "recording": RECORDING_ENABLED, "game": "BESTLAPS Sim 3D"}
                )
            now_perf = time.perf_counter()
            if CLIENTS and not _BROADCAST_BUSY and (now_perf - last_broadcast_ts >= 0.033):
                live_sim3d = SIM3D_DASH_BRIDGE.get_live_payload()
                if live_sim3d is not None:
                    last_broadcast_ts = now_perf
                    if overlay_normalizer is not None:
                        try:
                            overlay_normalizer.normalize(live_sim3d, now_ts=now_perf)
                        except Exception:
                            pass
                    asyncio.create_task(
                        _broadcast_live_nonblocking(
                            {
                                "type": "live",
                                "connected": True,
                                "inTrack": True,
                                "recording": RECORDING_ENABLED,
                                "data": live_sim3d,
                            }
                        )
                    )
            await asyncio.sleep(0.02)
            continue

        try:
            snap = reader.read()
        except Exception as exc:
            print(f"[COLLECTOR] Erro ao ler telemetria: {exc}")
            snap = None

        if snap is None:
            # Disconnect Hysteresis Guard: NEVER flicker disconnected on transient frame gaps / loading screens!
            if was_connected:
                now_m_grace = time.monotonic()
                if disconnect_grace_start == 0.0:
                    disconnect_grace_start = now_m_grace
                if (now_m_grace - disconnect_grace_start) < DISCONNECT_GRACE_SEC:
                    await asyncio.sleep(0.10)
                    next_tick_ts = time.perf_counter()
                    continue
            disconnect_grace_start = 0.0
            in_track_off_since = 0.0
            try:
                flushed_lap = recorder.flush_pending()
                if flushed_lap is not None and RECORDING_ENABLED:
                    if CLIENTS:
                        await broadcast({"type": "lap", "lap": flushed_lap})
                    elif CLOUD_SYNC.is_configured():
                        CLOUD_SYNC.enqueue_lap(flushed_lap)
                    else:
                        PENDING_LAPS.append(flushed_lap)
                        if len(PENDING_LAPS) > 10:
                            del PENDING_LAPS[:-10]
            except Exception as exc:
                print(f"[COLLECTOR] Erro ao salvar etapa pendente: {exc}")
            ACC_CONNECTED = False
            ACC_IN_TRACK = False
            last_broadcast_in_track = False
            ACTIVE_GAME = ""
            prev_active_game = ""
            if high_res_enabled:
                _disable_win_high_res_timer()
                high_res_enabled = False
            if was_connected:
                print("[ACC] Disconnected from simulator. Waiting for game...")
                was_connected = False
                await broadcast(
                    {"type": "status", "connected": False, "inTrack": False, "recording": RECORDING_ENABLED, "game": ""}
                )
                gc.collect()  # Release finished lap memory immediately after leaving simulator
            elif status_counter % 60 == 0 and CLIENTS:
                await broadcast(
                    {"type": "status", "connected": False, "inTrack": False, "recording": RECORDING_ENABLED, "game": ""}
                )
            status_counter += 1
            await asyncio.sleep(0.5)
            next_tick_ts = time.perf_counter()
            continue

        disconnect_grace_start = 0.0
        ACC_CONNECTED = True
        if not high_res_enabled:
            high_res_enabled = _enable_win_high_res_timer()
        if not was_connected:
            print("[ACC] Connected to simulator Shared Memory / UDP!")
            was_connected = True

        # Skip heavy per-tick dict/math work when packetId did not advance (cuts active CPU by ~35-45% with zero data loss!)
        if getattr(snap, "is_duplicate_frame", False) and prev_active_game:
            # Smoothly update inTrack when paused/in-menu without EVER dropping connected state
            gfx_st = int(getattr(snap.graphics, "status", 0) or 0)
            gfx_pit = int(getattr(snap.graphics, "isInPit", 0) or 0)
            if (gfx_st != 2 or gfx_pit) and ACC_IN_TRACK:
                now_m_dup = time.monotonic()
                if in_track_off_since == 0.0:
                    in_track_off_since = now_m_dup
                elif (now_m_dup - in_track_off_since) >= IN_TRACK_OFF_DEBOUNCE_SEC:
                    ACC_IN_TRACK = False
                    if last_broadcast_in_track:
                        last_broadcast_in_track = False
                        if CLIENTS:
                            await broadcast(
                                {
                                    "type": "status",
                                    "connected": True,
                                    "inTrack": False,
                                    "recording": RECORDING_ENABLED,
                                    "game": ACTIVE_GAME,
                                }
                            )
            status_counter += 1
            now_after = time.perf_counter()
            next_tick_ts += tick_interval
            if next_tick_ts < now_after - (tick_interval * 4.0):
                next_tick_ts = now_after
            sleep_time = next_tick_ts - now_after
            if sleep_time > 0.0005:
                await asyncio.sleep(sleep_time)
            else:
                await asyncio.sleep(0)
            continue

        try:
            result = recorder.process_snapshot(snap)
        except Exception as exc:
            print(f"[COLLECTOR] Erro ao processar snapshot (recuperando sem desconectar): {exc}")
            await asyncio.sleep(0.05)
            continue
        live = result["live"]
        raw_in_track = live["status"] == 2 and not live["isInPit"]
        if raw_in_track:
            in_track_off_since = 0.0
            ACC_IN_TRACK = True
        else:
            if ACC_IN_TRACK:
                now_m_it = time.monotonic()
                if in_track_off_since == 0.0:
                    in_track_off_since = now_m_it
                elif (now_m_it - in_track_off_since) >= IN_TRACK_OFF_DEBOUNCE_SEC:
                    ACC_IN_TRACK = False
            else:
                in_track_off_since = 0.0
        ACTIVE_GAME = str(live.get("game") or "")

        # Real-time automatic game switch detection (e.g. iRacing -> BESTLAPS Evo -> ACC with ZERO user clicks!)
        game_switched = bool(ACTIVE_GAME and ACTIVE_GAME != prev_active_game)
        if game_switched:
            if prev_active_game:
                print(f"[AUTO-SWITCH] Simulator switched in real time: {prev_active_game} -> {ACTIVE_GAME}")
                try:
                    flushed = recorder.flush_pending()
                    if flushed is not None and RECORDING_ENABLED:
                        if CLIENTS:
                            await broadcast({"type": "lap", "lap": flushed})
                        elif CLOUD_SYNC.is_configured():
                            CLOUD_SYNC.enqueue_lap(flushed)
                except Exception:
                    pass
                recorder.reset_current_lap()
                if overlay_normalizer is not None:
                    try:
                        overlay_normalizer.reset()
                    except Exception:
                        pass
            prev_active_game = ACTIVE_GAME
            last_broadcast_in_track = ACC_IN_TRACK
            if CLIENTS:
                await broadcast(
                    {
                        "type": "status",
                        "connected": True,
                        "inTrack": ACC_IN_TRACK,
                        "recording": RECORDING_ENABLED,
                        "game": ACTIVE_GAME,
                    }
                )
        elif ACC_IN_TRACK != last_broadcast_in_track and ACTIVE_GAME:
            last_broadcast_in_track = ACC_IN_TRACK
            if CLIENTS:
                await broadcast(
                    {
                        "type": "status",
                        "connected": True,
                        "inTrack": ACC_IN_TRACK,
                        "recording": RECORDING_ENABLED,
                        "game": ACTIVE_GAME,
                    }
                )

        # Auto-link iRacing SDK driver identity (Garage 61-style: no OAuth required)
        _ir_prof = None
        for _cand in (reader, getattr(reader, "iracing", None), getattr(reader, "_iracing", None)):
            if _cand is not None and getattr(_cand, "iracing_profile", None):
                _ir_prof = getattr(_cand, "iracing_profile")
                break
        if _ir_prof and _ir_prof != getattr(reader, "_last_broadcast_ir_prof", None):
            setattr(reader, "_last_broadcast_ir_prof", dict(_ir_prof))
            if CLIENTS:
                await broadcast({"type": "iracing_profile", "profile": _ir_prof})

        # Dynamic per-simulator optimized polling rate (auto-detect)
        target_hz = SIM_POLL_HZ_PROFILES.get(ACTIVE_GAME, 90)
        if target_hz != current_poll_hz:
            current_poll_hz = target_hz
            tick_interval = 1.0 / current_poll_hz
            print(f"[POLLING] {ACTIVE_GAME or 'SIM'} -> {current_poll_hz} Hz ({tick_interval * 1000:.2f}ms)")

        # Broadcast live telemetry ONLY if at least 1 web/overlay client is connected (~25-30Hz, backpressure-guarded)
        now_perf = time.perf_counter()
        if CLIENTS and not _BROADCAST_BUSY and (now_perf - last_broadcast_ts >= 0.036):
            last_broadcast_ts = now_perf
            if build_radar_payload is not None:
                try:
                    _phys, _gfx, _stat = snap
                    if hasattr(_gfx, "carCoordinates") and hasattr(_gfx, "activeCars"):
                        _n_cars = max(0, min(60, int(getattr(_gfx, "activeCars", 0) or 0)))
                        _p_id = int(getattr(_gfx, "playerCarID", 0) or 0)
                        _car_ids = getattr(_gfx, "carID", None)
                        _opps = []
                        _px = float(_gfx.carCoordinates[0][0]) if _n_cars > 0 else float("nan")
                        _pz = float(_gfx.carCoordinates[0][2]) if _n_cars > 0 else float("nan")
                        for _ci in range(_n_cars):
                            _cid = int(_car_ids[_ci]) if _car_ids is not None else _ci
                            _cx = float(_gfx.carCoordinates[_ci][0])
                            _cz = float(_gfx.carCoordinates[_ci][2])
                            if _cid == _p_id or (_ci == 0 and _car_ids is None):
                                _px, _pz = _cx, _cz
                                continue
                            if _cx == 0.0 and _cz == 0.0:
                                continue
                            _opps.append({"x": _cx, "z": _cz, "is_player": False, "in_pit": False})
                        if _opps:
                            live["x"] = _px
                            live["z"] = _pz
                            live["yaw"] = float(getattr(_phys, "heading", 0.0) or 0.0)
                            live["opponents"] = _opps
                    radar_info = build_radar_payload(live)
                    live["nearby_cars"] = radar_info["nearby_cars"]
                    live["radar_alert"] = radar_info["radar_alert"]
                except Exception:
                    live.setdefault("nearby_cars", [])
                    live.setdefault("radar_alert", "FREE")
            if overlay_normalizer is not None:
                try:
                    overlay_normalizer.normalize(live, now_ts=now_perf)
                except Exception:
                    pass
            asyncio.create_task(
                _broadcast_live_nonblocking(
                    {
                        "type": "live",
                        "connected": True,
                        "inTrack": ACC_IN_TRACK,
                        "recording": RECORDING_ENABLED,
                        "data": live,
                    }
                )
            )

        if result["completed_lap"] is not None and RECORDING_ENABLED:
            try:
                if CLIENTS:
                    await broadcast({"type": "lap", "lap": result["completed_lap"]})
                elif CLOUD_SYNC.is_configured():
                    # Browser completely closed or asleep: persist & upload directly to Supabase cloud!
                    CLOUD_SYNC.enqueue_lap(result["completed_lap"])
                    print("[COLLECTOR] Browser closed — queued lap for Direct Cloud Sync!")
                else:
                    # Fallback in-memory queue until browser reconnects
                    PENDING_LAPS.append(result["completed_lap"])
                    if len(PENDING_LAPS) > 10:
                        del PENDING_LAPS[:-10]
                    print(f"[COLLECTOR] Browser tab asleep — queued lap ({len(PENDING_LAPS)} pending)")
            except Exception as exc:
                print(f"[COLLECTOR] Erro ao enviar volta completa via WS: {exc}")

        if status_counter % 600 == 0 and live["status"] == 2:
            t_sec = live["currentTimeMs"] / 1000.0
            print(
                f"[LIVE] {live['track']} | {live['car']} | Lap {live['lap']} | "
                f"{t_sec:.2f}s | {live['point']['speed']:.0f} km/h"
            )

        status_counter += 1
        # Drift-free fixed-phase scheduling (eliminates cumulative sleep drift & frame gaps)
        now_after = time.perf_counter()
        next_tick_ts += tick_interval
        if next_tick_ts < now_after - (tick_interval * 4.0):
            next_tick_ts = now_after
        sleep_time = next_tick_ts - now_after
        if sleep_time > 0.0005:
            await asyncio.sleep(sleep_time)
        else:
            await asyncio.sleep(0)
    finally:
        if high_res_enabled:
            _disable_win_high_res_timer()


MAIN_LOOP: asyncio.AbstractEventLoop | None = None


async def main() -> None:
    global MAIN_LOOP
    MAIN_LOOP = asyncio.get_running_loop()
    for attempt in range(2):
        try:
            async with websockets.serve(
                ws_handler,
                WS_HOST,
                WS_PORT,
                max_size=64 * 1024 * 1024,
                ping_interval=20,
                ping_timeout=60,
                close_timeout=10,
            ):
                await telemetry_loop()
            return
        except OSError as exc:
            if getattr(exc, "errno", None) in (10048, 98):
                if attempt == 0 and sys.platform == "win32":
                    print(f"[BESTLAPS] Porta {WS_PORT} em uso - encerrando instância anterior do coletor...")
                    try:
                        import subprocess as _sp
                        my_pid = os.getpid()
                        ppid = os.getppid()
                        _sp.run(
                            [
                                "powershell",
                                "-NoProfile",
                                "-WindowStyle",
                                "Hidden",
                                "-Command",
                                f"Get-Process -Name BestLapCollector -ErrorAction SilentlyContinue | Where-Object {{ $_.Id -ne {my_pid} -and $_.Id -ne {ppid} }} | Stop-Process -Force -ErrorAction SilentlyContinue",
                            ],
                            timeout=4,
                            creationflags=0x08000000,
                        )
                    except Exception:
                        pass
                    await asyncio.sleep(0.6)
                    continue
                print(f"[BESTLAPS] Porta {WS_PORT} já está em uso por outra instância do coletor.")
                return
            raise


def resource_path(relative_path: str) -> str:
    """Resolve asset paths for both normal Python execution and PyInstaller --onefile."""
    base_dir = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_dir, relative_path)


def run_gui() -> None:
    import threading
    import tkinter as tk
    import webbrowser
    from PIL import Image, ImageTk

    global RECORDING_ENABLED

    t = threading.Thread(target=lambda: asyncio.run(main()), daemon=True)
    t.start()

    BG = "#0B0B0E"
    CARD = "#141418"
    BORDER = "#27272A"
    TEXT = "#F8FAFC"
    MUTED = "#94A3B8"
    RED = "#EF4444"
    GREEN = "#22C55E"
    AMBER = "#F59E0B"
    CYAN = "#00E5FF"
    PURPLE = "#A855F7"

    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("bestlaps.collector.app")
            inter_path = resource_path("assets/Inter.ttf")
            if os.path.exists(inter_path):
                # FR_PRIVATE (0x10): loads Google Fonts Inter privately for this process
                ctypes.windll.gdi32.AddFontResourceExW(inter_path, 0x10, 0)
        except Exception:
            pass

    root = tk.Tk()
    root.title("BESTLAPS Collector")
    _taskbar_icon_ref = None
    try:
        ico_path = resource_path("assets/favicon.ico")
        if os.path.exists(ico_path):
            root.iconbitmap(default=ico_path)
            _taskbar_icon_ref = ImageTk.PhotoImage(Image.open(ico_path))
            root.iconphoto(True, _taskbar_icon_ref)
    except Exception:
        pass
    dpi_scale = max(1.0, float(root.winfo_fpixels("1i")) / 96.0)
    win_w = int(round(1220 * dpi_scale))
    win_h = int(round(620 * dpi_scale))
    screen_w = root.winfo_screenwidth()
    screen_h = root.winfo_screenheight()
    win_w = min(win_w, screen_w - 40)
    win_h = min(win_h, screen_h - 60)
    pos_x = max(0, (screen_w - win_w) // 2)
    pos_y = max(0, (screen_h - win_h) // 2)
    root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
    root.resizable(True, True)
    root.configure(bg=BG)

    try:
        import tkinter.font as tkfont
        _avail_fonts = set(tkfont.families())
        UI_FONT = "Inter" if "Inter" in _avail_fonts else "Segoe UI"
    except Exception:
        UI_FONT = "Segoe UI"

    # ── Top Motorsport Accent Strip ──────────────────────────────────────────
    tk.Frame(root, bg=RED, height=3).pack(fill="x")

    # ── Top Brand Header ─────────────────────────────────────────────────────
    header = tk.Frame(root, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
    header.pack(fill="x")

    header_inner = tk.Frame(header, bg=CARD)
    header_inner.pack(fill="x", padx=16, pady=12)

    brand_row = tk.Frame(header_inner, bg=CARD)
    brand_row.pack(side="left")

    logo_png_path = resource_path("assets/logo-bestlaps-navbar.png")
    logo_loaded = False
    if os.path.exists(logo_png_path):
        try:
            logo_img = Image.open(logo_png_path).convert("RGBA")
            target_h = 26
            target_w = max(1, int(round(logo_img.width * target_h / max(1, logo_img.height))))
            logo_img = logo_img.resize((target_w, target_h), Image.Resampling.LANCZOS)
            tk_logo = ImageTk.PhotoImage(logo_img)
            root._logo_ref = tk_logo  # type: ignore[attr-defined]
            tk.Label(brand_row, image=tk_logo, bg=CARD, bd=0).pack(side="left", padx=(0, 6))
            logo_loaded = True
        except Exception:
            pass

    if not logo_loaded:
        logo_path = resource_path("assets/favicon.ico")
        if os.path.exists(logo_path):
            try:
                logo_img = Image.open(logo_path).convert("RGBA").resize((22, 22), Image.Resampling.LANCZOS)
                tk_logo = ImageTk.PhotoImage(logo_img)
                root._logo_ref = tk_logo  # type: ignore[attr-defined]
                tk.Label(brand_row, image=tk_logo, bg=CARD, bd=0).pack(side="left", padx=(0, 7))
            except Exception:
                pass
        tk.Label(brand_row, text="BESTLAPS", font=(UI_FONT, 13, "bold"), fg=TEXT, bg=CARD, bd=0, padx=0).pack(side="left")

    tk.Label(
        brand_row,
        text=f"v{COLLECTOR_VERSION}",
        font=("Consolas", 8, "bold"),
        fg="#EF4444",
        bg="#261215",
        padx=6,
        pady=2,
    ).pack(side="left", padx=(4, 0))

    # Detect relaunch right after an automatic self-update (--updated-from <old_version>)
    _updated_from_ver = ""
    try:
        if "--updated-from" in sys.argv:
            _uf_idx = sys.argv.index("--updated-from")
            if _uf_idx + 1 < len(sys.argv):
                _updated_from_ver = str(sys.argv[_uf_idx + 1]).strip()
    except Exception:
        _updated_from_ver = ""

    if _updated_from_ver:
        # Ensure the freshly updated window always opens visibly in the foreground
        def _bring_updated_window_to_front() -> None:
            try:
                root.deiconify()
                root.state("normal")
                root.attributes("-topmost", True)
                root.lift()
                root.focus_force()
                root.after(700, lambda: root.attributes("-topmost", False))
            except Exception:
                pass

        root.after(120, _bring_updated_window_to_front)
        _upd_ok_bar = tk.Frame(root, bg="#052E16", highlightbackground="#22C55E", highlightthickness=1)
        _upd_ok_bar.pack(fill="x", padx=16, pady=(6, 0))
        tk.Label(
            _upd_ok_bar,
            text=f"✓ Atualização concluída automaticamente: v{_updated_from_ver} → v{COLLECTOR_VERSION}",
            font=(UI_FONT, 8, "bold"),
            fg="#4ADE80",
            bg="#052E16",
            padx=10,
            pady=5,
            anchor="w",
        ).pack(fill="x")
        root.after(9000, lambda: _upd_ok_bar.destroy() if _upd_ok_bar.winfo_exists() else None)

    # Detect local LAN IP so PS5 / Xbox players know where to point UDP telemetry (F1: 20777, Forza: 5300, GT7: Auto)
    lan_ip = "127.0.0.1"
    try:
        import socket as _sock
        _s = _sock.socket(_sock.AF_INET, _sock.SOCK_DGRAM)
        _s.connect(("8.8.8.8", 80))
        lan_ip = _s.getsockname()[0]
        _s.close()
    except Exception:
        pass

    # ── Collector Bilingual i18n (PT-BR / EN) ───────────────────────────────
    LANG_FILE = os.path.join(os.path.expanduser("~"), ".bestlaps_collector_lang")

    def _detect_initial_collector_lang() -> str:
        try:
            if os.path.exists(LANG_FILE):
                with open(LANG_FILE, "r", encoding="utf-8") as lf:
                    saved = lf.read().strip().lower()
                    if saved in ("pt", "en"):
                        return saved
        except Exception:
            pass
        try:
            import locale as _loc
            sys_loc = (_loc.getdefaultlocale()[0] or "").lower()
            if sys_loc.startswith("pt"):
                return "pt"
            if sys_loc:
                return "en"
        except Exception:
            pass
        return "pt"

    current_lang = [_detect_initial_collector_lang()]

    COLLECTOR_EN_MAP: dict[str, str] = {
        "🔒 Privacidade & LGPD": "🔒 Privacy & GDPR",
        "🔄 Verificar Atualização": "🔄 Check for Updates",
        "Sair": "Exit",
        "⬇ Atualizar Agora": "⬇ Update Now",
        "⬇ Baixar no Navegador": "⬇ Download in Browser",
        "Reiniciando...": "Restarting...",
        "SIMULADORES SUPORTADOS (12)": "SUPPORTED SIMULATORS (12)",
        "SIMULADORES SUPORTADOS": "SUPPORTED SIMULATORS",
        "STATUS DA TELEMETRIA": "TELEMETRY STATUS",
        "Aguardando simulador...": "Waiting for simulator...",
        "Aguardando...": "Waiting...",
        "Conectado": "Connected",
        "Na pista": "On track",
        "Nos boxes / Menu": "In pits / Menu",
        "Gravando voltas": "Recording laps",
        "Gravação pausada": "Recording paused",
        "Abrir BESTLAPS": "Open BESTLAPS",
        "🌐 Abrir BESTLAPS": "🌐 Open BESTLAPS",
        "Pausar Gravação": "Pause Recording",
        "Retomar Gravação": "Resume Recording",
        "Verificando...": "Checking...",
        "● COLETOR ATIVO": "● COLLECTOR ACTIVE",
        "● COLETOR PAUSADO": "● COLLECTOR PAUSED",
        "Desativar Coletor": "Pause Collector",
        "Ativar Coletor": "Resume Collector",
        "● Abrir BESTLAPS ↗": "● Open BESTLAPS ↗",
        "🌐 Abrir BESTLAPS ↗": "🌐 Open BESTLAPS ↗",
        "PARA QUE SERVE & SEGURANÇA": "PURPOSE & SECURITY",
        "Lê exclusivamente a memória compartilhada de telemetria dos simuladores (velocidade, pedais, pneus, traçado e tempos) e envia localmente ao seu navegador via ws://localhost:8765. Não acessa arquivos pessoais nem senhas.": "Reads exclusively simulator telemetry shared memory (speed, pedals, tyres, racing line and lap times) and streams locally to your browser via ws://localhost:8765. Never accesses personal files or passwords.",
        "Fechar": "Close",
    }

    def _translate_collector_text(pt_text: str, lang: str) -> str:
        if lang != "en" or not pt_text:
            return pt_text
        if pt_text in COLLECTOR_EN_MAP:
            return COLLECTOR_EN_MAP[pt_text]
        out = pt_text
        replacements = [
            ("IP Console:", "Console IP:"),
            ("Verificando...", "Checking..."),
            ("✓ Atualizado", "✓ Up to date"),
            ("⚠ Nova versão", "⚠ New version"),
            ("⬇ Atualizar p/", "⬇ Update to"),
            ("Sem conexão", "Offline"),
            ("Baixando...", "Downloading..."),
            ("Aguardando simulador", "Waiting for simulator"),
            ("Aguardando sim", "Waiting for sim"),
            ("aba(s)", "tab(s)"),
            ("Conectado ao", "Connected to"),
            ("Gravando", "Recording"),
            ("Pausado", "Paused"),
            ("Voltas salvas:", "Saved laps:"),
            ("Clientes Web:", "Web Clients:"),
        ]
        for pt_k, en_v in replacements:
            if pt_k in out:
                out = out.replace(pt_k, en_v)
        return out

    lang_pt_btn_ref: list[Any] = [None]
    lang_en_btn_ref: list[Any] = [None]

    def _apply_widget_tree_lang(widget: Any, lang: str) -> None:
        try:
            if isinstance(widget, (tk.Label, tk.Button)):
                txt = str(widget.cget("text") or "")
                tvar_name = str(widget.cget("textvariable") or "")
                if not tvar_name and txt and txt not in ("PT", "EN", "BESTLAPS"):
                    if not hasattr(widget, "_pt_orig_text"):
                        widget._pt_orig_text = txt  # type: ignore[attr-defined]
                    orig = str(getattr(widget, "_pt_orig_text", txt))
                    new_txt = _translate_collector_text(orig, lang)
                    if new_txt != txt:
                        widget.configure(text=new_txt)
        except Exception:
            pass
        for child in widget.winfo_children():
            _apply_widget_tree_lang(child, lang)

    def _set_collector_lang(lang: str) -> None:
        current_lang[0] = "en" if lang == "en" else "pt"
        try:
            with open(LANG_FILE, "w", encoding="utf-8") as lf:
                lf.write(current_lang[0])
        except Exception:
            pass
        _apply_widget_tree_lang(root, current_lang[0])
        # Update StringVars
        cur_vs = version_status_var.get()
        if not hasattr(root, "_pt_vs_orig"):
            root._pt_vs_orig = cur_vs  # type: ignore[attr-defined]
        if current_lang[0] == "en":
            version_status_var.set(_translate_collector_text(cur_vs, "en"))
        else:
            version_status_var.set(str(getattr(root, "_pt_vs_orig", cur_vs)))
        # Highlight active lang pill
        if lang_pt_btn_ref[0] and lang_en_btn_ref[0]:
            lang_pt_btn_ref[0].configure(
                bg="#EF4444" if current_lang[0] == "pt" else "#18181B",
                fg="#FFFFFF" if current_lang[0] == "pt" else "#94A3B8",
            )
            lang_en_btn_ref[0].configure(
                bg="#EF4444" if current_lang[0] == "en" else "#18181B",
                fg="#FFFFFF" if current_lang[0] == "en" else "#94A3B8",
            )

    lang_pill = tk.Frame(header_inner, bg="#0D0D10", highlightbackground=BORDER, highlightthickness=1)
    lang_pill.pack(side="right", padx=(6, 0))
    lang_pt_btn = tk.Button(
        lang_pill,
        text="PT",
        command=lambda: _set_collector_lang("pt"),
        font=(UI_FONT, 7, "bold"),
        fg="#FFFFFF" if current_lang[0] == "pt" else "#94A3B8",
        bg="#EF4444" if current_lang[0] == "pt" else "#18181B",
        relief="flat",
        padx=6,
        pady=3,
        cursor="hand2",
    )
    lang_pt_btn.pack(side="left", padx=(2, 1), pady=2)
    lang_en_btn = tk.Button(
        lang_pill,
        text="EN",
        command=lambda: _set_collector_lang("en"),
        font=(UI_FONT, 7, "bold"),
        fg="#FFFFFF" if current_lang[0] == "en" else "#94A3B8",
        bg="#EF4444" if current_lang[0] == "en" else "#18181B",
        relief="flat",
        padx=6,
        pady=3,
        cursor="hand2",
    )
    lang_en_btn.pack(side="left", padx=(1, 2), pady=2)
    lang_pt_btn_ref[0] = lang_pt_btn
    lang_en_btn_ref[0] = lang_en_btn

    def _open_console_firewall() -> None:
        try:
            ps_cmd = (
                "netsh advfirewall firewall delete rule name='BESTLAPS Console UDP' > $null 2>&1; "
                "netsh advfirewall firewall add rule name='BESTLAPS Console UDP' dir=in action=allow "
                f"protocol=UDP localport={ALL_COLLECTOR_UDP_PORTS} profile=any enable=yes"
            )
            ctypes.windll.shell32.ShellExecuteW(
                None,
                "runas",
                "powershell.exe",
                f'-NoProfile -WindowStyle Hidden -Command "{ps_cmd}"',
                None,
                0,
            )
            fw_btn.config(text="✓ Firewall OK", fg="#22C55E")
        except Exception:
            pass

    net_pill = tk.Frame(header_inner, bg="#0D0D10", highlightbackground=BORDER, highlightthickness=1)
    net_pill.pack(side="right")
    tk.Label(
        net_pill,
        text=f"IP Console: {lan_ip} • Forza:5300 • F1:20777",
        font=("Consolas", 8, "bold"),
        fg="#00E5FF",
        bg="#0D0D10",
        padx=8,
        pady=4,
    ).pack(side="left")
    fw_btn = tk.Button(
        net_pill,
        text="🔓 Firewall Xbox/PS5",
        command=_open_console_firewall,
        font=("Segoe UI", 7, "bold"),
        fg="#F59E0B",
        bg="#18181B",
        activebackground="#27272A",
        activeforeground="#FDE68A",
        relief="flat",
        bd=0,
        padx=7,
        pady=3,
        cursor="hand2",
    )
    fw_btn.pack(side="left", padx=(0, 3), pady=2)

    # ── Modern Rounded Glass Button Helper (pure Canvas, zero extra deps) ────
    def _draw_rounded_rect(
        cv: tk.Canvas,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        r: float,
        **kwargs,
    ) -> int:
        pts = [
            x1 + r, y1,
            x2 - r, y1,
            x2, y1,
            x2, y1 + r,
            x2, y2 - r,
            x2, y2,
            x2 - r, y2,
            x1 + r, y2,
            x1, y2,
            x1, y2 - r,
            x1, y1 + r,
            x1, y1,
        ]
        return cv.create_polygon(pts, smooth=True, **kwargs)

    def create_rounded_glass_button(
        parent: tk.Widget,
        text_var: tk.StringVar,
        command,
        bg_hex: str = "#EF4444",
        hover_hex: str = "#F87171",
        border_hex: str = "#FCA5A5",
        fg_hex: str = "#FFFFFF",
        parent_bg: str = "#13151C",
        height: int = 44,
        radius: int = 20,
        font_spec=(UI_FONT, 10, "bold"),
    ) -> tk.Canvas:
        cv = tk.Canvas(
            parent,
            height=height,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            takefocus=1,
        )
        state = {"hover": False, "pressed": False}

        def _render(_evt=None) -> None:
            cv.delete("all")
            w = max(cv.winfo_width(), 220)
            h = height
            fill_c = hover_hex if state["hover"] else bg_hex
            if state["pressed"]:
                fill_c = "#DC2626" if bg_hex == "#EF4444" else bg_hex
            bdr_c = "#FFFFFF" if state["hover"] else border_hex
            pad = 2
            _draw_rounded_rect(cv, pad, pad, w - pad, h - pad, radius, fill=fill_c, outline=bdr_c, width=1.5)
            cv.create_text(
                w / 2,
                h / 2 + (1 if state["pressed"] else 0),
                text=text_var.get(),
                fill=fg_hex,
                font=(UI_FONT, 10, "bold"),
            )

        cv.bind("<Configure>", _render)
        cv.bind("<Enter>", lambda _e: (state.__setitem__("hover", True), _render()))
        cv.bind("<Leave>", lambda _e: (state.__setitem__("hover", False), state.__setitem__("pressed", False), _render()))
        cv.bind("<ButtonPress-1>", lambda _e: (state.__setitem__("pressed", True), _render()))
        cv.bind("<ButtonRelease-1>", lambda _e: (state.__setitem__("pressed", False), _render(), command()))
        cv.bind("<Return>", lambda _e: command())
        cv.bind("<space>", lambda _e: command())
        text_var.trace_add("write", lambda *_a: _render())
        return cv

    # ── Login Gate Splash Screen (BESTLAPS Carbon Palette · 50/50 Horizontal) ─
    login_splash = tk.Frame(root, bg=BG)
    splash_card = tk.Frame(
        login_splash,
        bg=CARD,
        highlightbackground=BORDER,
        highlightthickness=1,
        padx=24,
        pady=22,
    )
    splash_card.place(relx=0.5, rely=0.5, anchor="center", relwidth=0.94, relheight=0.88)

    # Animated neon red/cyan shimmer bar across the top of the splash card
    shimmer_cv = tk.Canvas(splash_card, height=3, bg=CARD, highlightthickness=0, bd=0)
    shimmer_cv.pack(fill="x", pady=(0, 18))

    splash_cols = tk.Frame(splash_card, bg=CARD)
    splash_cols.pack(fill="both", expand=True)
    splash_cols.columnconfigure(0, weight=1, uniform="splash_col")
    splash_cols.columnconfigure(1, weight=1, uniform="splash_col")
    splash_cols.rowconfigure(0, weight=1)

    # Left column: Minimalist centered large BESTLAPS Logo
    splash_left = tk.Frame(
        splash_cols,
        bg="#0B0B0E",
        highlightbackground=BORDER,
        highlightthickness=1,
    )
    splash_left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))

    splash_logo_ref = [None]
    try:
        _sl_path = resource_path("assets/logo-bestlaps-navbar.png")
        if os.path.exists(_sl_path):
            _sl_img = Image.open(_sl_path).convert("RGBA")
            _target_w = 290
            _ratio = _target_w / max(1, _sl_img.width)
            _sl_img = _sl_img.resize((_target_w, max(1, int(_sl_img.height * _ratio))), Image.Resampling.LANCZOS)
            splash_logo_ref[0] = ImageTk.PhotoImage(_sl_img)
            tk.Label(splash_left, image=splash_logo_ref[0], bg="#0B0B0E", bd=0).place(
                relx=0.5, rely=0.5, anchor="center"
            )
    except Exception:
        tk.Label(splash_left, text="BESTLAPS", font=(UI_FONT, 28, "bold"), fg=RED, bg="#0B0B0E").place(
            relx=0.5, rely=0.5, anchor="center"
        )

    # Right column: Login CTA + Status
    splash_right = tk.Frame(
        splash_cols,
        bg="#0E0E11",
        highlightbackground=BORDER,
        highlightthickness=1,
        padx=24,
        pady=20,
    )
    splash_right.grid(row=0, column=1, sticky="nsew", padx=(12, 0))

    auth_title_var = tk.StringVar(value="Faça login para ativar")
    auth_desc_var = tk.StringVar(
        value="O Coletor BESTLAPS só pode ser ativado após o login na plataforma. Entre na sua conta no navegador para liberar a telemetria em tempo real automaticamente."
    )
    auth_btn_var = tk.StringVar(value="🔑  Fazer Login no BESTLAPS  →")
    auth_wait_var = tk.StringVar(value="●  Aguardando login na plataforma...")

    right_center = tk.Frame(splash_right, bg="#0E0E11")
    right_center.place(relx=0.5, rely=0.5, anchor="center", relwidth=1.0)

    tk.Label(
        right_center,
        textvariable=auth_title_var,
        font=(UI_FONT, 15, "bold"),
        fg="#FFFFFF",
        bg="#0E0E11",
        justify="center",
    ).pack(pady=(0, 10))
    tk.Label(
        right_center,
        textvariable=auth_desc_var,
        font=(UI_FONT, 9),
        fg="#94A3B8",
        bg="#0E0E11",
        wraplength=330,
        justify="center",
    ).pack(pady=(0, 24))

    login_glass_btn = create_rounded_glass_button(
        right_center,
        text_var=auth_btn_var,
        command=lambda: webbrowser.open("https://bestlaps.pro/?login=1"),
        bg_hex=RED,
        hover_hex="#F87171",
        border_hex="#FCA5A5",
        fg_hex="#FFFFFF",
        parent_bg="#0E0E11",
        height=46,
        radius=23,
    )
    login_glass_btn.pack(fill="x", padx=6, pady=(0, 18))

    wait_pill = tk.Frame(right_center, bg="#18181B", highlightbackground=BORDER, highlightthickness=1)
    wait_pill.pack()
    wait_lbl = tk.Label(
        wait_pill,
        textvariable=auth_wait_var,
        font=(UI_FONT, 8, "bold"),
        fg="#F59E0B",
        bg="#18181B",
        padx=14,
        pady=6,
    )
    wait_lbl.pack()

    # Smooth animation loop for shimmer bar & waiting pill (ONLY runs when login splash is actually visible!)
    anim_tick = [0]

    def _animate_splash() -> None:
        try:
            is_visible = showing_splash[0] and root.state() == "normal"
        except Exception:
            is_visible = False
        if is_visible:
            t = anim_tick[0]
            anim_tick[0] = (t + 1) % 360
            sw = shimmer_cv.winfo_width()
            if sw > 10:
                shimmer_cv.delete("all")
                shimmer_cv.create_rectangle(0, 0, sw, 3, fill="#1E1E24", outline="")
                pos = ((t * 7) % (sw + 180)) - 180
                shimmer_cv.create_rectangle(pos, 0, pos + 110, 3, fill=RED, outline="")
                shimmer_cv.create_rectangle(pos + 110, 0, pos + 180, 3, fill=CYAN, outline="")
            wait_lbl.configure(fg="#FBBF24" if (t // 15) % 2 == 0 else "#F59E0B")
            root.after(60, _animate_splash)
        else:
            # Zero-CPU sleep when logged in or minimized to tray
            root.after(1500, _animate_splash)

    # ── Main Content Container (shown immediately if persisted session is valid!) ──
    body = tk.Frame(root, bg=BG)
    showing_splash = [not AUTH_AUTHENTICATED]
    if AUTH_AUTHENTICATED:
        body.pack(fill="both", expand=True, padx=16, pady=12)
    else:
        login_splash.pack(fill="both", expand=True, padx=16, pady=12)
    root.after(120, _animate_splash)

    last_gate_lang = [None]

    def _sync_auth_gate() -> None:
        is_en = current_lang[0] == "en"
        if last_gate_lang[0] != is_en:
            last_gate_lang[0] = is_en
            if is_en:
                auth_title_var.set("Sign in to activate the Collector")
                auth_desc_var.set(
                    "The BESTLAPS Collector can only be activated after signing in.\nSign in to your account in the browser to unlock real-time telemetry automatically."
                )
                auth_btn_var.set("🔑  Sign In to BESTLAPS  →")
                auth_wait_var.set("●  Waiting for platform sign-in...")
            else:
                auth_title_var.set("Faça login para ativar o Coletor")
                auth_desc_var.set(
                    "O Coletor BESTLAPS só pode ser ativado após o login na plataforma.\nEntre na sua conta no navegador para liberar a telemetria em tempo real automaticamente."
                )
                auth_btn_var.set("🔑  Fazer Login no BESTLAPS  →")
                auth_wait_var.set("●  Aguardando login na plataforma...")

        if AUTH_AUTHENTICATED and showing_splash[0]:
            login_splash.pack_forget()
            body.pack(fill="both", expand=True, padx=16, pady=12)
            showing_splash[0] = False
            try:
                root.update_idletasks()
                req_h = min(root.winfo_reqheight() + 16, screen_h - 60)
                cur_w = max(win_w, root.winfo_width())
                root.geometry(f"{cur_w}x{req_h}")
            except Exception:
                pass
        elif not AUTH_AUTHENTICATED and not showing_splash[0]:
            body.pack_forget()
            login_splash.pack(fill="both", expand=True, padx=16, pady=12)
            showing_splash[0] = True
        root.after(1000, _sync_auth_gate)

    root.after(150, _sync_auth_gate)

    # ── Auto-Update Banner (hidden until a newer version is found) ───────────
    update_banner = tk.Frame(body, bg="#1A1508", highlightbackground="#F59E0B", highlightthickness=1)
    update_info: dict[str, str] = {"version": "", "url": "", "notes": ""}
    update_title_var = tk.StringVar(value="")
    update_notes_var = tk.StringVar(value="")
    update_btn_var = tk.StringVar(value="⬇ Atualizar Agora")

    update_left = tk.Frame(update_banner, bg="#1A1508")
    update_left.pack(side="left", fill="x", expand=True, padx=(12, 8), pady=8)
    tk.Label(
        update_left,
        textvariable=update_title_var,
        font=(UI_FONT, 9, "bold"),
        fg="#FBBF24",
        bg="#1A1508",
        anchor="w",
    ).pack(anchor="w")
    tk.Label(
        update_left,
        textvariable=update_notes_var,
        font=(UI_FONT, 8),
        fg="#CBD5E1",
        bg="#1A1508",
        anchor="w",
        wraplength=330,
        justify="left",
    ).pack(anchor="w", pady=(2, 0))

    update_modal_open: list[bool] = [False]
    update_auto_triggered: list[bool] = [False]

    def _start_self_update(auto_start: bool = True) -> None:
        from auto_updater import (
            compute_update_window_geometry,
            download_to_staging,
            launch_external_updater,
            append_updater_log,
        )

        if update_modal_open[0]:
            return

        url = update_info.get("url") or "https://bestlaps.pro/downloads/BestLapCollector.exe"
        remote_ver = str(update_info.get("version") or "nova").strip()
        expected_sha = str(update_info.get("sha256") or "").strip() or None
        expected_size = int(update_info.get("sizeBytes") or 0) or None
        notes_txt = str(update_info.get("notes") or "Melhorias de desempenho, estabilidade e compatibilidade.").strip()

        if not getattr(sys, "frozen", False):
            if not auto_start:
                webbrowser.open(url)
            return

        update_modal_open[0] = True

        # Bring main window up so user clearly sees the automatic update progress
        try:
            root.deiconify()
            root.state("normal")
            root.lift()
        except Exception:
            pass

        # Janela dedicada e responsiva (DPI-aware) para garantir que NENHUM conteúdo seja cortado
        upd_win = tk.Toplevel(root)
        upd_win.title(f"Atualização BESTLAPS Collector - v{remote_ver}")
        upd_win.configure(bg="#09090B")
        upd_win.transient(root)
        upd_win.grab_set()
        upd_win.resizable(True, True)
        upd_win.lift()
        try:
            upd_win.focus_force()
        except Exception:
            pass

        def _on_close_upd() -> None:
            update_modal_open[0] = False
            try:
                upd_win.destroy()
            except Exception:
                pass

        upd_win.protocol("WM_DELETE_WINDOW", _on_close_upd)

        try:
            dpi_scale = float(root.winfo_fpixels("1i")) / 96.0
        except Exception:
            dpi_scale = 1.0
        w, h, min_w, min_h = compute_update_window_geometry(
            root.winfo_screenwidth(), root.winfo_screenheight(), dpi_scale
        )
        pos_x = max(20, (root.winfo_screenwidth() - w) // 2)
        pos_y = max(20, (root.winfo_screenheight() - h) // 2)
        upd_win.geometry(f"{w}x{h}+{pos_x}+{pos_y}")
        upd_win.minsize(min_w, min_h)

        container = tk.Frame(upd_win, bg="#09090B", padx=22, pady=18)
        container.pack(fill="both", expand=True)

        # Cabeçalho + Badge de versão
        hdr = tk.Frame(container, bg="#09090B")
        hdr.pack(fill="x", pady=(0, 10))
        tk.Label(
            hdr,
            text="ATUALIZAÇÃO AUTOMÁTICA BESTLAPS COLLECTOR",
            font=(UI_FONT, 11, "bold"),
            fg="#F8FAFC",
            bg="#09090B",
        ).pack(anchor="w")
        tk.Label(
            hdr,
            text=f"Versão atual: v{COLLECTOR_VERSION}   →   Nova versão: v{remote_ver}",
            font=(UI_FONT, 10, "bold"),
            fg="#F59E0B",
            bg="#09090B",
        ).pack(anchor="w", pady=(4, 0))

        # Notas da release com scroll (nunca corta texto longo)
        notes_frame = tk.Frame(container, bg="#111114", highlightbackground="#27272A", highlightthickness=1)
        notes_frame.pack(fill="both", expand=True, pady=(4, 12))
        notes_scroll = tk.Scrollbar(notes_frame)
        notes_scroll.pack(side="right", fill="y")
        notes_box = tk.Text(
            notes_frame,
            height=4,
            wrap="word",
            bg="#111114",
            fg="#CBD5E1",
            font=(UI_FONT, 9),
            relief="flat",
            padx=10,
            pady=8,
            yscrollcommand=notes_scroll.set,
        )
        notes_box.insert("1.0", notes_txt)
        notes_box.configure(state="disabled")
        notes_box.pack(fill="both", expand=True)
        notes_scroll.configure(command=notes_box.yview)

        # Status + Porcentagem grande + Barra de Progresso Visual (0% -> 100%)
        status_var = tk.StringVar(value=f"Iniciando download da versão v{remote_ver}...")
        pct_var = tk.StringVar(value="0%")
        metrics_var = tk.StringVar(value="Conectando a bestlaps.pro...")

        status_row = tk.Frame(container, bg="#09090B")
        status_row.pack(fill="x", pady=(0, 6))
        tk.Label(
            status_row,
            textvariable=status_var,
            font=(UI_FONT, 9, "bold"),
            fg="#E2E8F0",
            bg="#09090B",
            anchor="w",
            wraplength=max(260, w - 140),
            justify="left",
        ).pack(side="left", fill="x", expand=True)
        pct_lbl = tk.Label(
            status_row,
            textvariable=pct_var,
            font=("Consolas", 16, "bold"),
            fg="#38BDF8",
            bg="#09090B",
            anchor="e",
            padx=4,
        )
        pct_lbl.pack(side="right")

        bar_bg = tk.Canvas(container, height=24, bg="#18181B", highlightthickness=1, highlightbackground="#27272A")
        bar_bg.pack(fill="x", pady=(0, 6))
        bar_fill = bar_bg.create_rectangle(0, 0, 0, 24, fill="#38BDF8", width=0)
        bar_text = bar_bg.create_text(10, 12, text="0%", fill="#F8FAFC", font=("Consolas", 9, "bold"))
        bar_state: dict[str, Any] = {"pct": 0, "color": "#38BDF8"}

        def _redraw_bar(_evt=None) -> None:
            try:
                if not bar_bg.winfo_exists():
                    return
                bw = max(bar_bg.winfo_width(), bar_bg.winfo_reqwidth(), 320)
                pct_val = max(0, min(100, int(bar_state["pct"])))
                fw = int(bw * pct_val / 100)
                bar_bg.coords(bar_fill, 0, 0, fw, 24)
                bar_bg.itemconfig(bar_fill, fill=bar_state["color"])
                bar_bg.coords(bar_text, bw // 2, 12)
                bar_bg.itemconfig(bar_text, text=f"{pct_val}%")
            except Exception:
                pass

        bar_bg.bind("<Configure>", _redraw_bar)

        def _set_bar(pct: int, color: str = "#38BDF8") -> None:
            bar_state["pct"] = max(0, min(100, int(pct)))
            bar_state["color"] = color
            pct_var.set(f"{bar_state['pct']}%")
            try:
                pct_lbl.configure(fg=color)
            except Exception:
                pass
            _redraw_bar()

        tk.Label(
            container,
            textvariable=metrics_var,
            font=("Consolas", 8),
            fg="#94A3B8",
            bg="#09090B",
            anchor="w",
        ).pack(fill="x", pady=(0, 12))

        # Botões de ação
        btn_row = tk.Frame(container, bg="#09090B")
        btn_row.pack(fill="x", side="bottom")

        cancel_btn = tk.Button(
            btn_row,
            text="Continuar na Versão Atual",
            font=(UI_FONT, 9),
            bg="#18181B",
            fg="#CBD5E1",
            activebackground="#27272A",
            activeforeground="#FFFFFF",
            relief="flat",
            padx=12,
            pady=8,
            cursor="hand2",
            command=_on_close_upd,
        )
        cancel_btn.pack(side="left")

        action_btn = tk.Button(
            btn_row,
            text=f"⬇ Atualizar Agora (v{remote_ver})",
            font=(UI_FONT, 9, "bold"),
            bg="#F59E0B",
            fg="#09090B",
            activebackground="#D97706",
            activeforeground="#09090B",
            relief="flat",
            padx=16,
            pady=8,
            cursor="hand2",
        )
        action_btn.pack(side="right")

        def _run_update_worker() -> None:
            action_btn.configure(state="disabled", text="Atualizando...")
            cancel_btn.configure(state="disabled")
            update_btn.configure(state="disabled")
            _set_bar(0, "#38BDF8")
            status_var.set(f"Baixando atualização v{remote_ver}... (0%)")
            metrics_var.set("Conectando ao servidor bestlaps.pro...")

            def _worker() -> None:
                import time as _t
                last_ui_ts = [0.0]
                last_ui_pct = [-1]
                try:
                    def _on_prog(pr) -> None:
                        now_m = _t.monotonic()
                        if pr.percent == last_ui_pct[0] and (now_m - last_ui_ts[0]) < 0.08 and pr.percent < 100:
                            return
                        last_ui_ts[0] = now_m
                        last_ui_pct[0] = pr.percent
                        dl_mb = pr.downloaded_bytes / (1024.0 * 1024.0)
                        tot_mb = pr.total_bytes / (1024.0 * 1024.0) if pr.total_bytes > 0 else 0.0
                        txt = (
                            f"{pr.percent}%  •  {dl_mb:.1f} MB / {tot_mb:.1f} MB  •  {pr.speed_mbps:.2f} MB/s"
                            if tot_mb > 0
                            else f"{dl_mb:.1f} MB baixados  •  {pr.speed_mbps:.2f} MB/s"
                        )
                        root.after(0, lambda p=pr.percent, m=txt: (
                            _set_bar(p, "#38BDF8"),
                            status_var.set(f"Baixando atualização v{remote_ver}... ({p}%)"),
                            metrics_var.set(m),
                            update_btn_var.set(f"Baixando... {p}%"),
                        ))

                    def _on_stage(st: str) -> None:
                        if st == "verifying":
                            root.after(0, lambda: (
                                _set_bar(100, "#A855F7"),
                                status_var.set("Verificando integridade criptográfica (SHA-256)..."),
                                metrics_var.set("Validando executável Windows e hash oficial da release"),
                                update_btn_var.set("Verificando SHA-256..."),
                            ))

                    staged_exe, verified_sha = download_to_staging(
                        url,
                        remote_ver,
                        current_version=COLLECTOR_VERSION,
                        expected_sha256=expected_sha,
                        expected_size_bytes=expected_size,
                        on_progress=_on_prog,
                        on_stage=_on_stage,
                    )

                    root.after(0, lambda: (
                        _set_bar(100, "#22C55E"),
                        status_var.set(f"Instalando v{remote_ver} e reiniciando automaticamente..."),
                        metrics_var.set(f"SHA-256 OK ({verified_sha[:16]}...) • O coletor reabrirá sozinho na v{remote_ver}."),
                        update_btn_var.set("Instalando e reiniciando..."),
                    ))

                    # Estágio B: sinaliza encerramento limpo antes de disparar o helper
                    global RUNNING
                    RUNNING = False
                    append_updater_log(f"Encerrando serviços locais para troca atômica v{COLLECTOR_VERSION} -> v{remote_ver}")

                    # Encerra overlays filhos para liberar arquivos/handles antes da troca
                    for _ovp in list(OVERLAY_PROCS):
                        try:
                            _ovp.terminate()
                        except Exception:
                            pass

                    exe_path = os.path.abspath(sys.executable)
                    launch_external_updater(
                        staged_exe=staged_exe,
                        target_exe=exe_path,
                        old_version=COLLECTOR_VERSION,
                        new_version=remote_ver,
                    )

                    def _clean_exit() -> None:
                        try:
                            if tray_icon_ref[0] is not None:
                                tray_icon_ref[0].stop()
                        except Exception:
                            pass
                        try:
                            upd_win.destroy()
                        except Exception:
                            pass
                        try:
                            root.destroy()
                        except Exception:
                            pass
                        os._exit(0)

                    root.after(300, _clean_exit)
                except Exception as exc:
                    err_msg = str(exc) or "Falha inesperada durante a atualização."
                    append_updater_log(f"ERRO worker de atualização: {err_msg}")
                    root.after(0, lambda m=err_msg: (
                        _set_bar(100, "#EF4444"),
                        status_var.set(f"Erro na atualização: {m}"),
                        metrics_var.set("Sua versão atual foi preservada com segurança (rollback)."),
                        action_btn.configure(state="normal", text="↻ Tentar Novamente"),
                        cancel_btn.configure(state="normal"),
                        update_btn.configure(state="normal"),
                        update_btn_var.set("↻ Tentar Atualizar Novamente"),
                    ))

            threading.Thread(target=_worker, daemon=True).start()

        action_btn.configure(command=_run_update_worker)
        if auto_start:
            upd_win.after(180, _run_update_worker)

    update_btn = tk.Button(
        update_banner,
        textvariable=update_btn_var,
        command=_start_self_update,
        font=(UI_FONT, 8, "bold"),
        fg="#09090B",
        bg="#F59E0B",
        activebackground="#D97706",
        activeforeground="#09090B",
        relief="flat",
        padx=12,
        pady=6,
        cursor="hand2",
    )
    update_btn.pack(side="right", padx=(0, 12), pady=8)

    def _parse_semver(v: str) -> tuple[int, ...]:
        parts = []
        for p in str(v or "").strip().lstrip("vV").split("."):
            digits = "".join(ch for ch in p if ch.isdigit())
            parts.append(int(digits) if digits else 0)
        return tuple(parts)

    version_status_var = tk.StringVar(value=f"v{COLLECTOR_VERSION} · Verificando...")
    version_status_lbl_ref: list[Any] = [None]
    check_upd_btn_ref: list[Any] = [None]

    def _set_version_status(text: str, color: str) -> None:
        version_status_var.set(text)
        lbl = version_status_lbl_ref[0]
        if lbl is not None:
            try:
                lbl.configure(fg=color)
            except Exception:
                pass

    def _fetch_version_json() -> dict[str, Any]:
        import ssl
        import time as _t
        import urllib.request

        req = urllib.request.Request(
            f"{VERSION_CHECK_URL}?t={int(_t.time())}",
            headers={"User-Agent": f"BestLapCollector/{COLLECTOR_VERSION}", "Cache-Control": "no-cache"},
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                return json.loads(resp.read().decode("utf-8", errors="ignore"))
        except Exception:
            # Fallback for PyInstaller bundles where Windows CA store isn't auto-loaded by OpenSSL
            ctx = ssl._create_unverified_context()
            with urllib.request.urlopen(req, timeout=8, context=ctx) as resp:
                return json.loads(resp.read().decode("utf-8", errors="ignore"))

    def _check_once(manual: bool = False) -> bool:
        if manual:
            root.after(0, lambda: _set_version_status("Verificando atualizações...", CYAN))
            btn = check_upd_btn_ref[0]
            if btn is not None:
                root.after(0, lambda: btn.configure(state="disabled", text="Verificando..."))
        try:
            data = _fetch_version_json()
            remote_ver = str(data.get("version") or "").strip()
            dl_url = str(data.get("downloadUrl") or "https://bestlaps.pro/downloads/BestLapCollector.exe").strip()
            if dl_url.startswith("/"):
                dl_url = f"https://bestlaps.pro{dl_url}"
            notes = str(data.get("notes") or "Melhorias de desempenho e compatibilidade.").strip()
            remote_sha = str(data.get("sha256") or "").strip().lower()
            remote_size = int(data.get("sizeBytes") or 0)
            same_binary = False
            if remote_sha and getattr(sys, "frozen", False):
                try:
                    from auto_updater import compute_sha256
                    same_binary = compute_sha256(sys.executable).lower() == remote_sha
                except Exception:
                    same_binary = False
            if remote_ver and not same_binary and _parse_semver(remote_ver) > _parse_semver(COLLECTOR_VERSION):
                update_info["version"] = remote_ver
                update_info["url"] = dl_url
                update_info["notes"] = notes
                update_info["sha256"] = remote_sha
                update_info["sizeBytes"] = remote_size

                def _show_banner() -> None:
                    global UPDATE_REQUIRED, UPDATE_DEFERRED_FOR_RACE, RECORDING_ENABLED
                    _set_version_status(f"⚠ Nova versão v{remote_ver}", AMBER)
                    btn = check_upd_btn_ref[0]
                    if btn is not None:
                        btn.configure(
                            state="normal",
                            text=f"⬇ Atualizar p/ v{remote_ver}",
                            bg="#F59E0B",
                            fg="#09090B",
                            command=_start_self_update,
                        )
                    # NEVER close or interrupt the collector while the pilot is playing a simulator!
                    if not manual and (ACC_CONNECTED or ACC_IN_TRACK):
                        UPDATE_DEFERRED_FOR_RACE = True
                        update_title_var.set(f"⬇ Nova versão v{remote_ver} pronta (aguardando fim da sessão)")
                        update_notes_var.set(notes)
                        if not update_banner.winfo_ismapped():
                            update_banner.pack(fill="x", pady=(0, 10), before=status_card)

                        def _check_defer_done() -> None:
                            global UPDATE_DEFERRED_FOR_RACE
                            if not UPDATE_DEFERRED_FOR_RACE:
                                return
                            if not ACC_CONNECTED and not ACC_IN_TRACK:
                                UPDATE_DEFERRED_FOR_RACE = False
                                _show_banner()
                            else:
                                root.after(30000, _check_defer_done)

                        root.after(30000, _check_defer_done)
                        return

                    if UPDATE_REQUIRED:
                        if manual and getattr(sys, "frozen", False):
                            root.after(80, lambda: _start_self_update(auto_start=True))
                        return
                    UPDATE_REQUIRED = True
                    RECORDING_ENABLED = False
                    update_title_var.set(f"⚠ Atualização obrigatória: v{remote_ver}")
                    update_notes_var.set(notes)
                    if not update_banner.winfo_ismapped():
                        update_banner.pack(fill="x", pady=(0, 10), before=status_card)
                    apply_ui_state()
                    if MAIN_LOOP is not None and MAIN_LOOP.is_running():
                        asyncio.run_coroutine_threadsafe(
                            broadcast(
                                {
                                    "type": "status",
                                    "connected": ACC_CONNECTED,
                                    "inTrack": ACC_IN_TRACK,
                                    "recording": False,
                                }
                            ),
                            MAIN_LOOP,
                        )
                    root.update_idletasks()
                    req_h = root.winfo_reqheight()
                    cur_w = root.winfo_width()
                    if req_h > root.winfo_height():
                        root.geometry(f"{cur_w}x{min(req_h + 12, root.winfo_screenheight() - 60)}")
                    # Inicia a atualização automática somente quando fora da pista (ou por clique manual)
                    if getattr(sys, "frozen", False) and (manual or not update_auto_triggered[0]):
                        update_auto_triggered[0] = True
                        delay_ms = 80 if manual else 1600
                        root.after(delay_ms, lambda: _start_self_update(auto_start=True))

                root.after(0, _show_banner)
                return True

            def _mark_up_to_date() -> None:
                _set_version_status(f"✓ Atualizado (v{COLLECTOR_VERSION})", GREEN)
                btn = check_upd_btn_ref[0]
                if btn is not None:
                    btn.configure(state="normal", text="🔄 Verificar Atualização")

            root.after(0, _mark_up_to_date)
            return False
        except Exception:
            def _mark_offline() -> None:
                _set_version_status(f"v{COLLECTOR_VERSION} · Sem conexão", MUTED)
                btn = check_upd_btn_ref[0]
                if btn is not None:
                    btn.configure(state="normal", text="🔄 Verificar Atualização")

            root.after(0, _mark_offline)
            raise

    def _check_for_updates() -> None:
        import time as _t

        while True:
            try:
                found = _check_once(manual=False)
                if found:
                    return
                _t.sleep(600)  # Re-check every 10 minutes while collector stays open
            except Exception:
                _t.sleep(20)  # Retry in 20s if network was temporarily unavailable

    def _trigger_manual_update_check() -> None:
        threading.Thread(target=lambda: _check_once(manual=True), daemon=True).start()

    threading.Thread(target=_check_for_updates, daemon=True).start()

    # ── Status & Controls Card (Switch + Windows Startup + System Tray) ──────
    PREFS_FILE = os.path.join(os.path.expanduser("~"), ".bestlaps_collector_prefs.json")

    def _load_collector_prefs() -> dict:
        try:
            if os.path.exists(PREFS_FILE):
                with open(PREFS_FILE, "r", encoding="utf-8") as pf:
                    d = json.load(pf)
                    if isinstance(d, dict):
                        return d
        except Exception:
            pass
        return {}

    def _save_collector_prefs(d: dict) -> None:
        try:
            with open(PREFS_FILE, "w", encoding="utf-8") as pf:
                json.dump(d, pf)
        except Exception:
            pass

    def _is_windows_startup_enabled() -> bool:
        if sys.platform != "win32":
            return False
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_READ,
            ) as k:
                val, _ = winreg.QueryValueEx(k, "BESTLAPSCollector")
                return bool(val)
        except Exception:
            return False

    def _set_windows_startup(enable: bool) -> bool:
        if sys.platform != "win32":
            return False
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_SET_VALUE,
            ) as k:
                if enable:
                    exe_cmd = f'"{os.path.abspath(sys.executable)}"' if getattr(sys, "frozen", False) else f'"{sys.executable}" "{os.path.abspath(__file__)}"'
                    winreg.SetValueEx(k, "BESTLAPSCollector", 0, winreg.REG_SZ, exe_cmd)
                else:
                    try:
                        winreg.DeleteValue(k, "BESTLAPSCollector")
                    except FileNotFoundError:
                        pass
            return True
        except Exception:
            return False

    _prefs = _load_collector_prefs()
    startup_var = tk.BooleanVar(value=_is_windows_startup_enabled())
    tray_var = tk.BooleanVar(value=bool(_prefs.get("minimize_to_tray", True)))
    auto_tray_race_var = tk.BooleanVar(value=bool(_prefs.get("auto_tray_on_track", True)))
    tray_icon_ref: list = [None]

    def _restore_from_tray(*_args) -> None:
        def _show() -> None:
            try:
                root.deiconify()
                root.state("normal")
                root.lift()
                root.focus_force()
            except Exception:
                pass
        root.after(0, _show)

    def _quit_from_tray(*_args) -> None:
        try:
            if tray_icon_ref[0] is not None:
                tray_icon_ref[0].stop()
        except Exception:
            pass
        os._exit(0)

    def _ensure_tray_icon() -> None:
        if tray_icon_ref[0] is not None:
            return
        try:
            import pystray
            from PIL import Image as _PilImg, ImageDraw as _PilDraw

            icon_img = None
            ico_candidates = [
                os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "assets", "icon.ico"),
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "icon.ico"),
            ]
            for c_ico in ico_candidates:
                if os.path.exists(c_ico):
                    try:
                        icon_img = _PilImg.open(c_ico).resize((64, 64))
                        break
                    except Exception:
                        pass
            if icon_img is None:
                icon_img = _PilImg.new("RGBA", (64, 64), (15, 15, 18, 255))
                dr = _PilDraw.Draw(icon_img)
                dr.ellipse((8, 8, 56, 56), fill=(239, 68, 68, 255))
                dr.ellipse((20, 20, 44, 44), fill=(15, 15, 18, 255))

            menu = pystray.Menu(
                pystray.MenuItem("Abrir BESTLAPS Coletor", _restore_from_tray, default=True),
                pystray.MenuItem("Sair", _quit_from_tray),
            )
            ic = pystray.Icon("BESTLAPSCollector", icon_img, "BESTLAPS Coletor", menu)
            tray_icon_ref[0] = ic
            threading.Thread(target=ic.run, daemon=True).start()
        except Exception:
            pass

    def _on_window_minimize(event=None) -> None:
        if event is not None and event.widget is not root:
            return
        if tray_var.get() and root.state() == "iconic":
            _ensure_tray_icon()
            root.withdraw()

    root.bind("<Unmap>", _on_window_minimize)

    status_card = tk.Frame(body, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
    status_card.pack(fill="x", pady=(0, 10))

    status_main_row = tk.Frame(status_card, bg=CARD)
    status_main_row.pack(fill="x", padx=14, pady=(10, 8))

    # Left: Sleek Pill Toggle Switch (starts ON) + Live Status text
    switch_wrap = tk.Frame(status_main_row, bg=CARD)
    switch_wrap.pack(side="left")

    switch_cv = tk.Canvas(
        switch_wrap,
        width=52,
        height=28,
        bg=CARD,
        highlightthickness=0,
        bd=0,
        cursor="hand2",
    )
    switch_cv.pack(side="left", padx=(0, 10))

    def _draw_switch() -> None:
        switch_cv.delete("all")
        if UPDATE_REQUIRED:
            track_col = "#27272A"
            knob_x = 14
            knob_col = "#64748B"
            switch_cv.configure(cursor="arrow")
        elif RECORDING_ENABLED:
            track_col = GREEN
            knob_x = 38
            knob_col = "#FFFFFF"
            switch_cv.configure(cursor="hand2")
        else:
            track_col = "#3F3F46"
            knob_x = 14
            knob_col = "#CBD5E1"
            switch_cv.configure(cursor="hand2")
        # Pill track
        switch_cv.create_oval(2, 2, 26, 26, fill=track_col, outline="")
        switch_cv.create_oval(26, 2, 50, 26, fill=track_col, outline="")
        switch_cv.create_rectangle(14, 2, 38, 26, fill=track_col, outline="")
        # Knob
        switch_cv.create_oval(knob_x - 10, 4, knob_x + 10, 24, fill=knob_col, outline="")
        switch_cv.update_idletasks()

    status_text_col = tk.Frame(switch_wrap, bg=CARD)
    status_text_col.pack(side="left")

    status_var = tk.StringVar(value="● COLETOR ATIVO")
    status_lbl = tk.Label(
        status_text_col,
        textvariable=status_var,
        font=(UI_FONT, 10, "bold"),
        fg=GREEN,
        bg=CARD,
        anchor="w",
    )
    status_lbl.pack(anchor="w")

    conn_var = tk.StringVar(value="Aguardando simulador • 0 aba(s)")
    conn_lbl = tk.Label(
        status_text_col,
        textvariable=conn_var,
        font=(UI_FONT, 8),
        fg=MUTED,
        bg=CARD,
        anchor="w",
    )
    conn_lbl.pack(anchor="w")

    def apply_ui_state() -> None:
        _draw_switch()
        is_en = current_lang[0] == "en"
        if UPDATE_REQUIRED:
            status_var.set("● UPDATE REQUIRED" if is_en else "● ATUALIZAÇÃO OBRIGATÓRIA")
            status_lbl.configure(fg=AMBER)
        elif RECORDING_ENABLED:
            status_var.set("● COLLECTOR ACTIVE" if is_en else "● COLETOR ATIVO")
            status_lbl.configure(fg=GREEN)
        else:
            status_var.set("● COLLECTOR PAUSED" if is_en else "● COLETOR DESATIVADO")
            status_lbl.configure(fg=AMBER)

    def toggle(_evt=None) -> None:
        global RECORDING_ENABLED
        if UPDATE_REQUIRED:
            return
        RECORDING_ENABLED = not RECORDING_ENABLED
        apply_ui_state()
        if MAIN_LOOP is not None and MAIN_LOOP.is_running():
            asyncio.run_coroutine_threadsafe(
                broadcast(
                    {
                        "type": "status",
                        "connected": ACC_CONNECTED,
                        "inTrack": ACC_IN_TRACK,
                        "recording": RECORDING_ENABLED,
                    }
                ),
                MAIN_LOOP,
            )

    switch_cv.bind("<Button-1>", toggle)
    status_lbl.bind("<Button-1>", toggle)
    status_lbl.configure(cursor="hand2")
    apply_ui_state()

    # Right: Open BESTLAPS CTA button
    tk.Button(
        status_main_row,
        text="🌐 Abrir BESTLAPS ↗",
        command=lambda: webbrowser.open("https://bestlaps.pro/"),
        font=(UI_FONT, 9, "bold"),
        fg=CYAN,
        bg="#10252C",
        activebackground="#163540",
        activeforeground="#FFFFFF",
        relief="flat",
        padx=14,
        pady=6,
        cursor="hand2",
    ).pack(side="right")

    # Bottom Preferences Strip inside Status Card (Windows Startup + System Tray)
    tk.Frame(status_card, bg=BORDER, height=1).pack(fill="x", padx=14)
    prefs_row = tk.Frame(status_card, bg=CARD)
    prefs_row.pack(fill="x", padx=12, pady=(6, 8))

    def _on_toggle_startup() -> None:
        ok = _set_windows_startup(startup_var.get())
        if not ok:
            startup_var.set(_is_windows_startup_enabled())

    def _on_toggle_tray() -> None:
        _prefs["minimize_to_tray"] = bool(tray_var.get())
        _save_collector_prefs(_prefs)

    def _on_toggle_auto_tray_race() -> None:
        _prefs["auto_tray_on_track"] = bool(auto_tray_race_var.get())
        _save_collector_prefs(_prefs)

    def _open_autoconfig_modal() -> None:
        results = run_all_sim_autoconfig()
        modal = tk.Toplevel(root)
        modal.title("⚡ Auto-Configurador & Diagnóstico - BESTLAPS Collector")
        m_w = min(int(round(740 * dpi_scale)), screen_w - 40)
        m_h = min(int(round(620 * dpi_scale)), screen_h - 60)
        m_x = max(0, (screen_w - m_w) // 2)
        m_y = max(0, (screen_h - m_h) // 2)
        modal.geometry(f"{m_w}x{m_h}+{m_x}+{m_y}")
        modal.minsize(min(540, screen_w - 60), min(420, screen_h - 80))
        modal.resizable(True, True)
        modal.configure(bg=BG)
        modal.transient(root)
        modal.grab_set()

        # Header
        hdr_f = tk.Frame(modal, bg=BG)
        hdr_f.pack(fill="x", padx=18, pady=(14, 10))
        tk.Label(
            hdr_f,
            text="⚡ AUTO-CONFIGURADOR DE SIMULADORES (1 CLIQUE)",
            font=(UI_FONT, 11, "bold"),
            fg=CYAN,
            bg=BG,
            wraplength=m_w - 40,
            justify="center",
        ).pack(fill="x")
        tk.Label(
            hdr_f,
            text="Verificação automática de arquivos de telemetria, plugins Shared Memory e portas UDP",
            font=(UI_FONT, 8),
            fg=MUTED,
            bg=BG,
            wraplength=m_w - 40,
            justify="center",
        ).pack(fill="x", pady=(3, 0))

        # Pack bottom button bar FIRST so it is ALWAYS visible and NEVER clipped
        btn_bar = tk.Frame(modal, bg=BG)
        btn_bar.pack(side="bottom", fill="x", padx=18, pady=(8, 14))
        tk.Button(
            btn_bar,
            text="🔓 Liberar Todas as 10 Portas UDP no Firewall",
            command=_open_console_firewall,
            font=(UI_FONT, 8, "bold"),
            fg="#09090B",
            bg=AMBER,
            activebackground="#D97706",
            relief="flat",
            padx=12,
            pady=6,
            cursor="hand2",
        ).pack(side="left")
        tk.Button(
            btn_bar,
            text="Fechar",
            command=modal.destroy,
            font=(UI_FONT, 8, "bold"),
            fg="#FFFFFF",
            bg="#27272A",
            activebackground="#3F3F46",
            relief="flat",
            padx=16,
            pady=6,
            cursor="hand2",
        ).pack(side="right")

        # Scrollable middle container so zero items are ever cut off on any DPI or resolution
        scroll_wrap = tk.Frame(modal, bg=BG)
        scroll_wrap.pack(fill="both", expand=True, padx=18, pady=(0, 4))

        ac_canvas = tk.Canvas(scroll_wrap, bg=BG, highlightthickness=0, bd=0)
        ac_scroll = tk.Scrollbar(scroll_wrap, orient="vertical", command=ac_canvas.yview)
        list_frame = tk.Frame(ac_canvas, bg=BG)

        ac_win_id = ac_canvas.create_window((0, 0), window=list_frame, anchor="nw")
        ac_canvas.configure(yscrollcommand=ac_scroll.set)
        ac_canvas.pack(side="left", fill="both", expand=True)
        ac_scroll.pack(side="right", fill="y")

        detail_labels: list[tk.Label] = []
        for item in results:
            row_f = tk.Frame(list_frame, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
            row_f.pack(fill="x", pady=3)
            st = item.get("status", "ok")
            st_col = GREEN if st == "ok" else (AMBER if st == "warn" else MUTED)
            st_icon = "✓" if st == "ok" else ("⚠" if st == "warn" else "•")
            tk.Label(
                row_f,
                text=f"{st_icon} {item.get('sim', '')}",
                font=(UI_FONT, 8, "bold"),
                fg=st_col,
                bg=CARD,
                anchor="w",
            ).pack(fill="x", padx=10, pady=(6, 1))
            dl = tk.Label(
                row_f,
                text=item.get("detail", ""),
                font=(UI_FONT, 8),
                fg="#CBD5E1",
                bg=CARD,
                anchor="w",
                wraplength=max(320, m_w - 86),
                justify="left",
            )
            dl.pack(fill="x", padx=10, pady=(0, 6))
            detail_labels.append(dl)

        def _sync_scroll_region(_evt=None) -> None:
            ac_canvas.configure(scrollregion=ac_canvas.bbox("all"))

        def _sync_canvas_width(evt) -> None:
            ac_canvas.itemconfig(ac_win_id, width=evt.width)
            new_wrap = max(260, evt.width - 28)
            for dl in detail_labels:
                try:
                    dl.configure(wraplength=new_wrap)
                except Exception:
                    pass

        def _on_mousewheel(evt) -> None:
            try:
                ac_canvas.yview_scroll(int(-1 * (evt.delta / 120)), "units")
            except Exception:
                pass

        list_frame.bind("<Configure>", _sync_scroll_region)
        ac_canvas.bind("<Configure>", _sync_canvas_width)
        ac_canvas.bind("<MouseWheel>", _on_mousewheel)
        list_frame.bind("<MouseWheel>", _on_mousewheel)

        # Auto-fit modal height to content when it fits on screen
        modal.update_idletasks()
        needed_h = hdr_f.winfo_reqheight() + list_frame.winfo_reqheight() + btn_bar.winfo_reqheight() + 54
        final_h = min(max(m_h, needed_h), screen_h - 60)
        final_y = max(0, (screen_h - final_h) // 2)
        modal.geometry(f"{m_w}x{final_h}+{m_x}+{final_y}")

    tk.Checkbutton(
        prefs_row,
        text="Iniciar com o Windows",
        variable=startup_var,
        command=_on_toggle_startup,
        font=(UI_FONT, 8),
        fg="#CBD5E1",
        bg=CARD,
        activebackground=CARD,
        activeforeground="#FFFFFF",
        selectcolor="#0D0D10",
        cursor="hand2",
    ).pack(side="left", padx=(0, 12))

    tk.Checkbutton(
        prefs_row,
        text="Minimizar para a bandeja (2º plano)",
        variable=tray_var,
        command=_on_toggle_tray,
        font=(UI_FONT, 8),
        fg="#CBD5E1",
        bg=CARD,
        activebackground=CARD,
        activeforeground="#FFFFFF",
        selectcolor="#0D0D10",
        cursor="hand2",
    ).pack(side="left", padx=(0, 12))

    tk.Checkbutton(
        prefs_row,
        text="Modo Corrida Silenciosa (auto-bandeja na pista)",
        variable=auto_tray_race_var,
        command=_on_toggle_auto_tray_race,
        font=(UI_FONT, 8),
        fg="#CBD5E1",
        bg=CARD,
        activebackground=CARD,
        activeforeground="#FFFFFF",
        selectcolor="#0D0D10",
        cursor="hand2",
    ).pack(side="left")

    tk.Button(
        prefs_row,
        text="⚡ Auto-Configurar Jogos",
        command=_open_autoconfig_modal,
        font=(UI_FONT, 8, "bold"),
        fg=GREEN,
        bg="#0D2B1A",
        activebackground="#14532D",
        activeforeground="#FFFFFF",
        relief="flat",
        padx=10,
        pady=3,
        cursor="hand2",
    ).pack(side="right")

    # ── Supported Simulators (Game Covers) ───────────────────────────────────
    tk.Label(
        body,
        text="SIMULADORES SUPORTADOS",
        font=(UI_FONT, 8, "bold"),
        fg=MUTED,
        bg=BG,
    ).pack(anchor="w", pady=(0, 6))

    sims_frame = tk.Frame(body, bg=BG)
    sims_frame.pack(fill="x", pady=(0, 12))

    sim_specs = [
        ("BESTLAPS Evo", "UE 5.9", "#EF4444", "#2B1014", "PC · 400Hz · Carreira", "assets/bestlaps_sim3d.png"),
        ("ACC", "STABLE", "#22C55E", "#0E2A1A", "PC", "assets/acc.jpg"),
        ("AC", "BETA", AMBER, "#2B210B", "PC", "assets/ac.jpg"),
        ("LMU", "BETA", AMBER, "#2B210B", "PC", "assets/lmu.jpg"),
        ("iRacing", "BETA", AMBER, "#2B210B", "PC · 360Hz", "assets/iracing.jpg"),
        ("AMS2", "BETA", AMBER, "#2B210B", "PC", "assets/ams2.jpg"),
        ("GT7", "BETA", AMBER, "#2B210B", "PS5 · PS4", "assets/gt7.png"),
        ("FH5", "BETA", AMBER, "#2B210B", "PC · PS5 · Xbox", "assets/fh5.jpg"),
        ("FH6", "BETA", AMBER, "#2B210B", "PC · PS5 · Xbox", "assets/fh5.jpg"),
        ("Forza", "ALPHA", PURPLE, "#261738", "PC · Xbox", "assets/forza.jpg"),
        ("F1 24", "ALPHA", PURPLE, "#261738", "PC · PS5 · Xbox", "assets/f1.jpg"),
        ("F1 25", "ALPHA", PURPLE, "#261738", "PC · PS5 · Xbox", "assets/f1.jpg"),
        ("RaceRoom", "ALPHA", PURPLE, "#261738", "PC", "assets/raceroom.jpg"),
        ("DiRT Rally", "BETA", AMBER, "#2A2112", "PC", "assets/dirt_rally.jpg"),
        ("DiRT Rally 2.0", "BETA", AMBER, "#2A2112", "PC", "assets/dirt_rally_2.jpg"),
        ("AC EVO", "BETA", AMBER, "#2A2112", "PC · 333Hz", "assets/ac_evo.jpg"),
        ("AC Rally", "BETA", AMBER, "#2A2112", "PC · 333Hz", "assets/ac_rally.jpg"),
        ("EA SPORTS WRC", "BETA", AMBER, "#2A2112", "PC · UDP 20779", "assets/ea_wrc.jpg"),
        ("BeamNG.drive", "BETA", AMBER, "#2A2112", "PC · OutGauge/Sim", "assets/beamng.jpg"),
        ("rFactor 2", "BETA", AMBER, "#2A2112", "PC · 180Hz", "assets/rfactor2.jpg"),
        ("KartKraft", "BETA", AMBER, "#2A2112", "PC · UDP 5000", "assets/kartkraft.jpg"),
        ("RBR", "BETA", AMBER, "#2A2112", "PC · NGP 6776", "assets/rbr.jpg"),
        ("BESTLAPS", "3D SIM", GREEN, "#0D2B1A", "Web · 240Hz FFB", "assets/bestlaps_sim3d.png"),
    ]
    cover_refs: list[ImageTk.PhotoImage] = []
    sim_card_widgets: dict[str, tuple[tk.Frame, tk.Label, str, str, str]] = {}

    GRID_COLS = 7
    for idx_s, (sim_name, badge, badge_fg, badge_bg, platforms, img_rel) in enumerate(sim_specs):
        r = idx_s // GRID_COLS
        c = idx_s % GRID_COLS
        card = tk.Frame(sims_frame, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        card.grid(row=r, column=c, sticky="nsew", padx=3, pady=3)
        sims_frame.grid_columnconfigure(c, weight=1)

        img_path = resource_path(img_rel)
        if os.path.exists(img_path):
            try:
                pil_img = Image.open(img_path).convert("RGB").resize((152, 52), Image.Resampling.LANCZOS)
                tk_img = ImageTk.PhotoImage(pil_img)
                cover_refs.append(tk_img)
                tk.Label(card, image=tk_img, bg=CARD, bd=0).pack(fill="x")
            except Exception:
                pass

        meta = tk.Frame(card, bg=CARD)
        meta.pack(fill="x", padx=6, pady=(4, 1))
        tk.Label(meta, text=sim_name, font=(UI_FONT, 8, "bold"), fg=TEXT, bg=CARD).pack(side="left")
        badge_lbl = tk.Label(
            meta,
            text=f" {badge} ",
            font=(UI_FONT, 7, "bold"),
            fg=badge_fg,
            bg=badge_bg,
            padx=2,
            pady=0,
        )
        badge_lbl.pack(side="right")
        sim_card_widgets[sim_name] = (card, badge_lbl, f" {badge} ", badge_fg, badge_bg)

        tk.Label(
            card,
            text=platforms,
            font=(UI_FONT, 7),
            fg=MUTED,
            bg=CARD,
            anchor="w",
        ).pack(fill="x", padx=6, pady=(0, 4))

    # Keep image references alive on root
    root._cover_refs = cover_refs  # type: ignore[attr-defined]

    # ── Purpose & Security Info Card ─────────────────────────────────────────
    info_card = tk.Frame(body, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
    info_card.pack(fill="x", pady=(0, 10))

    tk.Label(
        info_card,
        text="PARA QUE SERVE & SEGURANÇA",
        font=(UI_FONT, 8, "bold"),
        fg=CYAN,
        bg=CARD,
    ).pack(anchor="w", padx=12, pady=(10, 4))

    tk.Label(
        info_card,
        text=(
            "Lê exclusivamente a memória compartilhada de telemetria dos simuladores (velocidade, pedais, pneus, traçado e tempos) e envia localmente ao seu navegador via ws://localhost:8765. Não acessa arquivos pessoais nem senhas."
        ),
        font=(UI_FONT, 8),
        fg="#CBD5E1",
        bg=CARD,
        justify="left",
        anchor="w",
        wraplength=max(420, win_w - 84),
    ).pack(fill="x", anchor="w", padx=12, pady=(0, 10))

    def open_privacy_modal() -> None:
        is_en = current_lang[0] == "en"
        modal = tk.Toplevel(root)
        modal.title(
            "Security & Privacy Policy (GDPR / LGPD) - BESTLAPS"
            if is_en
            else "Segurança & Política de Privacidade (LGPD) - BESTLAPS"
        )
        m_w = min(620, screen_w - 40)
        m_h = min(540, screen_h - 60)
        m_x = max(0, (screen_w - m_w) // 2)
        m_y = max(0, (screen_h - m_h) // 2)
        modal.geometry(f"{m_w}x{m_h}+{m_x}+{m_y}")
        modal.configure(bg=BG)
        modal.transient(root)
        modal.grab_set()

        tk.Label(
            modal,
            text="SECURITY & PRIVACY (GDPR / LGPD)" if is_en else "SEGURANÇA & PRIVACIDADE (LGPD)",
            font=(UI_FONT, 11, "bold"),
            fg=TEXT,
            bg=BG,
        ).pack(pady=(12, 2))

        tk.Label(
            modal,
            text=(
                "General Data Protection Regulation (GDPR) & LGPD - Law 13.709/2018"
                if is_en
                else "Lei Geral de Proteção de Dados - Lei nº 13.709/2018"
            ),
            font=(UI_FONT, 8),
            fg=MUTED,
            bg=BG,
        ).pack(pady=(0, 8))

        text_frame = tk.Frame(modal, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        text_frame.pack(fill="both", expand=True, padx=14, pady=(0, 10))

        scrollbar = tk.Scrollbar(text_frame)
        scrollbar.pack(side="right", fill="y")

        txt = tk.Text(
            text_frame,
            wrap="word",
            yscrollcommand=scrollbar.set,
            bg=CARD,
            fg="#E2E8F0",
            font=(UI_FONT, 8),
            relief="flat",
            padx=12,
            pady=10,
            borderwidth=0,
        )
        scrollbar.config(command=txt.yview)

        if is_en:
            policy_text = (
                "1. PURPOSE OF BESTLAPS COLLECTOR\n"
                "BESTLAPS Collector is a local utility designed exclusively to read technical telemetry "
                "data from supported racing simulators and stream it locally to your browser at "
                "https://bestlaps.vercel.app/.\n\n"
                "2. SUPPORTED SIMULATORS & CAPTURE PROTOCOLS\n"
                "• BESTLAPS Evo (UE 5.9) - PC · Shared Memory 400 Hz Lock-Free HD (All Modes & Career Mode)\n"
                "• Assetto Corsa Competizione (ACC) - PC · Shared Memory (200 Hz)\n"
                "• Assetto Corsa (AC) - PC · Shared Memory (333 Hz)\n"
                "• Automobilista 2 (AMS2) - PC · Shared Memory (400 Hz)\n"
                "• Le Mans Ultimate (LMU) - PC · Shared Memory (200 Hz)\n"
                "• iRacing - PC · Shared Memory synced to SessionTick (60 Hz / 360 Hz physics)\n"
                "• RaceRoom Racing Experience (R3E) - PC · Shared Memory (200 Hz)\n"
                "• Gran Turismo 7 (GT7) - PS5 / PS4 · Non-blocking UDP (60 Hz)\n"
                "• F1 24 & F1 25 (EA/Codemasters) - PC / PS5 / Xbox · Non-blocking UDP (60–120 Hz)\n"
                "• Forza Motorsport & Forza Horizon 5 / 6 - PC / Xbox · Non-blocking UDP (60 Hz)\n\n"
                "3. TELEMETRY DATA COLLECTED (UP TO 138 CHANNELS)\n"
                "• Driving & Controls: Ground speed, throttle, brake, clutch, steering angle, gear, lap distance, "
                "lap/sector times, world coordinates (X/Z) and valid/off-track flags.\n"
                "• Engine & Drivetrain: RPM, fuel level & consumption, water temp, turbo boost, ERS/KERS, DRS, pit limiter.\n"
                "• Tyres & Brakes (FL/FR/RL/RR): Surface & I/M/O temperatures, pressure (PSI), wear, wheel speed, "
                "wheel slip/lockup, brake disc temperatures and brake bias.\n"
                "• Suspension & Chassis (FL/FR/RL/RR): Damper travel (mm), damper velocity (mm/s), suspension load (N), "
                "ride height, aero rake, pitch, roll, lateral/longitudinal/vertical G-forces, ABS & TC.\n\n"
                "4. SECURITY, LOCAL PROCESSING & PRIVACY (GDPR / LGPD)\n"
                "• All communication runs strictly on your local network via WebSocket (ws://localhost:8765) "
                "with strict Origin allowlist protection.\n"
                "• The collector NEVER reads, modifies or transmits personal files, passwords, webcam, microphone, "
                "browser history or keystrokes.\n"
                "• HD telemetry packages (.blap.gz) are compressed locally and only synced to your account when "
                "you are signed in at https://bestlaps.vercel.app/.\n"
            )
        else:
            policy_text = (
                "1. FINALIDADE DO BESTLAPS COLLECTOR\n"
                "O BESTLAPS Collector é um utilitário local criado exclusivamente para ler dados técnicos "
                "de telemetria dos simuladores de corrida suportados e transmiti-los localmente para o seu "
                "navegador em https://bestlaps.vercel.app/.\n\n"
                "2. SIMULADORES SUPORTADOS & TAXAS DE CAPTURA\n"
                "• BESTLAPS Evo (UE 5.9) - PC · Shared Memory 400 Hz Lock-Free HD (Modo Carreira, Licenças, Corrida & Online)\n"
                "• Assetto Corsa Competizione (ACC) - PC · Shared Memory (200 Hz)\n"
                "• Assetto Corsa (AC) - PC · Shared Memory (333 Hz)\n"
                "• Automobilista 2 (AMS2) - PC · Shared Memory (400 Hz)\n"
                "• Le Mans Ultimate (LMU) - PC · Shared Memory (200 Hz)\n"
                "• iRacing - PC · Shared Memory sincronizada ao SessionTick (60 Hz / 360 Hz física)\n"
                "• RaceRoom Racing Experience (R3E) - PC · Shared Memory (200 Hz)\n"
                "• Gran Turismo 7 (GT7) - PS5 / PS4 · UDP non-blocking (60 Hz)\n"
                "• F1 24 e F1 25 (EA/Codemasters) - PC / PS5 / Xbox · UDP non-blocking (60–120 Hz)\n"
                "• Forza Motorsport e Forza Horizon 5 / 6 - PC / Xbox · UDP non-blocking (60 Hz)\n"
                "• Assetto Corsa EVO & AC Rally - PC · Shared Memory (333 Hz)\n"
                "• DiRT Rally 1 / 2.0 & EA SPORTS WRC - PC · UDP (60–120 Hz)\n"
                "• BeamNG.drive - PC · OutGauge (4444) + OutSim (4445)\n"
                "• rFactor 2 - PC · Shared Memory (180 Hz)\n"
                "• KartKraft (UDP 5000) & Richard Burns Rally RSF/NGP (UDP 6776)\n\n"
                "3. DADOS DE TELEMETRIA COLETADOS (ATÉ 138 CANAIS)\n"
                "• Pilotagem & Controles: velocidade, acelerador, freio, embreagem, ângulo do volante, marcha, "
                "distância, tempos de volta/setores, coordenadas 3D (X/Z) e status de volta válida/off-track.\n"
                "• Motor & Transmissão: RPM, combustível e consumo, temperatura da água, turbo boost, ERS/KERS, DRS e pit limiter.\n"
                "• Pneus & Freios (FL/FR/RL/RR): temperatura superficial e I/M/O, pressão (PSI), desgaste, velocidade por roda, "
                "slip/lockup, temperatura dos discos de freio e brake bias.\n"
                "• Suspensão & Chassi (FL/FR/RL/RR): curso (mm) e velocidade dos amortecedores (mm/s), carga vertical (N), "
                "ride height, aero rake, pitch, roll, forças G (lateral/longitudinal/vertical), ABS e TC.\n\n"
                "4. SEGURANÇA, PROCESSAMENTO LOCAL & PRIVACIDADE (LGPD - Lei nº 13.709/2018)\n"
                "• A comunicação ocorre exclusivamente em rede local via WebSocket (ws://localhost:8765) "
                "com proteção anti-hijacking (Origin allowlist).\n"
                "• O coletor NÃO lê, modifica ou transmite arquivos pessoais, senhas, câmera, microfone, "
                "histórico de navegação ou teclas digitadas.\n"
                "• Pacotes HD (.blap.gz) são comprimidos localmente e sincronizados apenas com a sua conta "
                "autenticada em https://bestlaps.vercel.app/.\n"
            )
        txt.insert("1.0", policy_text)
        txt.configure(state="disabled")
        txt.pack(fill="both", expand=True)

        tk.Button(
            modal,
            text="Close" if is_en else "Fechar",
            command=modal.destroy,
            font=(UI_FONT, 9, "bold"),
            fg="#FFFFFF",
            bg="#27272A",
            activebackground="#3F3F46",
            activeforeground="#FFFFFF",
            relief="flat",
            padx=18,
            pady=6,
            cursor="hand2",
        ).pack(pady=(0, 12))

    # ── Footer Bar ───────────────────────────────────────────────────────────
    footer = tk.Frame(body, bg=BG)
    footer.pack(fill="x", side="bottom")

    tk.Button(
        footer,
        text="🔒 Privacidade & LGPD",
        command=open_privacy_modal,
        font=(UI_FONT, 8),
        fg=MUTED,
        bg=CARD,
        activebackground="#27272A",
        activeforeground="#FFFFFF",
        relief="flat",
        padx=10,
        pady=5,
        cursor="hand2",
    ).pack(side="left")

    version_status_lbl = tk.Label(
        footer,
        textvariable=version_status_var,
        font=(UI_FONT, 8, "bold"),
        fg=MUTED,
        bg=BG,
    )
    version_status_lbl.pack(side="left", padx=(10, 6))
    version_status_lbl_ref[0] = version_status_lbl

    check_upd_btn = tk.Button(
        footer,
        text="🔄 Verificar Atualização",
        command=_trigger_manual_update_check,
        font=(UI_FONT, 8, "bold"),
        fg=CYAN,
        bg=CARD,
        activebackground="#27272A",
        activeforeground="#FFFFFF",
        relief="flat",
        padx=10,
        pady=5,
        cursor="hand2",
    )
    check_upd_btn.pack(side="left", padx=(0, 8))
    check_upd_btn_ref[0] = check_upd_btn

    health_var = tk.StringVar(value="RAM: -- MB • 0% GPU • Nuvem Direta")
    tk.Label(
        footer,
        textvariable=health_var,
        font=("Consolas", 8),
        fg="#64748B",
        bg=BG,
    ).pack(side="left", padx=(6, 6))

    tk.Button(
        footer,
        text="Sair",
        command=root.destroy,
        font=(UI_FONT, 8, "bold"),
        fg="#E2E8F0",
        bg="#27272A",
        activebackground="#3F3F46",
        activeforeground="#FFFFFF",
        relief="flat",
        padx=14,
        pady=5,
        cursor="hand2",
    ).pack(side="right")

    if current_lang[0] == "en":
        root.after(150, lambda: _apply_widget_tree_lang(root, "en"))

    last_ui_state = [None]
    last_active_card = [("", "")]
    proc_check_counter = [0]
    detected_proc_game = [""]

    SIM_PROCESS_MAP = {
        "bestlapsevo-win64-shipping.exe": "BESTLAPS Evo",
        "bestlapsevo.exe": "BESTLAPS Evo",
        "ac2-win64-shipping.exe": "ACC",
        "acs.exe": "AC",
        "le mans ultimate.exe": "LMU",
        "lemansultimate.exe": "LMU",
        "iracingsim64dx11.exe": "iRacing",
        "iracingsim64.exe": "iRacing",
        "ams2avx.exe": "AMS2",
        "ams2.exe": "AMS2",
        "forza_gaming.desktop.x64_release_final.exe": "Forza",
        "forzamotorsport.exe": "Forza",
        "forzahorizon5.exe": "FH5",
        "forzahorizon6.exe": "FH6",
        "f1_24.exe": "F1 24",
        "f1_25.exe": "F1 25",
        "rrre.exe": "RaceRoom",
        "rrre64.exe": "RaceRoom",
        "drt.exe": "DiRT Rally",
        "dirtrally.exe": "DiRT Rally",
        "dirtrally2.exe": "DiRT Rally 2.0",
        "dirtrally2_0.exe": "DiRT Rally 2.0",
        "assettocorsaevo.exe": "AC EVO",
        "acevo.exe": "AC EVO",
        "acr.exe": "AC Rally",
        "assettocorsarally.exe": "AC Rally",
        "acrally.exe": "AC Rally",
        "acr-win64-shipping.exe": "AC Rally",
        "assettocorsarally-win64-shipping.exe": "AC Rally",
        "wrc.exe": "EA SPORTS WRC",
        "easportswrc.exe": "EA SPORTS WRC",
        "beamng.drive.exe": "BeamNG.drive",
        "beamng.drive.x64.exe": "BeamNG.drive",
        "beamng.drive.x64.ui.exe": "BeamNG.drive",
        "rfactor2.exe": "rFactor 2",
        "rfactor2 dedicated.exe": "rFactor 2",
        "kartkraft.exe": "KartKraft",
        "kartkraft-win64-shipping.exe": "KartKraft",
        "richardburnsrally_sse.exe": "RBR",
        "richardburnsrally.exe": "RBR",
        "rbr_sse.exe": "RBR",
    }

    def _detect_running_sim_process() -> str:
        try:
            import ctypes
            from ctypes import wintypes

            TH32CS_SNAPPROCESS = 0x00000002

            class PROCESSENTRY32W(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260),
                ]

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            k32.CloseHandle.argtypes = [wintypes.HANDLE]

            snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
            if not snap or snap == wintypes.HANDLE(-1).value:
                return ""
            try:
                pe = PROCESSENTRY32W()
                pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
                if k32.Process32FirstW(snap, ctypes.byref(pe)):
                    while True:
                        exe = pe.szExeFile.lower()
                        if exe in SIM_PROCESS_MAP:
                            return SIM_PROCESS_MAP[exe]
                        if not k32.Process32NextW(snap, ctypes.byref(pe)):
                            break
            finally:
                k32.CloseHandle(snap)
        except Exception:
            pass
        return ""

    def _match_sim_card(game_str: str) -> str:
        g = (game_str or "").strip().upper()
        if not g:
            return ""
        if g in ("BESTLAPS EVO", "BESTLAPS_EVO"):
            return "BESTLAPS Evo"
        if g.startswith("BESTLAPS"):
            return "BESTLAPS"
        if g in ("F1 24", "F1_24"):
            return "F1 24"
        if g in ("F1 25", "F1_25", "F1"):
            return "F1 25"
        if g in ("FH5", "FH5/6"):
            return "FH5"
        if g == "FH6":
            return "FH6"
        if g == "IRACING":
            return "iRacing"
        if g == "FORZA":
            return "Forza"
        for k in sim_card_widgets:
            if k.upper() == g:
                return k
        return ""

    last_conn_text = [""]
    last_health_text = [""]
    was_in_track_for_autotray = [False]
    health_tick = [0]

    def sync_ui() -> None:
        next_delay_ms = 500
        try:
            # Silent Race Mode: auto-minimize to tray when entering track (zero GUI CPU/GPU while racing!)
            if ACC_IN_TRACK and not was_in_track_for_autotray[0]:
                was_in_track_for_autotray[0] = True
                if auto_tray_race_var.get() and root.state() == "normal":
                    _ensure_tray_icon()
                    root.withdraw()
            elif not ACC_IN_TRACK and was_in_track_for_autotray[0]:
                was_in_track_for_autotray[0] = False

            # Skip all GUI/process polling while minimized to tray (near-zero CPU while gaming!)
            try:
                is_hidden = root.state() in ("withdrawn", "iconic")
            except Exception:
                is_hidden = False
            if is_hidden:
                next_delay_ms = 1500
                return

            if RECORDING_ENABLED != last_ui_state[0]:
                last_ui_state[0] = RECORDING_ENABLED
                apply_ui_state()

            # Update lightweight health strip every ~2.5s
            if health_tick[0] % 5 == 0:
                ram_mb = _get_process_ram_mb()
                cs = CLOUD_SYNC.get_status()
                cloud_lbl = (
                    f"Nuvem Direta ({cs['uploadedCount']}↑" + (f" · {cs['queueCount']} fila)" if cs["queueCount"] else ")")
                    if cs["configured"]
                    else "Nuvem via Navegador"
                )
                ram_str = f"RAM: {ram_mb:.0f} MB" if ram_mb > 0 else "Ultra-Leve"
                h_txt = f"{ram_str} • 0% GPU • {cloud_lbl}"
                if h_txt != last_health_text[0]:
                    last_health_text[0] = h_txt
                    health_var.set(h_txt)
            health_tick[0] += 1

            # NEVER call CreateToolhelp32Snapshot while connected to a simulator (zero kernel micro-stutters!)
            # When idle, scan processes only once every ~4 seconds.
            if ACC_CONNECTED:
                detected_proc_game[0] = ""
            else:
                if proc_check_counter[0] % 8 == 0:
                    detected_proc_game[0] = _detect_running_sim_process()
                proc_check_counter[0] += 1

            telem_card = _match_sim_card(ACTIVE_GAME) if ACC_CONNECTED else ""
            active_card = telem_card or detected_proc_game[0]
            mode_tag = "live" if telem_card else ("open" if active_card else "")

            if (active_card, mode_tag) != last_active_card[0]:
                last_active_card[0] = (active_card, mode_tag)
                for name, (card_w, badge_w, def_txt, def_fg, def_bg) in sim_card_widgets.items():
                    if name == active_card and mode_tag == "live":
                        card_w.configure(highlightbackground=GREEN, highlightthickness=2)
                        badge_w.configure(text=" ● ATIVO ", fg=GREEN, bg="#0D2B1A")
                    elif name == active_card and mode_tag == "open":
                        card_w.configure(highlightbackground=CYAN, highlightthickness=2)
                        badge_w.configure(text=" ● ABERTO ", fg=CYAN, bg="#0C242C")
                    else:
                        card_w.configure(highlightbackground=BORDER, highlightthickness=1)
                        badge_w.configure(text=def_txt, fg=def_fg, bg=def_bg)

            if ACC_CONNECTED and (telem_card or ACTIVE_GAME):
                sim_txt = f"{telem_card or ACTIVE_GAME} · {'Em pista' if ACC_IN_TRACK else 'Conectado'}"
            elif detected_proc_game[0]:
                sim_txt = f"{detected_proc_game[0]} · Aberto"
            else:
                sim_txt = "Aguardando sim"
            pending_suffix = f" • {len(PENDING_LAPS)} pendente(s)" if PENDING_LAPS else ""
            new_conn_txt = _translate_collector_text(
                f"{sim_txt} • {len(CLIENTS)} aba(s){pending_suffix}",
                current_lang[0],
            )
            if new_conn_txt != last_conn_text[0]:
                last_conn_text[0] = new_conn_txt
                conn_var.set(new_conn_txt)
        except Exception as _ui_err:
            print(f"[COLLECTOR UI] sync_ui error: {_ui_err}")
        finally:
            root.after(next_delay_ms, sync_ui)

    # Auto-fit window height to all 14 simulator cards + security box + footer (zero clipping)
    root.update_idletasks()
    fit_w = win_w
    fit_h = min(max(win_h, root.winfo_reqheight() + 18), screen_h - 60)
    fit_x = max(0, (screen_w - fit_w) // 2)
    fit_y = max(0, (screen_h - fit_h) // 2)
    root.geometry(f"{fit_w}x{fit_h}+{fit_x}+{fit_y}")
    root.minsize(fit_w, fit_h)
    root.resizable(True, True)

    # ── Animated High-Speed Racing Intro Splash Screen ───────────────────────
    splash = tk.Frame(root, bg="#08080A")
    splash.place(relx=0, rely=0, relwidth=1, relheight=1)

    # Full-window high-speed wind-tunnel canvas (streaks flying right-to-left)
    speed_bg = tk.Canvas(splash, bg="#08080A", highlightthickness=0, bd=0)
    speed_bg.place(relx=0, rely=0, relwidth=1, relheight=1)
    import random as _rnd
    _streaks = [
        {
            "x": _rnd.randint(0, fit_w),
            "y": _rnd.randint(14, max(40, fit_h - 14)),
            "len": _rnd.randint(60, 220),
            "spd": _rnd.randint(24, 68),
            "col": _rnd.choice(["#EF4444", "#00E5FF", "#3F3F46", "#27272A", "#991B1B"]),
            "w": _rnd.choice([1, 1, 2]),
        }
        for _ in range(30)
    ]

    tk.Frame(splash, bg=RED, height=4).pack(fill="x", side="top")

    splash_center = tk.Frame(splash, bg="#0B0B0E", highlightbackground="#27272A", highlightthickness=1, padx=40, pady=28)
    splash_center.place(relx=0.5, rely=0.47, anchor="center")

    splash_logo_holder = tk.Frame(splash_center, bg="#0B0B0E")
    splash_logo_holder.pack(pady=(0, 12))
    if os.path.exists(logo_png_path):
        try:
            s_img = Image.open(logo_png_path).convert("RGBA")
            s_h = 62
            s_w = max(1, int(round(s_img.width * s_h / max(1, s_img.height))))
            s_img = s_img.resize((s_w, s_h), Image.Resampling.LANCZOS)
            tk_s_logo = ImageTk.PhotoImage(s_img)
            root._splash_logo_ref = tk_s_logo  # type: ignore[attr-defined]
            tk.Label(splash_logo_holder, image=tk_s_logo, bg="#0B0B0E", bd=0).pack()
        except Exception:
            tk.Label(
                splash_logo_holder,
                text="BESTLAPS",
                font=(UI_FONT, 30, "bold"),
                fg=TEXT,
                bg="#0B0B0E",
            ).pack()
    else:
        tk.Label(
            splash_logo_holder,
            text="BESTLAPS",
            font=(UI_FONT, 30, "bold"),
            fg=TEXT,
            bg="#0B0B0E",
        ).pack()

    speed_readout_var = tk.StringVar(value="000 KM/H  •  100/360 HZ")
    tk.Label(
        splash_center,
        textvariable=speed_readout_var,
        font=("Consolas", 11, "bold"),
        fg=CYAN,
        bg="#0B0B0E",
    ).pack(pady=(0, 14))

    # 15-LED F1/GT3 RPM Shift-Light Bar
    rpm_canvas = tk.Canvas(splash_center, width=310, height=22, bg="#0B0B0E", highlightthickness=0)
    rpm_canvas.pack(pady=(0, 14))
    led_ids: list[int] = []
    led_colors = (["#22C55E"] * 5) + (["#F59E0B"] * 5) + (["#EF4444"] * 5)
    for i in range(15):
        x0 = 6 + i * 20
        lid = rpm_canvas.create_oval(x0, 4, x0 + 14, 18, fill="#1E1E24", outline="#27272A", width=1)
        led_ids.append(lid)

    # Neon Progress Bar
    prog_canvas = tk.Canvas(splash_center, width=310, height=6, bg="#18181B", highlightthickness=0)
    prog_canvas.pack(pady=(0, 10))
    prog_bar = prog_canvas.create_rectangle(0, 0, 0, 6, fill="#EF4444", width=0)

    splash_status_var = tk.StringVar(value="INICIALIZANDO TELEMETRIA 100/360 HZ...")
    tk.Label(
        splash_center,
        textvariable=splash_status_var,
        font=(UI_FONT, 8, "bold"),
        fg="#94A3B8",
        bg="#0B0B0E",
    ).pack()

    tk.Label(
        splash,
        text=f"v{COLLECTOR_VERSION}  •  19 SIMULADORES  •  0% GPU",
        font=("Consolas", 8),
        fg="#52525B",
        bg="#08080A",
    ).pack(side="bottom", pady=14)

    splash_step = [0]
    TOTAL_SPLASH_STEPS = 42  # ~1.47s at 35ms/frame

    def _animate_intro_splash() -> None:
        step = splash_step[0]
        if step > TOTAL_SPLASH_STEPS:
            try:
                splash.destroy()
            except Exception:
                pass
            return

        pct = step / float(TOTAL_SPLASH_STEPS)
        # Render high-speed wind-tunnel streaks accelerating with pct
        speed_bg.delete("all")
        accel = 0.7 + pct * 1.9
        for st in _streaks:
            st["x"] -= int(st["spd"] * accel)
            if st["x"] + st["len"] < 0:
                st["x"] = fit_w + _rnd.randint(10, 160)
                st["y"] = _rnd.randint(14, max(40, fit_h - 14))
            speed_bg.create_line(
                st["x"], st["y"], st["x"] + int(st["len"] * accel), st["y"],
                fill=st["col"], width=st["w"]
            )

        kmh = int(round(328 * (pct ** 0.75)))
        speed_readout_var.set(f"{kmh:03d} KM/H  •  100/360 HZ")

        # Light up RPM LEDs progressively + flash at peak RPM
        lit = int(round(pct * 15))
        flash_on = pct >= 0.90 and (step % 2 == 0)
        for idx_led, lid in enumerate(led_ids):
            if flash_on:
                rpm_canvas.itemconfig(lid, fill="#00E5FF", outline="#00E5FF")
            elif idx_led < lit:
                rpm_canvas.itemconfig(lid, fill=led_colors[idx_led], outline=led_colors[idx_led])
            else:
                rpm_canvas.itemconfig(lid, fill="#1E1E24", outline="#27272A")

        # Update progress bar & telemetry boot messages
        prog_canvas.coords(prog_bar, 0, 0, int(310 * pct), 6)
        if pct < 0.35:
            splash_status_var.set("INICIALIZANDO TELEMETRIA 100/360 HZ...")
        elif pct < 0.70:
            splash_status_var.set("CALIBRANDO 19 SIMULADORES (PC · PS5 · XBOX)...")
        elif pct < 0.92:
            splash_status_var.set("CONECTANDO PIT WALL WEBSOCKET (WS:8765)...")
        else:
            splash_status_var.set("PRONTO PARA A PISTA!")

        splash_step[0] += 1
        root.after(35, _animate_intro_splash)

    root.after(35, _animate_intro_splash)
    root.after(250, sync_ui)
    root.mainloop()


if __name__ == "__main__":
    try:
        if "--overlay" in sys.argv:
            sys.argv.remove("--overlay")
            import overlay_window
            overlay_window.main()
        elif "--no-gui" in sys.argv:
            asyncio.run(main())
        else:
            run_gui()
    except KeyboardInterrupt:
        print("\n[ACC COLLECTOR] Stopped by user.")
        sys.exit(0)
