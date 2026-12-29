"""FastMCP Server for AutomationDirect Do-more Designer 2.11.2 & BRX PLC Family (V5.2).

Registers:
  - 92 MCP Tools across Domains 1-14 (all <= 38 chars so mcp_domore-designer-brx_<name> <= 64)
  - 7 Read-Only MCP Resources (domore://...)
  - 4 Guided MCP Prompts
  - Core Agent Operating Rules (instructions.md)
"""

from __future__ import annotations

import argparse
import functools
import json
import re
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from . import __version__
from .config import ServerConfig, discover_environment
from .dmd_controller import DoMoreController
from .dmd_csv_profiles import (
    generate_and_parse_memory_csv,
    generate_element_doc_csv,
    list_projects,
    manage_eds_repository,
    manage_modbus_profiles,
    parse_element_doc_csv,
)
from .dmd_export_ast import (
    UDT_IDENT_RE,
    build_axscript_sequence,
    build_print_or_json_script,
    format_udt_block_lines,
    normalize_udt_field_type,
    parse_project_export,
    parse_udt_config_blocks,
    patch_project_export,
    search_and_xref_ast,
)
from .dmd_validator import validate_mnemonics
from .knowledge import (
    compute_brx_io_mappings,
    get_hardware_kb,
    get_instructions_kb,
    get_profiles_and_csv_kb,
    get_program_check_rules_kb,
    get_system_nicknames_kb,
    lookup_brx_hardware,
    lookup_instruction_set,
)
from .plc_protocols import SocketHarnessRegistry
from .plc_protocols import plc_modbus_client as _plc_modbus_client
from .plc_protocols import plc_mqtt_sparkplug_harness as _plc_mqtt_sparkplug_harness
from .plc_protocols import plc_opcua_client as _plc_opcua_client
from .plc_protocols import plc_probe_and_diagnostics as _plc_probe_and_diagnostics
from .plc_protocols import plc_rest_read as _plc_rest_read
from .safety import SafetyManager

INSTRUCTIONS_PATH = Path(__file__).resolve().parent / "instructions.md"
INSTRUCTIONS_TEXT = INSTRUCTIONS_PATH.read_text(encoding="utf-8") if INSTRUCTIONS_PATH.is_file() else ""

mcp = FastMCP("domore-designer-brx", instructions=INSTRUCTIONS_TEXT)
# FastMCP has no version kwarg; without this, initialize -> serverInfo.version reports the MCP SDK version.
mcp._mcp_server.version = __version__

_cfg = ServerConfig.from_env()
_safety = SafetyManager(_cfg)
_ctrl = DoMoreController(_cfg, _safety)
_sockets = SocketHarnessRegistry()


def _safe_tool(fn: Any) -> Any:
    @functools.wraps(fn)
    def _wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            return {"ok": False, "error": str(exc), "error_type": type(exc).__name__}

    return _wrapper


def _safe_async_tool(fn: Any) -> Any:
    @functools.wraps(fn)
    async def _wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return await fn(*args, **kwargs)
        except Exception as exc:
            return {"ok": False, "error": str(exc), "error_type": type(exc).__name__}

    return _wrapper


# ===========================================================================
# DOMAIN 1: ENVIRONMENT, PROCESS LIFECYCLE, CONFIG & SAFETY GUARDRAILS (01-06)
# ===========================================================================

@mcp.tool()
@_safe_tool
def dmd_discover_environment(check_uipi: bool = True, scan_nics: bool = True) -> dict[str, Any]:
    """[01] Discover Do-more Designer 2.11.2 binaries, VirtualStore INI, 4K HiDPI scale, UIPI parity, and NICs."""
    return discover_environment(_cfg, check_uipi=check_uipi, scan_nics=scan_nics)


@mcp.tool()
@_safe_tool
def dmd_manage_ide_session(
    action: str,
    project_path: str | None = None,
    arrange_mode: str | None = None,
    dismiss_startup_modals: bool = True,
) -> dict[str, Any]:
    """[02] Launch, attach, focus, maximize, arrange windows, reset layout, or close DmDesigner.exe."""
    return _ctrl.manage_ide_session(action, project_path=project_path, arrange_mode=arrange_mode, dismiss_startup_modals=dismiss_startup_modals)


@mcp.tool()
@_safe_tool
def dmd_get_ide_state(include_output_window: bool = True, include_open_tabs: bool = True) -> dict[str, Any]:
    """[03] Read live DmDesigner.exe state, status bar panes, active modal, open tabs, and Output Window counts."""
    return _ctrl.get_ide_state(include_output_window=include_output_window, include_open_tabs=include_open_tabs)


@mcp.tool()
@_safe_tool
def dmd_manage_ini_and_global_options(
    action: str,
    section: str | None = None,
    key: str | None = None,
    value: str | None = None,
    auto_export_project: bool | None = None,
    auto_export_cmore: bool | None = None,
    autosave_count: int | None = None,
) -> dict[str, Any]:
    """[04] Read/write VirtualStore-aware DmDesigner2_11.INI and global IDE options."""
    return _ctrl.manage_ini_and_global_options(
        action,
        section=section,
        key=key,
        value=value,
        auto_export_project=auto_export_project,
        auto_export_cmore=auto_export_cmore,
        autosave_count=autosave_count,
    )


@mcp.tool()
@_safe_tool
def dmd_configure_safety_guardrails(
    read_only_mode: bool | None = None,
    require_live_confirmation: bool | None = None,
    auto_backup_before_write: bool | None = None,
    backup_dir: str | None = None,
    audit_log_path: str | None = None,
) -> dict[str, Any]:
    """[05] Configure runtime PLC safety guardrails, read-only mode, backups, and JSONL audit log."""
    policy = _safety.configure(
        read_only_mode=read_only_mode,
        require_live_confirmation=require_live_confirmation,
        auto_backup_before_write=auto_backup_before_write,
        backup_dir=backup_dir,
        audit_log_path=audit_log_path,
    )
    return {"ok": True, "policy": policy}


@mcp.tool()
@_safe_tool
def dmd_get_safety_status(tail_audit_entries: int = 20) -> dict[str, Any]:
    """[06] Return current safety policy, recent backups, and tail of redacted JSONL audit log."""
    return _safety.get_status(tail_audit_entries=tail_audit_entries)


# ===========================================================================
# DOMAIN 2: PROJECT LIFECYCLE, OPTIONS, MIGRATION & COMPARISON (07-13)
# ===========================================================================

@mcp.tool()
@_safe_tool
def dmd_list_projects(directory: str | None = None, include_examples: bool = False, include_backups: bool = False) -> dict[str, Any]:
    """[07] List Do-more .dmd projects and parse binary MXPRJ headers without launching Designer."""
    return list_projects(directory, default_projects_dir=str(Path(_cfg.public_docs_dir) / "Projects"), include_examples=include_examples, include_backups=include_backups)


@mcp.tool()
@_safe_tool
def dmd_create_project(
    mode: str = "offline",
    cpu_model: str = "BX-DM1E-36ED23",
    project_name: str = "",
    save_dir: str | None = None,
    comm_link: str | None = None,
) -> dict[str, Any]:
    """[08] Create a new offline or online Do-more BRX project (persisting .dmd to disk when save_dir is given)."""
    return _ctrl.create_project(mode=mode, cpu_model=cpu_model, project_name=project_name, save_dir=save_dir, comm_link=comm_link)


@mcp.tool()
@_safe_tool
def dmd_open_save_close_project(
    action: str,
    path: str | None = None,
    new_cpu_model: str | None = None,
    save_if_modified: bool = True,
) -> dict[str, Any]:
    """[09] Open, save, save_as, close, change_cpu, backup, or restore_backup on a .dmd project."""
    return _ctrl.open_save_close_project(action, path=path, new_cpu_model=new_cpu_model, save_if_modified=save_if_modified)


@mcp.tool()
@_safe_tool
def dmd_configure_project_options(
    exclude_nicknames_from_plc: bool | None = None,
    title_fields: dict[str, Any] | None = None,
    project_notes: str | None = None,
    attach_doc_path: str | None = None,
    save_as_default_options: bool = False,
) -> dict[str, Any]:
    """[10] Configure 2.11 Project Options (IDD=9266), Title Page, and Project Notes with Rule W83 checks."""
    return _ctrl.configure_project_options(
        exclude_nicknames_from_plc=exclude_nicknames_from_plc,
        title_fields=title_fields,
        project_notes=project_notes,
        attach_doc_path=attach_doc_path,
        save_as_default_options=save_as_default_options,
    )


@mcp.tool()
@_safe_tool
def dmd_export_project(
    output_path: str | None = None,
    include_sys_config: bool = True,
    include_element_doc: bool = True,
    use_element_names: bool = True,
) -> dict[str, Any]:
    """[11] Export the open Do-more project to full round-trip _EXPORT_DMD.txt."""
    return _ctrl.export_project(output_path=output_path, include_sys_config=include_sys_config, include_element_doc=include_element_doc, use_element_names=use_element_names)


@mcp.tool()
@_safe_tool
def dmd_import_project(
    txt_path: str,
    save_dmd_path: str | None = None,
    run_pre_validation: bool = True,
    run_program_check: bool = True,
) -> dict[str, Any]:
    """[12] Pre-validate and atomically import a _EXPORT_DMD.txt into Do-more Designer with Program Check."""
    return _ctrl.import_project(txt_path, save_dmd_path=save_dmd_path, run_pre_validation=run_pre_validation, run_program_check=run_program_check)


@mcp.tool()
@_safe_tool
def dmd_migrate_or_compare_projects(
    mode: str,
    source_path: str,
    target_path: str | None = None,
    target_cpu: str = "BX-DM1E-36ED23",
    compare_memory_images: bool = False,
) -> dict[str, Any]:
    """[13] Compare two projects (MXPRJ/AST diff + ID=37061) or migrate DirectSOFT projects (ID=37402)."""
    return _ctrl.migrate_or_compare_projects(
        mode,
        source_path,
        target_path=target_path,
        target_cpu=target_cpu,
        compare_memory_images=compare_memory_images,
    )


