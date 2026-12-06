"""
BESTLAPS Physical Telemetry Engine (Python 3.11+ asyncio).
Modular, zero-regression extension for real-world automotive, motorcycle & heavy-vehicle
telemetry (OBD-II/UDS/J1939/CAN-DBC, FuelTech & Peripherals, Racelogic VBOX & GNSS/IMU)
plus an isolated Sandbox Mock Services suite.
"""

from .manager import PhysicalTelemetryManager

__all__ = ["PhysicalTelemetryManager"]
