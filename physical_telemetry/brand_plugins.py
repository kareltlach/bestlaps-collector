"""
Extensible Plugin & Brand Registry for Physical Telemetry:
- GPS/Track/Kart/Drag Loggers & Mobile Apps (AiM, RaceBox, Garmin Catalyst, Alfano, Dragy, RaceChrono, Harry's, TrackAddict)
- Programmable ECUs (Injepro, Pandoo, Octtane, MoTeC, Haltech, Link, MaxxECU, Emtron, Syvecs, Life Racing, Cosworth, Magneti Marelli, MegaSquirt, Speeduino, RusEFI)
- Motorcycle Loggers/Quickshifters (2D, Starlane, HM Quickshifter, Translogic, I2M)
- Heavy Vehicles / Fleets / Telematics (FMS ISO 11992 / J1939 FMS, ISOBUS ISO 11783, Teltonika, Queclink, Suntech, CalAmp)
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, Callable, Dict, List


@dataclass
class BrandPluginSpec:
    id: str
    brand: str
    category: str  # "logger_gps" | "ecu_br" | "ecu_global" | "motorcycle" | "truck_fleet"
    models: List[str]
    protocols: List[str]
    formats: List[str]
    vehicle_profile: str  # "car" | "motorcycle" | "truck"
    notes: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


BRAND_PLUGINS: List[BrandPluginSpec] = [
    # A. Loggers GPS / Pista / Kart / Arrancada / Apps Móveis
    BrandPluginSpec("aim_sports", "AiM Sports", "logger_gps", ["MyChron", "Solo 2", "Solo 2 DL", "MXL", "MXS", "MXP"], ["CAN", "Wi-Fi", "USB"], [".csv", ".xrk"], "car", "Canais de pista, voltas, setores, motor e sensores externos."),
    BrandPluginSpec("racebox", "RaceBox", "logger_gps", ["RaceBox Mini", "RaceBox Mini S", "RaceBox Pro"], ["BLE 25Hz", "GNSS", "IMU"], [".csv", ".vbo"], "car", "GNSS 25Hz alta frequência, rumo e G-Force/IMU."),
    BrandPluginSpec("garmin_catalyst", "Garmin Catalyst", "logger_gps", ["Garmin Catalyst"], ["SD Card", "GNSS"], [".csv"], "car", "Importação de voltas, setores e comparação de desempenho."),
    BrandPluginSpec("alfano", "Alfano", "logger_gps", ["Alfano 6", "Alfano 7", "ADM"], ["BLE", "USB"], [".csv", ".gpx"], "car", "Logs de pista, kart, setores e sensores de motor/pneus."),
    BrandPluginSpec("dragy", "Dragy", "logger_gps", ["Dragy DRG70", "Dragy Pro"], ["BLE", "GNSS"], [".csv", ".gpx"], "car", "Medições de arrancada (0-100, 100-200, 402m) e pista."),
    BrandPluginSpec("mobile_laptimers", "Apps Lap Timer", "logger_gps", ["RaceChrono", "Harry's LapTimer", "TrackAddict"], ["BLE GPS", "OBD", "Export"], [".vbo", ".csv", ".nmea"], "car", "Importação de exports móveis com GPS externo."),

    # B. ECUs Programáveis (Brasil / LATAM)
    BrandPluginSpec("injepro", "Injepro", "ecu_br", ["S3000", "S4000", "S4500", "S8000", "EFI-PRO"], ["CAN", "USB/Serial"], [".dbc", ".csv"], "car", "Mapeamento CAN/Serial completo de motor, boost, lambda e cortes."),
    BrandPluginSpec("pandoo", "Pandoo", "ecu_br", ["PowerGrip", "FuelInject", "ProInject"], ["CAN", "USB/Serial"], [".dbc", ".csv"], "car", "Telemetria de injeção, pressão de turbo, EGT e tração."),
    BrandPluginSpec("octtane", "Octtane", "ecu_br", ["T1", "T2", "T3"], ["CAN", "USB/Serial"], [".dbc", ".csv"], "car", "Canais de motor, sonda wideband, pressões e arrancada."),

    # B. ECUs Programáveis (Global / Motorsport / Open-Source)
    BrandPluginSpec("motec", "MoTeC", "ecu_global", ["M130", "M150", "M190", "M800", "M84", "C125", "C127", "C185"], ["CAN", "CAN-FD", "Ethernet"], [".dbc", ".csv", ".ld"], "car", "Integração CAN/DBC de alta frequência compatível com 138+ canais."),
    BrandPluginSpec("haltech", "Haltech", "ecu_global", ["Nexus R3", "Nexus R5", "Elite 1500", "Elite 2500"], ["CAN", "USB"], [".dbc", ".csv"], "car", "Protocolo Haltech CAN v2 (RPM, MAP, Lambda, EGT, Gear, TC)."),
    BrandPluginSpec("link_ecu", "Link ECU", "ecu_global", ["G4X", "G5"], ["CAN", "USB/Serial"], [".dbc", ".csv"], "car", "Generic Dash / CAN stream para circuito, drift e arrancada."),
    BrandPluginSpec("maxxecu", "MaxxECU", "ecu_global", ["Street", "Race", "Pro"], ["CAN", "Bluetooth", "USB"], [".dbc", ".csv"], "car", "Default CAN protocol + canais estendidos de boost/tração."),
    BrandPluginSpec("emtron_syvecs_life", "Emtron / Syvecs / Life Racing", "ecu_global", ["Emtron KV/SL", "Syvecs S6/S8/S12", "Life Racing F88"], ["CAN", "CAN-FD"], [".dbc", ".csv"], "car", "ECUs motorsport GT3/Endurance via DBC configurável."),
    BrandPluginSpec("cosworth_marelli", "Cosworth / Magneti Marelli", "ecu_global", ["Cosworth Pi Toolbox", "Magneti Marelli SRG/ECU"], ["CAN", "Ethernet"], [".dbc", ".csv"], "car", "Padrão de fábrica para carros de turismo, GT e fórmulas."),
    BrandPluginSpec("opensource_ecu", "MegaSquirt / Speeduino / RusEFI", "ecu_global", ["MS2/MS3", "Speeduino", "RusEFI"], ["CAN", "USB/Serial"], [".dbc", ".csv"], "car", "Protocolos abertos CAN/Serial (TunerStudio / Dash Broadcasting)."),

    # C. Motocicletas (Track Day & Motovelocidade)
    BrandPluginSpec("2d_data", "2D Data Recording", "motorcycle", ["2D BigDash", "2D Kit"], ["CAN", "USB"], [".dbc", ".csv"], "motorcycle", "Telemetria de motovelocidade: suspensão, lean angle, TC e voltas."),
    BrandPluginSpec("starlane", "Starlane", "motorcycle", ["Stealth GPS", "Corsaro"], ["GPS", "Wi-Fi", "CAN"], [".csv", ".gpx"], "motorcycle", "Tempos de volta, setores e sensores de motocicleta."),
    BrandPluginSpec("hm_translogic", "HM Quickshifter / Translogic", "motorcycle", ["HM Plus SS", "Translogic QSXi"], ["CAN", "Analog"], [".dbc", ".csv"], "motorcycle", "Canais de corte de ignição, força na alavanca e trocas de marcha."),
    BrandPluginSpec("i2m_chrome", "I2M Chrome", "motorcycle", ["Chrome Pro", "Chrome Plus", "Chrome Lite"], ["CAN", "GPS", "IMU"], [".csv", ".dbc"], "motorcycle", "Painel/logger completo de pista para motos com IMU e freio."),

    # D. Caminhões, Frotas & Telemática Pesada / Industrial
    BrandPluginSpec("fms_isobus", "FMS (ISO 11992) & ISOBUS (ISO 11783)", "truck_fleet", ["Scania", "Volvo", "Mercedes-Benz", "DAF", "MAN", "Iveco"], ["J1939 FMS", "ISOBUS"], [".dbc"], "truck", "Padrão internacional de frotas pesadas, odômetro, consumo e eixos."),
    BrandPluginSpec("fleet_telematics", "Gateways Telemáticos", "truck_fleet", ["Teltonika", "Queclink", "Suntech", "CalAmp"], ["TCP/UDP", "JSON/CSV", "CAN"], [".csv", ".json"], "truck", "Ingestão de payloads telemáticos de frota, eventos de frenagem e alertas."),
]

# FMS (ISO 11992 / J1939 FMS) & ISOBUS PGN Decoders
FMS_ISOBUS_PGN_DECODERS: Dict[int, Callable[[bytes], Dict[str, float]]] = {
    # FMS Fuel Consumption (PGN 65257): Total Fuel Used (L)
    65257: lambda d: {
        "fms_total_fuel_l": int.from_bytes(d[4:8], "little") * 0.5 if len(d) >= 8 else 0.0,
    },
    # FMS High-Res Vehicle Distance / Odometer (PGN 65217): km
    65217: lambda d: {
        "fms_odometer_km": (int.from_bytes(d[0:4], "little") * 5.0) / 1000.0 if len(d) >= 4 else 0.0,
    },
    # FMS Dash Display (PGN 65276): Fuel Level %
    65276: lambda d: {
        "fuel_level_pct": d[1] * 0.4 if len(d) >= 2 else 0.0,
    },
    # FMS EEC2 (PGN 61443): Accelerator Pedal Position %
    61443: lambda d: {
        "throttle_pct": d[1] * 0.4 if len(d) >= 2 else 0.0,
    },
}


def parse_telematics_payload(vendor: str, payload: Dict[str, Any]) -> Dict[str, float]:
    """Normalizes Teltonika, Queclink, Suntech, or CalAmp fleet JSON/key-value payloads."""
    out: Dict[str, float] = {}
    keymap = {
        "speed": "speed_kmh",
        "spd": "speed_kmh",
        "rpm": "rpm",
        "engine_rpm": "rpm",
        "fuel_level": "fuel_level_pct",
        "coolant_temp": "coolant_temp_c",
        "oil_pressure": "oil_pressure_bar",
        "odometer": "fms_odometer_km",
        "harsh_braking": "fleet_harsh_brake",
        "harsh_cornering": "fleet_harsh_corner",
        "lat": "gnss_lat",
        "lon": "gnss_lon",
    }
    for k, v in payload.items():
        norm = keymap.get(str(k).lower())
        if norm is not None:
            try:
                out[norm] = float(v)
            except (ValueError, TypeError):
                pass
    out["telematics_vendor_code"] = float(abs(hash(vendor)) % 1000)
    return out


def list_brand_plugins() -> List[Dict[str, Any]]:
    return [p.to_dict() for p in BRAND_PLUGINS]
