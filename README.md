# Do-more Designer 2.11.1 & BRX PLC MCP Server (Windows 11)

A complete **Model Context Protocol (MCP)** server that gives an AI coding assistant direct control to **configure, program, validate, simulate, download, monitor, and troubleshoot** AutomationDirect **BRX PLCs** using **Do-more Designer 2.11.1** on **Windows 11**.

---

## Architecture — Why a 4-Layer Hybrid Design

Do-more Designer 2.11.1 (`DmDesigner.exe`) is a 32-bit Windows MFC desktop application with **no public CLI, COM API, or SDK**. Its `.dmd` project files are binary, and the `#BEGIN SYS_CONFIG` section of exported `.txt` files is an opaque hardware blob (`// Do not modify SYS_CONFIG block!`).

To provide complete end-to-end BRX configuration and programming with maximum reliability, this MCP server combines **four complementary layers**:

1. **Offline Text / Mnemonic / CSV Engine (`dmd_text.py`)**
   - Full parser & serializer for Do-more Project Export `.txt` files that **preserves `#BEGIN SYS_CONFIG` and `#BEGIN MEM_CONFIG` byte-for-byte** while editing Programs (`$PRGRM`), Tasks (`$TASK`), Subroutines (`$SUBR`), ISRs (`$ISR`), rung comments, and Element Documentation (`#BEGIN ELEMENT_DOC`, including 5-column `FLAGS = REST_READONLY`).
   - Static mnemonic validator checking Do-more Designer 2.11.1 instructions (including 2.11 `ENCRYPT`/`DECRYPT`), logic stack balance (including multi-leg `CNT`, `TMRA`, `UDC`, `SR`, `DRUM`), Stage-in-Program placement rules, and nickname rules.
   - Snippet generator for `Tools -> Insert Instructions from File`, Element Documentation CSV generator/parser, and Memory Data CSV generator enforcing byte-boundary and `$`-escaped string rules.
2. **Windows 11 UI Automation & Win32 IDE Controller (`win_uia.py`, `designer_controller.py`)**
   - HiDPI-aware (`PerMonitorV2`) dual `pywinauto` UIA + Win32 backend built specifically for Do-more Designer 2.11.1 MFC menus, dialogs, System Configuration, Program Check, Output Window scraping, live PNG screenshots, and `DmSim.exe` Simulator control.
   - Automatic Windows 11 **UIPI elevation mismatch detection** + optional elevated Streamable HTTP bridge (`start_http_bridge.ps1`) when `DmDesigner.exe` runs as Administrator.
   - Calibration profile support (`~/.domore-designer-mcp/ui_profile.json`) via `domore-mcp-doctor --calibrate`.
3. **Direct Headless BRX Network Layer (`plc_comm.py`)**
   - **BRX HTTP REST API** (`/data/json?...`): read any BRX memory element, range, string, structure (`S`/`L`/`A`), or nickname + decoded CPU diagnostics (`DST10` mode, scan times, packed IPv4, I/O error flags, battery, math flags, `$LastError0..3`).
   - **Pure-Python Modbus TCP Client** (FC1/2/3/4/5/6/15/16): reads/writes Do-more's dedicated Modbus sandbox (`MC1+`, `MI1+`, `MHR1+`, `MIR1+`) with `int16`, `uint16`, `int32`, `uint32`, and `float32` + word-order support (works against both physical BRX PLCs and `DmSim.exe` on `127.0.0.1`).
   - **Embedded `DmLogger` UDP Listener**: background ring-buffer capture on UDP port `29298` (`0x7272`) for real-time `DMLOGGER` instruction streaming.
   - **Optional OPC UA Client** (`asyncua`): reads/writes tags on Do-more 2.11's **`BX-P-OPCUA`** Pluggable Option Module (port `4840`).
4. **Embedded BRX & Do-more 2.11.1 Knowledge + Safety Interlocks (`knowledge.py`, `safety.py`)**
   - MCP Resources exposing BRX CPU/POM specs, the Do-more 2.11.1 instruction catalog, built-in memory blocks & system elements (`ST`/`DST`/`SDT`), keyboard shortcuts, and Modbus sandbox mapping.
   - Industrial safety guardrails: explicit `confirm_live_plc=True` interlock for physical PLC writes (with `MySim` / `DM-SIM` / `127.0.0.1` exempt for rapid simulation), read-only audit mode, automatic timestamped pre-write backups, and JSONL audit logging.

