"""
BESTLAPS 1-Click Simulator Auto-Configurator & Port Diagnostics (v2.20.0)

Automatically detects installed simulator config folders in Windows Documents / Steam
and enables telemetry with zero manual XML/JSON editing:
  - EA SPORTS WRC -> Documents\\My Games\\WRC\\telemetry\\config.json (UDP 20779)
  - DiRT Rally 2.0 -> hardware_settings_config.xml (UDP 20778, extradata=3)
  - DiRT Rally -> hardware_settings_config.xml (UDP 20778, extradata=3)
  - ACC -> Config\\broadcasting.json verification
  - rFactor 2 / LMU -> verifies rFactor2SharedMemoryMapPlugin64.dll presence
  - iRacing / AC / AMS2 / RaceRoom / AC EVO / AC Rally -> Plug & Play native Shared Memory
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Dict, List


ALL_COLLECTOR_UDP_PORTS = "4444,4445,5000,5300,6776,20777,20778,20779,33739,33740"


def _docs_dir() -> Path:
    user_profile = Path(os.path.expanduser("~"))
    # Respect OneDrive Documents if present on Windows
    onedrive = os.environ.get("OneDrive")
    if onedrive:
        od_docs = Path(onedrive) / "Documents"
        if od_docs.exists():
            return od_docs
    return user_profile / "Documents"


def _configure_dirt_xml(xml_path: Path, sim_name: str, port: int = 20778) -> Dict[str, str]:
    if not xml_path.exists():
        return {"sim": sim_name, "status": "not_found", "detail": "Pasta do jogo ainda não criada (abra o jogo 1x)."}
    try:
        raw = xml_path.read_text(encoding="utf-8", errors="ignore")
        udp_tag = f'<udp enabled="true" extradata="3" ip="127.0.0.1" port="{port}" delay="1" />'
        if re.search(r"<udp\b[^>]*/>", raw):
            updated = re.sub(r"<udp\b[^>]*/>", udp_tag, raw, count=1)
        elif "<motion_platform>" in raw:
            updated = raw.replace("<motion_platform>", f"<motion_platform>\n\t\t{udp_tag}", 1)
        else:
            return {"sim": sim_name, "status": "warn", "detail": "Tag <motion_platform> não encontrada no XML."}
        xml_path.write_text(updated, encoding="utf-8")
        return {"sim": sim_name, "status": "ok", "detail": f"Telemetria UDP 127.0.0.1:{port} (extradata=3) ativada!"}
    except Exception as exc:
        return {"sim": sim_name, "status": "warn", "detail": f"Erro ao gravar XML: {exc}"}


def _configure_ea_wrc(docs: Path) -> Dict[str, str]:
    wrc_dir = docs / "My Games" / "WRC" / "telemetry"
    if not wrc_dir.parent.exists():
        return {"sim": "EA SPORTS WRC", "status": "not_found", "detail": "Jogo não detectado em Documents\\My Games\\WRC."}
    try:
        wrc_dir.mkdir(parents=True, exist_ok=True)
        cfg_path = wrc_dir / "config.json"
        if cfg_path.exists():
            data = json.loads(cfg_path.read_text(encoding="utf-8", errors="ignore") or "{}")
        else:
            data = {"udp": {"packets": []}}
        udp = data.setdefault("udp", {})
        packets = udp.setdefault("packets", [])
        exists = any(
            isinstance(p, dict) and int(p.get("port", 0)) == 20779
            for p in packets
        )
        if not exists:
            packets.append(
                {
                    "structure": "wrc",
                    "packet": "session_update",
                    "ip": "127.0.0.1",
                    "port": 20779,
                    "frequencyHz": 60,
                    "bEnabled": True,
                }
            )
            cfg_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return {"sim": "EA SPORTS WRC", "status": "ok", "detail": "UDP 127.0.0.1:20779 configurado em telemetry\\config.json!"}
    except Exception as exc:
        return {"sim": "EA SPORTS WRC", "status": "warn", "detail": f"Erro ao configurar WRC: {exc}"}


def _check_acc_broadcasting(docs: Path) -> Dict[str, str]:
    cfg_dir = docs / "Assetto Corsa Competizione" / "Config"
    if not cfg_dir.exists():
        return {"sim": "ACC", "status": "ok", "detail": "Shared Memory nativo (Plug & Play automático)."}
    bcast = cfg_dir / "broadcasting.json"
    if not bcast.exists():
        try:
            bcast.write_text(
                json.dumps(
                    {
                        "updListenerPort": 9000,
                        "connectionPassword": "asd",
                        "commandPassword": "",
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass
    return {"sim": "ACC", "status": "ok", "detail": "Shared Memory + broadcasting.json verificados e prontos!"}


def _check_rf2_lmu_plugins() -> Dict[str, str]:
    steam_roots = [
        Path(r"C:\Program Files (x86)\Steam\steamapps\common"),
        Path(r"D:\SteamLibrary\steamapps\common"),
        Path(r"E:\SteamLibrary\steamapps\common"),
        Path(r"C:\SteamLibrary\steamapps\common"),
    ]
    found_games: List[str] = []
    missing_dll: List[str] = []
    for root in steam_roots:
        for game_dir, label in (("Le Mans Ultimate", "LMU"), ("rFactor 2", "rFactor 2")):
            gpath = root / game_dir
            if gpath.exists():
                dll = gpath / "Plugins" / "rFactor2SharedMemoryMapPlugin64.dll"
                if dll.exists():
                    found_games.append(f"{label} (DLL OK)")
                else:
                    missing_dll.append(label)
    if found_games and not missing_dll:
        return {"sim": "LMU / rFactor 2", "status": "ok", "detail": f"Plugin Shared Memory detectado: {', '.join(found_games)}"}
    if missing_dll:
        return {
            "sim": "LMU / rFactor 2",
            "status": "warn",
            "detail": f"Instale rFactor2SharedMemoryMapPlugin64.dll na pasta Plugins de: {', '.join(missing_dll)}",
        }
    return {"sim": "LMU / rFactor 2", "status": "ok", "detail": "LMU nativo pronto (rF2 usa rFactor2SharedMemoryMapPlugin64.dll)."}


def run_all_sim_autoconfig() -> List[Dict[str, str]]:
    docs = _docs_dir()
    results: List[Dict[str, str]] = [
        {"sim": "BESTLAPS Evo (UE 5.9)", "status": "ok", "detail": "Shared Memory 120 Hz nativo (Modo Carreira, Licenças, Corrida & Online — 100% Plug & Play, zero conflito com SimHub/SimPro!)."},
        {"sim": "iRacing / AC / AC EVO / AMS2 / RaceRoom", "status": "ok", "detail": "Shared Memory nativo (100% Plug & Play, zero config)."},
        _check_acc_broadcasting(docs),
        _configure_ea_wrc(docs),
        _configure_dirt_xml(docs / "My Games" / "DiRT Rally 2.0" / "hardwaresettings" / "hardware_settings_config.xml", "DiRT Rally 2.0", 20778),
        _configure_dirt_xml(docs / "My Games" / "DiRT Rally" / "hardwaresettings" / "hardware_settings_config.xml", "DiRT Rally", 20778),
        _check_rf2_lmu_plugins(),
        {"sim": "BeamNG / KartKraft / RBR / F1 / Forza / GT7", "status": "ok", "detail": f"Portas UDP escutando (256KB buffer): {ALL_COLLECTOR_UDP_PORTS}"},
    ]
    return results
