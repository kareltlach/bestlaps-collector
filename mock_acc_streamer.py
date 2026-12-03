"""
Mock ACC Streamer for testing live WebSocket integration without running Assetto Corsa Competizione.
Generates a realistic 60Hz GT3 lap around Monza and streams it over ws://localhost:8765,
then emits a completed_lap event at the finish line.
"""

import asyncio
import json
import math
import uuid
from datetime import datetime, timezone
from typing import Set

import websockets
from websockets.server import WebSocketServerProtocol

CLIENTS: Set[WebSocketServerProtocol] = set()
WS_PORT = 8765


async def ws_handler(websocket: WebSocketServerProtocol) -> None:
    CLIENTS.add(websocket)
    print(f"[MOCK WS] Client connected ({len(CLIENTS)} total)")
    try:
        await websocket.wait_closed()
    finally:
        CLIENTS.discard(websocket)
        print(f"[MOCK WS] Client disconnected ({len(CLIENTS)} total)")


async def broadcast(message: dict) -> None:
    if not CLIENTS:
        return
    payload = json.dumps(message)
    await asyncio.gather(*(c.send(payload) for c in list(CLIENTS)), return_exceptions=True)


async def mock_loop() -> None:
    print(f"[MOCK ACC] Streaming simulated Monza GT3 session on ws://localhost:{WS_PORT}")
    track_length = 5793.0
    lap_num = 1

    while True:
        points = []
        total_steps = 5400  # ~90s at 60Hz
        for i in range(total_steps):
            frac = i / total_steps
            dist = frac * track_length
            angle = frac * 2 * math.pi
            # Synthetic speed profile with straights & chicanes
            speed = 215.0 + 60.0 * math.sin(angle * 3) - 55.0 * max(0.0, math.cos(angle * 5))
            speed = max(68.0, min(282.0, speed))
            brake = 92.0 if math.cos(angle * 5) > 0.72 else 0.0
            gas = 0.0 if brake > 0 else 100.0
            gear = min(6, max(1, int(speed / 44)))
            rpm = int(4500 + (speed % 44) * 85)
            x = math.cos(angle) * 600.0 + math.sin(angle * 2) * 120.0
            z = math.sin(angle) * 400.0

            pt = {
                "dist": round(dist, 3),
                "normPos": round(frac, 6),
                "timeMs": int(i * (1000.0 / 60.0)),
                "speed": round(speed, 2),
                "gas": round(gas, 2),
                "brake": round(brake, 2),
                "steer": round(math.sin(angle * 5) * 45.0, 2),
                "gear": gear,
                "rpm": rpm,
                "latG": round(math.sin(angle * 5) * 1.45, 3),
                "longG": round(-1.35 if brake > 0 else 0.45, 3),
                "abs": 1 if brake > 85 else 0,
                "tc": 1 if (gas > 90 and speed < 110) else 0,
                "x": round(x, 3),
                "z": round(z, 3),
            }
            points.append(pt)

            if i % 3 == 0:
                await broadcast(
                    {
                        "type": "live",
                        "connected": True,
                        "inTrack": True,
                        "data": {
                            "status": 2,
                            "isInPit": False,
                            "track": "monza",
                            "car": "ferrari_296_gt3",
                            "trackLength": track_length,
                            "lap": lap_num,
                            "currentTimeMs": pt["timeMs"],
                            "isValidLap": True,
                            "airTemp": 23.5,
                            "roadTemp": 29.0,
                            "point": pt,
                        },
                    }
                )
            await asyncio.sleep(1.0 / 60.0)

        lap_time_ms = int(total_steps * (1000.0 / 60.0))
        lap_payload = {
            "id": str(uuid.uuid4()),
            "lapNumber": lap_num,
            "track": "monza",
            "car": "ferrari_296_gt3",
            "trackLength": track_length,
            "lapTimeMs": lap_time_ms,
            "sectorsMs": [int(lap_time_ms * 0.34), int(lap_time_ms * 0.33), lap_time_ms - int(lap_time_ms * 0.67)],
            "isValidLap": True,
            "airTemp": 23.5,
            "roadTemp": 29.0,
            "tyreCompound": "dry_compound",
            "recordedAt": datetime.now(timezone.utc).isoformat(),
            "points": points,
        }
        await broadcast({"type": "lap", "lap": lap_payload})
        print(f"[MOCK ACC] Completed Lap {lap_num} ({lap_time_ms / 1000:.3f}s)")
        lap_num += 1


async def main() -> None:
    async with websockets.serve(ws_handler, "0.0.0.0", WS_PORT):
        await mock_loop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n[MOCK ACC] Stopped.")