---

## Quick Start on Windows 11

### Single-File Installer (V4.3)

Copy **`dist/DoMore-Designer-2.11.x-MCP-InstallerV4.3.cmd`** to your Windows 11 PC and **double-click it** (no unzip or admin elevation required). Full revision history and SHA-256 checksums are documented in **`dist/DoMore-Designer-2.11.x-MCP-InstallerV4.3-Revision-Notes--And-SHA256-Hashes.txt`**.

### What the 6-Stage Installer Does
1. **Shows dependency checks & stages upfront** and asks permission before changing anything.
2. **Verifies Windows 11** (64-bit, Build 22000+) and internet / offline `wheels\` availability.
3. **Detects & verifies Do-more Designer 2.11.x** (`DmDesigner.exe` version, companion tools, Public Documents, `DmDesigner2_11.ini`, and Windows 11 UIPI `RUNASADMIN` flags), with separate options to open the official AutomationDirect download page (with step-by-step instructions), re-scan, enter a custom path, continue, or abort.
4. **Auto-acquires missing prerequisites** (Microsoft Visual C++ 2015–2022 Runtime and official Python 3.12 via Windows 11 `winget` with direct HTTPS fallback, rejecting Windows 11's fake Microsoft Store Python alias stub!).
5. **Installs everything cleanly** into an isolated `.venv` (including `pywinauto`, `pywin32`, `comtypes`, `pillow`, `mcp`, `httpx`, `pydantic`, and optional `asyncua` for 2.11.x `BX-P-OPCUA`), safely merges Antigravity / Claude Desktop / Cursor MCP configs (clean UTF-8 without BOM + timestamped `.bak` backups), and creates Start Menu shortcuts.
6. **Runs a live end-to-end MCP self-test** (`domore-mcp-verify`), verifying all **47 tools, 4 resources, and 3 prompts** over real `stdio` JSON-RPC and printing a PASS/WARN/FAIL readiness scorecard (saved to `install_report.json` + `install_log.txt`).

To rebuild the installer packages from source at any time:
```bash
python scripts/build_installer_bundle.py
```

### Option 3: Scripted PowerShell Install (Advanced / Unattended)

```powershell
cd C:\Tools\domore-designer-mcp
.\install_windows.ps1 -PlcIp "192.168.1.100" -WithOpcUa -ConfigureAntigravity
```

Optional installer flags:
- `-PlcIp "192.168.1.100"` — sets default `BRX_PLC_IP` and probes the PLC during setup
- `-WithOpcUa` — installs optional `asyncua` dependency for the Do-more 2.11 `BX-P-OPCUA` POM module
- `-ConfigureAntigravity` — merges `domore-designer-brx` into `%USERPROFILE%\.gemini\config\mcp_config.json`
- `-UseHttpBridge` — configures Antigravity to connect via `http://127.0.0.1:8765/mcp` instead of `stdio`

### 2. Choose Standard (`stdio`) vs. Elevated Bridge (`streamable-http`)

#### Option A: Standard `stdio` (Recommended when `DmDesigner.exe` runs normally / unelevated)
In `%USERPROFILE%\.gemini\config\mcp_config.json` (see `configs/antigravity_mcp_config.example.json`):
```json
{
  "mcpServers": {
    "domore-designer-brx": {
      "command": "C:\\Tools\\domore-designer-mcp\\.venv\\Scripts\\python.exe",
      "args": ["-m", "domore_designer_mcp.server"],
      "env": {
        "BRX_PLC_IP": "192.168.1.100",
        "DMD_REQUIRE_CONFIRM": "true",
        "DMD_AUTO_BACKUP": "true"
      }
    }
  }
}
```
(A `start_server.bat` launcher and `configs/claude_desktop_config.example.json` are also included.)

#### Option B: Elevated Streamable HTTP Bridge (Required if `DmDesigner.exe` runs as Administrator)
Windows 11 UIPI prevents an unelevated MCP `stdio` process from sending clicks/keys to an elevated `DmDesigner.exe`. Solve this cleanly:
1. Run PowerShell **as Administrator** and start the local bridge:
   ```powershell
   .\start_http_bridge.ps1 -PlcIp "192.168.1.100"
   ```