# ===========================================================================
# DOMAIN 3: MEMORY ARCHITECTURE, UDTs, HEAP ITEMS & MEMORY IMAGES (14-19)
# ===========================================================================

@mcp.tool()
@_safe_tool
def dmd_inspect_memory_configuration(export_txt_path: str | None = None, include_builtin_blocks: bool = True) -> dict[str, Any]:
    """[14] Inspect UDT definitions, Memory Blocks, and Heap Items from _EXPORT_DMD.txt or live Memory Config (IDD=20212)."""
    if export_txt_path and Path(export_txt_path).is_file():
        ast = parse_project_export(Path(export_txt_path).read_text(encoding="utf-8", errors="replace"))
        mem_lines = ast.sections.get("MEM_CONFIG").lines if "MEM_CONFIG" in ast.sections else []
        udt_lines = ast.sections.get("UDT_CONFIG").lines if "UDT_CONFIG" in ast.sections else []
        blocks, heaps = [], []
        for ln in mem_lines:
            p = ln.strip().split()
            if len(p) >= 4:
                (heaps if p[3] == "0" else blocks).append({"name": p[0], "data_type": p[1], "radix": p[2], "count": int(p[3]) if p[3].isdigit() else p[3]})
            elif len(p) == 3 and p[2] == "0":
                heaps.append({"name": p[0], "data_type": p[1], "radix": "", "count": 0})
        return {
            "ok": True,
            "ram_used_bytes": None,
            "ram_max_bytes": None,
            "data_blocks": blocks,
            "heap_items": heaps,
            "udt_definitions": parse_udt_config_blocks(udt_lines),
            "udt_raw_lines": udt_lines,
            "built_in_structs": list(get_system_nicknames_kb().get("builtin_structures", {}).keys()) if include_builtin_blocks else [],
        }
    return _ctrl.inspect_memory_configuration_ui(include_builtin_blocks=include_builtin_blocks)


@mcp.tool()
@_safe_tool
def dmd_manage_udt_schemas(
    action: str,
    udt_name: str,
    fields: list[dict[str, Any]] | None = None,
    apply_via_import: bool = True,
    export_txt_path: str | None = None,
) -> dict[str, Any]:
    """[15] Create, edit, delete, or inspect User Data Types using strict 6-column PrgExtDm.dll UDT_CONFIG grammar."""
    act = action.strip().lower()
    uname = udt_name.strip()
    builtins = set(get_system_nicknames_kb().get("builtin_structures", {}).keys())
    if uname.upper() in builtins:
        return {"ok": False, "error": f"UDT name '{uname}' collides with a Built-In Structure."}
    if not UDT_IDENT_RE.match(uname):
        return {"ok": False, "error": f"UDT name '{uname}' is invalid (must be 1..16 chars, letters/digits/underscore, cannot start with digit)."}

    norm_fields: list[dict[str, Any]] = []
    has_nested = False
    for fld in fields or []:
        fn = str(fld.get("name", "")).strip()
        if not UDT_IDENT_RE.match(fn):
            return {"ok": False, "error": f"UDT field name '{fn}' is invalid (must be 1..16 chars, letters/digits/underscore, cannot start with digit)."}
        dt = normalize_udt_field_type(str(fld.get("data_type", "SDWORD")), fld.get("string_max_len"))
        if dt.upper() not in {"BIT", "UBYTE", "SBYTE", "UWORD", "SWORD", "SDWORD", "REAL"}:
            has_nested = True
        norm_fields.append({**fld, "name": fn, "data_type": dt})

    udt_spec = {"name": uname, "fields": norm_fields}
    rendered_lines = format_udt_block_lines(udt_spec) if norm_fields else []
    dwords = max(1, len(norm_fields))

    applied_to_file: str | None = None
    imported_to_designer = False
    import_result: dict[str, Any] | None = None

    if apply_via_import and act in ("create", "edit", "upsert", "delete"):
        if act in ("create", "edit", "upsert") and not norm_fields:
            return {"ok": False, "error": f"fields list is required when action='{act}'"}

        target_txt: Path
        designer_open = _ctrl.find_designer_window() is not None
        if export_txt_path:
            target_txt = Path(export_txt_path).resolve()
            if not target_txt.is_file():
                return {"ok": False, "error": f"export_txt_path not found: {target_txt}"}
            _safety.backup_file(target_txt, reason="pre_udt_patch")
        else:
            if not designer_open:
                return {"ok": False, "error": "DmDesigner.exe is not running and no export_txt_path was provided for apply_via_import=True."}
            target_txt = Path(_cfg.public_docs_dir) / "Temp" / "mcp_udt_schema_patch.txt"
            exp_res = _ctrl.export_project(output_path=str(target_txt))
            if not exp_res.get("ok"):
                return exp_res

        patch_res = patch_project_export(
            str(target_txt),
            str(target_txt),
            add_udts=[udt_spec] if act != "delete" else None,
            delete_udts=[uname] if act == "delete" else None,
        )
        val = validate_mnemonics(str(target_txt), is_file_path=True)
        if not patch_res.get("ok") or not val.get("ok"):
            return {"ok": False, "error": "UDT_CONFIG validation failed", "validation_errors": val.get("errors", [])}
        applied_to_file = str(target_txt)

        if designer_open:
            import_result = _ctrl.import_project(str(target_txt), save_dmd_path=_ctrl._active_project_path)
            imported_to_designer = bool(import_result.get("ok"))
            if not imported_to_designer:
                return {"ok": False, "error": "Designer import failed after UDT patch", "import_result": import_result}

    return {
        "ok": True,
        "action": act,
        "udt_name": uname,
        "total_dwords": dwords,
        "field_layout": norm_fields,
        "udt_config_lines": rendered_lines,
        "nestable": not has_nested,
        "deep": has_nested,
        "apply_via_import": apply_via_import,
        "export_txt_path": applied_to_file,
        "imported_to_designer": imported_to_designer,
        "import_result": import_result,
    }


@mcp.tool()
@_safe_tool
def dmd_manage_data_blocks_and_heap_items(
    action: str,
    name: str | None = None,
    data_type: str | None = None,
    size: int | None = None,
    string_max_len: int | None = None,
    retentive: bool = True,
    radix: str = "decimal",
) -> dict[str, Any]:
    """[16] Create, resize, or inspect Memory Data Blocks (IDD=9001) and Heap Items."""
    return _ctrl.manage_data_blocks_and_heap_items(
        action,
        name=name,
        data_type=data_type,
        size=size,
        string_max_len=string_max_len,
        retentive=retentive,
        radix=radix,
    )


