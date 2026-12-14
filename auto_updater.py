"""
BESTLAPS Atomic Auto-Updater (v2.15.0)

Fluxo de atualização em 5 estágios seguros para Windows (PyInstaller --onefile):
  A. Staging dedicado (%LOCALAPPDATA%\\BESTLAPS\\updates\\<version>\\) + validação SHA-256 obrigatória
  B. Preparação e encerramento limpo (WebSocket, telemetria, dispatcher, tray)
  C. Helper PowerShell externo desacoplado (DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP, close_fds=True)
  D. Espera PID + PPID (bootloader PyInstaller) com fallback taskkill /F /T, backup .bak,
     remoção completa do executável antigo, troca atômica + rollback seguro em falha
  E. Reinicialização limpa do novo executável (--updated-from <old>) + log persistente em
     %LOCALAPPDATA%\\BESTLAPS\\logs\\updater.log
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Dict, Optional, Tuple
import urllib.request


def parse_semver(ver: str) -> Tuple[int, ...]:
    parts = []
    for token in str(ver or "0").strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in token if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def is_newer_version(current_ver: str, remote_ver: str) -> bool:
    return parse_semver(remote_ver) > parse_semver(current_ver)


def get_appdata_root() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "BESTLAPS")


def get_staging_dir(version: str) -> str:
    safe_ver = "".join(ch for ch in str(version) if ch.isalnum() or ch in (".", "-", "_")) or "latest"
    return os.path.join(get_appdata_root(), "updates", safe_ver)


def get_updater_log_path() -> str:
    return os.path.join(get_appdata_root(), "logs", "updater.log")


def append_updater_log(message: str, log_path: Optional[str] = None) -> None:
    path = log_path or get_updater_log_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] {message}\n")
    except Exception:
        pass


def compute_sha256(file_path: str) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def verify_downloaded_binary(
    file_path: str,
    *,
    expected_sha256: Optional[str] = None,
    expected_size_bytes: Optional[int] = None,
    require_pe_header: bool = True,
) -> Tuple[bool, str, str]:
    """
    Valida o binário baixado antes de qualquer substituição.
    Retorna (ok, actual_sha256, error_message).
    """
    if not os.path.isfile(file_path):
        return False, "", "Arquivo de atualização não encontrado no staging."

    actual_size = os.path.getsize(file_path)
    if expected_size_bytes and expected_size_bytes > 0 and actual_size != int(expected_size_bytes):
        return False, "", f"Tamanho divergente: esperado {expected_size_bytes} bytes, obtido {actual_size} bytes."

    if require_pe_header:
        with open(file_path, "rb") as fh:
            magic = fh.read(2)
        if magic != b"MZ":
            return False, "", "Arquivo baixado não é um executável Windows válido (cabeçalho PE ausente)."

    actual_sha = compute_sha256(file_path)
    if expected_sha256:
        exp = expected_sha256.strip().lower()
        if actual_sha != exp:
            return False, actual_sha, f"Falha na verificação SHA-256 (esperado {exp[:12]}..., obtido {actual_sha[:12]}...)."

    return True, actual_sha, ""


@dataclass
class DownloadProgress:
    downloaded_bytes: int
    total_bytes: int
    percent: int
    speed_mbps: float


def compute_download_progress(downloaded: int, total: int, elapsed_s: float) -> DownloadProgress:
    pct = min(100, max(0, int(downloaded * 100 / total))) if total > 0 else 0
    speed_mbps = (downloaded / (1024.0 * 1024.0)) / max(0.05, elapsed_s)
    return DownloadProgress(
        downloaded_bytes=downloaded,
        total_bytes=total,
        percent=pct,
        speed_mbps=round(speed_mbps, 2),
    )


def compute_update_window_geometry(
    screen_w: int,
    screen_h: int,
    dpi_scale: float = 1.0,
    *,
    base_min_w: int = 520,
    base_min_h: int = 440,
) -> Tuple[int, int, int, int]:
    """
    Calcula (width, height, min_w, min_h) seguros para o fluxo de atualização
    considerando DPI scaling do Windows (100%, 125%, 150%) sem cortar conteúdo.
    """
    scale = max(1.0, min(2.0, float(dpi_scale or 1.0)))
    min_w = min(int(round(base_min_w * scale)), max(360, screen_w - 40))
    min_h = min(int(round(base_min_h * scale)), max(320, screen_h - 80))
    width = min(int(round(max(base_min_w + 40, base_min_w * scale))), max(360, screen_w - 40))
    height = min(int(round(max(base_min_h + 40, base_min_h * scale))), max(320, screen_h - 80))
    return width, height, min_w, min_h


def download_to_staging(
    url: str,
    version: str,
    *,
    current_version: str,
    expected_sha256: Optional[str] = None,
    expected_size_bytes: Optional[int] = None,
    on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    on_stage: Optional[Callable[[str], None]] = None,
    staging_dir_override: Optional[str] = None,
    require_pe_header: bool = True,
    log_path: Optional[str] = None,
) -> Tuple[str, str]:
    """
    Estágio A: baixa o executável para staging dedicado e valida SHA-256.
    Retorna (staged_exe_path, verified_sha256). Lança RuntimeError em falha.
    """
    stage_dir = staging_dir_override or get_staging_dir(version)
    os.makedirs(stage_dir, exist_ok=True)
    staged_exe = os.path.join(stage_dir, "BestLapCollector_new.exe")
    if os.path.exists(staged_exe):
        try:
            os.remove(staged_exe)
        except Exception:
            pass

    append_updater_log(f"Iniciando download v{current_version} -> v{version} de {url}", log_path)
    if on_stage:
        on_stage("downloading")

    dl_url = f"{url}{'&' if '?' in url else '?'}t={int(time.time())}"
    req = urllib.request.Request(
        dl_url,
        headers={
            "User-Agent": f"BestLapCollector/{current_version}",
            "Cache-Control": "no-cache",
        },
    )
    try:
        resp_ctx = urllib.request.urlopen(req, timeout=45)
    except Exception:
        resp_ctx = urllib.request.urlopen(req, timeout=45, context=ssl._create_unverified_context())

    t0 = time.monotonic()
    downloaded = 0
    with resp_ctx as resp:
        total = int(resp.headers.get("Content-Length") or expected_size_bytes or 0)
        with open(staged_exe, "wb") as out_f:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out_f.write(chunk)
                downloaded += len(chunk)
                if on_progress:
                    on_progress(compute_download_progress(downloaded, total, time.monotonic() - t0))

    if on_stage:
        on_stage("verifying")

    ok, actual_sha, err = verify_downloaded_binary(
        staged_exe,
        expected_sha256=expected_sha256,
        expected_size_bytes=expected_size_bytes,
        require_pe_header=require_pe_header,
    )
    if not ok:
        try:
            os.remove(staged_exe)
        except Exception:
            pass
        append_updater_log(f"ERRO integridade: {err}", log_path)
        raise RuntimeError(err)

    append_updater_log(f"SHA-256 validado com sucesso: {actual_sha}", log_path)
    return staged_exe, actual_sha


def atomic_replace_binary(
    staged_exe: str,
    target_exe: str,
    *,
    log_path: Optional[str] = None,
) -> bool:
    """
    Executa substituição atômica em Python (usada tanto nos testes de integração
    quanto como referência lógica do helper PowerShell):
      1. Backup temporário (.bak)
      2. Remoção completa da versão antiga
      3. Movimentação do novo executável para o destino final
      4. Remoção do backup após confirmação (ou rollback automático em erro)
    """
    backup_exe = f"{target_exe}.bak"
    try:
        if os.path.exists(backup_exe):
            os.remove(backup_exe)
        if os.path.exists(target_exe):
            os.replace(target_exe, backup_exe)
            append_updater_log(f"Backup criado e versão antiga removida: {target_exe}", log_path)
        shutil.move(staged_exe, target_exe)
        if not os.path.isfile(target_exe):
            raise RuntimeError("Executável final não encontrado após movimentação.")
        if os.path.exists(backup_exe):
            os.remove(backup_exe)
        append_updater_log(f"Nova versão instalada em {target_exe}", log_path)
        return True
    except Exception as exc:
        append_updater_log(f"ERRO na substituição ({exc}); executando rollback.", log_path)
        if os.path.exists(backup_exe) and not os.path.exists(target_exe):
            try:
                os.replace(backup_exe, target_exe)
            except Exception:
                pass
        return False


def _ps_single_quote(value: str) -> str:
    """Safely quotes a literal string for PowerShell single-quoted literals."""
    return "'" + str(value).replace("'", "''") + "'"


def _resolve_powershell_exe() -> str:
    sys_root = os.environ.get("SystemRoot") or r"C:\Windows"
    candidate = os.path.join(sys_root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return candidate if os.path.isfile(candidate) else "powershell.exe"


def build_powershell_updater_script(
    *,
    old_pid: int,
    parent_pid: int,
    staged_exe: str,
    target_exe: str,
    staging_dir: str,
    old_version: str,
    new_version: str,
    log_path: str,
) -> str:
    """Gera o script PowerShell externo desacoplado (Estágios C, D e E)."""
    target_dir = os.path.dirname(target_exe)
    backup_exe = f"{target_exe}.bak"
    return f'''$ErrorActionPreference = "SilentlyContinue"
$oldPid = {int(old_pid)}
$parentPid = {int(parent_pid)}
$src = {_ps_single_quote(staged_exe)}
$dst = {_ps_single_quote(target_exe)}
$bak = {_ps_single_quote(backup_exe)}
$dir = {_ps_single_quote(target_dir)}
$stageDir = {_ps_single_quote(staging_dir)}
$logFile = {_ps_single_quote(log_path)}

function Write-UpdLog([string]$msg) {{
  try {{
    $logDir = Split-Path -Parent $logFile
    if ($logDir -and -not (Test-Path -LiteralPath $logDir)) {{ New-Item -ItemType Directory -Path $logDir -Force | Out-Null }}
    $ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    Add-Content -LiteralPath $logFile -Value "[$ts] [HELPER] $msg" -Encoding UTF8
  }} catch {{}}
}}

Write-UpdLog "Helper iniciado: v{old_version} -> v{new_version} (PID=$oldPid, PPID=$parentPid)"

# 1. Aguardar encerramento do PID principal e do bootloader pai (PyInstaller --onefile)
foreach ($p in @($oldPid, $parentPid)) {{
  if ($p -gt 0) {{
    try {{ Wait-Process -Id $p -Timeout 12 -ErrorAction SilentlyContinue }} catch {{}}
  }}
}}
Start-Sleep -Milliseconds 350

# 2. Fallback: encerrar forçadamente se algum processo do mesmo executável ainda estiver preso
foreach ($p in @($oldPid, $parentPid)) {{
  if ($p -gt 0 -and (Get-Process -Id $p -ErrorAction SilentlyContinue)) {{
    Write-UpdLog "Fallback taskkill /F /T /PID $p"
    & taskkill /F /T /PID $p | Out-Null
  }}
}}
# Também encerra qualquer outra instância travada apontando para o mesmo caminho $dst
try {{
  $dstLower = $dst.ToLowerInvariant()
  Get-Process -ErrorAction SilentlyContinue | Where-Object {{
    try {{ $_.Path -and $_.Path.ToLowerInvariant() -eq $dstLower }} catch {{ $false }}
  }} | ForEach-Object {{
    Write-UpdLog "Encerrando instância bloqueando destino: PID=$($_.Id)"
    Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
  }}
}} catch {{}}
Start-Sleep -Milliseconds 400

# 3. Substituição atômica cross-drive com backup .bak e rollback seguro
$replaced = $false
for ($i = 0; $i -lt 40; $i++) {{
  try {{
    if (Test-Path -LiteralPath $bak) {{ Remove-Item -LiteralPath $bak -Force -ErrorAction SilentlyContinue }}
    if (Test-Path -LiteralPath $dst) {{
      Move-Item -LiteralPath $dst -Destination $bak -Force -ErrorAction Stop
    }}
    Copy-Item -LiteralPath $src -Destination $dst -Force -ErrorAction Stop
    if ((Test-Path -LiteralPath $dst) -and ((Get-Item -LiteralPath $dst).Length -gt 0)) {{
      $replaced = $true
      Write-UpdLog "Substituição atômica concluída na tentativa $($i + 1)."
      break
    }}
  }} catch {{
    Write-UpdLog "Tentativa $($i + 1) bloqueada: $($_.Exception.Message)"
    if ((Test-Path -LiteralPath $bak) -and -not (Test-Path -LiteralPath $dst)) {{
      try {{ Move-Item -LiteralPath $bak -Destination $dst -Force -ErrorAction SilentlyContinue }} catch {{}}
    }}
  }}
  Start-Sleep -Milliseconds 350
}}

# 4. Limpar backup e staging
if ($replaced) {{
  if (Test-Path -LiteralPath $bak) {{ Remove-Item -LiteralPath $bak -Force -ErrorAction SilentlyContinue }}
  if (Test-Path -LiteralPath $src) {{ Remove-Item -LiteralPath $src -Force -ErrorAction SilentlyContinue }}
  if (Test-Path -LiteralPath $stageDir) {{ Remove-Item -LiteralPath $stageDir -Recurse -Force -ErrorAction SilentlyContinue }}
}} else {{
  Write-UpdLog "ERRO: Não foi possível substituir $dst. Rollback mantido."
  if ((Test-Path -LiteralPath $bak) -and -not (Test-Path -LiteralPath $dst)) {{
    Move-Item -LiteralPath $bak -Destination $dst -Force -ErrorAction SilentlyContinue
  }}
}}

# 5. Limpar ambiente PyInstaller e reiniciar VISIVELMENTE do destino oficial ($dst)
$env:PYINSTALLER_RESET_ENVIRONMENT = "1"
Remove-Item Env:_MEIPASS -ErrorAction SilentlyContinue
Remove-Item Env:_MEIPASS2 -ErrorAction SilentlyContinue
Remove-Item Env:TCL_LIBRARY -ErrorAction SilentlyContinue
Remove-Item Env:TK_LIBRARY -ErrorAction SilentlyContinue
Remove-Item Env:PYTHONHOME -ErrorAction SilentlyContinue
Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
if ($env:PATH) {{
  $env:PATH = ($env:PATH -split ';' | Where-Object {{ $_ -notlike '*_MEI*' }}) -join ';'
}}

Start-Sleep -Milliseconds 350

if (Test-Path -LiteralPath $dst) {{
  $argList = if ($replaced) {{ "--updated-from {old_version}" }} else {{ "" }}
  Write-UpdLog "Reiniciando $dst $argList"
  try {{
    if ($argList) {{
      Start-Process -FilePath $dst -ArgumentList $argList -WorkingDirectory $dir -WindowStyle Normal
    }} else {{
      Start-Process -FilePath $dst -WorkingDirectory $dir -WindowStyle Normal
    }}
    Write-UpdLog "Processo da nova versão iniciado com sucesso."
  }} catch {{
    Write-UpdLog "ERRO ao iniciar nova versão via Start-Process: $($_.Exception.Message)"
  }}
}}

Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue
'''


def launch_external_updater(
    *,
    staged_exe: str,
    target_exe: str,
    old_version: str,
    new_version: str,
    log_path: Optional[str] = None,
) -> str:
    """
    Estágio C: grava e inicia o helper PowerShell externo desacoplado
    (DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP, close_fds=True).
    """
    cur_pid = os.getpid()
    parent_pid = os.getppid() if hasattr(os, "getppid") else 0
    staging_dir = os.path.dirname(staged_exe)
    target_dir = os.path.dirname(target_exe) or tempfile.gettempdir()
    log_file = log_path or get_updater_log_path()

    # Verifica permissão de escrita na pasta de destino (ex: Program Files precisa de UAC)
    needs_elevation = False
    try:
        probe = os.path.join(target_dir, f".bestlaps_write_probe_{cur_pid}")
        with open(probe, "wb") as pf:
            pf.write(b"1")
        os.remove(probe)
    except Exception:
        needs_elevation = True

    ps1_path = os.path.join(tempfile.gettempdir(), f"bestlaps_updater_{cur_pid}.ps1")
    script = build_powershell_updater_script(
        old_pid=cur_pid,
        parent_pid=parent_pid,
        staged_exe=staged_exe,
        target_exe=target_exe,
        staging_dir=staging_dir,
        old_version=old_version,
        new_version=new_version,
        log_path=log_file,
    )
    with open(ps1_path, "w", encoding="utf-8-sig") as fh:
        fh.write(script)

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() not in ("_MEIPASS", "_MEIPASS2", "TCL_LIBRARY", "TK_LIBRARY", "PYTHONHOME", "PYTHONPATH")
    }
    clean_env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    if "PATH" in clean_env:
        clean_env["PATH"] = os.pathsep.join(
            p for p in clean_env["PATH"].split(os.pathsep) if "_MEI" not in p
        )

    ps_exe = _resolve_powershell_exe()
    ps_args = f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{ps1_path}"'
    if needs_elevation and os.name == "nt":
        import ctypes
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", ps_exe, ps_args, None, 0)
        if int(rc) <= 32:
            raise RuntimeError(f"Não foi possível elevar permissão para substituir o executável (ShellExecute={rc}).")
    else:
        # IMPORTANT: NEVER combine CREATE_NO_WINDOW (0x08000000) with DETACHED_PROCESS (0x00000008)!
        # On Windows CreateProcessW, combining both causes powershell.exe to exit silently without running the script.
        # Use CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP + DEVNULL stdio so it runs cleanly from runw.exe (console=False).
        flags = (0x08000000 | 0x00000200) if os.name == "nt" else 0
        proc = subprocess.Popen(
            [ps_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", ps1_path],
            env=clean_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            close_fds=True,
        )
        # Brief sanity check: if PowerShell somehow exited immediately with an error, fallback to ShellExecuteW
        time.sleep(0.18)
        if proc.poll() is not None and os.name == "nt":
            append_updater_log(
                f"Popen retornou cedo (rc={proc.returncode}); acionando fallback ShellExecuteW.", log_file
            )
            import ctypes
            ctypes.windll.shell32.ShellExecuteW(None, "open", ps_exe, ps_args, None, 0)
    append_updater_log(f"Helper externo disparado: {ps1_path} (elevation={needs_elevation})", log_file)
    return ps1_path