2. Point Antigravity's `mcp_config.json` to the local HTTP endpoint (see `configs/antigravity_http_bridge.example.json`):
   ```json
   {
     "mcpServers": {
       "domore-designer-brx": {
         "url": "http://127.0.0.1:8765/mcp"
       }
     }
   }
   ```

### 3. Run Doctor & Optional UI Calibration

With Do-more Designer 2.11.x open on Windows 11, run:
```powershell
.\.venv\Scripts\python.exe -m domore_designer_mcp.doctor --plc-ip 192.168.1.100 --calibrate --print-configs
```
This verifies:
- `DmDesigner.exe` 2.11.x version, `DmSim.exe`, `DMLoader.exe`, `NetEdit3.exe`, `DmDesigner2_11.ini`, and Public Documents path
- Windows 11 UIA availability and UIPI elevation alignment
- Captures a local UI control profile to `%USERPROFILE%\.domore-designer-mcp\ui_profile.json`
- Probes BRX ports `80` (REST API), `502` (Modbus TCP), and `4840` (OPC UA)

---

## BRX PLC & Do-more Designer Setup Checklist

For the smoothest AI-assisted experience, enable these standard settings inside Do-more Designer 2.11.x:

1. **Auto-Generate Project Export on Save** *(enabled by default in 2.11.x; powers zero-dialog fast export)*:
   `View -> Options -> Global -> Auto-generate Project Export on Save` writes `<Project>_EXPORT_DMD.txt` alongside your `.dmd` file automatically.
2. **BRX Web Server / REST API** *(for `plc_rest_read` and `plc_get_diagnostics`)*:
   `PLC -> System Configuration -> CPU Configuration -> Web Server` -> Enable Web Server & Enable REST API (default HTTP port `80`).
3. **Modbus TCP Server** *(for `plc_modbus_read` / `plc_modbus_write`)*:
   Enabled by default on BRX Ethernet ports and `DmSim.exe` (port `502`), mapped to `MC1+`, `MI1+`, `MHR1+`, `MIR1+`.
4. **Physical Mode Switch**:
   Set the BRX front-panel toggle switch to **`TERM`** so `dmd_download_to_plc` and `dmd_set_plc_mode` can transition between `PROGRAM` and `RUN`.
5. **OPC UA (Do-more 2.11 `BX-P-OPCUA` POM)**:
   Configure the POM in `PLC -> System Configuration -> CPU Configuration -> Setup POM` and install this server with `-WithOpcUa`.

---

## Environment Variables & CLI Flags

| Environment Variable | Default | Purpose |
|---|---|---|
| `DMD_EXE_PATH` | Auto-discovered | Explicit path to `DmDesigner.exe` (2.11.x) |
| `DMD_PUBLIC_DIR` | Auto-discovered | Override `C:\Users\Public\Documents\Do-more\Designer2_11` |
| `DMD_PROJECTS_DIR` | `<PublicDocs>\Projects` | Default `.dmd` project folder |
| `DMD_INI_PATH` | `<PublicDocs>\Bin\DmDesigner2_11.ini` | Override `DmDesigner2_11.ini` path |
| `BRX_PLC_IP` | *(none)* | Default BRX PLC IP address for network tools |
| `BRX_REST_PORT` | `80` | BRX HTTP REST API port |
| `BRX_MODBUS_PORT` | `502` | BRX / DmSim Modbus TCP port |
| `BRX_DMLOGGER_PORT` | `29298` | Default UDP port for `DMLOGGER` listener |
| `BRX_OPCUA_PORT` | `4840` | BRX `BX-P-OPCUA` port |
| `DMD_REQUIRE_CONFIRM` | `true` | Require `confirm_live_plc=True` for physical PLC writes |
| `DMD_AUTO_BACKUP` | `true` | Back up `.dmd`/`.txt`/`.ini` files before modifying |
| `DMD_READONLY` | `false` | Lock server in strict read-only audit mode |
| `DMD_BACKUP_DIR` | `~/.domore-designer-mcp/backups` | Directory for automatic pre-write backups |
| `DMD_AUDIT_LOG` | `~/.domore-designer-mcp/audit.jsonl` | Path for structured JSONL audit log |
| `DMD_UI_PROFILE` | `~/.domore-designer-mcp/ui_profile.json` | Path for UIA calibration overrides |

