"""Configuration and Windows 11 auto-discovery for Do-more Designer 2.11.1."""

from __future__ import annotations

import ctypes
import os
import platform as _platform
import re
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


class DesignerInstallation(BaseModel):
    """Discovered paths and runtime info for Do-more Designer 2.11.1 on Windows 11."""

    platform: str = Field(default_factory=_platform.system)
    os_release: str = Field(default_factory=_platform.release)
    is_windows: bool = Field(default_factory=lambda: sys.platform == "win32")
    designer_exe: str | None = None
    designer_version: str | None = None
    bin_dir: str | None = None
    public_doc_dir: str | None = None
    public_bin_dir: str | None = None
    ini_path: str | None = None
    projects_dir: str | None = None
    backup_dir: str | None = None
    simulator_exe: str | None = None
    dmloader_exe: str | None = None
    dmlogger_exe: str | None = None
    netedit_exe: str | None = None
    help_chm: str | None = None
    comm_rst_path: str | None = None
    process_elevated: bool | None = None
    discovery_notes: list[str] = Field(default_factory=list)


class ServerConfig(BaseModel):
    """Top-level configuration for the Do-more Designer MCP server."""

    target_version: str = "2.11.1"
    designer_exe: str | None = None
    public_dir: str | None = None
    projects_dir: str | None = None
    ini_path: str | None = None
    ui_profile_path: str | None = None
    backup_root: str | None = None
    audit_log_path: str | None = None
    default_plc_ip: str | None = None
    default_modbus_port: int = 502
    default_rest_port: int = 80
    default_dmlogger_port: int = 29298
    default_opcua_port: int = 4840
    require_live_plc_confirmation: bool = True
    auto_backup_before_write: bool = True
    read_only_mode: bool = False
    uia_timeout_seconds: float = 15.0
    uia_backend: str = "auto"  # "auto", "uia", "win32"

    @classmethod
    def from_env(cls) -> ServerConfig:
        """Load server configuration from environment variables."""

        def _env_bool(name: str, default: bool) -> bool:
            raw = os.environ.get(name)
            if raw is None:
                return default
            return raw.strip().lower() in {"1", "true", "yes", "on"}

        def _env_int(name: str, default: int) -> int:
            raw = os.environ.get(name)
            if raw is None:
                return default
            try:
                return int(raw.strip())
            except ValueError:
                return default

        def _env_float(name: str, default: float) -> float:
            raw = os.environ.get(name)
            if raw is None:
                return default
            try:
                return float(raw.strip())
            except ValueError:
                return default

        home_cfg = Path.home() / ".domore-designer-mcp"
        return cls(
            target_version=os.environ.get("DMD_TARGET_VERSION", "2.11.1"),
            designer_exe=os.environ.get("DMD_EXE_PATH") or None,
            public_dir=os.environ.get("DMD_PUBLIC_DIR") or None,
            projects_dir=os.environ.get("DMD_PROJECTS_DIR") or None,
            ini_path=os.environ.get("DMD_INI_PATH") or None,
            ui_profile_path=os.environ.get(
                "DMD_UI_PROFILE", str(home_cfg / "ui_profile.json")
            ),
            backup_root=os.environ.get("DMD_BACKUP_DIR", str(home_cfg / "backups")),
            audit_log_path=os.environ.get(
                "DMD_AUDIT_LOG", str(home_cfg / "audit.jsonl")
            ),
            default_plc_ip=os.environ.get("BRX_PLC_IP") or None,
            default_modbus_port=_env_int("BRX_MODBUS_PORT", 502),
            default_rest_port=_env_int("BRX_REST_PORT", 80),
            default_dmlogger_port=_env_int("BRX_DMLOGGER_PORT", 29298),
            default_opcua_port=_env_int("BRX_OPCUA_PORT", 4840),
            require_live_plc_confirmation=_env_bool("DMD_REQUIRE_CONFIRM", True),
            auto_backup_before_write=_env_bool("DMD_AUTO_BACKUP", True),
            read_only_mode=_env_bool("DMD_READONLY", False),
            uia_timeout_seconds=_env_float("DMD_UIA_TIMEOUT", 15.0),
            uia_backend=os.environ.get("DMD_UIA_BACKEND", "auto"),
        )


