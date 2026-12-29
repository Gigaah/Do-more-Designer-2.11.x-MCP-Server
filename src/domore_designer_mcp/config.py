"""Environment discovery, VirtualStore-aware INI resolution, and server configuration for Do-more Designer 2.11.2."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from typing import Any

import psutil
from pydantic import BaseModel, Field

DEFAULT_BIN_DIR = Path(r"C:\Program Files (x86)\Do-more\Designer2_11\Bin")
DEFAULT_PUBLIC_DOCS_DIR = Path(r"C:\Users\Public\Documents\Do-more\Designer2_11")
DEFAULT_PROFILES_DIR = Path(r"C:\Users\Public\Documents\Do-more\Profiles")
DEFAULT_HAPTOOLS_DIR = Path(r"C:\Program Files (x86)\HAPTools")
DEFAULT_SYSTEM_INI = Path(r"C:\Windows\DmDesigner2_11.INI")


class ServerConfig(BaseModel):
    """Runtime configuration loaded from environment variables."""

    bin_dir: str = Field(default_factory=lambda: os.environ.get("DMD_BIN_DIR", str(DEFAULT_BIN_DIR)))
    public_docs_dir: str = Field(
        default_factory=lambda: os.environ.get("DMD_PUBLIC_DOCS_DIR", str(DEFAULT_PUBLIC_DOCS_DIR))
    )
    profiles_dir: str = Field(
        default_factory=lambda: os.environ.get("DMD_PROFILES_DIR", str(DEFAULT_PROFILES_DIR))
    )
    haptools_dir: str = Field(
        default_factory=lambda: os.environ.get("DMD_HAPTOOLS_DIR", str(DEFAULT_HAPTOOLS_DIR))
    )
    designer_exe_override: str | None = Field(default_factory=lambda: os.environ.get("DMD_EXE_PATH"))
    read_only_mode: bool = Field(
        default_factory=lambda: os.environ.get("DMD_READONLY", "false").lower() in ("1", "true", "yes")
    )
    require_live_confirmation: bool = Field(
        default_factory=lambda: os.environ.get("DMD_REQUIRE_CONFIRM", "true").lower()
        in ("1", "true", "yes")
    )
    auto_backup_before_write: bool = Field(
        default_factory=lambda: os.environ.get("DMD_AUTO_BACKUP", "true").lower()
        in ("1", "true", "yes")
    )
    backup_dir: str | None = Field(default_factory=lambda: os.environ.get("DMD_BACKUP_DIR"))
    audit_log_path: str | None = Field(default_factory=lambda: os.environ.get("DMD_AUDIT_LOG"))
    uia_timeout_seconds: float = Field(
        default_factory=lambda: float(os.environ.get("DMD_UIA_TIMEOUT", "12.0"))
    )

    @classmethod
    def from_env(cls) -> ServerConfig:
        return cls()


def is_process_elevated() -> bool:
    """Return True if the current Python process is running elevated (Administrator)."""
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
    except Exception:
        return False


def get_system_dpi_scale() -> float:
    """Return Windows system DPI scale factor (e.g. 2.5 at 250% 4K HiDPI)."""
    if sys.platform != "win32":
        return 1.0
    try:
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        try:
            u32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            pass
        dpi = int(u32.GetDpiForSystem())
        if dpi > 0:
            return round(dpi / 96.0, 2)
    except Exception:
        pass
    return 1.0


def read_pe_file_version(exe_path: Path) -> str | None:
    """Read VS_FIXEDFILEINFO version string from a Windows PE binary (e.g. '2.11.2.75')."""
    if sys.platform != "win32" or not exe_path.is_file():
        return None
    try:
        import win32api

        info = win32api.GetFileVersionInfo(str(exe_path), "\\")
        ms = info["FileVersionMS"]
        ls = info["FileVersionLS"]
        return f"{win32api.HIWORD(ms)}.{win32api.LOWORD(ms)}.{win32api.HIWORD(ls)}.{win32api.LOWORD(ls)}"
    except Exception:
        return None


def resolve_active_ini_path() -> tuple[Path, bool]:
    """Return (active_ini_path, virtualstore_active) matching C:\\Windows\\DmDesigner2_11.bat."""
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        vs_ini = Path(local_app) / "VirtualStore" / "Windows" / "DmDesigner2_11.INI"
        if vs_ini.is_file():
            return vs_ini, True
    return DEFAULT_SYSTEM_INI, False


def _is_pid_elevated(pid: int) -> bool | None:
    if sys.platform != "win32":
        return None
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    TOKEN_QUERY = 0x0008
    TokenElevation = 20
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    h_proc = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h_proc:
        return True if ctypes.get_last_error() == 5 else None
    try:
        h_tok = ctypes.c_void_p()
        if not adv.OpenProcessToken(h_proc, TOKEN_QUERY, ctypes.byref(h_tok)):
            return None
        try:
            elev = ctypes.c_uint32(0)
            ret = ctypes.c_uint32(0)
            if adv.GetTokenInformation(h_tok, TokenElevation, ctypes.byref(elev), 4, ctypes.byref(ret)):
                return bool(elev.value)
            return None
        finally:
            k32.CloseHandle(h_tok)
    finally:
        k32.CloseHandle(h_proc)


def discover_environment(
    cfg: ServerConfig | None = None,
    *,
    check_uipi: bool = True,
    scan_nics: bool = True,
) -> dict[str, Any]:
    """Discover Do-more Designer 2.11.2 binaries, public docs, VirtualStore INI, HiDPI, UIPI, and NICs."""
    c = cfg or ServerConfig.from_env()
    bin_dir = Path(c.bin_dir)
    if c.designer_exe_override and Path(c.designer_exe_override).is_file():
        bin_dir = Path(c.designer_exe_override).parent

    public_docs = Path(c.public_docs_dir)
    projects_dir = public_docs / "Projects"
    profiles_dir = Path(c.profiles_dir)
    haptools_dir = Path(c.haptools_dir)

    exe_names = [
        "DmDesigner.exe",
        "DmSim.exe",
        "DMLoader.exe",
        "DmLogger.exe",
        "CSMainDm.exe",
        "DmUpdate.exe",
        "VersionDm.exe",
        "DmVideoDownloader.exe",
    ]
    executables: dict[str, str | None] = {}
    for name in exe_names:
        p = bin_dir / name
        executables[name] = str(p) if p.is_file() else None

    for hname in ("NetEdit3.exe", "IPConfig103.exe", "ERMwb.exe", "DBWIN32.exe"):
        hp = haptools_dir / hname
        executables[hname] = str(hp) if hp.is_file() else None

    designer_exe = Path(executables["DmDesigner.exe"]) if executables.get("DmDesigner.exe") else None
    designer_version = read_pe_file_version(designer_exe) if designer_exe else None
    ini_path, virtualstore_active = resolve_active_ini_path()
    dpi_scale = get_system_dpi_scale()

    mcp_elevated = is_process_elevated()
    designer_elevated: bool | None = None
    if check_uipi:
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                if (proc.info.get("name") or "").lower() == "dmdesigner.exe":
                    designer_elevated = _is_pid_elevated(int(proc.info["pid"]))
                    break
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

    uipi_compatible = not (designer_elevated is True and not mcp_elevated)

    nics: list[dict[str, Any]] = []
    if scan_nics:
        for if_name, addrs in psutil.net_if_addrs().items():
            ipv4 = [a.address for a in addrs if getattr(a.family, "name", "") == "AF_INET"]
            if ipv4:
                nics.append({"interface": if_name, "ipv4": ipv4})

    return {
        "ok": True,
        "designer_version": designer_version,
        "bin_dir": str(bin_dir),
        "executables": executables,
        "public_docs_dir": str(public_docs),
        "projects_dir": str(projects_dir),
        "profiles_dir": str(profiles_dir),
        "active_ini_path": str(ini_path),
        "virtualstore_active": virtualstore_active,
        "dpi_scale": dpi_scale,
        "mcp_elevated": mcp_elevated,
        "designer_elevated": designer_elevated,
        "uipi_compatible": uipi_compatible,
        "nics": nics,
    }