CLI flags for `domore-designer-mcp` (`python -m domore_designer_mcp.server`):
`--transport {stdio,streamable-http}`, `--host`, `--port`, `--designer-exe`, `--plc-ip`, `--read-only`, `--no-confirm`.

---

## Complete Tool, Resource & Prompt Reference (47 Tools, 4 Resources, 3 Prompts)

### Group A — Environment, Workspace, INI & Safety (6 tools)
- `dmd_discover_environment` — Discover Do-more Designer 2.11.x paths, version, utilities, UIA status, and elevation state.
- `dmd_list_projects` — List `.dmd` projects and companion `*_EXPORT_DMD.txt` / `*_EXPORT_CMORE.csv` files.
- `dmd_read_ini` / `dmd_configure_ini` — Read and safely modify/uncomment keys in `DmDesigner2_11.ini` (with automatic backup).
- `dmd_get_safety_status` / `dmd_configure_safety` — Inspect or update live PLC confirmation interlock, auto-backup, and read-only mode.

### Group B — Offline Do-more Text / Mnemonic / Documentation / Memory Engine (8 tools)
- `dmd_parse_project_export` — Parse `.txt` project exports into structured JSON (CPU, `SYS_CONFIG`/`MEM_CONFIG` status, code blocks, multi-output rungs, element docs).
- `dmd_validate_mnemonics` — Statically validate Do-more 2.11.x mnemonics (`NOT` vs `INV`), `KBDmR.dll` element casts (`:S`, `:UB0`), array subscripts, quoted `#BEGIN COMMENT` lines, `#BEGIN MEM_CONFIG` heap items, logic stack balance, and nickname rules.
- `dmd_build_instruction_snippet` — Generate, validate, and save `.txt` snippets for `Tools -> Insert Instructions from File`.
- `dmd_patch_project_export` — Add/replace/delete code blocks, append rungs, or upsert element docs while preserving `#BEGIN SYS_CONFIG` and auto-maintaining `#BEGIN MEM_CONFIG` `PROGRAM`/`TASK` heap items.
- `dmd_generate_element_doc_csv` / `dmd_parse_element_doc_csv` — Create/parse Do-more Element Documentation CSVs.
- `dmd_generate_memory_data_csv` — Generate validated Memory Data CSVs (byte-boundary & `$`-escape compliant).
- `dmd_lookup_instruction` — Search the embedded Do-more Designer 2.11.x instruction catalog.

### Group C — Do-more Designer 2.11.x, BRX Hardware & DmSim IDE Automation (22 tools)
- `dmd_launch` / `dmd_launch_utility` / `dmd_launch_simulator` — Launch/attach `DmDesigner.exe` (maximizes MDI frame & dismisses startup modals), `DmSim.exe`, `NetEdit3.exe`, `DMLoader.exe`, `DmLogger.exe`.
- `dmd_get_state` / `dmd_read_output_window` — Inspect active window, project title, online/offline state, modal dialogs, and WOW64-safe Output Window `SysListView32` counts/rows.
- `dmd_new_project` / `dmd_open_project` — Create new offline BRX/Simulator projects or open `.dmd` files (CLI-first).
- `dmd_export_project` / `dmd_import_project` — Zero-dialog `Ctrl+S` AutoSaveExport fast path + Codejock XTP fallback, and atomic `Import -> Output Window check -> F8/Check -> Win11 Save As`.
- `dmd_insert_instructions_from_file` — Drive `Tools -> Insert Instructions from File` safely without disturbing `SYS_CONFIG`.
- `dmd_import_element_doc` / `dmd_export_element_doc` — Import/export Element Documentation CSV (Do-more or C-more format).
- `dmd_accept_and_check` — Press `F8` (Accept), run Program Check (`Check` toolbar / XTP menu), optionally Save (`Ctrl+S`), and return structured Output Window diagnostics.
- `dmd_connect_plc` — Connect online via `PLC -> Connect...` (`MySim` or any configured BRX comm link).
- `dmd_open_system_config` — Open (or reuse open) `System Configuration` directly to `cpu`, `io`, `brx_onboard_io`, `module`, `device`, `io_mappings`, `memory`, `ethernet_io`, `modbus_scanner`, or `eip_scanner`.
- `dmd_add_rack_module` — Add BRX expansion modules (`BX-16NA`, `BX-12TA`, `BX-08AD-1`, `BX-SERIO`, etc.) via 250%-HiDPI-safe Win32 `#32768` context-menu navigation.
- `dmd_configure_serial_port` — Atomically configure `@IntSerial`, POM, or `BX-SERIO` (ports 1..4) serial mode, baud, parity, stop bits, and RS-232/422/485 wiring.
- `dmd_get_io_mappings` — Deterministically compute BRX `X`/`Y`/`WX`/`WY` ranges (including 36-pt CPU `X20..X23` analog status offset -> `X24` Slot 1 start and 12-pt 16-bit stride) + live `I/O Mappings` scraping.
- `dmd_download_to_plc` *(safety-guarded)* — Write Project to PLC (`Shift+F9`), handling post-download edge-bit save prompts.
- `dmd_upload_from_plc` — Read Project from PLC (`Ctrl+F9`).
- `dmd_set_plc_mode` *(safety-guarded)* — Switch PLC between `RUN` and `PROGRAM` (`Ctrl+Shift+R`).
- `dmd_change_value` *(safety-guarded on write)* — Read or write any PLC memory element via `Debug -> Change Value` (`Ctrl+Shift+F2`).

