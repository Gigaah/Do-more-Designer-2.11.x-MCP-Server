"""Build self-contained Windows 11 V5.2 single-file SmartInstaller and revision/SHA-256 history into dist/.

Matches C-more EA9 V2.5 & C-more EA7 V5.1 packaging conventions:
  1. dist/DoMore-Designer-2.11.x-MCP-InstallerV5.2.cmd
     Single-file self-extracting Windows 11 installer (pure ASCII + CRLF,
     SHA-256 verified embedded payload, launches scripts/SmartInstaller.ps1 directly).
  2. dist/DoMore-Designer-2.11.x-MCP-InstallerV5.2-Revision-Notes--And-SHA256-Hashes.txt
     Complete revision notes history and SHA-256 hashes (pure ASCII + CRLF).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import textwrap
import zipfile
from pathlib import Path

RELEASE_VERSION = "V5.2"
PACKAGE_VERSION = "5.2.0"
PAYLOAD_BEGIN = ":::DOMORE_BRX_PAYLOAD_ZIP_BEGIN:::"
PAYLOAD_END = ":::DOMORE_BRX_PAYLOAD_ZIP_END:::"

SINGLE_FILE_FILENAME = f"DoMore-Designer-2.11.x-MCP-Installer{RELEASE_VERSION}.cmd"
REVISION_NOTES_FILENAME = (
    f"DoMore-Designer-2.11.x-MCP-Installer{RELEASE_VERSION}-Revision-Notes--And-SHA256-Hashes.txt"
)

LEGACY_DIST_FILENAMES: set[str] = {
    "DoMore-Designer-2.11.x-MCP-InstallerV5.1.cmd",
    "DoMore-Designer-2.11.x-MCP-InstallerV5.1-Revision-Notes--And-SHA256-Hashes.txt",
    "DoMore-Designer-2.11.x-MCP-InstallerV5.0.cmd",
    "DoMore-Designer-2.11.x-MCP-InstallerV5.0-Revision-Notes--And-SHA256-Hashes.txt",
    "Do-more-2.11-BRX-MCP-InstallerV5.0.cmd",
    "Do-more-2.11-BRX-MCP-InstallerV5.0-Revision-Notes--And-SHA256-Hashes.txt",
    "DoMore-Designer-2.11.x-MCP-InstallerV4.3.cmd",
    "DoMore-Designer-2.11.x-MCP-InstallerV4.3-Revision-Notes--And-SHA256-Hashes.txt",
    "DoMore-Designer-2.11.x-MCP-InstallerV4.2.cmd",
    "DoMore-Designer-2.11.x-MCP-InstallerV4.2-Revision-Notes--And-SHA256-Hashes.txt",
    "DoMore-Designer-2.11.x-MCP-InstallerV4.1.cmd",
    "DoMore-Designer-2.11.x-MCP-InstallerV4.1-Revision-Notes--And-SHA256-Hashes.txt",
    "DoMore-Designer-2.11.x-MCP-InstallerV4.0.cmd",
    "DoMore-Designer-2.11.x-MCP-InstallerV4.0-Revision-Notes--And-SHA256-Hashes.txt",
}

CRLF_SUFFIXES = {".bat", ".cmd", ".ps1", ".txt"}

INCLUDE_FILES = [
    "INSTALL.bat",
    "START_HERE.txt",
    "README.md",
    "CHANGELOG.md",
    "LICENSE",
    "pyproject.toml",
    "install_windows.ps1",
    "start_server.bat",
    "start_http_bridge.ps1",
]
INCLUDE_DIRS = ["src", "configs", "scripts", "tests"]
EXCLUDED_NAMES = {"__pycache__", ".pytest_cache", ".ruff_cache", ".venv", "dist", "build"}


def _should_exclude(path: Path) -> bool:
    for part in path.parts:
        if part in EXCLUDED_NAMES or part.endswith(".egg-info"):
            return True
    return path.suffix in {".pyc", ".pyo"}


def _normalize_bytes(path: Path) -> bytes:
    raw = path.read_bytes()
    if path.suffix.lower() in CRLF_SUFFIXES:
        text = raw.decode("utf-8")
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
        return text.encode("utf-8")
    return raw


def _collect_release_files(repo_root: Path, wheels_dir: Path | None = None) -> list[tuple[Path, str]]:
    files: list[tuple[Path, str]] = []
    for rel in INCLUDE_FILES:
        p = repo_root / rel
        if not p.is_file():
            raise FileNotFoundError(f"Required release file missing: {p}")
        files.append((p, rel))

    for dname in INCLUDE_DIRS:
        dpath = repo_root / dname
        if not dpath.is_dir():
            continue
        for child in sorted(dpath.rglob("*")):
            if child.is_file() and not _should_exclude(child.relative_to(repo_root)):
                files.append((child, child.relative_to(repo_root).as_posix()))

    if wheels_dir and wheels_dir.is_dir():
        for whl in sorted(wheels_dir.glob("*.whl")):
            files.append((whl, f"wheels/{whl.name}"))

    return files


def build_zip_payload_bytes(
    repo_root: Path,
    *,
    wheels_dir: Path | None = None,
) -> tuple[bytes, str, list[str]]:
    """Build deterministic in-memory ZIP payload (no standalone .zip written to disk)."""
    entries = _collect_release_files(repo_root, wheels_dir=wheels_dir)
    archived_names: list[str] = []
    buf = io.BytesIO()

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for src_path, arcname in entries:
            data = _normalize_bytes(src_path)
            zi = zipfile.ZipInfo(arcname, date_time=(2026, 12, 28, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            zf.writestr(zi, data)
            archived_names.append(arcname)

    zip_bytes = buf.getvalue()
    sha256_hex = hashlib.sha256(zip_bytes).hexdigest()
    return zip_bytes, sha256_hex, archived_names


def build_single_file_cmd_from_bytes(
    zip_bytes: bytes,
    zip_sha256: str,
    output_cmd: Path,
) -> tuple[Path, str]:
    """Generate a single-file self-extracting Windows 11 .cmd installer embedding zip_bytes."""
    actual_sha = hashlib.sha256(zip_bytes).hexdigest()
    if actual_sha != zip_sha256:
        raise ValueError(f"Payload SHA-256 mismatch: {actual_sha} != {zip_sha256}")

    b64_payload = base64.b64encode(zip_bytes).decode("ascii")
    wrapped_b64 = "\r\n".join(textwrap.wrap(b64_payload, 76))

    # Split marker strings so exact markers appear ONLY once at the payload section
    ps_begin_expr = f"'{PAYLOAD_BEGIN[:16]}' + '{PAYLOAD_BEGIN[16:]}'"
    ps_end_expr = f"'{PAYLOAD_END[:16]}' + '{PAYLOAD_END[16:]}'"

    ps_extract_cmd = (
        "$ErrorActionPreference='Stop';"
        "Add-Type -AssemblyName System.IO.Compression.FileSystem;"
        "$self=$env:DOMORE_BRX_SELF_FILE;"
        "$exp=$env:DOMORE_BRX_EXPECTED_SHA256;"
        "$stage=Join-Path $env:TEMP ('DoMoreBRXMCP_Stage_' + $PID);"
        "[void](New-Item -ItemType Directory -Force -Path $stage);"
        "try{"
        f"Write-Host 'Extracting Do-more Designer 2.11.2 BRX MCP Installer ({RELEASE_VERSION})...' -ForegroundColor Cyan;"
        "$lines=[System.IO.File]::ReadAllLines($self);"
        "$in=$false;"
        "$sb=New-Object System.Text.StringBuilder;"
        f"$mBegin={ps_begin_expr};"
        f"$mEnd={ps_end_expr};"
        "foreach($l in $lines){"
        "if($l -eq $mBegin){$in=$true;continue}"
        "if($l -eq $mEnd){break}"
        "if($in){[void]$sb.Append($l)}"
        "}"
        "$bytes=[System.Convert]::FromBase64String($sb.ToString());"
        "$sha=[System.Security.Cryptography.SHA256]::Create();"
        "$hash=([System.BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-','').ToLower();"
        "$sha.Dispose();"
        "if($hash -ne $exp){throw ('Installer integrity check failed! Expected ' + $exp + ', got ' + $hash)}"
        "$zipPath=Join-Path $stage 'payload.zip';"
        "$srcDir=Join-Path $stage 'bundle';"
        "[System.IO.File]::WriteAllBytes($zipPath,$bytes);"
        "[System.IO.Compression.ZipFile]::ExtractToDirectory($zipPath,$srcDir);"
        "$installer=Join-Path $srcDir 'scripts\\SmartInstaller.ps1';"
        "try{Unblock-File -Path $installer -ErrorAction SilentlyContinue}catch{};"
        "& $installer -SourceRoot $srcDir;"
        "exit $LASTEXITCODE"
        "}finally{"
        "Remove-Item -Path $stage -Recurse -Force -ErrorAction SilentlyContinue"
        "}"
    )

    header_lines = [
        "@echo off",
        f"title Do-more Designer 2.11.2 & BRX PLC MCP Server - Installer {RELEASE_VERSION}",
        "setlocal EnableExtensions",
        'set "DOMORE_BRX_SELF_FILE=%~f0"',
        f'set "DOMORE_BRX_EXPECTED_SHA256={zip_sha256}"',
        "echo.",
        f"echo Do-more Designer 2.11.2 ^& BRX PLC MCP Server - Installer {RELEASE_VERSION}",
        "echo Verifying package integrity and starting 6-stage Smart Installer...",
        "echo.",
        f'powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "{ps_extract_cmd}"',
        'set "DOMORE_BRX_EXIT=%ERRORLEVEL%"',
        "echo.",
        'if "%DOMORE_BRX_EXIT%"=="0" (',
        "    echo Installation finished. Press any key to close this window...",
        ") else (",
        "    echo Installer exited with code %DOMORE_BRX_EXIT%. Review messages above, then press any key to close...",
        ")",
        "pause >nul",
        "exit /b %DOMORE_BRX_EXIT%",
        "",
        PAYLOAD_BEGIN,
    ]

    full_text = "\r\n".join(header_lines) + "\r\n" + wrapped_b64 + "\r\n" + PAYLOAD_END + "\r\n"
    full_bytes = full_text.encode("ascii")
    output_cmd.parent.mkdir(parents=True, exist_ok=True)
    output_cmd.write_bytes(full_bytes)
    cmd_sha = hashlib.sha256(full_bytes).hexdigest()
    return output_cmd, cmd_sha


def format_revision_notes_and_hashes(
    *,
    cmd_sha256: str,
    cmd_size_bytes: int,
    payload_sha256: str,
    payload_size_bytes: int,
    bundled_file_count: int,
) -> str:
    lines = [
        "================================================================================",
        "DO-MORE DESIGNER 2.11.2 & BRX PLC MCP SERVER (WINDOWS 11)",
        f"INSTALLER {RELEASE_VERSION} -- REVISION NOTES & SHA-256 HASHES",
        "================================================================================",
        "Release Date      : 2026-12-29",
        f"Current Version   : {RELEASE_VERSION} (Package v{PACKAGE_VERSION} -- 92 Tools, 7 KBs, 7 Resources, 4 Prompts)",
        f"Installer File    : {SINGLE_FILE_FILENAME}",
        "Privilege Model   : Standard User (Medium Integrity / Zero UAC Elevation Required)",
        "Target Platform   : Windows 11 (64-bit) + AutomationDirect Do-more Designer 2.11.2",
        "Upgrade Behavior  : Automatically detects & upgrades existing %LOCALAPPDATA%\\DoMore-Designer-MCP",
        "                    and safely merges 'domore-designer-brx' (HTTP port 8765) alongside EA7 & EA9",
        "================================================================================",
        "",
        f"CURRENT RELEASE ({RELEASE_VERSION}) SHA-256 CHECKSUMS",
        "----------------------------------------",
        f"{cmd_sha256}  {SINGLE_FILE_FILENAME}",
        f"  File Size                  : {cmd_size_bytes:,} bytes",
        f"  Embedded Payload SHA-256   : {payload_sha256}",
        f"  Embedded Payload Size      : {payload_size_bytes:,} bytes ({bundled_file_count} bundled files)",
        "",
        "Windows PowerShell Verification Command:",
        f"  Get-FileHash .\\{SINGLE_FILE_FILENAME} -Algorithm SHA256",
        "",
        "--------------------------------------------------------------------------------",
        "VERSION 5.2 (2026-12-29) -- Live-Verification Patches 1-7 (Plane 4 MQTT/Sparkplug B, Safety, Actions)",
        "--------------------------------------------------------------------------------",
        "File Names & SHA-256 Hashes:",
        f"  * {SINGLE_FILE_FILENAME} ({cmd_size_bytes:,} bytes)",
        f"      SHA-256          : {cmd_sha256}",
        f"      Embedded Payload : {payload_sha256}",
        f"  * {REVISION_NOTES_FILENAME}",
        "  * Standalone .zip    : Retired (single-file .cmd only)",
        "",
        "Changes in V5.2 (fixes from the V5.1 zero-touch live verification pass):",
        "  1. plc_mqtt_sparkplug_harness: listen with group_id+node_id now subscribes to the",
        "     valid filter spBv1.0/<group>/+/<node>/# (V5.1 built spBv1.0/<g>/#/<n> -> rejected);",
        "     unknown actions and send_ncmd without group/node are rejected; subscribe rc checked.",
        "  2. Built-in Sparkplug B protobuf codec (no new dependencies): NBIRTH/NDATA/DDATA/NCMD",
        "     payloads decoded into decoded_metrics; send_ncmd dict payloads encoded as protobuf.",
        "  3. SafetyManager.is_simulator_target() parses URL / host:port targets, so",
        "     opc.tcp://127.0.0.1:4840 / localhost:502 are treated as simulator targets.",
        "  4. Unknown actions now return ok=False instead of silently falling back:",
        "     dmd_search_replace_and_xref, dmd_monitor_and_autotune_pid,",
        "     dmd_read_protocol_and_scanner_monitors, dmd_configure_tdo_and_camming,",
        "     dmd_control_blocks_and_stages_online, dmd_control_simulator.",
        "  5. dmd_control_simulator accepts documented 'snapshot'/'restore' aliases.",
        "  6. MCP initialize serverInfo.version reports the package version (was SDK 1.30.0).",
        "  7. Hermetic test suite: tests/fixtures/test_EXPORT_DMD.txt fallback, Windows-only",
        "     tests skip cleanly, new tests/test_v52_regressions.py (incl. live MQTT round-trip).",
        "",
        "--------------------------------------------------------------------------------",
        "VERSION 5.1 (2026-12-28) -- Zero-Touch Patches 1-7 across All 4 Control Planes",
        "--------------------------------------------------------------------------------",
        "  * DoMore-Designer-2.11.x-MCP-InstallerV5.1.cmd (272,751 bytes)",
        "      SHA-256          : 089e313f3e15d6f092fe7d489a6aebbffaf2ccde03072e329aa3acc63946d2d2",
        "      Embedded Payload : dd369f61f40b61f498a2e7b9632bbd2c81895290011950eca6260ba269c4dcb7",
        "Changes in V5.1 (Zero-Touch Hardening across 92 Tools, 7 Resources, 4 Prompts):",
        "  1. Renamed 9 tools exceeding 40 characters so all 92 tools satisfy Antigravity",
        "     64-char host function limit (mcp_domore-designer-brx_<tool_name> <= 64).",
        "  2. Added dynamic DoMoreController.resolve_active_plc_target() enforcing",
        "     confirm_live_plc=True on non-simulator targets while allowing zero-touch MySim.",
        "  3. Fixed #BEGIN UDT_CONFIG 6-column grammar (PrgExtDm.dll :: ExportStruct.cpp)",
        "     in patch_project_export and validate_mnemonics.",
        "  4. Fixed VirtualStore DmDesigner2_11.INI parser (strict=False, '=' delimiter,",
        "     line-level patching), AST replace disk persistence, and Plane 1 UDT/IIoT apply.",
        "  5. Hardened Windows 11 24H2 file dialogs, create/open/save_as/import lifecycle,",
        "     Plane 2 SystemConfigDriver & dialog drivers, Plane 3 online connect/debug/views,",
        "     asyncua 3.x OPC UA NodeId/DataValue read/write, and live DmSim I/O + PID control.",
        "",
        "--------------------------------------------------------------------------------",
        "PRIOR RELEASE SHA-256 ARCHIVE (V5.1 -> V1.0)",
        "--------------------------------------------------------------------------------",
        "  * V5.1 (2026-12-28) DoMore-Designer-2.11.x-MCP-InstallerV5.1.cmd",
        "      SHA-256 : 089e313f3e15d6f092fe7d489a6aebbffaf2ccde03072e329aa3acc63946d2d2",
        "  * V5.0 (2026-12-28) DoMore-Designer-2.11.x-MCP-InstallerV5.0.cmd",
        "      SHA-256 : 2cde2836b13edbcb0421a1eac5bc74405f5c6f2fae525309b913b936bf6dbebe",
        "  * V4.3 (2026-12-25) DoMore-Designer-2.11.x-MCP-InstallerV4.3.cmd",
        "      SHA-256 : 39dc7d099281dbcc77101eeac94c9b3f0e7b51433a45ed6a621d4453b58fb289",
        "  * V4.2 (2026-12-25) DoMore-Designer-2.11.x-MCP-InstallerV4.2.cmd",
        "      SHA-256 : ed26ea6d376c7f4f71fe8ccb43f0565304546f51dbbfe31da80a2e6d70ec070c",
        "  * V4.1 (2026-12-25) DoMore-Designer-2.11.x-MCP-InstallerV4.1.cmd",
        "      SHA-256 : d6a4a799326d53d51e08d3fa7df0ff2020acc1f87a05904cc4187172ceb0b7bb",
        "  * V4.0 (2026-12-25) DoMore-Designer-2.11.x-MCP-InstallerV4.0.cmd",
        "      SHA-256 : e93dbd3bcc1b26bbe81b8b4ce8332432a0787d5d1c7e34891ca1b171639998cc",
        "  * V3.0 (2026-12-25) DoMore-Designer-2.11.x-MCP-Installer.cmd",
        "      SHA-256 : 6cc41d93fbb424ff27af4f78630fb3335e599015c29b99b720e5f438e535a743",
        "  * V2.0 (2026-12-25) DoMore-Designer-2.11.x-MCP-Installer.cmd",
        "      SHA-256 : ca47f35a9941d0f58b604f0b11f871642825b2147b0df2d25069a6d49c55638b",
        "",
    ]
    return "\r\n".join(lines)


def build_all(
    repo_root: Path,
    dist_dir: Path | None = None,
    *,
    wheels_dir: Path | None = None,
) -> dict[str, object]:
    out_dir = dist_dir or (repo_root / "dist")
    out_dir.mkdir(parents=True, exist_ok=True)
    for legacy_name in LEGACY_DIST_FILENAMES:
        lp = out_dir / legacy_name
        if lp.is_file():
            lp.unlink()
    for stale_zip in out_dir.glob("*.zip"):
        stale_zip.unlink()

    zip_bytes, payload_sha, entries = build_zip_payload_bytes(repo_root, wheels_dir=wheels_dir)
    cmd_path, cmd_sha = build_single_file_cmd_from_bytes(
        zip_bytes, payload_sha, out_dir / SINGLE_FILE_FILENAME
    )
    notes_path = out_dir / REVISION_NOTES_FILENAME
    notes_text = format_revision_notes_and_hashes(
        cmd_sha256=cmd_sha,
        cmd_size_bytes=cmd_path.stat().st_size,
        payload_sha256=payload_sha,
        payload_size_bytes=len(zip_bytes),
        bundled_file_count=len(entries),
    )
    notes_path.write_bytes(notes_text.encode("ascii"))

    return {
        "version": RELEASE_VERSION,
        "dist_dir": str(out_dir),
        "single_file_installer": {
            "path": str(cmd_path),
            "size_bytes": cmd_path.stat().st_size,
            "sha256": cmd_sha,
            "embedded_payload_sha256": payload_sha,
            "embedded_payload_size_bytes": len(zip_bytes),
            "file_count": len(entries),
        },
        "revision_notes_and_hashes_file": str(notes_path),
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Build Windows 11 single-file V5.0 installer and revision/SHA-256 history for Do-more 2.11 BRX MCP."
    )
    parser.add_argument("--repo-root", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--dist-dir", default=None)
    parser.add_argument("--wheels-dir", default=None)
    args = parser.parse_args(argv)
    result = build_all(
        Path(args.repo_root),
        Path(args.dist_dir) if args.dist_dir else None,
        wheels_dir=Path(args.wheels_dir) if args.wheels_dir else None,
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