def is_process_elevated() -> bool | None:
    """Return True if running elevated (Administrator) on Windows, else False/None."""
    if sys.platform != "win32":
        return None
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
    except Exception:
        return None


def get_windows_file_version(exe_path: Path) -> str | None:
    """Read PE FileVersion from a Windows executable using version.dll."""
    if sys.platform != "win32" or not exe_path.exists():
        return None
    try:
        version_dll = ctypes.windll.version  # type: ignore[attr-defined]
        path_str = str(exe_path)
        size = version_dll.GetFileVersionInfoSizeW(path_str, None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not version_dll.GetFileVersionInfoW(path_str, 0, size, buf):
            return None
        val_ptr = ctypes.c_void_p()
        val_len = ctypes.c_uint()
        if not version_dll.VerQueryValueW(
            buf, "\\", ctypes.byref(val_ptr), ctypes.byref(val_len)
        ):
            return None

        class VSFixedFileInfo(ctypes.Structure):
            _fields_ = [
                ("dwSignature", ctypes.c_uint32),
                ("dwStrucVersion", ctypes.c_uint32),
                ("dwFileVersionMS", ctypes.c_uint32),
                ("dwFileVersionLS", ctypes.c_uint32),
                ("dwProductVersionMS", ctypes.c_uint32),
                ("dwProductVersionLS", ctypes.c_uint32),
                ("dwFileFlagsMask", ctypes.c_uint32),
                ("dwFileFlags", ctypes.c_uint32),
                ("dwFileOS", ctypes.c_uint32),
                ("dwFileType", ctypes.c_uint32),
                ("dwFileSubtype", ctypes.c_uint32),
                ("dwFileDateMS", ctypes.c_uint32),
                ("dwFileDateLS", ctypes.c_uint32),
            ]

        info = ctypes.cast(val_ptr, ctypes.POINTER(VSFixedFileInfo)).contents
        return (
            f"{info.dwFileVersionMS >> 16}.{info.dwFileVersionMS & 0xFFFF}."
            f"{info.dwFileVersionLS >> 16}.{info.dwFileVersionLS & 0xFFFF}"
        )
    except Exception:
        return None


def _extract_exe_from_command(cmd: str) -> Path | None:
    """Parse an executable path from a Windows registry shell open command."""
    cmd = cmd.strip()
    if not cmd:
        return None
    if cmd.startswith('"'):
        end = cmd.find('"', 1)
        if end > 1:
            return Path(cmd[1:end])
    match = re.search(r"([A-Za-z]:\\[^\"']+?\.exe)", cmd, re.IGNORECASE)
    if match:
        return Path(match.group(1))
    return None


def _registry_candidate_exes() -> list[Path]:
    """Query Windows Registry for installed DmDesigner.exe locations."""
    if sys.platform != "win32":
        return []
    candidates: list[Path] = []
    try:
        import winreg

        shell_keys = [
            (winreg.HKEY_CLASSES_ROOT, r"dmd_auto_file\shell\open\command"),
            (
                winreg.HKEY_CLASSES_ROOT,
                r"Applications\DmDesigner.exe\shell\open\command",
            ),
            (
                winreg.HKEY_CURRENT_USER,
                r"Software\Classes\dmd_auto_file\shell\open\command",
            ),
        ]
        for hive, subkey in shell_keys:
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    val, _ = winreg.QueryValueEx(key, "")
                    exe = _extract_exe_from_command(str(val))
                    if exe and exe not in candidates:
                        candidates.append(exe)
            except OSError:
                continue

        # Scan standard Uninstall keys for Do-more Designer InstallLocation
        uninstall_paths = [
            (
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
            ),
            (
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
            ),
            (
                winreg.HKEY_CURRENT_USER,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
            ),
        ]
        for hive, base_key in uninstall_paths:
            try:
                with winreg.OpenKey(hive, base_key) as root:
                    idx = 0
                    while True:
                        try:
                            name = winreg.EnumKey(root, idx)
                            idx += 1
                        except OSError:
                            break
                        try:
                            with winreg.OpenKey(root, name) as item:
                                disp, _ = winreg.QueryValueEx(item, "DisplayName")
                                if "do-more" not in str(disp).lower():
                                    continue
                                loc, _ = winreg.QueryValueEx(item, "InstallLocation")
                                loc_path = Path(str(loc))
                                for sub in (
                                    loc_path / "Bin" / "DmDesigner.exe",
                                    loc_path / "DmDesigner.exe",
                                ):
                                    if sub not in candidates:
                                        candidates.append(sub)
                        except OSError:
                            continue
            except OSError:
                continue
    except Exception:
        pass
    return candidates


def _version_sort_key(path: Path) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", str(path))]
    return tuple(nums) if nums else (0,)


def discover_designer_installation(config: ServerConfig | None = None) -> DesignerInstallation:
    """Locate Do-more Designer 2.11.1 binaries, INI, Public Documents, and Projects folders."""
    cfg = config or ServerConfig.from_env()
    info = DesignerInstallation(process_elevated=is_process_elevated())
    notes: list[str] = []

    exe_candidates: list[Path] = []
    if cfg.designer_exe:
        exe_candidates.append(Path(cfg.designer_exe))

    # Version folder tag e.g. "2.11.1" -> "Designer2_11"
    major_minor = "_".join(cfg.target_version.split(".")[:2])
    folder_tag = f"Designer{major_minor}"

    # 1. Registry discovery
    exe_candidates.extend(_registry_candidate_exes())

    # 2. Standard Windows install locations (prioritize 2.11)
    standard_roots = [
        Path(rf"C:\Do-more\{folder_tag}\Bin\DmDesigner.exe"),
        Path(rf"C:\Program Files (x86)\Do-more\{folder_tag}\Bin\DmDesigner.exe"),
        Path(rf"C:\Program Files\Do-more\{folder_tag}\Bin\DmDesigner.exe"),
        Path(rf"C:\Program Files (x86)\AutomationDirect\Do-more\{folder_tag}\Bin\DmDesigner.exe"),
        Path(rf"C:\Program Files\AutomationDirect\Do-more\{folder_tag}\Bin\DmDesigner.exe"),
        Path(r"C:\Program Files (x86)\Do-More Designer\DmDesigner.exe"),
        Path(r"C:\Program Files\AutomationDirect\Do-More Designer\DmDesigner.exe"),
    ]
    exe_candidates.extend(standard_roots)

    # 3. Glob fallback across any installed Designer2_X version
    for base_parent in (
        Path(r"C:\Do-more"),
        Path(r"C:\Program Files (x86)\Do-more"),
        Path(r"C:\Program Files\Do-more"),
    ):
        if base_parent.exists():
            matches = sorted(
                base_parent.glob("Designer*/Bin/DmDesigner.exe"),
                key=_version_sort_key,
                reverse=True,
            )
            exe_candidates.extend(matches)

    existing_candidates: list[Path] = []
    seen: set[str] = set()
    for cand in exe_candidates:
        key = str(cand).lower()
        if key in seen:
            continue
        seen.add(key)
        if cand.is_file():
            existing_candidates.append(cand)

    found_exe: Path | None = None
    found_ver: str | None = None
    if cfg.designer_exe and existing_candidates:
        found_exe = existing_candidates[0]
        found_ver = get_windows_file_version(found_exe)
    elif existing_candidates:
        # Prefer exact target version (e.g. 2.11.1) > matching major.minor (2.11) > path version
        best_rank: tuple[int, tuple[int, ...]] = (-1, (0,))
        target_mm = ".".join(cfg.target_version.split(".")[:2])
        for cand in existing_candidates:
            ver = get_windows_file_version(cand)
            if ver and ver.startswith(cfg.target_version):
                tier = 3
            elif ver and ver.startswith(target_mm):
                tier = 2
            elif folder_tag.lower() in str(cand).lower():
                tier = 1
            else:
                tier = 0
            rank = (tier, _version_sort_key(cand))
            if rank > best_rank:
                best_rank = rank
                found_exe = cand
                found_ver = ver

    if found_exe:
        info.designer_exe = str(found_exe)
        info.bin_dir = str(found_exe.parent)
        info.designer_version = found_ver
        if info.designer_version and not info.designer_version.startswith(
            ".".join(cfg.target_version.split(".")[:2])
        ):
            notes.append(
                f"Found DmDesigner.exe version {info.designer_version}; expected {cfg.target_version}."
            )
        # Companion tools in the same Bin directory
        bin_path = found_exe.parent
        for attr, names in [
            ("simulator_exe", ["DmSim.exe", "DMSim.exe"]),
            ("dmloader_exe", ["DMLoader.exe", "DmLoader.exe"]),
            ("dmlogger_exe", ["DmLogger.exe", "DMLogger.exe"]),
            ("netedit_exe", ["NetEdit3.exe", "NetEdit.exe"]),
            ("help_chm", ["DmDesigner.chm", "DmDesigner2_11.chm"]),
        ]:
            for fname in names:
                p = bin_path / fname
                if p.is_file():
                    setattr(info, attr, str(p))
                    break
            # Also check parent directory for CHM or Utilities
            if getattr(info, attr) is None:
                for fname in names:
                    p = bin_path.parent / fname
                    if p.is_file():
                        setattr(info, attr, str(p))
                        break

        # NetEdit3 is commonly installed in Host Engineering's shared HAPTools folder
        if info.netedit_exe is None:
            for hap_dir in (
                Path(r"C:\Program Files (x86)\HAPTools"),
                Path(r"C:\Program Files\HAPTools"),
                Path(r"C:\HAPTools"),
            ):
                for fname in ("NetEdit3.exe", "NetEdit.exe"):
                    cand = hap_dir / fname
                    if cand.is_file():
                        info.netedit_exe = str(cand)
                        break
                if info.netedit_exe is not None:
                    break
    else:
        if info.is_windows:
            notes.append(
                f"DmDesigner.exe not found automatically. Set DMD_EXE_PATH to your Do-more Designer {cfg.target_version} executable."
            )
        else:
            notes.append(
                "Running on non-Windows host; offline text/mnemonic engine and direct PLC network tools are active, while Windows UIA Designer automation requires Windows 11."
            )

    # 4. Public Documents directory (C:\Users\Public\Documents\Do-more\Designer2_11)
    public_candidates: list[Path] = []
    if cfg.public_dir:
        public_candidates.append(Path(cfg.public_dir))
    public_env = os.environ.get("PUBLIC", r"C:\Users\Public")
    public_domore = Path(public_env) / "Documents" / "Do-more"
    public_candidates.append(public_domore / folder_tag)
    if public_domore.exists():
        public_candidates.extend(
            sorted(public_domore.glob("Designer*"), key=_version_sort_key, reverse=True)
        )
    if found_exe:
        public_candidates.append(found_exe.parent.parent)

    for pub in public_candidates:
        if pub.is_dir():
            info.public_doc_dir = str(pub)
            pub_bin = pub / "Bin"
            if pub_bin.is_dir():
                info.public_bin_dir = str(pub_bin)
            break

    # 5. INI file discovery (DmDesigner2_11.ini / DmDesigner.ini across Public, ProgramData,
    #    AppData, LocalAppData, VirtualStore, Bin, and Windows root)
    ini_candidates: list[Path] = []
    if cfg.ini_path:
        ini_candidates.append(Path(cfg.ini_path))

    ini_search_dirs: list[Path] = []
    for base in [info.public_bin_dir, info.bin_dir, info.public_doc_dir]:
        if base:
            ini_search_dirs.append(Path(base))

    prog_data = os.environ.get("ProgramData") or os.environ.get("ALLUSERSPROFILE") or r"C:\ProgramData"
    app_data = os.environ.get("APPDATA")
    local_app_data = os.environ.get("LOCALAPPDATA")
    win_dir = os.environ.get("WINDIR") or r"C:\Windows"

    for env_root in (prog_data, app_data, local_app_data):
        if not env_root:
            continue
        rp = Path(env_root)
        for sub in (
            rp / "Do-more" / folder_tag / "Bin",
            rp / "Do-more" / folder_tag,
            rp / "Host Engineering" / "Do-more" / folder_tag,
            rp / "AutomationDirect" / "Do-more" / folder_tag,
        ):
            ini_search_dirs.append(sub)
        domore_parent = rp / "Do-more"
        if domore_parent.is_dir():
            for ddir in sorted(domore_parent.glob("Designer*"), key=_version_sort_key, reverse=True):
                ini_search_dirs.append(ddir / "Bin")
                ini_search_dirs.append(ddir)

    if local_app_data:
        vs_root = Path(local_app_data) / "VirtualStore"
        ini_search_dirs.extend(
            [
                vs_root / "Windows",
                vs_root / "Program Files (x86)" / "Do-more" / folder_tag / "Bin",
                vs_root / "Program Files" / "Do-more" / folder_tag / "Bin",
            ]
        )
    if win_dir:
        ini_search_dirs.append(Path(win_dir))

    seen_ini_dirs: set[str] = set()
    for base_p in ini_search_dirs:
        dkey = str(base_p).lower()
        if dkey in seen_ini_dirs:
            continue
        seen_ini_dirs.add(dkey)
        ini_candidates.extend(
            [
                base_p / f"DmDesigner{major_minor}.ini",
                base_p / "DmDesigner.ini",
            ]
        )
        if base_p.is_dir() and base_p.name.lower() != "windows":
            ini_candidates.extend(sorted(base_p.glob("DmDesigner*.ini"), reverse=True))

    for ini_p in ini_candidates:
        if ini_p.is_file():
            info.ini_path = str(ini_p)
            break

    # Comm RST file
    for base in [info.public_bin_dir, info.bin_dir]:
        if not base:
            continue
        for rst_name in ("DmDComm.rst", "DMDCOMM.RST"):
            rst = Path(base) / rst_name
            if rst.is_file():
                info.comm_rst_path = str(rst)
                break
        if info.comm_rst_path:
            break

    # 6. Projects & Backup folders
    proj_candidates: list[Path] = []
    if cfg.projects_dir:
        proj_candidates.append(Path(cfg.projects_dir))
    if info.public_doc_dir:
        proj_candidates.append(Path(info.public_doc_dir) / "Projects")
    if found_exe:
        proj_candidates.append(found_exe.parent.parent / "Projects")

    for proj in proj_candidates:
        if proj.is_dir():
            info.projects_dir = str(proj)
            bkp = proj / "Backup"
            if bkp.is_dir():
                info.backup_dir = str(bkp)
            break

    info.discovery_notes = notes
    return info


def list_designer_projects(projects_dir: str | Path) -> list[dict[str, Any]]:
    """List .dmd projects and companion _EXPORT_DMD.txt / _EXPORT_CMORE.csv files in a folder."""
    root = Path(projects_dir)
    if not root.is_dir():
        return []

    results: list[dict[str, Any]] = []
    for dmd in sorted(root.glob("*.dmd")):
        stem = dmd.stem
        auto_export = dmd.with_name(f"{stem}_EXPORT_DMD.txt")
        cmore_csv = dmd.with_name(f"{stem}_EXPORT_CMORE.csv")
        cmore_txt = dmd.with_name(f"{stem}_EXPORT_CMORE.txt")
        cmore_found = cmore_csv if cmore_csv.is_file() else (cmore_txt if cmore_txt.is_file() else None)
        stat = dmd.stat()
        results.append(
            {
                "name": stem,
                "dmd_path": str(dmd),
                "size_bytes": stat.st_size,
                "modified_epoch": stat.st_mtime,
                "auto_export_txt": str(auto_export) if auto_export.is_file() else None,
                "cmore_export_csv": str(cmore_found) if cmore_found else None,
                "cmore_export_txt": str(cmore_found) if cmore_found else None,
            }
        )

    # Also surface standalone .txt exports that don't have a sibling .dmd yet
    dmd_stems = {item["name"].lower() for item in results}
    for txt in sorted(root.glob("*.txt")):
        if txt.name.endswith("_EXPORT_DMD.txt") or txt.name.endswith("_EXPORT_CMORE.txt"):
            base_stem = (
                txt.name.replace("_EXPORT_DMD.txt", "").replace("_EXPORT_CMORE.txt", "")
            )
            if base_stem.lower() in dmd_stems:
                continue
        stat = txt.stat()
        results.append(
            {
                "name": txt.stem,
                "dmd_path": None,
                "txt_path": str(txt),
                "size_bytes": stat.st_size,
                "modified_epoch": stat.st_mtime,
            }
        )
    return results
