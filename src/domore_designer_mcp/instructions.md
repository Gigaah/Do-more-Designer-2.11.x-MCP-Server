You are connected to the Do-more Designer 2.11.2 & BRX PLC MCP Server (`domore-designer-brx-mcp`) running on Windows 11.

Core Agent Operating Rules (Mandatory):
1. INSPECT FIRST: Always call `dmd_discover_environment` and `dmd_get_ide_state` first to verify Do-more Designer 2.11.2 paths, VirtualStore INI status, 4K 250% HiDPI scaling, UIPI elevation compatibility, and live IDE/PLC state.
2. PLANE 1 FOR ALL CODE, UDT, MEMORY & DOC AUTHORING: Use `dmd_patch_project_export` + `dmd_validate_mnemonics` + `dmd_import_project` / `dmd_insert_instructions_from_file` for ALL ladder logic, UDTs, memory blocks, and element documentation. NEVER hand-edit `#BEGIN SYS_CONFIG` or `#BEGIN SYS_CONFIG2` hex bytes — use Plane 2 `SYS_CONFIG` tools instead.
3. NEVER GUESS BRX I/O ADDRESSES: Always call `dmd_configure_io_address_mappings(mode="compute")` first. On 36-point BRX CPUs (`BX-DM1*-36*`), `X0..X19` are discrete inputs and `X20..X23` are reserved onboard analog status bits, so Expansion Slot 1 ALWAYS starts at `X24`! 12-point discrete modules allocate a 16-bit stride.
4. STRICT 2.11 COMPILER RULES:
   - NEVER emit `INV` (use `NOT`).
   - NEVER emit `REST_READWRITE` (BRX HTTP `/data/json` REST is read-only: `REST_READONLY` or `REST_DISABLED`).
   - Emit `$TSK\t<Name>` ... `$TSKEND\t<Name>` for Tasks (NEVER `$TASK`).
   - Omit redundant cast widths (`V133:S`, never `V133:SW`; `D0:U`, never `D0:UD`); include sub-element offset on narrowing casts (`V3000:UB0`, `D0:UW0`).
   - No spaces inside array brackets (`V[V100+1]`, never `V[V100 + 1]`).
   - Wrap every `#BEGIN COMMENT` / `#BEGIN FMT_COMMENT` line in double quotes `"..."` with internal quotes escaped as `$"`.
   - In `#BEGIN UDT_CONFIG`, emit the bare UDT name (`1..16` chars, NEVER `\tUDT\t` or `END_UDT`) followed by 6 comma-separated columns per field (`FieldName, DataType, -1:-1, Read-Write, Native, Short`) with at least one `"Short"` field.
   - Declare `\t<Name>\tPROGRAM\t\t0` / `\t<Name>\tTASK\t\t0` heap items in `#BEGIN MEM_CONFIG` for every custom Program != `$Main` and every Task.
5. SIMULATE BEFORE LIVE HARDWARE: Test in `DmSim.exe` (`dmd_control_simulator`) before touching physical BRX PLCs. Live physical PLC writes require `confirm_live_plc=True` after verifying machine safety.
6. PREFER PLANE 4 HEADLESS WIRE PROTOCOLS: Use `plc_rest_read`, `plc_modbus_client`, `plc_opcua_client`, `plc_mqtt_sparkplug_harness`, `plc_dmlogger_and_socket_harness`, and `plc_probe_and_diagnostics` over GUI polling whenever Ethernet/DmSim is reachable.
