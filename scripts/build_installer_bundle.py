"""Build self-contained Windows 11 V4.3 single-file installer and revision/SHA-256 history into dist/.

Produces:
  1. dist/DoMore-Designer-2.11.x-MCP-InstallerV4.3.cmd
     Single-file self-extracting Windows 11 installer (pure ASCII + CRLF,
     SHA-256 verified embedded payload, launches scripts/SmartInstaller.ps1 directly).
  2. dist/DoMore-Designer-2.11.x-MCP-InstallerV4.3-Revision-Notes--And-SHA256-Hashes.txt
     Complete V4.3..V1.0 revision notes history, historical filenames, and SHA-256 hashes.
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

RELEASE_VERSION = "V4.3"
PAYLOAD_BEGIN = ":::DMD_PAYLOAD_ZIP_BEGIN:::"
PAYLOAD_END = ":::DMD_PAYLOAD_ZIP_END:::"

SINGLE_FILE_FILENAME = f"DoMore-Designer-2.11.x-MCP-Installer{RELEASE_VERSION}.cmd"
REVISION_NOTES_FILENAME = (
    f"DoMore-Designer-2.11.x-MCP-Installer{RELEASE_VERSION}-Revision-Notes--And-SHA256-Hashes.txt"
)

# Legacy dist filenames removed automatically so dist/ stays clean (no standalone .zip)
LEGACY_DIST_FILENAMES = {
    "DoMore-Designer-2.11.x-MCP-InstallerV4.2.cmd",
    "DoMore-Designer-2.11.x-MCP-InstallerV4.2-Revision-Notes--And-SHA256-Hashes.txt",
    "DoMore-Designer-2.11.x-MCP-InstallerV4.1.cmd",
    "DoMore-Designer-2.11.x-MCP-InstallerV4.1-Revision-Notes--And-SHA256-Hashes.txt",
    "DoMore-Designer-2.11.x-MCP-InstallerV4.0.cmd",
    "DoMore-Designer-2.11.x-MCP-InstallerV4.0-Revision-Notes--And-SHA256-Hashes.txt",
    "DoMore-Designer-2.11.x-MCP-Installer.cmd",
    "DoMore-Designer-2.11.x-MCP-Installer.zip",
    "DoMore-Designer-2.11.x-MCP-Installer-SHA256-Hashes.txt",
    "DoMore-Designer-2.11.1-MCP-Smart-Installer.cmd",
    "DoMore-Designer-2.11.1-MCP-Win11-Installer.zip",
    "SHA256SUMS.txt",
}

# Files that MUST have Windows CRLF (\r\n) line endings inside the bundle
CRLF_SUFFIXES = {".bat", ".cmd", ".ps1", ".txt"}

# Explicit allowlist of top-level files and directories to bundle cleanly
INCLUDE_FILES = [
    "INSTALL.bat",
    "START_HERE.txt",
    "README.md",
    "pyproject.toml",
    "install_windows.ps1",
    "start_server.bat",
    "start_http_bridge.ps1",
]
INCLUDE_DIRS = [
    "src",
    "configs",
    "scripts",
    "tests",
]

EXCLUDED_NAMES = {
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "dist",
    "build",
}


def _should_exclude(path: Path) -> bool:
    for part in path.parts:
        if part in EXCLUDED_NAMES or part.endswith(".egg-info"):
            return True
    if path.suffix in {".pyc", ".pyo"}:
        return True
    return False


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
                arcname = child.relative_to(repo_root).as_posix()
                files.append((child, arcname))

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
            zi = zipfile.ZipInfo(arcname, date_time=(2026, 12, 25, 0, 0, 0))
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

    # Split marker strings inside PS command so exact markers appear ONLY once at the payload section
    ps_begin_expr = f"'{PAYLOAD_BEGIN[:14]}' + '{PAYLOAD_BEGIN[14:]}'"
    ps_end_expr = f"'{PAYLOAD_END[:14]}' + '{PAYLOAD_END[14:]}'"

    # Inline PowerShell 5.1 & 7+ extractor: zero double quotes, zero '%', zero pipes, pure ASCII.
    ps_extract_cmd = (
        "$ErrorActionPreference='Stop';"
        "Add-Type -AssemblyName System.IO.Compression.FileSystem;"
        "$self=$env:DMD_SELF_FILE;"
        "$exp=$env:DMD_EXPECTED_SHA256;"
        "$stage=Join-Path $env:TEMP ('DoMoreMCP_Stage_' + $PID);"
        "[void](New-Item -ItemType Directory -Force -Path $stage);"
        "try{"
        f"Write-Host 'Extracting Do-more Designer 2.11.x MCP Installer ({RELEASE_VERSION})...' -ForegroundColor Cyan;"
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
        f"title Do-more Designer 2.11.x ^& BRX PLC MCP Server - Installer {RELEASE_VERSION}",
        "setlocal EnableExtensions",
        'set "DMD_SELF_FILE=%~f0"',
        f'set "DMD_EXPECTED_SHA256={zip_sha256}"',
        "echo.",
        f"echo Do-more Designer 2.11.x ^& BRX PLC MCP Server - Installer {RELEASE_VERSION}",
        "echo Verifying package integrity and starting installer...",
        "echo.",
        f'powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "{ps_extract_cmd}"',
        'set "DMD_EXIT=%ERRORLEVEL%"',
        "echo.",
        'if "%DMD_EXIT%"=="0" (',
        "    echo Installation finished. Press any key to close this window...",
        ") else (",
        "    echo Installer exited with code %DMD_EXIT%. Review messages above, then press any key to close...",
        ")",
        "pause >nul",
        "exit /b %DMD_EXIT%",
        "",
        PAYLOAD_BEGIN,
    ]

    full_text = "\r\n".join(header_lines) + "\r\n" + wrapped_b64 + "\r\n" + PAYLOAD_END + "\r\n"
    # Verify strict ASCII so Windows PowerShell 5.1 and cmd.exe never hit codepage surprises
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
    """Build pure-ASCII CRLF revision notes & complete V4.3..V1.0 SHA-256 hash history."""
    lines = [
        "================================================================================",
        "DO-MORE DESIGNER 2.11.x & BRX PLC MCP SERVER (WINDOWS 11)",
        "INSTALLER V4.3 -- REVISION NOTES HISTORY & SHA-256 HASHES",
        "================================================================================",
        "Release Date      : 2026-12-25",
        f"Current Version   : {RELEASE_VERSION} (Package v4.3.0 -- 47 Tools, 4 Resources, 3 Prompts)",
        f"Installer File    : {SINGLE_FILE_FILENAME}",
        "Privilege Model   : Standard User (Medium Integrity / Zero UAC Elevation Required)",
        "Target Platform   : Windows 11 (64-bit) + AutomationDirect Do-more Designer 2.11.x",
        "================================================================================",
        "",
        "CURRENT RELEASE (V4.3) SHA-256 CHECKSUMS",
        "----------------------------------------",
        f"{cmd_sha256}  {SINGLE_FILE_FILENAME}",
        f"  File Size                  : {cmd_size_bytes:,} bytes",
        f"  Embedded Payload SHA-256   : {payload_sha256}",
        f"  Embedded Payload Size      : {payload_size_bytes:,} bytes ({bundled_file_count} bundled files)",
        "",
        "Windows PowerShell Verification Command:",
        f"  Get-FileHash .\\{SINGLE_FILE_FILENAME} -Algorithm SHA256",
        "",
        "Packaging Note (V4.0+):",
        "  Starting in V4.0, the separate .zip archive is no longer generated because the",
        f"  single-file self-extracting installer ({SINGLE_FILE_FILENAME})",
        "  already embeds and SHA-256 verifies the complete archive automatically.",
        "",
        "================================================================================",
        "COMPLETE REVISION HISTORY & PRIOR VERSION SHA-256 HASHES (V4.3 -> V1.0)",
        "================================================================================",
        "",
        "--------------------------------------------------------------------------------",
        "VERSION 4.3 (2026-12-25) -- Fix 'Import Successful' -> Save As Handoff",
        "--------------------------------------------------------------------------------",
        "File Names & SHA-256 Hashes:",
        f"  * {SINGLE_FILE_FILENAME} ({cmd_size_bytes:,} bytes)",
        f"      SHA-256          : {cmd_sha256}",
        f"      Embedded Payload : {payload_sha256}",
        f"  * {REVISION_NOTES_FILENAME}",
        "  * Standalone .zip    : Retired (single-file .cmd only)",
        "",
        "Changes in V4.3:",
        "  1. Clean 'Import Successful' Dismissal Before Program Check & Save As:",
        "     - Increased large-project import progress budget to 60s and added a quiet",
        "       post-progress settle window so 'Import Successful' is always caught and",
        "       dismissed ('OK') until main.is_enabled == True.",
        "     - Added _dismiss_import_completion_modals() and explicit non-Save-dialog",
        "       guarding in _save_project_as_if_prompted() so 'Import Successful' can",
        "       never be passed into _complete_file_dialog().",
        "  2. Immediate File-Dialog Closure Recognition (_is_same_file_dialog_open):",
        "     - Treated the file dialog as closed immediately whenever active_dialog",
        "       transitions to 'Importing...', 'Import Successful', 'Import Error',",
        "       'Confirm Save As', or 'File Properties'.",
        "",
        "--------------------------------------------------------------------------------",
        "VERSION 4.2 (2026-12-25) -- Fix ComboBox 'DropDown' Open-Button Collision",
        "--------------------------------------------------------------------------------",
        "File Names & SHA-256 Hashes:",
        "  * DoMore-Designer-2.11.x-MCP-InstallerV4.2.cmd (243,359 bytes)",
        "      SHA-256          : ed26ea6d376c7f4f71fe8ccb43f0565304546f51dbbfe31da80a2e6d70ec070c",
        "      Embedded Payload : db29995dc10d4cbdb77e1e4d7c502efb0660db995aad26f813006c040a912f56",
        "  * DoMore-Designer-2.11.x-MCP-InstallerV4.2-Revision-Notes--And-SHA256-Hashes.txt",
        "  * Standalone .zip    : Retired (single-file .cmd only)",
        "",
        "Changes in V4.2:",
        "  1. Exclude Win32 ComboBox 'DropDown' Arrows Named 'Open' (_resolve_control):",
        "     - In Windows 11 UIA, all three ComboBox dropdown arrows inside 'Import",
        "       Project' expose control_type='Button', name='Open', automation_id='DropDown'",
        "       ahead of the real Open button (automation_id='1', class_name='Button').",
        "     - Excluded automation_id='DropDown' from generic Button lookups so a",
        "       ComboBox arrow is never clicked instead of the dialog's confirm button.",
        "  2. Prioritize Win32 IDOK (automation_id='1', class_name='Button') First:",
        "     - Updated _try_click_file_dialog_submit() to click automation_id='1'",
        "       (Button/SplitButton) FIRST on Open and Save As dialogs, and updated",
        "       file-name Edit read-back validation to accept either full path or basename.",
        "",
        "--------------------------------------------------------------------------------",
        "VERSION 4.1 (2026-12-25) -- Final dmd_import_project File-Dialog & Disk Guard",
        "--------------------------------------------------------------------------------",
        "File Names & SHA-256 Hashes:",
        "  * DoMore-Designer-2.11.x-MCP-InstallerV4.1.cmd (241,467 bytes)",
        "      SHA-256          : d6a4a799326d53d51e08d3fa7df0ff2020acc1f87a05904cc4187172ceb0b7bb",
        "      Embedded Payload : 4a180ca33cc850dfce5b75b05c207dc88a7f3b6c96d3126b313a64190497d22d",
        "  * DoMore-Designer-2.11.x-MCP-InstallerV4.1-Revision-Notes--And-SHA256-Hashes.txt",
        "  * Standalone .zip    : Retired (single-file .cmd only)",
        "",
        "Changes in V4.1:",
        "  1. Hosted Windows 11 'Import Project' Open Dialog Submission (_complete_file_dialog):",
        "     - Bound UIA directly via IUIAutomation::ElementFromHandle (_uia_window_wrapper)",
        "       so hosted depth-1 Windows 11 Common Item '#32770' file dialogs resolve",
        "       controls directly without top-level-only lookup misses.",
        "     - Prioritized ComboBoxEx32 Edit automation_id='1148' ('File name:') on Open",
        "       dialogs (vs automation_id='1001' on Save As), verified read-back text,",
        "       committed ValuePattern text via real '{END}{SPACE}{BACKSPACE}' keystrokes,",
        "       supported both Button and SplitButton ('Open', automation_id='1'), and",
        "       verified file-dialog closure (with '{END}{ENTER}' and Alt+O/Alt+S fallbacks).",
        "  2. Positive Post-Import Transition Proof (dmd_import_project):",
        "     - Prevented 'Import Project' itself from ever being treated as a post-import",
        "       completion modal (and removed titlebar 'Close' from generic modal clicks).",
        "     - Required positive proof of import ('Importing...' / 'Import Successful'",
        "       modal or window title transition to UNTITLED) before running Program Check",
        "       or Save As, eliminating false positives against a previously open project.",
        "  3. Verified Save-Project-As & On-Disk .dmd Verification:",
        "     - Used 'File -> Save Project As' whenever the imported project is not UNTITLED.",
        "     - Recorded pre-save (exists, mtime, size, SHA-256) of target_dmd_path and",
        "       verified post-save disk modification and size >= 512 bytes before reporting",
        "       ok=True / saved_dmd_path.",
        "  4. Installer Stage 6 Polish:",
        "     - Filtered DmDesigner.exe process check to require a visible MainWindowHandle",
        "       so background hidden processes do not trigger the live UIA calibration prompt.",
        "",
        "--------------------------------------------------------------------------------",
        "VERSION 4.0 (2026-12-25) -- Round 3 Fit & Finish Polish & Single-File Release",
        "--------------------------------------------------------------------------------",
        "File Names & SHA-256 Hashes:",
        "  * DoMore-Designer-2.11.x-MCP-InstallerV4.0.cmd (233,351 bytes)",
        "      SHA-256          : e93dbd3bcc1b26bbe81b8b4ce8332432a0787d5d1c7e34891ca1b171639998cc",
        "      Embedded Payload : bb56c8782df0b6bc6f73a17ade4be49bcc7a451e044f779fa62c4e0347e6513f",
        "  * DoMore-Designer-2.11.x-MCP-InstallerV4.0-Revision-Notes--And-SHA256-Hashes.txt",
        "  * Standalone .zip    : Retired in V4.0 (single-file .cmd only)",
        "",
        "Changes in V4.0:",
        "  1. 250% HiDPI Codejock XTPPopupBar Menu Fix (dmd_import_project / Export):",
        "     - Ranked matching MenuItem controls by XTPPopupBar bounds containment and",
        "       physical pixel area (width * height) descending so Codejock's 96-DPI",
        "       logical ghost subtree is never clicked on 4K 250% Per-Monitor-V2 displays.",
        "     - Normalized '&' mnemonics, tab-delimited hotkeys ('\\tCtrl+O'), and",
        "       trailing ellipses ('Project...') with 220ms hover-first flyout opening.",
        "  2. Zero-Warning 'Program Check PASSED' Modal Handling (dmd_accept_and_check):",
        "     - Detected and dismissed Do-more Designer's modal '#32770' dialog titled",
        "       'Program Check PASSED' ('Program Check found no rule violations') when a",
        "       build has 0 Errors and 0 Warnings (where Designer leaves the Output",
        "       Window closed), returning passed=True (no_rule_violations_modal=True)",
        "       and proceeding cleanly with save_after=True.",
        "  3. Post-Save-As 'File Properties - <Name>.dmd' & Large-Import Progress Handling:",
        "     - Completed the full Windows 11 Save-As modal sequence:",
        "       Save As (auto_id='1001') -> 'Confirm Save As' (Yes) ->",
        "       'File Properties - <Name>.dmd' (OK) so .dmd and *_EXPORT_DMD.txt flush",
        "       atomically with the main IDE frame re-enabled.",
        "     - Waited gracefully through 'Importing C:\\...' progress dialogs on 1,000+",
        "       rung imports before clicking 'OK' on 'Import Successful'.",
        "  4. Windows 11 Hosted Common Item Dialogs & Nested Modals (get_active_dialog):",
        "     - Matched visible '#32770' dialogs by PID/owner without requiring direct",
        "       main_hwnd ownership, prioritized enabled leaf child modals ('Import",
        "       Successful', 'Confirm Save As') over parent/progress dialogs, and added",
        "       depth-1 UIA child Window fallback when main is disabled so hosted",
        "       'Save As' / 'Import Project' / 'Open' dialogs always report cleanly.",
        "  5. Sub-50ms dmd_get_state() When Output Window Pane Is Closed:",
        "     - Replaced full-IDE UIA descendants() scans with Win32 EnumChildWindows +",
        "       shallow DockingPane BFS (skipping MDIClient ladder cells and ToolBars)",
        "       and read-only auto_show=False in dmd_get_state(), cutting hidden-pane",
        "       state checks from 14s-22s to <50ms.",
        "  6. Automatic #BEGIN MEM_CONFIG Heap Validation (dmd_validate_mnemonics):",
        "     - Confirmed automatic custom PROGRAM/TASK heap-item validation whenever",
        "       #BEGIN MEM_CONFIG or #BEGIN SYS_CONFIG is present (require_mem_config=None),",
        "       accepted 2+ column heap entries, and added mem_config_checked to output.",
        "",
        "--------------------------------------------------------------------------------",
        "VERSION 3.0 (2026-12-25) -- Round 2 Live Retest Stability & WOW64 Crash Fixes",
        "--------------------------------------------------------------------------------",
        "File Names & SHA-256 Hashes:",
        "  * DoMore-Designer-2.11.x-MCP-Installer.cmd (218,346 bytes)",
        "      SHA-256 : 6cc41d93fbb424ff27af4f78630fb3335e599015c29b99b720e5f438e535a743",
        "  * DoMore-Designer-2.11.x-MCP-Installer.zip (157,976 bytes -- standalone & embedded)",
        "      SHA-256 : 514d4c7588a3fe6e1069f3255cba5b2764a39cf8658f3bc094abdf0326aac83d",
        "  * Checksums File : DoMore-Designer-2.11.x-MCP-Installer-SHA256-Hashes.txt",
        "  * Intermediate Build V3.0-rc1 (prior to SmartInstaller.ps1 VirtualStore INI sync):",
        "      DoMore-Designer-2.11.x-MCP-Installer.cmd :",
        "        c39d10bf481aa41054974cd56abd00b9d3dcc6661e7338709131cb6bd77eb842",
        "      DoMore-Designer-2.11.x-MCP-Installer.zip :",
        "        9f86dc493092058b0a6f3872448dd091e188dcbc441b94e4b779818501808dfd",
        "",
        "Changes in V3.0:",
        "  1. Fixed 32-bit DmDesigner.exe crash and MCP deadlock in dmd_accept_and_check /",
        "     dmd_read_output_window by switching Output Window scraping to pure UIA-first",
        "     (_extract_uia_list_rows + 0/0/0 filter short-circuit), isolating private",
        "     WinDLL('user32')/WinDLL('kernel32') handles, replacing all SendMessageW",
        "     calls with SendMessageTimeoutW (SMTO_ABORTIFHUNG), and bounding WOW64",
        "     VirtualAllocEx buffers below 0x7FFF0000.",
        "  2. Added post-load late 'Tip of the Day' dismissal, pre-flight modal guards",
        "     (_ensure_ide_unblocked), strict pane_found=True validation, and expanded",
        "     Windows 11 DmDesigner2_11.ini discovery (ProgramData, AppData, VirtualStore).",
        "  3. Updated dmd_open_project to reuse an existing DmDesigner.exe PID via Ctrl+O",
        "     instead of spawning duplicate Designer processes.",
        "  4. Filtered hidden/0x0 'Internet Explorer_Hidden' windows in find_designer_window()",
        "     and fixed Designer 2.11.2 title parsing ('Do-more Designer 2.11.2 - <Name> - [$Main]'),",
        "     unlocking <1s Ctrl+S -> *_EXPORT_DMD.txt AutoSaveExport.",
        "  5. Fixed tab-delimited 'PLC\\t<Model>' export header parsing and populated",
        "     cpu_model, rung_count, and comment_count (even when include_rungs=False).",
        "",
        "--------------------------------------------------------------------------------",
        "VERSION 2.0 (2026-12-25) -- Round 1 Architectural, HiDPI & Compiler Upgrade",
        "--------------------------------------------------------------------------------",
        "File Names & SHA-256 Hashes:",
        "  * DoMore-Designer-2.11.x-MCP-Installer.cmd (209,220 bytes)",
        "      SHA-256 : ca47f35a9941d0f58b604f0b11f871642825b2147b0df2d25069a6d49c55638b",
        "  * DoMore-Designer-2.11.x-MCP-Installer.zip (151,306 bytes -- standalone & embedded)",
        "      SHA-256 : 6c937c288a50094315dfab66ee6bfac925beaa72b6987a21f8ae05d6eb8d4653",
        "  * Checksums File : DoMore-Designer-2.11.x-MCP-Installer-SHA256-Hashes.txt",
        "",
        "Changes in V2.0:",
        "  1. Windows 11 4K @ 250% HiDPI UIA/Win32 Engine (P0-1..P0-6): Per-Monitor-V2 DPI",
        "     awareness, Afx:* main-frame vs #32770 modal separation, automatic main-frame",
        "     maximization, Codejock XTPToolBar/XTPPopupBar & Win32 #32768 context-menu",
        "     navigation, physical screen-center mouse clicks (eliminating COM -2147220991),",
        "     Win32 ComboBox CBN_SELCHANGE, and Win11 automation_id='1001' file dialogs.",
        "  2. Do-more 2.11.x KBDmR Compiler Parity & BRX Hardware Catalog (P1-1..P1-7):",
        "     Rejected DirectSOFT 'INV' (use 'NOT'), enforced strict element cast grammar",
        "     (:S, :UB0, :UW0, etc.), V-only 0..63 array subscripts without whitespace,",
        "     STREAMIN hex-length rejection, quoted #BEGIN COMMENT / FMT_COMMENT,",
        "     #BEGIN MEM_CONFIG heap items, multi-output rung grouping, AC BRX CPUs",
        "     (BX-DM1E-36ED23, etc.), GX/GY blocks, and 16-bit stride I/O calculation.",
        "  3. Workflow & Hardware Tools (P2-1..P2-3, 44 -> 47 Tools): Added <200ms Ctrl+S",
        "     AutoSaveExport fast path, atomic dmd_import_project pipeline, and",
        "     dmd_add_rack_module, dmd_configure_serial_port, and dmd_get_io_mappings.",
        "",
        "--------------------------------------------------------------------------------",
        "VERSION 1.0 (2026-12-25) -- Initial MCP Server (44 Tools) & Win11 Installer",
        "--------------------------------------------------------------------------------",
        "File Names & SHA-256 History:",
        "  * Initial V1.0a File Names:",
        "      - DoMore-Designer-2.11.1-MCP-Smart-Installer.cmd",
        "      - DoMore-Designer-2.11.1-MCP-Win11-Installer.zip",
        "      - SHA256SUMS.txt",
        "  * Final V1.0 Renamed File Names (shared with V2.0 & V3.0):",
        "      - DoMore-Designer-2.11.x-MCP-Installer.cmd",
        "      - DoMore-Designer-2.11.x-MCP-Installer.zip",
        "      - DoMore-Designer-2.11.x-MCP-Installer-SHA256-Hashes.txt",
        "      - Installed Python Wheel SHA-256 Prefix (from Win11 install_log.txt):",
        "          domore_designer_mcp-1.0.0-py3-none-any.whl : f61e7c42e3...",
        "        (Note: V1.0 dist/ hash file was overwritten in-place when V2.0 was",
        "         built under the same DoMore-Designer-2.11.x-MCP-Installer.* filenames.)",
        "",
        "Changes in V1.0:",
        "  1. Initial 44-tool Do-more Designer 2.11.x & BRX PLC MCP Server for Windows 11",
        "     combining offline mnemonic/CSV generation, Windows UI Automation, direct BRX",
        "     REST API, Modbus TCP client, DMLogger UDP listener, optional OPC UA, and",
        "     live-PLC safety interlocks, automatic pre-write backups, and JSONL auditing.",
        "  2. 6-stage standard-user Windows 11 PowerShell 5.1 self-extracting installer",
        "     with automatic Python 3.12 winget/HTTPS acquisition, 2.11.x PE verification,",
        "     HAPTools\\NetEdit3.exe detection, bright-green default prompts, idempotent",
        "     re-run upgrades, Start Menu shortcuts, and ASCII 'INSTALL SUCCEEDED!' banner.",
        "================================================================================",
        "",
    ]
    return "\r\n".join(lines)


def build_all(
    repo_root: Path,
    dist_dir: Path | None = None,
    *,
    wheels_dir: Path | None = None,
) -> dict[str, object]:
    """Build V4.0 single-file .cmd self-extracting installer and revision-notes + SHA-256 .txt."""
    out_dir = dist_dir or (repo_root / "dist")
    out_dir.mkdir(parents=True, exist_ok=True)

    # Remove retired standalone .zip and legacy unversioned dist artifacts
    for legacy_name in LEGACY_DIST_FILENAMES:
        legacy_path = out_dir / legacy_name
        if legacy_path.is_file():
            legacy_path.unlink()
    for stale_zip in out_dir.glob("*.zip"):
        stale_zip.unlink()

    zip_bytes, payload_sha, entries = build_zip_payload_bytes(
        repo_root, wheels_dir=wheels_dir
    )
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
    # Enforce pure ASCII + CRLF for Windows 11 Notepad compatibility
    notes_bytes = notes_text.encode("ascii")
    notes_path.write_bytes(notes_bytes)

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
        description="Build Windows 11 single-file V4.0 installer and revision/SHA-256 history for Do-more Designer MCP."
    )
    parser.add_argument(
        "--repo-root",
        default=str(Path(__file__).resolve().parent.parent),
        help="Path to domore-designer-mcp repository root.",
    )
    parser.add_argument("--dist-dir", default=None, help="Output directory (default: <repo>/dist).")
    parser.add_argument(
        "--wheels-dir",
        default=None,
        help="Optional directory of pre-downloaded Windows .whl files for air-gapped installation.",
    )
    args = parser.parse_args(argv)

    result = build_all(
        Path(args.repo_root),
        Path(args.dist_dir) if args.dist_dir else None,
        wheels_dir=Path(args.wheels_dir) if args.wheels_dir else None,
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