@mcp.tool()
@_safe_tool
def dmd_manage_memory_image_regions(
    action: str,
    block_name: str | None = None,
    start_index: int = 0,
    count: int = 1,
    csv_path: str | None = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[17] Manage Memory Image Manager regions (ID=37187 / IDD=8767) with W088 safety."""
    return _ctrl.manage_memory_image_regions(
        action,
        block_name=block_name,
        start_index=start_index,
        count=count,
        csv_path=csv_path,
        confirm_live_plc=confirm_live_plc,
    )


@mcp.tool()
@_safe_tool
def dmd_generate_and_parse_memory_csv(
    action: str,
    csv_path: str,
    records: list[dict[str, Any]] | None = None,
    udt_schema: str | None = None,
) -> dict[str, Any]:
    """[18] Generate, parse, or validate Do-more 2.11 Memory Data CSV files (Bit, Numeric, String, Shared-UDT)."""
    return generate_and_parse_memory_csv(action, csv_path, records=records, udt_schema=udt_schema)


@mcp.tool()
@_safe_tool
def dmd_import_export_plc_memory_data(
    action: str,
    csv_path: str,
    ranges: list[dict[str, Any]] | None = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[19] Import (ID=37401 / IDD=20809) or Export (ID=37400 / IDD=20808) live PLC Memory Data CSV."""
    return _ctrl.import_export_plc_memory_data(action, csv_path, ranges=ranges, confirm_live_plc=confirm_live_plc)


# ===========================================================================
# DOMAIN 4: BRX CPU, POM, RACK I/O & ANALOG/SPECIALTY HARDWARE SETUP (20-26)
# ===========================================================================

@mcp.tool()
@_safe_tool
def dmd_lookup_brx_hardware_catalog(
    query: str | None = None,
    category: str = "all",
    check_rack_power_budget: list[str] | None = None,
) -> dict[str, Any]:
    """[20] Query all 146+ BX-* hardware models across 11 categories and compute 24VDC rack power budget."""
    return lookup_brx_hardware(query=query, category=category, check_rack_power_budget=check_rack_power_budget)


@mcp.tool()
@_safe_tool
def dmd_configure_cpu_general(
    watchdog_ms: int | None = None,
    timesync_mode: str | None = None,
    sntp_server: str | None = None,
    tls_timeslice_us: int | None = None,
    retentive_ranges: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """[21] Configure BRX CPU general settings (watchdog, TimeSync/SNTP, TLS time slice, retentive ranges)."""
    return _ctrl.drive_system_config(
        "cpu_general",
        settings={
            "watchdog_ms": watchdog_ms,
            "timesync_mode": timesync_mode,
            "sntp_server": sntp_server,
            "tls_timeslice_us": tls_timeslice_us,
            "retentive_ranges": retentive_ranges,
        },
    )


@mcp.tool()
@_safe_tool
def dmd_configure_brx_pom(
    pom_type: str,
    ip_mode: str | None = None,
    ip_address: str | None = None,
    subnet_mask: str | None = None,
    gateway: str | None = None,
    opcua_config: dict[str, Any] | None = None,
    sparkplug_config: dict[str, Any] | None = None,
    serial_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """[22] Configure BRX POM (BX-P-OPCUA, BX-P-SPARK, BX-P-ECOMEX, BX-P-ECOMLT, BX-P-SER, BX-P-USB-B/C)."""
    warnings = _ctrl.validate_ip_settings(ip_address, subnet_mask, gateway)
    res = _ctrl.drive_system_config(
        "pom",
        settings={
            "pom_type": pom_type,
            "ip_mode": ip_mode,
            "ip_address": ip_address,
            "opcua_config": opcua_config,
            "sparkplug_config": sparkplug_config,
            "serial_config": serial_config,
        },
    )
    res.update({"pom_type": pom_type, "warnings": warnings})
    return res


@mcp.tool()
@_safe_tool
def dmd_configure_local_io_master_and_rack(
    action: str,
    master_mode: str | None = None,
    slot: int | None = None,
    module_part: str | None = None,
    optional: bool = False,
    config_name: str | None = None,
) -> dict[str, Any]:
    """[23] Configure BRX Local I/O Master and add/remove expansion modules using verified Menu 15748 IDs."""
    hw = get_hardware_kb().get("models", {})
    cmd_id = hw.get((module_part or "").upper(), {}).get("add_module_cmd_id")
    return _ctrl.drive_system_config(
        "local_io",
        settings={
            "action": action,
            "master_mode": master_mode,
            "slot": slot,
            "module_part": module_part,
            "add_module_cmd_id": cmd_id,
            "optional": optional,
            "config_name": config_name,
        },
    )


@mcp.tool()
@_safe_tool
def dmd_configure_io_address_mappings(
    mode: str = "compute",
    cpu_model: str | None = None,
    rack_modules: list[str] | None = None,
    manual_overrides: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """[24] Compute exact BRX X/Y/WX/WY/RX/RY I/O mappings (36-pt X24 & 12-pt 16-bit stride) or configure IDD=20210."""
    if mode.strip().lower() == "compute":
        return compute_brx_io_mappings(cpu_model or "BX-DM1E-36ED23", rack_modules, manual_overrides)
    return _ctrl.drive_system_config(
        "io_mappings",
        settings={"mode": mode, "cpu_model": cpu_model, "rack_modules": rack_modules, "manual_overrides": manual_overrides},
    )


@mcp.tool()
@_safe_tool
def dmd_configure_analog_and_temp(
    target: str,
    slot: int | None = None,
    channels: list[dict[str, Any]] | None = None,
    temp_scale: str | None = None,
    ac_rejection: str | None = None,
) -> dict[str, Any]:
    """[25] Configure BRX onboard or expansion analog & universal temperature (BX-xxUT) channels."""
    return _ctrl.drive_system_config(
        "analog_temp",
        settings={"target": target, "slot": slot, "channels": channels or [], "temp_scale": temp_scale, "ac_rejection": ac_rejection},
    )


@mcp.tool()
@_safe_tool
def dmd_configure_specialty_io_modules(module_type: str, slot: int | None = None, settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """[26] Configure specialty BRX I/O modules (BX-16TD2W diagnostics, SPI Port, CTRIO2)."""
    return _ctrl.drive_system_config("specialty_io", settings={"module_type": module_type, "slot": slot, "settings": settings or {}})


# ===========================================================================
# DOMAIN 5: BRX HIGH-SPEED I/O, INTERRUPTS, MOTION/AXIS, PWM, TDO & CAMMING (27-33)
# ===========================================================================

@mcp.tool()
@_safe_tool
def dmd_configure_discrete_input_filters(target: str, slot: int | None = None, filters: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """[27] Configure BRX onboard or BX-HSIO discrete input response filters (13.33ns base clock)."""
    return _ctrl.drive_system_config("input_filters", settings={"target": target, "slot": slot, "filters": filters or []})


@mcp.tool()
@_safe_tool
def dmd_configure_hsio_input_functions(
    target: str,
    function_index: int,
    func_type: str,
    device_name: str,
    input_pins: dict[str, Any],
    slot: int | None = None,
    reset_config: dict[str, Any] | None = None,
    scaling: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """[28] Configure BRX High-Speed I/O Input Functions (Counter, Edge Timer, Dual-Edge Timer, Pulse Catch)."""
    return _ctrl.drive_system_config(
        "hsio_functions",
        settings={
            "target": target,
            "slot": slot,
            "function_index": function_index,
            "func_type": func_type,
            "device_name": device_name,
            "input_pins": input_pins,
            "reset_config": reset_config,
            "scaling": scaling,
        },
    )


@mcp.tool()
@_safe_tool
def dmd_configure_motion_axes(
    target: str,
    axis_index: int,
    axis_name: str,
    mode: str,
    slot: int | None = None,
    pulse_mode: str = "step_dir",
    encoder_feedback: str = "open_loop_pulse",
    encoder_source: str | None = None,
    limits: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """[29] Configure BRX onboard or BX-HSIO Motion Axes (IDD=21086)."""
    return _ctrl.drive_system_config(
        "motion_axes",
        settings={
            "target": target,
            "slot": slot,
            "axis_index": axis_index,
            "axis_name": axis_name,
            "mode": mode,
            "pulse_mode": pulse_mode,
            "encoder_feedback": encoder_feedback,
            "encoder_source": encoder_source,
            "limits": limits,
        },
    )


@mcp.tool()
@_safe_tool
def dmd_configure_pwm_outputs(
    target: str,
    channel_index: int,
    device_name: str,
    slot: int | None = None,
    enabled: bool = True,
    output_pin: str | None = None,
) -> dict[str, Any]:
    """[30] Configure BRX PWM Output channels (IDD=20834)."""
    return _ctrl.drive_system_config(
        "pwm",
        settings={"target": target, "slot": slot, "channel_index": channel_index, "device_name": device_name, "enabled": enabled, "output_pin": output_pin},
    )


@mcp.tool()
@_safe_tool
def dmd_configure_tdo_and_camming(
    table_type: str,
    name: str,
    source_register: str | None = None,
    use_scaling: bool = False,
    default_output_state: bool = False,
    entries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """[31] Configure TDO Preset (37232), TDO PLS (37231), or AXCAM (37230) tables."""
    return _ctrl.configure_tdo_and_camming(
        table_type,
        name,
        source_register=source_register,
        use_scaling=use_scaling,
        default_output_state=default_output_state,
        entries=entries,
    )


@mcp.tool()
@_safe_tool
def dmd_configure_hw_interrupt_triggers(
    trigger_type: str,
    index: int,
    enabled: bool = True,
    isr_block_name: str = "",
    event_expression: str | None = None,
    timer_mode: str | None = None,
    timer_duration_us: int | None = None,
    match_source: str | None = None,
    match_value: int | None = None,
) -> dict[str, Any]:
    """[32] Configure BRX Hardware Interrupt Triggers (Input Events 1-4, HW Timers 1-4, Match Registers)."""
    return _ctrl.drive_system_config(
        "hw_interrupts",
        settings={
            "trigger_type": trigger_type,
            "index": index,
            "enabled": enabled,
            "isr_block_name": isr_block_name,
            "event_expression": event_expression,
            "timer_mode": timer_mode,
            "timer_duration_us": timer_duration_us,
            "match_source": match_source,
            "match_value": match_value,
        },
    )


@mcp.tool()
@_safe_tool
def dmd_build_axscript_motion_sequence(axis_device: str, steps: list[dict[str, Any]], template: str = "custom") -> dict[str, Any]:
    """[33] Build and validate a Do-more 2.11 AXSCRIPT motion sequence mnemonic."""
    return build_axscript_sequence(axis_device, steps, template=template)


# ===========================================================================
# DOMAIN 6: FIELDBUS, REMOTE I/O & INDUSTRIAL PROTOCOL CONFIGURATION (34-42)
# ===========================================================================

@mcp.tool()
@_safe_tool
def dmd_configure_serial_ports(
    target: str,
    protocol: str,
    slot: int | None = None,
    port: str = "A",
    baud: int = 19200,
    data_bits: int = 8,
    parity: str = "none",
    stop_bits: int = 1,
    physical: str = "rs232",
    device_name: str | None = None,
    station_address: int = 1,
) -> dict[str, Any]:
    """[34] Configure @IntSerial, BX-P-SER POM, or BX-SERIO / -2 / -4 serial ports."""
    return _ctrl.drive_system_config(
        "serial_ports",
        settings={
            "target": target,
            "slot": slot,
            "port": port,
            "protocol": protocol,
            "baud": baud,
            "data_bits": data_bits,
            "parity": parity,
            "stop_bits": stop_bits,
            "physical": physical,
            "device_name": device_name,
            "station_address": station_address,
        },
    )


@mcp.tool()
@_safe_tool
def dmd_configure_ethernet_io_master(
    action: str,
    adapter: str = "primary",
    slave_name: str | None = None,
    slave_type: str | None = None,
    ip_address: str | None = None,
    poll_rate_ms: int = 10,
) -> dict[str, Any]:
    """[35] Configure Ethernet I/O Master and remote BX-DMIO / BX-EBC100 slaves (IDD=20341)."""
    return _ctrl.drive_system_config(
        "ethernet_io_master",
        settings={"action": action, "adapter": adapter, "slave_name": slave_name, "slave_type": slave_type, "ip_address": ip_address, "poll_rate_ms": poll_rate_ms},
    )


@mcp.tool()
@_safe_tool
def dmd_manage_eds_repository(action: str, eds_path: str | None = None, vendor_filter: str | None = None) -> dict[str, Any]:
    """[36] List, parse, or import ODVA EtherNet/IP .EDS files in Do-more Profiles\\EDS."""
    return manage_eds_repository(action, profiles_dir=_cfg.profiles_dir, eds_path=eds_path, vendor_filter=vendor_filter)


@mcp.tool()
@_safe_tool
def dmd_configure_ethernet_ip_scanner(
    action: str,
    adapter_name: str | None = None,
    ip_address: str | None = None,
    eds_file: str | None = None,
    connection_name: str | None = None,
    rpi_ms: int = 20,
    t2o_element: str | None = None,
    o2t_element: str | None = None,
    generate_udt_field_names: bool = True,
) -> dict[str, Any]:
    """[37] Configure Do-more 2.11 EtherNet/IP Scanner (IDD=21450, up to 32 adapters, 504-byte assemblies)."""
    return _ctrl.drive_system_config(
        "eip_scanner",
        settings={
            "action": action,
            "adapter_name": adapter_name,
            "ip_address": ip_address,
            "eds_file": eds_file,
            "connection_name": connection_name,
            "rpi_ms": rpi_ms,
            "t2o_element": t2o_element,
            "o2t_element": o2t_element,
            "generate_udt_field_names": generate_udt_field_names,
        },
    )


@mcp.tool()
@_safe_tool
def dmd_configure_ethernet_ip_adapter(
    enabled: bool = True,
    max_sessions: int = 16,
    port: int = 44818,
    inactivity_timeout_s: int = 60,
    blocks: list[dict[str, Any]] | None = None,
    export_brx_eds_path: str | None = None,
) -> dict[str, Any]:
    """[38] Configure BRX EtherNet/IP Server/Adapter (IDD=20823)."""
    return _ctrl.drive_system_config(
        "eip_adapter",
        settings={
            "enabled": enabled,
            "max_sessions": max_sessions,
            "port": port,
            "inactivity_timeout_s": inactivity_timeout_s,
            "blocks": blocks or [],
            "export_brx_eds_path": export_brx_eds_path,
        },
    )


@mcp.tool()
@_safe_tool
def dmd_manage_modbus_device_profiles(action: str, profile_name: str | None = None, profile_spec: dict[str, Any] | None = None) -> dict[str, Any]:
    """[39] List, parse, or generate Modbus Device Profiles (.mdp) in Do-more Profiles."""
    return manage_modbus_profiles(action, profiles_dir=_cfg.profiles_dir, profile_name=profile_name, profile_spec=profile_spec)


@mcp.tool()
@_safe_tool
def dmd_configure_modbus_io_scanner(
    action: str,
    device_name: str | None = None,
    profile_name: str | None = None,
    client_device: str = "@IntModTCPClient",
    ip_address: str | None = None,
    unit_id: int = 1,
    read_interval_ms: int = 100,
    write_interval_ms: int = 250,
    register_maps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """[40] Configure Do-more Modbus I/O Scanner (IDD=21444 / 20853)."""
    return _ctrl.drive_system_config(
        "modbus_scanner",
        settings={
            "action": action,
            "device_name": device_name,
            "profile_name": profile_name,
            "client_device": client_device,
            "ip_address": ip_address,
            "unit_id": unit_id,
            "read_interval_ms": read_interval_ms,
            "write_interval_ms": write_interval_ms,
            "register_maps": register_maps,
        },
    )


@mcp.tool()
@_safe_tool
def dmd_configure_modbus_and_peerlink(
    modbus_server_enabled: bool | None = None,
    modbus_port: int = 502,
    modbus_max_sessions: int = 16,
    modbus_timeout_s: int = 60,
    dmpp_ack_timeout_ms: int | None = None,
    dmpp_cmd_timeout_ms: int | None = None,
    dmpp_retries: int | None = None,
) -> dict[str, Any]:
    """[41] Configure Modbus/TCP Server (IDD=21439) and DMPP RX/WX Peerlink settings (IDD=21081)."""
    return _ctrl.drive_system_config(
        "modbus_peerlink",
        settings={
            "modbus_server_enabled": modbus_server_enabled,
            "modbus_port": modbus_port,
            "modbus_max_sessions": modbus_max_sessions,
            "modbus_timeout_s": modbus_timeout_s,
            "dmpp_ack_timeout_ms": dmpp_ack_timeout_ms,
            "dmpp_cmd_timeout_ms": dmpp_cmd_timeout_ms,
            "dmpp_retries": dmpp_retries,
        },
    )


@mcp.tool()
@_safe_tool
def dmd_configure_comm_devices(action: str, device_type: str, device_name: str, config: dict[str, Any]) -> dict[str, Any]:
    """[42] Configure System Config Comm Devices (MQTT, SMTP, FTP, TCP, UDP, Modbus, EIP) enforcing 15-char name rules."""
    clean_name = device_name.lstrip("@")
    if len(clean_name) > 15 or (clean_name and clean_name[0].isdigit()):
        return {"ok": False, "error": f"Invalid Do-more device name '{device_name}' (max 15 chars after '@', cannot start with digit)."}
    return _ctrl.drive_system_config(
        "comm_devices",
        open_cmd_name="device_configuration",
        open_cmd_id=40543,
        settings={"action": action, "device_type": device_type, "device_name": f"@{clean_name}", "config": config},
    )


# ===========================================================================
# DOMAIN 7: NETWORK SERVICES, CYBERSECURITY, CERTIFICATES & ACCESS CONTROL (43-47)
# ===========================================================================

@mcp.tool()
@_safe_tool
def dmd_configure_ip_and_web_rest_server(
    ip_mode: str | None = None,
    ip_address: str | None = None,
    subnet_mask: str | None = None,
    gateway: str | None = None,
    dns_server: str | None = None,
    http_enabled: bool | None = None,
    http_port: int = 80,
    http_max_sessions: int = 8,
    enable_rest_api: bool | None = None,
    enable_user_http_headers: bool | None = None,
) -> dict[str, Any]:
    """[43] Configure BRX IP Address and HTTP Web / REST API Server (IDD=20847)."""
    errs = _ctrl.validate_ip_settings(ip_address, subnet_mask, gateway)
    if errs:
        return {"ok": False, "error": "; ".join(errs)}
    return _ctrl.drive_system_config(
        "ip_http_rest",
        settings={
            "ip_mode": ip_mode,
            "ip_address": ip_address,
            "subnet_mask": subnet_mask,
            "gateway": gateway,
            "dns_server": dns_server,
            "http_enabled": http_enabled,
            "http_port": http_port,
            "http_max_sessions": http_max_sessions,
            "enable_rest_api": enable_rest_api,
            "enable_user_http_headers": enable_user_http_headers,
        },
    )


@mcp.tool()
@_safe_tool
def dmd_configure_eth_security_whitelists(
    primary_domore_policy: str | None = None,
    ecomex_domore_policy: str | None = None,
    disabled_protocols: list[str] | None = None,
    whitelist_service: str | None = None,
    whitelist_entries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """[44] Configure 2.10.2+ Encrypted Do-more Protocol ($EthSecrtyPolicy DST73, IDD=20877) and IP Whitelists (IDD=20848)."""
    return _ctrl.drive_system_config(
        "eth_security",
        settings={
            "primary_domore_policy": primary_domore_policy,
            "ecomex_domore_policy": ecomex_domore_policy,
            "disabled_protocols": disabled_protocols,
            "whitelist_service": whitelist_service,
            "whitelist_entries": whitelist_entries,
        },
    )


@mcp.tool()
@_safe_tool
def dmd_manage_tls_certificates(
    action: str,
    server_name: str | None = None,
    application_uri: str | None = None,
    endpoint_ips: list[str] | None = None,
    lifetime_years: int = 10,
    cert_path: str | None = None,
    remote_host: str | None = None,
) -> dict[str, Any]:
    """[45] Inspect X.509 PEM certs or manage Do-more 2.11 TLS Certificate Sets (IDD=9270/20878)."""
    if action == "inspect_pem" and cert_path and Path(cert_path).is_file():
        from cryptography import x509

        cert = x509.load_pem_x509_certificate(Path(cert_path).read_bytes())
        return {
            "ok": True,
            "action": action,
            "cert_summary": {
                "subject": cert.subject.rfc4514_string(),
                "issuer": cert.issuer.rfc4514_string(),
                "not_before": str(cert.not_valid_before_utc),
                "not_after": str(cert.not_valid_after_utc),
            },
            "output_files": [cert_path],
        }
    return _ctrl.drive_system_config(
        "tls_certs",
        settings={
            "action": action,
            "server_name": server_name,
            "application_uri": application_uri,
            "endpoint_ips": endpoint_ips,
            "lifetime_years": lifetime_years,
            "cert_path": cert_path,
            "remote_host": remote_host,
        },
    )


@mcp.tool()
@_safe_tool
def dmd_configure_plc_users_and_passwords(
    action: str,
    username: str | None = None,
    password: str | None = None,
    privileges: list[str] | None = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[46] Configure BRX PLC Users & Passwords (ID=37011 / IDD=20262); passwords are redacted from audit logs."""
    return _ctrl.configure_plc_users_and_passwords(
        action,
        username=username,
        password=password,
        privileges=privileges,
        confirm_live_plc=confirm_live_plc,
    )


@mcp.tool()
@_safe_tool
def dmd_configure_code_block_protection(
    block_name: str,
    action: str,
    protection_level: str | None = None,
    password: str = "",
    new_password: str | None = None,
) -> dict[str, Any]:
    """[47] Configure Code-Block protection level (warns that locked blocks are never exported to _EXPORT_DMD.txt)."""
    return _ctrl.configure_code_block_protection(
        block_name,
        action,
        protection_level=protection_level,
        password=password,
        new_password=new_password,
    )


# ===========================================================================
# DOMAIN 8: CONTROL LOGIC SYNTHESIS, CODE-BLOCKS, MNEMONICS & ANALYSIS (48-56)
# ===========================================================================

@mcp.tool()
@_safe_tool
def dmd_lookup_instruction_set(query: str, category: str | None = None, cpu_filter: str = "BRX") -> dict[str, Any]:
    """[48] Search the 400+ Do-more 2.11.2 instruction catalog."""
    return lookup_instruction_set(query, category=category, cpu_filter=cpu_filter)


@mcp.tool()
@_safe_tool
def dmd_parse_project_export(export_txt_path: str, include_rungs: bool = True, code_block_filter: list[str] | None = None) -> dict[str, Any]:
    """[49] Parse a _EXPORT_DMD.txt file into structured AST (CPU, SYS_CONFIG, DEVICE, UDT, MEM, Code-Blocks, Docs)."""
    p = Path(export_txt_path)
    if not p.is_file():
        return {"ok": False, "error": f"Export file not found: {p}"}
    ast = parse_project_export(p.read_text(encoding="utf-8", errors="replace"))
    filt = {b.lower() for b in code_block_filter} if code_block_filter else None
    blocks = [b.to_dict(include_rungs=include_rungs) for b in ast.code_blocks if not filt or b.name.lower() in filt]
    udt_lines = ast.sections["UDT_CONFIG"].lines if "UDT_CONFIG" in ast.sections else []
    return {
        "ok": True,
        "cpu_model": ast.cpu_model,
        "has_sys_config": ast.has_sys_config,
        "has_sys_config2": ast.has_sys_config2,
        "devices": ast.sections["DEVICE"].lines if "DEVICE" in ast.sections else [],
        "udt_definitions": parse_udt_config_blocks(udt_lines),
        "udt_raw_lines": udt_lines,
        "mem_config": ast.sections["MEM_CONFIG"].lines if "MEM_CONFIG" in ast.sections else [],
        "code_blocks": blocks,
        "element_doc_count": len(ast.element_docs),
        "element_doc_sample": [d.to_dict() for d in ast.element_docs[:20]],
    }


@mcp.tool()
@_safe_tool
def dmd_manage_code_blocks_and_order(
    action: str,
    block_type: str | None = None,
    block_name: str | None = None,
    time_slice_us: int | None = None,
    task_mode: str | None = None,
    sub_params: dict[str, Any] | None = None,
    ordered_block_names: list[str] | None = None,
) -> dict[str, Any]:
    """[50] Manage Code-Blocks (create/delete via Plane 1 AST or ID=37269) and Execution Order (ID=40531)."""
    return _ctrl.manage_code_blocks_and_order(
        action,
        block_type=block_type,
        block_name=block_name,
        time_slice_us=time_slice_us,
        task_mode=task_mode,
        sub_params=sub_params,
        ordered_block_names=ordered_block_names,
    )


@mcp.tool()
@_safe_tool
def dmd_build_print_and_json_scripts(script_type: str, spec: dict[str, Any]) -> dict[str, Any]:
    """[51] Build STRPRINT, EMAIL, DMLOGGER, JSONBUILD, or JSONPARSE mnemonic scripts."""
    return build_print_or_json_script(script_type, spec)


@mcp.tool()
@_safe_tool
def dmd_validate_mnemonics(content_or_path: str, is_file_path: bool = False, strict_2_11_rules: bool = True) -> dict[str, Any]:
    """[52] Run offline Do-more 2.11.2 static compiler validation (UDT_CONFIG, NOT vs INV, casts, subscripts, comments, IIoT flags)."""
    return validate_mnemonics(content_or_path, is_file_path=is_file_path, strict_2_11_rules=strict_2_11_rules)


@mcp.tool()
@_safe_tool
def dmd_patch_project_export(
    source_txt_path: str,
    output_txt_path: str,
    add_or_replace_blocks: dict[str, dict[str, Any]] | None = None,
    delete_blocks: list[str] | None = None,
    add_udts: list[dict[str, Any]] | None = None,
    add_mem_entries: list[dict[str, Any]] | None = None,
    upsert_element_docs: list[dict[str, Any]] | None = None,
    validate_after_patch: bool = True,
) -> dict[str, Any]:
    """[53] Patch _EXPORT_DMD.txt while preserving #BEGIN SYS_CONFIG byte-for-byte and auto-injecting heap items."""
    res = patch_project_export(
        source_txt_path,
        output_txt_path,
        add_or_replace_blocks=add_or_replace_blocks,
        delete_blocks=delete_blocks,
        add_udts=add_udts,
        add_mem_entries=add_mem_entries,
        upsert_element_docs=upsert_element_docs,
    )
    if validate_after_patch and res.get("ok"):
        val = validate_mnemonics(output_txt_path, is_file_path=True)
        res["validation_errors"] = val["errors"]
        res["ok"] = val["ok"]
    else:
        res["validation_errors"] = []
    return res


@mcp.tool()
@_safe_tool
def dmd_insert_instructions_from_file(
    rungs_or_blocks: list[str],
    target_code_block: str = "$Main",
    insert_position: str = "end",
    validate_first: bool = True,
) -> dict[str, Any]:
    """[54] Validate and insert mnemonic rungs/blocks into open Designer project via Tools->Insert Instructions (ID=37086)."""
    snippet = "\r\n".join(rungs_or_blocks) + "\r\n"
    if validate_first:
        val = validate_mnemonics(snippet)
        if not val["ok"]:
            return {"ok": False, "snippet_path": None, "compiler_errors": val["errors"], "inserted_count": 0}
    snip_path = Path(_cfg.public_docs_dir) / "Temp" / "mcp_insert_snippet.txt"
    snip_path.parent.mkdir(parents=True, exist_ok=True)
    snip_path.write_text(snippet, encoding="utf-8")
    return _ctrl.insert_instructions_from_file(
        str(snip_path),
        target_code_block=target_code_block,
        insert_position=insert_position,
        inserted_count=len(rungs_or_blocks),
    )


@mcp.tool()
@_safe_tool
def dmd_search_replace_and_xref(
    action: str,
    element_or_instruction: str,
    replace_with: str | None = None,
    move_documentation: bool = False,
    scope: str = "full",
    export_txt_path: str | None = None,
) -> dict[str, Any]:
    """[55] Search, replace (persisting to disk with backup), or cross-reference elements/instructions via AST or IDE.

    action: find | find_all | replace | xref | usage_map.
    """
    cmd_map = {
        "find": ("find", 36901),
        "find_all": ("find_all", 37446),
        "replace": ("replace", 36903),
        "xref": ("cross_reference_view", 37205),
        "usage_map": ("cross_reference_view", 37205),
    }
    act = action.strip().lower()
    if act not in cmd_map:
        return {"ok": False, "error": f"Unsupported search/xref action: {action!r} (use {', '.join(cmd_map)})"}
    if export_txt_path and Path(export_txt_path).is_file():
        ast = parse_project_export(Path(export_txt_path).read_text(encoding="utf-8", errors="replace"))
        return search_and_xref_ast(
            ast,
            element_or_instruction,
            action=act,
            replace_with=replace_with,
            persist_path=export_txt_path if act == "replace" else None,
            safety=_safety,
        )
    cname, cid = cmd_map[act]
    return _ctrl.dispatch_ide_command(
        cname,
        cid,
        details={"action": action, "target": element_or_instruction, "replace_with": replace_with, "move_documentation": move_documentation, "scope": scope},
    )


@mcp.tool()
@_safe_tool
def dmd_run_program_check_and_rules(
    accept_first: bool = True,
    save_after: bool = False,
    ignore_rule_ids: list[str] | None = None,
    unignore_rule_ids: list[str] | None = None,
) -> dict[str, Any]:
    """[56] Accept rungs (F8/36888), run Program Check (37114), and return structured error/warning/message counts."""
    return _ctrl.run_program_check_and_rules(
        accept_first=accept_first,
        save_after=save_after,
        ignore_rule_ids=ignore_rule_ids,
        unignore_rule_ids=unignore_rule_ids,
    )


# ===========================================================================
# DOMAIN 9: ELEMENT DOCUMENTATION, SYMBOLIC CONSTANTS, IIoT FLAGS & C-MORE (57-61)
# ===========================================================================

@mcp.tool()
@_safe_tool
def dmd_manage_element_docs_and_consts(
    action: str,
    records: list[dict[str, Any]] | None = None,
    constant_name: str | None = None,
    constant_value: str | None = None,
) -> dict[str, Any]:
    """[57] Manage Element Documentation (36907 / Plane 1 upsert), Symbolic Constants (37074), Clean Doc DB (37075), and Nicknames (36908)."""
    return _ctrl.manage_element_docs_and_consts(
        action,
        records=records,
        constant_name=constant_name,
        constant_value=constant_value,
    )


@mcp.tool()
@_safe_tool
def dmd_configure_iiot_element_exposure(
    mappings: list[dict[str, Any]],
    apply_via_import: bool = True,
    export_txt_path: str | None = None,
) -> dict[str, Any]:
    """[58] Validate and apply 2.11 IIoT ELEMENT_DOC FLAGS (REST, BX-P-OPCUA <=500, BX-P-SPARK <=300) to _EXPORT_DMD.txt / Designer."""
    opcua_cnt = 0
    spark_cnt = 0
    warnings: list[str] = []
    upsert_docs: list[dict[str, Any]] = []

    for m in mappings:
        el = str(m.get("element", "")).strip()
        if not el:
            return {"ok": False, "error": "Each mapping entry must specify 'element'."}
        if re.match(r"^(SC|UN)\d+$", el, re.IGNORECASE):
            return {"ok": False, "error": f"Symbolic Constant / Unassigned Nickname '{el}' cannot carry IIoT FLAGS."}
        rest = str(m.get("rest") or "REST_READONLY").upper()
        if rest == "REST_READWRITE":
            return {"ok": False, "error": "REST_READWRITE is invalid in Do-more 2.11; REST API is read-only (use REST_READONLY or REST_DISABLED)."}
        if rest not in ("REST_READONLY", "REST_DISABLED"):
            return {"ok": False, "error": f"Invalid REST flag '{rest}'."}
        opc = str(m.get("opcua") or "OPCUA_DISABLED").upper()
        if opc not in ("OPCUA_DISABLED", "OPCUA_READONLY", "OPCUA_READWRITE"):
            return {"ok": False, "error": f"Invalid OPC UA flag '{opc}'."}
        spk = str(m.get("sparkplug") or "SPARK_DISABLED").upper()
        if spk not in ("SPARK_DISABLED", "SPARK_READONLY", "SPARK_READWRITE"):
            return {"ok": False, "error": f"Invalid Sparkplug flag '{spk}'."}
        if opc in ("OPCUA_READONLY", "OPCUA_READWRITE"):
            opcua_cnt += 1
        if spk in ("SPARK_READONLY", "SPARK_READWRITE"):
            spark_cnt += 1
        upsert_docs.append(
            {
                "element": el,
                "nickname": str(m.get("nickname", "")),
                "extra_info": str(m.get("extra_info", "")),
                "description": str(m.get("description", "")),
                "flags": f"FLAGS = {rest} {spk} {opc}",
            }
        )

    if opcua_cnt > 500:
        return {"ok": False, "error": f"OPC UA exposure ({opcua_cnt}) exceeds BX-P-OPCUA limit of 500 data points."}
    if spark_cnt > 300:
        return {"ok": False, "error": f"Sparkplug B exposure ({spark_cnt}) exceeds BX-P-SPARK limit of 300 tags."}

    applied_to_file: str | None = None
    imported_to_designer = False
    import_result: dict[str, Any] | None = None

    if apply_via_import and upsert_docs:
        designer_open = _ctrl.find_designer_window() is not None
        if export_txt_path:
            target_txt = Path(export_txt_path).resolve()
            if not target_txt.is_file():
                return {"ok": False, "error": f"export_txt_path not found: {target_txt}"}
            _safety.backup_file(target_txt, reason="pre_iiot_flags_patch")
        else:
            if not designer_open:
                return {"ok": False, "error": "DmDesigner.exe is not running and no export_txt_path was provided for apply_via_import=True."}
            target_txt = Path(_cfg.public_docs_dir) / "Temp" / "mcp_iiot_exposure_patch.txt"
            exp_res = _ctrl.export_project(output_path=str(target_txt))
            if not exp_res.get("ok"):
                return exp_res

        patch_res = patch_project_export(str(target_txt), str(target_txt), upsert_element_docs=upsert_docs)
        val = validate_mnemonics(str(target_txt), is_file_path=True)
        if not patch_res.get("ok") or not val.get("ok"):
            return {"ok": False, "error": "IIoT ELEMENT_DOC validation failed", "validation_errors": val.get("errors", [])}
        applied_to_file = str(target_txt)

        if designer_open:
            import_result = _ctrl.import_project(str(target_txt), save_dmd_path=_ctrl._active_project_path)
            imported_to_designer = bool(import_result.get("ok"))
            if not imported_to_designer:
                return {"ok": False, "error": "Designer import failed after IIoT ELEMENT_DOC patch", "import_result": import_result}

    return {
        "ok": True,
        "opcua_total_count": opcua_cnt,
        "sparkplug_total_count": spark_cnt,
        "warnings": warnings,
        "apply_via_import": apply_via_import,
        "export_txt_path": applied_to_file,
        "imported_to_designer": imported_to_designer,
        "import_result": import_result,
    }


@mcp.tool()
@_safe_tool
def dmd_import_export_element_doc_csv(
    action: str,
    csv_path: str,
    records: list[dict[str, Any]] | None = None,
    import_behavior: str = "merge_csv_priority",
) -> dict[str, Any]:
    """[59] Parse, generate, export (ID=37082), or import (ID=37081) Element Documentation CSV."""
    act = action.strip().lower()
    if act == "parse":
        return parse_element_doc_csv(csv_path)
    if act == "generate":
        return generate_element_doc_csv(csv_path, records or [])
    return _ctrl.import_export_element_doc_csv(act, csv_path, import_behavior=import_behavior)


@mcp.tool()
@_safe_tool
def dmd_export_cmore_hmi_tags(
    output_csv_path: str,
    driver: str = "symbolic",
    include_used: bool = True,
    include_nicknamed: bool = True,
    include_system: bool = False,
    expand_udt_ranges: list[str] | None = None,
    bulk_tag_prefix: str | None = None,
) -> dict[str, Any]:
    """[60] Export Do-more 2.11 C-more HMI tags (ID=37490 / IDD=7747, 128-char tag names & UDT expansion)."""
    return _ctrl.export_cmore_hmi_tags(
        output_csv_path,
        driver=driver,
        include_used=include_used,
        include_nicknamed=include_nicknamed,
        include_system=include_system,
        expand_udt_ranges=expand_udt_ranges,
        bulk_tag_prefix=bulk_tag_prefix,
    )


@mcp.tool()
@_safe_tool
def dmd_print_project_documentation(
    output_pdf_path: str,
    views: list[str] | None = None,
    split_wide_rungs_new_page: bool = True,
) -> dict[str, Any]:
    """[61] Print project documentation to PDF via File->Print All (ID=36883 / IDD=4248)."""
    return _ctrl.print_project_documentation(
        output_pdf_path,
        views=views,
        split_wide_rungs_new_page=split_wide_rungs_new_page,
    )


# ===========================================================================
# DOMAIN 10: COMM LINKS, PLC DISCOVERY, ONLINE SYNC, DOWNLOAD/UPLOAD & MODE (62-68)
# ===========================================================================

@mcp.tool()
@_safe_tool
def dmd_discover_and_configure_new_plcs(
    action: str,
    target_mac_or_serial: str | None = None,
    ip_mode: str = "static",
    ip_address: str | None = None,
    subnet_mask: str | None = None,
    gateway: str | None = None,
    hostname: str | None = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[62] Scan PLCs, blink LED, assign out-of-box IP, or run DNS Lookup (ID=37133)."""
    return _ctrl.discover_and_configure_new_plcs(
        action,
        target_mac_or_serial=target_mac_or_serial,
        ip_mode=ip_mode,
        ip_address=ip_address,
        subnet_mask=subnet_mask,
        gateway=gateway,
        hostname=hostname,
        confirm_live_plc=confirm_live_plc,
    )


@mcp.tool()
@_safe_tool
def dmd_manage_comm_links(
    action: str,
    link_name: str | None = None,
    transport: str = "ethernet",
    ip_or_host: str | None = None,
    udp_port: int = 28784,
    com_port: str | None = None,
    baud: int = 38400,
    timeout_ms: int = 300,
) -> dict[str, Any]:
    """[63] Manage DMDCOMM.RST Communication Links (ID=36910 / IDD=29000/29015)."""
    return _ctrl.manage_comm_links(
        action,
        link_name=link_name,
        transport=transport,
        ip_or_host=ip_or_host,
        udp_port=udp_port,
        com_port=com_port,
        baud=baud,
        timeout_ms=timeout_ms,
    )


@mcp.tool()
@_safe_tool
def dmd_connect_disconnect_plc(
    action: str,
    link_name: str | None = None,
    sync_action: str = "use_disk",
    username: str | None = None,
    password: str | None = None,
) -> dict[str, Any]:
    """[64] Connect (36909/36874), disconnect (36919), or reopen session (37170) to a BRX PLC or DmSim."""
    return _ctrl.connect_disconnect_plc(action, link_name=link_name, sync_action=sync_action, username=username, password=password)


@mcp.tool()
@_safe_tool
def dmd_upload_from_plc(save_dmd_path: str | None = None, also_export_txt: bool = True) -> dict[str, Any]:
    """[65] Read Project from PLC (ID=36880)."""
    return _ctrl.upload_from_plc(save_dmd_path=save_dmd_path, also_export_txt=also_export_txt)


@mcp.tool()
@_safe_tool
def dmd_download_to_plc(
    allow_program_mode_transition: bool = True,
    return_to_run_after: bool = True,
    include_memory_images: bool = False,
    project_notes: str | None = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[66] Safety-guarded Write Project to PLC (ID=36882 / IDD=9008)."""
    return _ctrl.download_to_plc(
        allow_program_mode_transition=allow_program_mode_transition,
        return_to_run_after=return_to_run_after,
        include_memory_images=include_memory_images,
        project_notes=project_notes,
        confirm_live_plc=confirm_live_plc,
    )


@mcp.tool()
@_safe_tool
def dmd_set_plc_mode_and_clock(
    mode: str | None = None,
    set_clock_to_pc: bool = False,
    manual_iso_datetime: str | None = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[67] Safety-guarded PLC Mode switch (36911 / IDD=4189) and Set PLC Clock (37189 / IDD=20201)."""
    return _ctrl.set_plc_mode_and_clock(
        mode=mode,
        set_clock_to_pc=set_clock_to_pc,
        manual_iso_datetime=manual_iso_datetime,
        confirm_live_plc=confirm_live_plc,
    )


@mcp.tool()
@_safe_tool
def dmd_clear_or_reinit_plc(
    action: str,
    clear_targets: list[str] | None = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[68] Clear PLC Memory (37008 / IDD=20269) or Re-initialize PLC I/O (37227)."""
    return _ctrl.clear_or_reinit_plc(action, clear_targets=clear_targets, confirm_live_plc=confirm_live_plc)


# ===========================================================================
# DOMAIN 11: ONLINE EXECUTION DEBUGGING, SCAN CONTROL, STAGES & FORCES (69-72)
# ===========================================================================

@mcp.tool()
@_safe_tool
def dmd_toggle_live_status_and_change_value(
    action: str,
    element: str | None = None,
    value: Any = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[69] Toggle live ladder status (36915..36918) or read/write values via Change Value (36916 / IDD=4229)."""
    return _ctrl.toggle_live_status_and_change_value(action, element=element, value=value, confirm_live_plc=confirm_live_plc)


@mcp.tool()
@_safe_tool
def dmd_control_scan_execution(action: str, n_scans: int = 1, confirm_live_plc: bool = False) -> dict[str, Any]:
    """[70] Control Debug View (37126 / IDD=20282): Pause, Resume, Single Scan, N-Scans, Unsuspend All."""
    return _ctrl.control_scan_execution(action, n_scans=n_scans, confirm_live_plc=confirm_live_plc)


@mcp.tool()
@_safe_tool
def dmd_control_blocks_and_stages_online(
    action: str,
    block_name: str | None = None,
    stage_name: str | None = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[71] Online RUN/ENTASK/HALT/Suspend code-blocks and Enable/Disable Stages (40533..40561)."""
    return _ctrl.control_blocks_and_stages_online(action, block_name=block_name, stage_name=stage_name, confirm_live_plc=confirm_live_plc)


@mcp.tool()
@_safe_tool
def dmd_manage_io_and_element_forces(
    action: str,
    element: str | None = None,
    force_value: Any = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[72] Configure I/O and Element Forces (ID=37171 / IDD=20263)."""
    return _ctrl.manage_io_and_element_forces(action, element=element, force_value=force_value, confirm_live_plc=confirm_live_plc)


# ===========================================================================
# DOMAIN 12: LIVE COMMISSIONING VIEWS, PROTOCOL MONITORS & PID AUTO-TUNE (73-80)
# ===========================================================================

@mcp.tool()
@_safe_tool
def dmd_manage_data_views(
    action: str,
    dvw_path: str | None = None,
    elements: list[str] | None = None,
    edits: dict[str, Any] | None = None,
    export_path: str | None = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[73] Manage Data Views (.dvw, ID=36914): open, add elements, read status rows, stage/write edits, export CSV."""
    return _ctrl.open_and_read_mdi_view(
        "new_data_view",
        36914,
        is_live_plc_action=(action == "write_all_edits"),
        confirm_live_plc=confirm_live_plc,
        details={"action": action, "dvw_path": dvw_path, "elements": elements, "edits": edits, "export_path": export_path},
    )


@mcp.tool()
@_safe_tool
def dmd_manage_memory_views(
    action: str,
    block_name: str,
    display_format: str | None = None,
    fields_to_write: list[str] | None = None,
    csv_path: str | None = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[74] Manage Memory Views (ID=37412 / IDD=26609) with 2.11 binary format & Write Specific Fields."""
    return _ctrl.open_and_read_mdi_view(
        "new_memory_view",
        37412,
        is_live_plc_action=(action in ("write_edited", "write_specific_fields", "import_csv")),
        confirm_live_plc=confirm_live_plc,
        block_name=block_name,
        details={"action": action, "block_name": block_name, "display_format": display_format, "fields_to_write": fields_to_write, "csv_path": csv_path},
    )


@mcp.tool()
@_safe_tool
def dmd_manage_trend_views_and_archives(
    action: str,
    elements: list[str] | None = None,
    file_path: str | None = None,
    export_csv_path: str | None = None,
) -> dict[str, Any]:
    """[75] Manage Trend Views (ID=37135 / IDD=4319) and .trarc Trend Archives."""
    return _ctrl.open_and_read_mdi_view(
        "new_trend_view",
        37135,
        details={"action": action, "elements": elements, "file_path": file_path, "export_csv_path": export_csv_path},
    )


@mcp.tool()
@_safe_tool
def dmd_monitor_and_autotune_pid(
    action: str,
    pid_struct: str | None = None,
    tune_mode: str = "closed_loop",
    algorithm: str = "PID",
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[76] Open PID Overview (37259), PID View (37271), Auto-Tune Wizard (37257 / IDD=26124), or Tuning History (37267).

    action: open_overview | open_loop | start_autotune | read_tuning_history | insert_pidinit
    (start_autotune / insert_pidinit are live-PLC actions gated by confirm_live_plc).
    """
    cmd_map = {
        "open_overview": ("pid_overview", 37259),
        "open_loop": ("pid_view", 37271),
        "start_autotune": ("pid_auto_tune", 37257),
        "read_tuning_history": ("pid_tuning_history", 37267),
        "insert_pidinit": ("pid_view", 37271),
    }
    act = action.strip().lower()
    if act not in cmd_map:
        return {"ok": False, "error": f"Unsupported PID action: {action!r} (use {', '.join(cmd_map)})"}
    cname, cid = cmd_map[act]
    return _ctrl.open_and_read_mdi_view(
        cname,
        cid,
        is_live_plc_action=(act in ("start_autotune", "insert_pidinit")),
        confirm_live_plc=confirm_live_plc,
        details={"action": action, "pid_struct": pid_struct, "tune_mode": tune_mode, "algorithm": algorithm},
    )


@mcp.tool()
@_safe_tool
def dmd_inspect_system_info_and_event_logs(
    action: str,
    export_path: str | None = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[77] Inspect PLC System Information & Event Logs (ID=36913 / IDD=4201, 20265)."""
    return _ctrl.open_and_read_mdi_view(
        "system_information",
        36913,
        is_live_plc_action=action.startswith("clear_"),
        confirm_live_plc=confirm_live_plc,
        details={"action": action, "export_path": export_path},
    )


@mcp.tool()
@_safe_tool
def dmd_inspect_io_system_view(refresh_ethernet_bases: bool = True) -> dict[str, Any]:
    """[78] Open PLC I/O System View (ID=37282) with optional 2.11 foreground Ethernet Base Refresh (40218)."""
    res = _ctrl.open_and_read_mdi_view("io_system_view", 37282, details={"refresh_ethernet_bases": refresh_ethernet_bases})
    if refresh_ethernet_bases and res.get("ok"):
        _ctrl.dispatch_ide_command("refresh_ethernet_io_bases", 40218)
    return res


@mcp.tool()
@_safe_tool
def dmd_read_protocol_and_scanner_monitors(
    monitor: str,
    control_action: str = "none",
    device_name: str | None = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[79] Open and read OPC UA (37489), Sparkplug B (37482), EIP Scanner (37486), Modbus Scanner (37476), Eth I/O (37283), or CTRIO (37226) monitors."""
    mon_map = {
        "opcua": ("opcua_monitor", 37489),
        "sparkplug": ("sparkplug_b_monitor", 37482),
        "eip_scanner": ("ethernet_ip_scanner_monitor", 37486),
        "modbus_scanner": ("modbus_io_scanner_monitor", 37476),
        "ethernet_io": ("ethernet_io_monitor", 37283),
        "ctrio": ("monitor_ctrio", 37226),
    }
    mon = monitor.strip().lower()
    if mon not in mon_map:
        return {"ok": False, "error": f"Unsupported monitor: {monitor!r} (use {', '.join(mon_map)})"}
    cname, cid = mon_map[mon]
    return _ctrl.open_and_read_mdi_view(
        cname,
        cid,
        is_live_plc_action=(control_action != "none"),
        confirm_live_plc=confirm_live_plc,
        details={"monitor": monitor, "control_action": control_action, "device_name": device_name},
    )


@mcp.tool()
@_safe_tool
def dmd_json_pretty_print(source_type: str = "string", element: str = "SL0", byte_count: int | None = None) -> dict[str, Any]:
    """[80] Open Debug -> JSON Pretty Print (ID=37462 / IDD=20846), read formatted output, and close cleanly."""
    return _ctrl.json_pretty_print(source_type=source_type, element=element, byte_count=byte_count)


# ===========================================================================
# DOMAIN 13: PLC FILE SYSTEMS, FIRMWARE & FIELD DEPLOYMENT IMAGES (81-84)
# ===========================================================================

@mcp.tool()
@_safe_tool
def dmd_manage_plc_filesystems(
    filesystem: str = "@SDCardFS",
    action: str = "list",
    plc_path: str = "\\",
    pc_path: str | None = None,
    new_name: str | None = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[81] Browse and manage @RamFS and @SDCardFS PLC file systems (ID=37228 / IDD=9070)."""
    return _ctrl.manage_plc_filesystems(
        filesystem=filesystem,
        action=action,
        plc_path=plc_path,
        pc_path=pc_path,
        new_name=new_name,
        confirm_live_plc=confirm_live_plc,
    )


@mcp.tool()
@_safe_tool
def dmd_create_sdcard_plc_image(output_bin_path: str) -> dict[str, Any]:
    """[82] Create microSD PLC Image file (ID=37286 / IDD=20840); must be named Image.bin on microSD root."""
    return _ctrl.create_sdcard_plc_image(output_bin_path)


@mcp.tool()
@_safe_tool
def dmd_generate_and_run_dmloader(
    action: str,
    image_path: str,
    nic_name: str | None = None,
    target_ip: str | None = None,
    password: str | None = None,
    set_clock: bool = False,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[83] Generate DMLoader image (ID=37406 / IDD=8846) or deploy via standalone DMLoader.exe."""
    return _ctrl.generate_and_run_dmloader(
        action,
        image_path,
        nic_name=nic_name,
        target_ip=target_ip,
        password=password,
        set_clock=set_clock,
        confirm_live_plc=confirm_live_plc,
    )


@mcp.tool()
@_safe_tool
def dmd_update_firmware_and_poms(target: str, action: str = "check_versions", confirm_live_plc: bool = False) -> dict[str, Any]:
    """[84] Check or flash BRX CPU OS/Booter/FPGA firmware (37229 / IDD=21423) or POM firmware via HAPTools NetEdit3.exe."""
    return _ctrl.update_firmware_and_poms(target, action=action, confirm_live_plc=confirm_live_plc)


# ===========================================================================
# DOMAIN 14: SIMULATOR, HEADLESS WIRE PROTOCOLS & UNIVERSAL UI FALLBACK (85-92)
# ===========================================================================

@mcp.tool()
@_safe_tool
def dmd_control_simulator(
    action: str,
    keyswitch: str | None = None,
    connect_designer: bool = False,
    discrete_inputs: dict[str, bool] | None = None,
    analog_inputs: dict[str, int] | None = None,
    pid_sim_config: dict[str, Any] | None = None,
    state_file: str | None = None,
) -> dict[str, Any]:
    """[85] Launch, stop, set keyswitch (RUN/TERM/STOP), drive X0..X15/WX0..WX7, configure PID Sim (IDD=130), or snapshot DmSim.exe.

    action: launch | stop | set_keyswitch | set_inputs | read_outputs | status | configure_pid_sim |
    snapshot_state (alias snapshot) | restore_state (alias restore). snapshot/restore require state_file.
    """
    return _ctrl.control_simulator(
        action,
        keyswitch=keyswitch,
        connect_designer=connect_designer,
        discrete_inputs=discrete_inputs,
        analog_inputs=analog_inputs,
        pid_sim_config=pid_sim_config,
        state_file=state_file,
    )


@mcp.tool()
@_safe_tool
def plc_probe_and_diagnostics(host: str = "127.0.0.1", timeout_s: float = 1.5) -> dict[str, Any]:
    """[86] Headless TCP/UDP probe (80, 502, 4840, 44818, 28784) and BRX DST/ST health diagnostics."""
    return _plc_probe_and_diagnostics(host, timeout_s=timeout_s)


@mcp.tool()
@_safe_tool
def plc_rest_read(host: str = "127.0.0.1", port: int = 80, elements: dict[str, str] | None = None, timeout_s: float = 2.0) -> dict[str, Any]:
    """[87] Headless BRX HTTP /data/json REST read client."""
    return _plc_rest_read(host, port=port, elements=elements or {"scan": "DST0"}, timeout_s=timeout_s)


@mcp.tool()
@_safe_tool
def plc_modbus_client(
    action: str,
    host: str = "127.0.0.1",
    port: int = 502,
    unit_id: int = 1,
    area: str = "MHR",
    address: int = 1,
    count: int = 1,
    codec: str = "int16",
    word_swap: bool = False,
    values: list[Any] | None = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[88] Headless Modbus TCP client for BRX/DmSim MC1+, MI1+, MHR1+, MIR1+."""
    return _plc_modbus_client(
        action,
        host=host,
        port=port,
        unit_id=unit_id,
        area=area,
        address=address,
        count=count,
        codec=codec,
        word_swap=word_swap,
        values=values,
        confirm_live_plc=confirm_live_plc,
        safety=_safety,
    )


@mcp.tool()
@_safe_async_tool
async def plc_opcua_client(
    action: str,
    endpoint_url: str,
    node_ids: list[str] | None = None,
    value: Any = None,
    security_policy: str | None = None,
    username: str | None = None,
    password: str | None = None,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[89] Headless asyncua OPC UA client (TCP 4840) for 2.11 BX-P-OPCUA POM."""
    return await _plc_opcua_client(
        action,
        endpoint_url,
        node_ids=node_ids,
        value=value,
        security_policy=security_policy,
        username=username,
        password=password,
        confirm_live_plc=confirm_live_plc,
        safety=_safety,
    )


@mcp.tool()
@_safe_tool
def plc_mqtt_sparkplug_harness(
    action: str,
    broker_host: str,
    broker_port: int = 1883,
    tls: bool = False,
    group_id: str | None = None,
    node_id: str | None = None,
    topic: str | None = None,
    payload: Any = None,
    listen_seconds: float = 3.0,
    confirm_live_plc: bool = False,
) -> dict[str, Any]:
    """[90] Headless MQTT & Sparkplug B (spBv1.0) test harness for 2.11 BX-P-SPARK POM.

    action: listen (alias subscribe) | publish_mqtt | send_ncmd.
    listen with group_id+node_id subscribes to ``spBv1.0/<group>/+/<node>/#``; Sparkplug B protobuf
    payloads (NBIRTH/NDATA/DDATA/NCMD...) are decoded into ``decoded_metrics``.
    send_ncmd publishes to ``spBv1.0/<group>/NCMD/<node>``; a dict payload ``{metric: value}`` is encoded
    as a Sparkplug B protobuf Payload (interlocked by confirm_live_plc unless the broker is a simulator/localhost).
    """
    return _plc_mqtt_sparkplug_harness(
        action,
        broker_host,
        broker_port=broker_port,
        tls=tls,
        group_id=group_id,
        node_id=node_id,
        topic=topic,
        payload=payload,
        listen_seconds=listen_seconds,
        confirm_live_plc=confirm_live_plc,
        safety=_safety,
    )


@mcp.tool()
@_safe_tool
def plc_dmlogger_and_socket_harness(
    service: str,
    action: str,
    port: int | None = None,
    bind_ip: str = "0.0.0.0",
    max_entries: int = 500,
) -> dict[str, Any]:
    """[91] Embedded UDP 29298 (DmLogger) & loopback TCP/UDP/HTTP/FTP test harnesses."""
    return _sockets.control(service, action, port=port, bind_ip=bind_ip, max_entries=max_entries)


@mcp.tool()
@_safe_tool
def dmd_ui_inspect_and_action(
    action: str,
    target_window: str | None = None,
    control_id: int | None = None,
    cmd_id: int | None = None,
    x: int | None = None,
    y: int | None = None,
    coord_mode: str = "screen",
    text: str | None = None,
    output_png: str | None = None,
) -> dict[str, Any]:
    """[92] Universal Win32/UIA inspection, command dispatch, input, and screenshot escape hatch."""
    return _ctrl.ui_inspect_and_action(
        action,
        target_window=target_window,
        control_id=control_id,
        cmd_id=cmd_id,
        x=x,
        y=y,
        coord_mode=coord_mode,
        text=text,
        output_png=output_png,
    )


# ===========================================================================
# 7 READ-ONLY MCP RESOURCES (domore://...)
# ===========================================================================

@mcp.resource("domore://state")
def resource_state() -> str:
    return json.dumps({"ide": _ctrl.get_ide_state(include_output_window=False), "safety": _safety.get_status(tail_audit_entries=5)}, indent=2)


@mcp.resource("domore://kb/hardware")
def resource_kb_hardware() -> str:
    return json.dumps(get_hardware_kb(), indent=2)


@mcp.resource("domore://kb/instructions")
def resource_kb_instructions() -> str:
    return json.dumps(get_instructions_kb(), indent=2)


@mcp.resource("domore://kb/system-nicknames")
def resource_kb_system_nicknames() -> str:
    return json.dumps(get_system_nicknames_kb(), indent=2)


@mcp.resource("domore://kb/program-check-rules")
def resource_kb_program_check_rules() -> str:
    return json.dumps(get_program_check_rules_kb(), indent=2)


@mcp.resource("domore://profiles/eds")
def resource_profiles_eds() -> str:
    return json.dumps(get_profiles_and_csv_kb().get("eds_files", []), indent=2)


@mcp.resource("domore://profiles/mdp")
def resource_profiles_mdp() -> str:
    return json.dumps(get_profiles_and_csv_kb().get("mdp_profiles", []), indent=2)


# ===========================================================================
# 4 GUIDED MCP PROMPTS
# ===========================================================================

@mcp.prompt()
def new_brx_project_workflow(cpu_model: str = "BX-DM1E-36ED23", project_name: str = "NewBRXProject") -> str:
    return (
        f"Guide the user through creating a new Do-more 2.11 BRX project '{project_name}' on {cpu_model}:\n"
        "1. Call dmd_discover_environment and dmd_get_ide_state.\n"
        "2. Call dmd_create_project(mode='offline', cpu_model=..., project_name=...).\n"
        "3. Call dmd_configure_io_address_mappings(mode='compute') before referencing any X/Y/WX/WY.\n"
        "4. Export _EXPORT_DMD.txt, synthesize UDTs/memory/logic via dmd_patch_project_export, validate via dmd_validate_mnemonics, import via dmd_import_project, and verify 0 Program Check errors.\n"
        "5. Test in DmSim.exe via dmd_control_simulator."
    )


@mcp.prompt()
def commission_iiot_pom_workflow(pom_type: str = "BX-P-OPCUA") -> str:
    return (
        f"Commission a Do-more 2.11 {pom_type} IIoT POM:\n"
        "1. Configure POM via dmd_configure_brx_pom.\n"
        "2. Map ELEMENT_DOC IIoT FLAGS via dmd_configure_iiot_element_exposure (OPC UA <= 500, Sparkplug <= 300; never REST_READWRITE).\n"
        "3. Verify Rule W83 via dmd_configure_project_options (Exclude Nicknames from PLC is OFF).\n"
        "4. Download, inspect Monitor (37489/37482), and verify live via plc_opcua_client or plc_mqtt_sparkplug_harness."
    )


@mcp.prompt()
def safe_live_plc_download_workflow(target_ip: str = "192.168.1.100") -> str:
    return (
        f"Safely download to physical BRX PLC at {target_ip}:\n"
        "1. Call dmd_get_safety_status and plc_probe_and_diagnostics.\n"
        "2. Upload/backup existing PLC program via dmd_upload_from_plc.\n"
        "3. Verify 0 Program Check errors via dmd_run_program_check_and_rules.\n"
        "4. Confirm physical machine safety, then call dmd_download_to_plc(confirm_live_plc=True) and verify RUN mode."
    )


@mcp.prompt()
def pid_simulation_and_autotune_workflow(pid_struct: str = "PID0") -> str:
    return (
        f"Simulate and auto-tune {pid_struct} using DmSim.exe:\n"
        "1. Launch DmSim.exe with TERM keyswitch and configure PID Process Simulator (IDD=130) via dmd_control_simulator.\n"
        "2. Connect Designer (MySim), download, and switch to RUN.\n"
        "3. Open PID View and run closed-loop Auto-Tune via dmd_monitor_and_autotune_pid.\n"
        "4. Verify step response in Trend View."
    )


def main() -> None:
    import os

    parser = argparse.ArgumentParser(description="Do-more Designer 2.11.2 & BRX PLC MCP Server")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--plc-ip", default=None, help="Optional default BRX PLC IP address")
    parser.add_argument("--read-only", action="store_true", help="Start in strict read-only audit mode")
    args = parser.parse_args()
    if args.plc_ip:
        os.environ["BRX_PLC_IP"] = args.plc_ip
    if args.read_only:
        _safety.read_only_mode = True
    if args.transport == "streamable-http":
        mcp.settings.host = args.host
        mcp.settings.port = args.port
        mcp.run(transport="streamable-http")
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
