# Do-more Designer 2.11.2 & BRX PLC MCP Server (`V5.2` / `v5.2.0`)

Production-grade Windows 11 Model Context Protocol (MCP) server and single-file SmartInstaller for AutomationDirect / Host Engineering **Do-more Designer 2.11.2** (`v2.11.2.75`), the **BRX PLC Family** (`BX-DM1` / `BX-DM1E`, 7 POMs, 190 `BX-*` catalog models), and **Do-more Simulator (`DmSim.exe`)**.

## One-Click Windows 11 SmartInstaller (`V5.2`)
1. Download **`dist/DoMore-Designer-2.11.x-MCP-InstallerV5.2.cmd`** (or from the [latest GitHub Release](https://github.com/Gigaah/Do-more-Designer-2.11.x-MCP-Server/releases/latest)).
2. Double-click it — zero UAC elevation required. It automatically:
   - Verifies Windows 11 Build 22000+, Do-more Designer 2.11.x PE version, companions (`DmSim.exe`, `DMLoader.exe`, `DmLogger.exe`, `CSMainDm.exe`, `NetEdit3.exe`), VirtualStore INI, and UIPI alignment.
   - Auto-acquires missing Visual C++ Runtime and Python 3.12 if needed.
   - Detects and upgrades an existing `%LOCALAPPDATA%\DoMore-Designer-MCP` installation in-place.
   - Refreshes all 7 Knowledge Bases from your local Do-more 2.11 binaries & Profiles.
   - Safely merges `"domore-designer-brx"` into Antigravity / Claude Desktop / Cursor configs (UTF-8 no-BOM + `.bak` backup), coexisting cleanly alongside `cmore-programmer` (EA7, port `8766`) and `cmore-ea9-programmer` (EA9, port `8767`) using HTTP bridge port **`8765`**.
   - Runs a live 92-tool / 7-resource / 4-prompt MCP stdio readiness scorecard.

## Architecture & Capabilities
- **92 MCP Tools** across 14 engineering domains (Environment/Safety, Project Lifecycle, Memory/UDTs/Images, BRX Hardware/POM/Rack I/O, HSIO/Motion/PWM/TDO/AXCAM, Fieldbus/EIP/Modbus/Serial, Cybersecurity/TLS/Passwords, Control Logic/AST/Validator/XRef, Element Docs/IIoT Flags/C-more 2.11, Online Sync/Download/Mode, Debug/Scan/Forces, Data/Memory/Trend/PID Auto-Tune/6 Monitors, PLC File Systems/Image.bin/DMLoader/Firmware, Simulator & Wire Protocols).
- **7 Auto-Extracted Knowledge Bases** (`scripts/extract_domore_kb.py`): 190 `BX-*` models, 405 public instructions (507 `KBDmL.mn0` opcodes), 175 `KBDmR.snn` `$` system nicknames, compiler rules, Program Check rules, 100 `WM_COMMAND` + 92 `IDD_*` IDs, 18 `.mdp` profiles, and 31 `.eds` files.
- **7 Read-Only MCP Resources** (`domore://state`, `domore://kb/*`, `domore://profiles/*`) & **4 Guided MCP Prompts**.
- **Four Control Planes**:
  1. **Plane 1**: Deterministic `_EXPORT_DMD.txt` AST, 2.11 static compiler validator, CSV / `.mdp` / `.eds` / `MXPRJ` engines.
  2. **Plane 2**: 250%-HiDPI Win32 `PostMessageW(WM_COMMAND)` + UIA dialog automation for `#BEGIN SYS_CONFIG` / `#BEGIN SYS_CONFIG2`.
  3. **Plane 3**: Online IDE commissioning views, Debug View, Forces, PID Auto-Tune, 6 Protocol Monitors, `@RamFS`/`@SDCardFS`, `Image.bin`, `DMLoader`, Firmware/`NetEdit3`.
  4. **Plane 4**: Headless wire protocols (BRX HTTP `/data/json` REST, Modbus/TCP, OPC UA, MQTT/Sparkplug B, DmLogger UDP 29298, loopback TCP/UDP/HTTP/FTP harnesses) & `DmSim.exe`.

## What's New in `V5.2` (`v5.2.0` — Live-Verification Patches)
- **MQTT / Sparkplug B group+node listen fixed**: `plc_mqtt_sparkplug_harness(action="listen", group_id, node_id)` now subscribes to the valid filter `spBv1.0/<group>/+/<node>/#` (V5.1 produced the invalid `spBv1.0/<g>/#/<n>`).
- **Built-in Sparkplug B protobuf codec**: NBIRTH/NDATA/DDATA/NCMD payloads are decoded into `decoded_metrics`; `send_ncmd` with a `{metric: value}` dict publishes a real Sparkplug B protobuf `Payload` to `spBv1.0/<group>/NCMD/<node>` (no new dependencies).
- **Consistent simulator detection**: `SafetyManager.is_simulator_target()` parses `opc.tcp://host:port/...` URLs and `host:port`, so localhost OPC UA writes behave like localhost Modbus writes; physical endpoints still require `confirm_live_plc=True`.
- **No silent fallbacks**: unknown `action` / `monitor` / `table_type` values return `ok: false` with the list of valid values (search/xref, PID, protocol monitors, TDO/AXCAM, online blocks/stages, simulator, MQTT).
- **`dmd_control_simulator`** accepts the documented `snapshot` / `restore` aliases; MCP `serverInfo.version` now reports `5.2.0`.
- **Hermetic tests**: `tests/fixtures/test_EXPORT_DMD.txt`, Windows-only tests skip cleanly, and `tests/test_v52_regressions.py` (incl. a live MQTT NCMD round-trip when a broker is on `127.0.0.1:1883`).

## What's New in `V5.1` (`v5.1.0` — Zero-Touch Hardening)
- **92/92 Host Function Limit Compliance**: Shortened 9 oversized tool names so every `mcp_domore-designer-brx_<tool_name>` satisfies `<= 64` characters.
- **Dynamic PLC Target Safety Interlock**: `DoMoreController.resolve_active_plc_target()` permits zero-touch `confirm_live_plc=False` writes **only** when actively online with `MySim`/`DmSim`, enforcing `SafetyViolationError` on physical PLCs or offline sessions.
- **Strict `#BEGIN UDT_CONFIG` 6-Column Grammar & CRLF Fidelity**: Matches `PrgExtDm.dll :: ExportStruct.cpp` (`FieldName, DataType, MemoryLayout, ReadWrite, DisplayFormat, DataViewDetail`) and repairs VirtualStore `DmDesigner2_11.INI` Windows path parsing.
- **Zero-Touch Windows 11 24H2 & Plane 2/3 Dialog Drivers**: Background-safe UIA `TaskDialog` (`Confirm Save As`) overwrite acknowledgments, `SystemConfigDriver` (`IDD=20202`) with `exclude_hwnd` sub-dialog synchronization, `IDD=9001` Data Block creation, C-more/Doc CSV/DMLoader `.DLI`/PDF documentation generators, online `MySim` connection sync (`IDD=6726`), `asyncua` 3.x OPC UA typed writes, Modbus FC16 `float32`, and live `DmSim.exe` I/O + PID Process Simulator control.

## Developer Quick Start
```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -e ".[dev]"
.\.venv\Scripts\python.exe scripts\extract_domore_kb.py
.\.venv\Scripts\python.exe -m domore_designer_mcp.installer_verify
.\.venv\Scripts\pytest.exe tests -v
```