### Group D — Universal Precision UIA Inspection, Actions & Screenshots (3 tools)
- `dmd_inspect_ui` — Inspect visible UIA controls (includes both screen-absolute `center_x`/`center_y` and window-relative `rel_center_x`/`rel_center_y`).
- `dmd_screenshot` — Capture a live PNG screenshot returned directly to the AI vision model.
- `dmd_ui_action` — Universal action dispatcher (`click`, `double_click`, `right_click`, `set_text`, `select_combo`, `set_checkbox`, `select_radio`, `select_tree_item`, `select_tab`, `read`, `invoke_menu`, `click_toolbar_button`, `send_keys`, `click_coords`, `right_click_coords`, `close_dialog`).

### Group E — Direct Headless BRX PLC Network Tools (8 tools)
- `plc_probe_network` — Probe BRX IP for REST API (`80`), Modbus TCP (`502`), and OPC UA (`4840`).
- `plc_rest_read` — Read any BRX memory element, range, string, structure, or nickname via `/data/json`.
- `plc_get_diagnostics` — Decoded CPU diagnostics (mode, scan times, IP, I/O errors, battery, math flags, last 4 errors).
- `plc_modbus_read` / `plc_modbus_write` *(safety-guarded)* — Typed Modbus TCP access to `MC1+`, `MI1+`, `MHR1+`, `MIR1+`.
- `plc_dmlogger_control` — Start, stop, and read the embedded UDP `29298` (`0x7272`) `DMLOGGER` listener.
- `plc_opcua_read` / `plc_opcua_write` *(safety-guarded)* — Read/write OPC UA tags on Do-more 2.11 `BX-P-OPCUA` modules.

### MCP Resources (4) & Prompts (3)
- **Resources**: `domore://reference/brx-hardware`, `domore://reference/instructions`, `domore://reference/system-elements`, `domore://state/environment`
- **Prompts**: `program_brx_plc`, `configure_brx_hardware`, `troubleshoot_brx_plc`

---

## Development & Testing

```bash
# Run full automated test suite
pytest -v

# Lint check
ruff check src tests
```

## Troubleshooting

- **Clicks/keys are ignored on Do-more Designer**: Run `domore-mcp-doctor`. If it reports a UIPI elevation mismatch (`DmDesigner.exe` is elevated while Python is not), either launch Do-more Designer normally (unelevated) or start `start_http_bridge.ps1` as Administrator and connect via `http://127.0.0.1:8765/mcp`.
- **Scaling / coordinate drift on 125%–150% displays**: The server automatically activates Windows 11 `PerMonitorV2` DPI awareness; prefer control-name/automation-ID actions (`dmd_inspect_ui` + `dmd_ui_action`) over raw coordinates.
- **`plc_rest_read` connection refused**: Enable the Web Server & REST API in `PLC -> System Configuration -> CPU Configuration -> Web Server` and download System Configuration in `PROGRAM` mode.
- **Cannot switch PLC to RUN/PROGRAM**: Confirm the physical switch on the front of the BRX CPU is in the **`TERM`** position.
