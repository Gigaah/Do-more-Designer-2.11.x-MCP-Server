"""Complete Windows 11 MCP Server for Do-more Designer 2.11.x and AutomationDirect BRX PLCs."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP, Image

from .config import ServerConfig, list_designer_projects
from .designer_controller import DesignerController
from .dmd_text import (
    BLOCK_TYPE_TO_DIRECTIVES,
    CodeBlock,
    ElementDocRecord,
    Rung,
    build_instruction_snippet,
    ensure_mem_config_heap_items,
    generate_element_doc_csv,
    generate_memory_data_csv,
    parse_element_doc_csv,
    parse_project_export,
    serialize_project_export,
    validate_mnemonics,
)
from .ini_manager import DmDesignerIni
from .knowledge import (
    ALL_INSTRUCTIONS,
    BRX_CPU_MODELS,
    BRX_EXPANSION_MODULES,
    BRX_IO_MAPPING_RULES,
    BRX_POM_MODULES,
    DESIGNER_SHORTCUTS,
    MEMORY_BLOCKS,
    MODBUS_MAP_INFO,
    SYSTEM_ELEMENTS,
    search_instructions,
)
from .plc_comm import (
    BrxRestClient,
    DmLoggerListener,
    ModbusTcpClient,
    opcua_read_nodes,
    opcua_write_node,
    probe_brx_network,
)
from .safety import SafetyManager
from .win_uia import UIABackend

# CRITICAL for MCP stdio transport: all logs MUST go to stderr, never stdout!
logging.basicConfig(
    level=logging.INFO,
    stream=sys.stderr,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("domore_designer_mcp")

SERVER_INSTRUCTIONS = """
You are connected to the Do-more Designer 2.11.x & BRX PLC MCP Server running on Windows 11.

Core Workflows & Compiler Rules (Verified on Do-more Designer 2.11.x):
1. INSPECT FIRST: Call `dmd_discover_environment` and `dmd_get_state` to confirm Do-more Designer 2.11.x paths, UIPI elevation compatibility, and active project/PLC state.
2. FILE-FIRST PROJECT SYNTHESIS & COMPILER RULES:
   - Prefer generating or patching complete, validated `.txt` files (`dmd_patch_project_export` / `dmd_build_instruction_snippet`) and compiling atomically via `dmd_import_project` or `dmd_insert_instructions_from_file` rather than typing rungs one-by-one in the GUI.
   - Full round-trip Project Export `.txt` structure:
     `PLC <CPU-Model>` -> `#BEGIN SYS_CONFIG ... #END` (opaque hex; never hand-edit) -> `#BEGIN DEVICE ... #END` -> `#BEGIN MEM_CONFIG ... #END` -> `$PRGRM $Main ... $PGMEND $Main` -> custom `$PRGRM` / `$TASK` / `$SUBR` / `$ISR` blocks -> `#BEGIN ELEMENT_DOC ... #END`.
   - Invert powerflow mnemonic is `NOT` (`INV` is rejected by Do-more Designer 2.11.x).
   - Element casts (`KBDmR.dll`): omit redundant size matching base width (`V133:S`, NEVER `V133:SW` or `D0:SD`); narrowing casts MUST specify an offset (`V3000:UB0` or `V3000:UB1`, `D0:UW0`; NEVER `V3000:UB`); widening casts (`V0:SD`, `V0:UD`, `V0:R`, byte-aligned `C0:UB`) are valid.
   - Every line inside `#BEGIN COMMENT ... #END` (or `#BEGIN FMT_COMMENT`) MUST be wrapped in double quotes `"..."` with internal quotes escaped as `$"`.
   - Every custom `$PRGRM` (other than `$Main`) and every `$TASK` MUST have a heap item entry `\t<Name>\tPROGRAM\t\t0` or `\t<Name>\tTASK\t\t0` inside `#BEGIN MEM_CONFIG` (`dmd_patch_project_export` auto-injects these).
   - Stage bits (`S0..S127`) are scoped per Program code-block; cross-program checks must qualify the program name (e.g. `AutoSeq.S0`).
   - Array subscripts allow NO spaces inside `[...]` (`V[V100+1]`, never `V[V100 + 1]`), require `V` index registers only, and limit displacement to `+0..+63`. `STREAMIN` parameter 2 (Length) must be decimal or an element (never `0x` hex).
3. BRX HARDWARE & I/O ADDRESSING:
   - Never guess `X`/`Y`/`WX`/`WY` addresses! Call `dmd_get_io_mappings` first. On 36-point BRX CPUs (`BX-DM1E-36*`), `X0..X19` are discrete inputs and `X20..X23` are reserved onboard analog status bits, so Expansion Slot 1 starts at `X24`! 12-point discrete modules (`BX-12TA`, `BX-12ND3`, `BX-012NA`) allocate a 16-bit stride.
   - Use `dmd_add_rack_module` and `dmd_configure_serial_port` for BRX expansion racks and `@IntSerial` / `BX-SERIO` ports; use `dmd_open_system_config` + `dmd_inspect_ui` + `dmd_ui_action` for other System Configuration tabs.
   - Note: `dmd_inspect_ui` returns both screen-absolute `center_x`/`center_y` (use `coord_mode="screen"` or `relative=False`) and window-relative `rel_center_x`/`rel_center_y` (use `coord_mode="window"` or `relative=True`).
4. TESTING, SAFETY & LIVE MONITORING:
   - Test in Do-more Simulator (`dmd_launch_simulator`) before touching a physical BRX PLC.
   - Live PLC writes require `confirm_live_plc=True` after confirming physical machine safety.
   - Prefer fast headless tools (`plc_get_diagnostics`, `plc_rest_read`, `plc_modbus_read`, `plc_dmlogger_control`, `plc_opcua_read`) over GUI polling whenever BRX Ethernet is reachable.
""".strip()


def create_server(
    config: ServerConfig | None = None,
    *,
    uia_backend: UIABackend | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> FastMCP:
    """Create and wire the full Do-more Designer 2.11.x & BRX PLC FastMCP server."""
    cfg = config or ServerConfig.from_env()
    safety = SafetyManager(cfg)
    controller = DesignerController(cfg, safety, backend=uia_backend)
    dmlogger = DmLoggerListener()

    mcp = FastMCP(
        name="Do-more Designer 2.11.x & BRX PLC",
        instructions=SERVER_INSTRUCTIONS,
        host=host,
        port=port,
        streamable_http_path="/mcp",
    )

    def _resolve_ip(plc_ip: str | None) -> str:
        ip = (plc_ip or cfg.default_plc_ip or "").strip()
        if not ip:
            raise ValueError(
                "plc_ip is required (or set BRX_PLC_IP environment variable)."
            )
        return ip

    # =======================================================================
    # GROUP A: Environment, Workspace, INI & Safety
    # =======================================================================

    @mcp.tool()
    def dmd_discover_environment(refresh: bool = True) -> dict[str, Any]:
        """Discover Do-more Designer 2.11.1 executables, Public Documents, INI, Projects folder, and Windows 11 elevation status."""
        install = controller.get_installation(refresh=refresh)
        return {
            "installation": install.model_dump(),
            "uia_backend_available": controller.backend.is_available(),
            "safety": safety.get_status(),
            "default_plc_ip": cfg.default_plc_ip,
        }

    @mcp.tool()
    def dmd_list_projects(folder_path: str | None = None) -> dict[str, Any]:
        """List .dmd projects and companion _EXPORT_DMD.txt files in the Designer 2.11.1 Projects folder (or a custom directory)."""
        target_dir = folder_path or controller.get_installation().projects_dir
        if not target_dir:
            return {
                "projects_dir": None,
                "projects": [],
                "note": "Projects folder not auto-detected; pass folder_path explicitly or set DMD_PROJECTS_DIR.",
            }
        projects = list_designer_projects(target_dir)
        return {"projects_dir": target_dir, "count": len(projects), "projects": projects}

    @mcp.tool()
    def dmd_read_ini(ini_path: str | None = None) -> dict[str, Any]:
        """Read sections, active settings, and commented toggles from DmDesigner2_11.ini."""
        path = ini_path or controller.get_installation().ini_path
        if not path:
            raise FileNotFoundError(
                "DmDesigner INI file not found. Pass ini_path or set DMD_INI_PATH."
            )
        ini = DmDesignerIni(path)
        return {"ini_path": path, "sections": ini.read_sections()}

    @mcp.tool()
    def dmd_configure_ini(
        section: str,
        key: str,
        value: str,
        ini_path: str | None = None,
    ) -> dict[str, Any]:
        """Safely set or uncomment a key in DmDesigner2_11.ini (creates automatic backup first). Restart Designer to apply."""
        safety.check_write_allowed("dmd_configure_ini", target=f"{section}.{key}", is_live_plc_action=False)
        path = ini_path or controller.get_installation().ini_path
        if not path:
            raise FileNotFoundError("DmDesigner INI file not found. Pass ini_path explicitly.")
        backup = safety.backup_file(path, reason="pre_ini_edit")
        ini = DmDesignerIni(path)
        ini.set(section, key, value, uncomment=True)
        return {
            "updated": True,
            "ini_path": path,
            "backup_path": backup,
            "section": section,
            "key": key,
            "value": value,
            "note": "Close and reopen Do-more Designer 2.11.1 for INI settings to take effect.",
        }

    @mcp.tool()
    def dmd_get_safety_status() -> dict[str, Any]:
        """Return current industrial PLC safety guardrails, read-only mode, backup folder, and audit log status."""
        return safety.get_status()

    @mcp.tool()
    def dmd_configure_safety(
        require_live_plc_confirmation: bool | None = None,
        auto_backup_before_write: bool | None = None,
        read_only_mode: bool | None = None,
    ) -> dict[str, Any]:
        """Update runtime safety interlocks (confirmation requirement, pre-write backups, or read-only mode)."""
        return safety.update(
            require_live_plc_confirmation=require_live_plc_confirmation,
            auto_backup_before_write=auto_backup_before_write,
            read_only_mode=read_only_mode,
        )

    # =======================================================================
    # GROUP B: Offline Do-more Text / Mnemonic / Documentation / Memory Engine
    # =======================================================================

    @mcp.tool()
    def dmd_parse_project_export(
        txt_path: str,
        include_rungs: bool = True,
    ) -> dict[str, Any]:
        """Parse a Do-more Designer Project Export (.txt or *_EXPORT_DMD.txt) into structured JSON (CPU, SYS_CONFIG presence, code blocks, rungs, element docs)."""
        p = Path(txt_path)
        if not p.is_file():
            raise FileNotFoundError(f"Export text file not found: {p}")
        proj = parse_project_export(p.read_text(encoding="utf-8", errors="replace"))
        return {"source_path": str(p), **proj.to_summary_dict(include_rungs=include_rungs)}

    @mcp.tool()
    def dmd_validate_mnemonics(
        mnemonic_text: str,
        default_block_type: str = "PROGRAM",
        require_mem_config: bool | None = None,
    ) -> dict[str, Any]:
        """Statically validate Do-more Designer 2.11.x ladder mnemonics, casts, array subscripts, quoted comments, MEM_CONFIG heap items, logic stack balance, and element documentation."""
        return validate_mnemonics(
            mnemonic_text,
            default_block_type=default_block_type,
            require_mem_config=require_mem_config,
        )

    @mcp.tool()
    def dmd_build_instruction_snippet(
        output_txt_path: str,
        plc_model: str = "BX-DM1E-18ED23-D",
        rungs: list[dict[str, Any]] | None = None,
        code_blocks: list[dict[str, Any]] | None = None,
        element_docs: list[dict[str, Any]] | None = None,
        include_code_block_delimiters: bool = False,
    ) -> dict[str, Any]:
        """Build, validate, and save a Do-more .txt instruction file ready for Tools -> Insert Instructions from File.

        Pass EITHER `rungs` (list of `{"instructions": ["STR X0", "OUT Y0"], "comment": "..."}`) for inserting
        into an existing code-block, OR `code_blocks` (list of `{"name": "MyTask", "block_type": "TASK", "rungs": [...]}`)
        for inserting whole new Programs/Tasks/Subroutines/ISRs. Optional `element_docs` embeds `#BEGIN ELEMENT_DOC`.
        """
        safety.check_write_allowed(
            "dmd_build_instruction_snippet", target=output_txt_path, is_live_plc_action=False
        )
        built = build_instruction_snippet(
            plc_model=plc_model,
            rungs=rungs,
            code_blocks=code_blocks,
            element_docs=element_docs,
            include_code_block_delimiters=include_code_block_delimiters,
        )
        out = Path(output_txt_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(built["text"], encoding="utf-8")
        return {
            "saved_to": str(out),
            "import_mode": built["import_mode"],
            "validation": built["validation"],
            "preview": built["text"],
        }

    @mcp.tool()
    def dmd_patch_project_export(
        source_txt_path: str,
        output_txt_path: str,
        *,
        replace_code_block: dict[str, Any] | None = None,
        append_rungs_to_block: dict[str, Any] | None = None,
        delete_code_block_name: str | None = None,
        upsert_element_docs: list[dict[str, Any]] | None = None,
        new_plc_model: str | None = None,
    ) -> dict[str, Any]:
        """Modify an exported Do-more .txt project while preserving #BEGIN SYS_CONFIG and auto-maintaining #BEGIN MEM_CONFIG PROGRAM/TASK heap items.

        - `replace_code_block`: `{"name": "$Main", "block_type": "PROGRAM", "rungs": [{"instructions": [...], "comment": "..."}]}`
        - `append_rungs_to_block`: `{"name": "$Main", "rungs": [{"instructions": [...], "comment": "..."}]}`
        - `upsert_element_docs`: `[{"element": "X0", "nickname": "StartPB", "extra_info": "TB1-1", "description": "Start button"}]`
        """
        safety.check_write_allowed(
            "dmd_patch_project_export", target=output_txt_path, is_live_plc_action=False
        )
        src = Path(source_txt_path)
        if not src.is_file():
            raise FileNotFoundError(f"Source export file not found: {src}")

        proj = parse_project_export(src.read_text(encoding="utf-8", errors="replace"))
        if new_plc_model:
            proj.plc_model = new_plc_model

        if delete_code_block_name:
            proj.code_blocks = [
                b for b in proj.code_blocks if b.name.lower() != delete_code_block_name.lower()
            ]

        if replace_code_block:
            bname = str(replace_code_block["name"])
            btype = str(replace_code_block.get("block_type", "PROGRAM")).upper()
            start_d, end_d = BLOCK_TYPE_TO_DIRECTIVES.get(btype, ("$PRGRM", "$PGMEND"))
            new_rungs = [
                Rung(instructions=list(r.get("instructions", [])), comment=r.get("comment"))
                for r in replace_code_block.get("rungs", [])
            ]
            existing = proj.get_block(bname)
            if existing:
                existing.rungs = new_rungs
            else:
                proj.code_blocks.append(
                    CodeBlock(
                        name=bname,
                        block_type=btype,
                        start_directive=start_d,
                        end_directive=end_d,
                        rungs=new_rungs,
                    )
                )

        if append_rungs_to_block:
            bname = str(append_rungs_to_block["name"])
            blk = proj.get_block(bname)
            if blk is None:
                raise ValueError(f"Code block '{bname}' not found in {src}.")
            for r in append_rungs_to_block.get("rungs", []):
                blk.rungs.append(
                    Rung(instructions=list(r.get("instructions", [])), comment=r.get("comment"))
                )

        if upsert_element_docs:
            by_elem = {d.element.upper(): d for d in proj.element_docs}
            for item in upsert_element_docs:
                elem = str(item["element"]).strip()
                rec = ElementDocRecord(
                    element=elem,
                    nickname=str(item.get("nickname", "")),
                    extra_info=str(item.get("extra_info", "")),
                    description=str(item.get("description", "")),
                    flags=item.get("flags"),
                )
                if elem.upper() in by_elem and elem.upper() not in ("SK", "UB", "UN", "US"):
                    existing_rec = by_elem[elem.upper()]
                    existing_rec.nickname = rec.nickname
                    existing_rec.extra_info = rec.extra_info
                    existing_rec.description = rec.description
                    if rec.flags is not None:
                        existing_rec.flags = rec.flags
                else:
                    proj.element_docs.append(rec)
                    by_elem[elem.upper()] = rec

        injected_heaps = ensure_mem_config_heap_items(proj, create_if_missing=True)
        rendered = serialize_project_export(proj)
        validation = validate_mnemonics(rendered)
        out = Path(output_txt_path)
        if out.is_file():
            safety.backup_file(out, reason="pre_patch_export")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(rendered, encoding="utf-8")

        return {
            "saved_to": str(out),
            "preserved_sys_config": proj.has_sys_config,
            "preserved_mem_config": proj.has_mem_config,
            "injected_mem_config_heap_items": injected_heaps,
            "code_block_count": len(proj.code_blocks),
            "element_doc_count": len(proj.element_docs),
            "validation": validation,
        }

    @mcp.tool()
    def dmd_generate_element_doc_csv(
        output_csv_path: str,
        records: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Generate and validate a Do-more Element Documentation CSV (File -> Import -> Element Documentation)."""
        safety.check_write_allowed(
            "dmd_generate_element_doc_csv", target=output_csv_path, is_live_plc_action=False
        )
        res = generate_element_doc_csv(records)
        out = Path(output_csv_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(res["csv_text"], encoding="utf-8")
        return {"saved_to": str(out), **res}

    @mcp.tool()
    def dmd_parse_element_doc_csv(csv_path: str) -> dict[str, Any]:
        """Parse an exported Do-more Element Documentation CSV/TXT file into structured records."""
        p = Path(csv_path)
        if not p.is_file():
            raise FileNotFoundError(f"Element Documentation CSV not found: {p}")
        recs = parse_element_doc_csv(p.read_text(encoding="utf-8", errors="replace"))
        return {"source_path": str(p), "record_count": len(recs), "records": recs}

    @mcp.tool()
    def dmd_generate_memory_data_csv(
        output_csv_path: str,
        ranges: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Generate and validate a Do-more Import Memory Data CSV (enforces byte-boundary/multiple-of-8 bit rules & $-escaped strings)."""
        safety.check_write_allowed(
            "dmd_generate_memory_data_csv", target=output_csv_path, is_live_plc_action=False
        )
        res = generate_memory_data_csv(ranges)
        out = Path(output_csv_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(res["csv_text"], encoding="utf-8")
        return {"saved_to": str(out), **res}

    @mcp.tool()
    def dmd_lookup_instruction(query: str, limit: int = 20) -> dict[str, Any]:
        """Search Do-more Designer 2.11.1 instruction mnemonics, categories, parameters, and usage notes."""
        matches = search_instructions(query, limit=limit)
        return {"query": query, "count": len(matches), "matches": matches}

    # =======================================================================
    # GROUP C: Do-more Designer 2.11.x & DmSim IDE Automation (Windows 11 UIA)
    # =======================================================================

    @mcp.tool()
    def dmd_launch(
        project_or_shortcut_path: str | None = None,
        wait_seconds: float = 10.0,
        dismiss_startup_dialogs: bool = True,
    ) -> dict[str, Any]:
        """Launch Do-more Designer 2.11.x (maximizing main frame & dismissing Tip/Select modals) or attach to a running instance."""
        return controller.launch_designer(
            project_or_shortcut_path=project_or_shortcut_path,
            wait_seconds=wait_seconds,
            dismiss_startup_dialogs=dismiss_startup_dialogs,
        )

    @mcp.tool()
    def dmd_launch_utility(utility: str) -> dict[str, Any]:
        """Launch a Host Engineering companion tool: 'simulator' (DmSim.exe), 'netedit' (NetEdit3.exe), 'dmloader', or 'dmlogger'."""
        return controller.launch_utility(utility)

    @mcp.tool()
    def dmd_get_state() -> dict[str, Any]:
        """Get live state of Do-more Designer 2.11.x (running window, project name, online/offline status, active dialog, Output Window)."""
        return controller.get_state()

    @mcp.tool()
    def dmd_new_project(
        project_name: str,
        plc_family: str = "Do-more BRX Series",
        cpu_type: str = "BX-DM1E-18ED23-D",
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """Create a new offline BRX or Simulator project in Do-more Designer 2.11.x."""
        return controller.new_offline_project(
            project_name=project_name,
            plc_family=plc_family,
            cpu_type=cpu_type,
            overwrite=overwrite,
        )

    @mcp.tool()
    def dmd_open_project(
        dmd_path: str,
        prefer_cli: bool = False,
        new_instance: bool = False,
    ) -> dict[str, Any]:
        """Open an existing .dmd project file in Do-more Designer 2.11.x (reuses running Designer PID via Ctrl+O; launches via CLI only if not running or new_instance=True)."""
        return controller.open_project(
            dmd_path, prefer_cli=prefer_cli, new_instance=new_instance
        )

    @mcp.tool()
    def dmd_export_project(
        output_txt_path: str,
        include_sys_config: bool = True,
        include_mem_config: bool = True,
        include_element_doc: bool = True,
        use_element_names: bool = True,
        parse_result: bool = True,
        prefer_autosave_fast_path: bool = True,
    ) -> dict[str, Any]:
        """Export the open Do-more Designer project to .txt (fast Ctrl+S AutoSaveExport path -> XTP File->Export->Project fallback)."""
        return controller.export_project(
            output_txt_path,
            include_sys_config=include_sys_config,
            include_mem_config=include_mem_config,
            include_element_doc=include_element_doc,
            use_element_names=use_element_names,
            parse_result=parse_result,
            prefer_autosave_fast_path=prefer_autosave_fast_path,
        )

    @mcp.tool()
    def dmd_import_project(
        source_txt_path: str,
        target_dmd_path: str | None = None,
        overwrite: bool = False,
        validate_first: bool = True,
        run_check: bool = True,
    ) -> dict[str, Any]:
        """Atomically validate, import a Do-more .txt project export, scrape Output Window errors, run Accept + Program Check, and Save As .dmd."""
        return controller.import_project(
            source_txt_path,
            target_dmd_path,
            overwrite=overwrite,
            validate_first=validate_first,
            run_check=run_check,
        )

    @mcp.tool()
    def dmd_insert_instructions_from_file(
        snippet_txt_path: str,
        mode: str = "as_rungs",
        target_code_block: str = "$Main",
        position: str = "end",
        before_rung_number: int | None = None,
        doc_import_method: str = "merge_txt_priority",
        ignore_mem_config: bool = False,
        accept_and_check_after: bool = True,
        validate_first: bool = True,
    ) -> dict[str, Any]:
        """Safely insert ladder rungs or whole code-blocks into the open BRX project via Tools -> Insert Instructions from File (preserves SYS_CONFIG)."""
        return controller.insert_instructions_from_file(
            snippet_txt_path,
            mode=mode,
            target_code_block=target_code_block,
            position=position,
            before_rung_number=before_rung_number,
            doc_import_method=doc_import_method,
            ignore_mem_config=ignore_mem_config,
            accept_and_check_after=accept_and_check_after,
            validate_first=validate_first,
        )

    @mcp.tool()
    def dmd_import_element_doc(
        csv_path: str,
        behavior: str = "merge_csv_priority",
    ) -> dict[str, Any]:
        """Import nicknames/descriptions CSV into the open Do-more project (behavior: merge_project_priority, merge_csv_priority, delete_existing)."""
        return controller.import_element_doc(csv_path, behavior=behavior)

    @mcp.tool()
    def dmd_export_element_doc(
        output_csv_path: str,
        cmore_format: bool = False,
    ) -> dict[str, Any]:
        """Export element documentation CSV (standard Do-more or C-more HMI format) from the open project."""
        return controller.export_element_doc(output_csv_path, cmore_format=cmore_format)

    @mcp.tool()
    def dmd_accept_and_check(save_after: bool = False) -> dict[str, Any]:
        """Accept modified rungs (F8), run Program Check, optionally Save (Ctrl+S), and return Output Window errors/warnings."""
        return controller.accept_and_check(save_after=save_after)

    @mcp.tool()
    def dmd_read_output_window(clear_after: bool = False) -> dict[str, Any]:
        """Read exact Error, Warning, and Message counts and SysListView32 rows from Do-more Designer's Output Window."""
        return controller.read_output_window(clear_after=clear_after)

    @mcp.tool()
    def dmd_connect_plc(
        link_name: str = "MySim",
        sync_action: str = "ask",
    ) -> dict[str, Any]:
        """Connect Do-more Designer online to a BRX PLC or Simulator via PLC -> Connect... (sync_action: use_disk, use_plc, ask)."""
        return controller.connect_plc(link_name=link_name, sync_action=sync_action)

    @mcp.tool()
    def dmd_launch_simulator(connect_designer: bool = True) -> dict[str, Any]:
        """Launch Do-more Simulator (DmSim.exe) and optionally connect Do-more Designer to the 'MySim' link."""
        sim_res = controller.launch_utility("simulator")
        conn_res = None
        if connect_designer and controller.find_designer_window():
            conn_res = controller.connect_plc(link_name="MySim", sync_action="ask")
        return {"simulator": sim_res, "designer_connection": conn_res}

    @mcp.tool()
    def dmd_open_system_config(
        section: str = "cpu_configuration",
        include_tree: bool = True,
    ) -> dict[str, Any]:
        """Open (or reuse already-open) System Configuration and navigate to a section (cpu, io, brx_onboard_io, module, device, io_mappings, memory, ethernet_io, modbus_scanner, eip_scanner)."""
        return controller.open_system_config(section=section, include_tree=include_tree)

    @mcp.tool()
    def dmd_add_rack_module(
        part_number: str,
        category: str | None = None,
        slot_index: int | None = None,
        base_index: int = 0,
    ) -> dict[str, Any]:
        """Add a BRX expansion I/O or communication module (e.g. BX-16NA, BX-12TA, BX-08AD-1, BX-SERIO) in System Configuration -> I/O Configuration (HiDPI 250% Win32 #32768 context-menu safe)."""
        return controller.add_rack_module(
            part_number=part_number,
            category=category,
            slot_index=slot_index,
            base_index=base_index,
        )

    @mcp.tool()
    def dmd_configure_serial_port(
        device_name: str = "@IntSerial",
        port_index: int = 1,
        function_mode: str | None = None,
        wiring_mode: str | None = None,
        baud_rate: int | str | None = None,
        data_bits: int | str | None = None,
        parity: str | None = None,
        stop_bits: int | str | None = None,
        station_address: int | None = None,
        apply_and_close: bool = True,
    ) -> dict[str, Any]:
        """Configure BRX onboard (@IntSerial), POM, or BX-SERIO (ports 1..4) serial settings atomically (mode, baud, data bits, parity, stop bits, RS-232/422/485)."""
        return controller.configure_serial_port(
            device_name=device_name,
            port_index=port_index,
            function_mode=function_mode,
            wiring_mode=wiring_mode,
            baud_rate=baud_rate,
            data_bits=data_bits,
            parity=parity,
            stop_bits=stop_bits,
            station_address=station_address,
            apply_and_close=apply_and_close,
        )

    @mcp.tool()
    def dmd_get_io_mappings(
        cpu_model: str | None = None,
        expansion_modules: list[str] | None = None,
        project_txt_path: str | None = None,
        read_live_dialog: bool = True,
    ) -> dict[str, Any]:
        """Compute exact BRX X, Y, WX, WY I/O address mappings (accounting for 36-pt CPU X20..X23 analog status reservation -> Slot 1 at X24, and 12-pt 16-bit stride) and optionally read live I/O Mappings."""
        return controller.get_io_mappings(
            cpu_model=cpu_model,
            expansion_modules=expansion_modules,
            project_txt_path=project_txt_path,
            read_live_dialog=read_live_dialog,
        )

    @mcp.tool()
    def dmd_download_to_plc(
        target_label: str = "BRX_PLC",
        dmd_path_for_backup: str | None = None,
        force_all: bool = False,
        switch_to_run_after: bool = False,
        project_notes: str | None = None,
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        """SAFETY-GUARDED: Write Project to PLC (Shift+F9). Requires confirm_live_plc=True for physical PLCs (simulator 'MySim'/'DM-SIM' exempt)."""
        return controller.download_to_plc(
            target_label=target_label,
            dmd_path_for_backup=dmd_path_for_backup,
            force_all=force_all,
            switch_to_run_after=switch_to_run_after,
            project_notes=project_notes,
            confirm_live_plc=confirm_live_plc,
        )

    @mcp.tool()
    def dmd_upload_from_plc() -> dict[str, Any]:
        """Read Project from connected BRX PLC into Do-more Designer (Ctrl+F9)."""
        return controller.upload_from_plc()

    @mcp.tool()
    def dmd_set_plc_mode(
        mode: str,
        target_label: str = "BRX_PLC",
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        """SAFETY-GUARDED: Switch connected PLC between RUN and PROGRAM mode (Ctrl+Shift+R). Physical mode switch must be in TERM."""
        return controller.set_plc_mode(
            mode=mode,
            target_label=target_label,
            confirm_live_plc=confirm_live_plc,
        )

    @mcp.tool()
    def dmd_change_value(
        element: str,
        new_value: str | None = None,
        write: bool = False,
        target_label: str = "BRX_PLC",
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        """Read or SAFETY-GUARDED write ANY PLC memory element via Designer's Debug -> Change Value dialog (Ctrl+Shift+F2)."""
        return controller.change_value(
            element=element,
            new_value=new_value,
            write=write,
            target_label=target_label,
            confirm_live_plc=confirm_live_plc,
        )

    # =======================================================================
    # GROUP D: Universal Precision UIA Inspection, Actions & Screenshots
    # =======================================================================

    @mcp.tool()
    def dmd_inspect_ui(
        target: str = "active_dialog_or_main",
        max_depth: int = 4,
        filter_text: str | None = None,
    ) -> dict[str, Any]:
        """Inspect visible UI Automation control tree (includes screen-absolute center_x/center_y and window-relative rel_center_x/rel_center_y)."""
        return controller.inspect_ui(
            target=target, max_depth=max_depth, filter_text=filter_text
        )

    @mcp.tool()
    def dmd_screenshot(
        target: str = "active_dialog_or_main",
        save_path: str | None = None,
    ) -> Image:
        """Capture a live PNG screenshot of Do-more Designer, its active modal dialog, or Do-more Simulator (DmSim)."""
        png, _meta = controller.screenshot(target=target, save_path=save_path)
        return Image(data=png, format="png")

    @mcp.tool()
    def dmd_ui_action(
        action: str,
        target: str = "active_dialog_or_main",
        name: str | None = None,
        name_regex: str | None = None,
        automation_id: str | None = None,
        control_type: str | None = None,
        class_name: str | None = None,
        found_index: int = 0,
        value: Any = None,
        menu_path: str | None = None,
        keys: str | None = None,
        x: int | None = None,
        y: int | None = None,
        button: str = "left",
        double: bool = False,
        relative: bool = True,
        coord_mode: str | None = None,
    ) -> dict[str, Any]:
        """Universal UIA/Win32 action on Do-more Designer or any open dialog.

        Supported actions: click, double_click, right_click, set_text, select_combo, set_checkbox,
        select_radio, select_tree_item, select_tab, read, invoke_menu, click_toolbar_button,
        send_keys, click_coords, right_click_coords, close_dialog.
        For click_coords with `center_x`/`center_y` from `dmd_inspect_ui`, pass `coord_mode="screen"` (or `relative=False`).
        """
        return controller.ui_action(
            action=action,
            target=target,
            name=name,
            name_regex=name_regex,
            automation_id=automation_id,
            control_type=control_type,
            class_name=class_name,
            found_index=found_index,
            value=value,
            menu_path=menu_path,
            keys=keys,
            x=x,
            y=y,
            button=button,
            double=double,
            relative=relative,
            coord_mode=coord_mode,
        )

    # =======================================================================
    # GROUP E: Direct Headless BRX PLC Network Tools (REST, Modbus, DMLogger, OPC UA)
    # =======================================================================

    @mcp.tool()
    def plc_probe_network(
        plc_ip: str | None = None,
        rest_port: int | None = None,
        modbus_port: int | None = None,
        opcua_port: int | None = None,
        timeout: float = 1.5,
    ) -> dict[str, Any]:
        """Probe a BRX PLC IP address for HTTP REST API (80), Modbus TCP (502), and OPC UA 2.11 (4840) reachability."""
        ip = _resolve_ip(plc_ip)
        return probe_brx_network(
            ip,
            rest_port=rest_port or cfg.default_rest_port,
            modbus_port=modbus_port or cfg.default_modbus_port,
            opcua_port=opcua_port or cfg.default_opcua_port,
            timeout=timeout,
        )

    @mcp.tool()
    def plc_rest_read(
        elements: dict[str, str],
        plc_ip: str | None = None,
        port: int | None = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        """Read ANY BRX PLC memory element, range (up to 128), string, structure (S/L/A), field, or nickname via official BRX HTTP REST API (/data/json).

        Example `elements`: `{"mode": "DST10", "inputs": "X0,16", "timer0": "T0,L", "temp": "R0"}`
        """
        ip = _resolve_ip(plc_ip)
        client = BrxRestClient(ip, port=port or cfg.default_rest_port, timeout=timeout)
        return client.read(elements)

    @mcp.tool()
    def plc_get_diagnostics(
        plc_ip: str | None = None,
        port: int | None = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        """Fetch decoded BRX CPU diagnostics via REST API (mode, scan times, IP config, I/O errors, battery, math flags, last 4 runtime errors)."""
        ip = _resolve_ip(plc_ip)
        client = BrxRestClient(ip, port=port or cfg.default_rest_port, timeout=timeout)
        return client.get_diagnostics()

    @mcp.tool()
    def plc_modbus_read(
        start_element: str,
        count: int = 1,
        plc_ip: str | None = None,
        port: int | None = None,
        unit_id: int = 1,
        data_type: str = "int16",
        word_order: str = "little",
        allow_zero_based: bool = False,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        """Read BRX or DmSim Modbus TCP memory (MC1+, MI1+, MHR1+, MIR1+) with typed decoding (int16, uint16, int32, uint32, float32)."""
        ip = _resolve_ip(plc_ip)
        client = ModbusTcpClient(
            ip, port=port or cfg.default_modbus_port, unit_id=unit_id, timeout=timeout
        )
        return client.read_domore(
            start_element,
            count=count,
            data_type=data_type,
            word_order=word_order,
            allow_zero_based=allow_zero_based,
        )

    @mcp.tool()
    def plc_modbus_write(
        start_element: str,
        values: list[bool | int | float],
        plc_ip: str | None = None,
        port: int | None = None,
        unit_id: int = 1,
        data_type: str = "int16",
        word_order: str = "little",
        allow_zero_based: bool = False,
        confirm_live_plc: bool = False,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        """SAFETY-GUARDED: Write BRX or DmSim Modbus TCP coils (MC1+) or holding registers (MHR1+). Requires confirm_live_plc=True for non-localhost PLCs."""
        ip = _resolve_ip(plc_ip)
        safety.check_write_allowed(
            "plc_modbus_write",
            target=ip,
            confirm_live_plc=confirm_live_plc,
            is_live_plc_action=True,
        )
        client = ModbusTcpClient(
            ip, port=port or cfg.default_modbus_port, unit_id=unit_id, timeout=timeout
        )
        res = client.write_domore(
            start_element,
            values,
            data_type=data_type,
            word_order=word_order,
            allow_zero_based=allow_zero_based,
        )
        safety.record_audit(
            "plc_modbus_write",
            target=f"{ip}:{start_element}",
            details={"values": values, "data_type": data_type},
        )
        return res

    @mcp.tool()
    def plc_dmlogger_control(
        action: str = "read",
        host: str = "0.0.0.0",
        port: int = 29298,
        limit: int = 50,
        source_ip: str | None = None,
        clear: bool = False,
    ) -> dict[str, Any]:
        """Control embedded UDP listener (default port 29298 / 0x7272) for BRX DMLOGGER instructions (action: start, stop, read)."""
        act = action.lower().strip()
        if act == "start":
            return dmlogger.start(host=host, port=port)
        if act == "stop":
            return dmlogger.stop()
        if act == "read":
            return dmlogger.read_messages(limit=limit, source_ip=source_ip, clear=clear)
        raise ValueError("action must be 'start', 'stop', or 'read'.")

    @mcp.tool()
    async def plc_opcua_read(
        node_ids: list[str],
        endpoint_url: str | None = None,
        plc_ip: str | None = None,
        port: int | None = None,
        username: str | None = None,
        password: str | None = None,
    ) -> dict[str, Any]:
        """Read OPC UA tags from a BRX PLC equipped with the Do-more 2.11 BX-P-OPCUA POM module (requires optional asyncua package)."""
        url = endpoint_url or f"opc.tcp://{_resolve_ip(plc_ip)}:{port or cfg.default_opcua_port}"
        return await opcua_read_nodes(url, node_ids, username=username, password=password)

    @mcp.tool()
    async def plc_opcua_write(
        node_id: str,
        value: Any,
        endpoint_url: str | None = None,
        plc_ip: str | None = None,
        port: int | None = None,
        username: str | None = None,
        password: str | None = None,
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        """SAFETY-GUARDED: Write an OPC UA tag to a BRX PLC BX-P-OPCUA server (Do-more 2.11+)."""
        target_host = plc_ip or endpoint_url or cfg.default_plc_ip
        safety.check_write_allowed(
            "plc_opcua_write",
            target=target_host,
            confirm_live_plc=confirm_live_plc,
            is_live_plc_action=True,
        )
        url = endpoint_url or f"opc.tcp://{_resolve_ip(plc_ip)}:{port or cfg.default_opcua_port}"
        res = await opcua_write_node(url, node_id, value, username=username, password=password)
        safety.record_audit("plc_opcua_write", target=f"{url}:{node_id}", details={"value": value})
        return res

    # =======================================================================
    # MCP RESOURCES (Static & Live Reference Knowledge)
    # =======================================================================

    @mcp.resource("domore://reference/brx-hardware", mime_type="application/json")
    def resource_brx_hardware() -> str:
        """Complete BRX CPU models (DC & 120-240VAC), expansion modules, I/O allocation rules, and POMs (including 2.11 BX-P-OPCUA)."""
        return json.dumps(
            {
                "cpus": BRX_CPU_MODELS,
                "poms": BRX_POM_MODULES,
                "expansion_modules": BRX_EXPANSION_MODULES,
                "io_mapping_rules": BRX_IO_MAPPING_RULES,
            },
            indent=2,
        )

    @mcp.resource("domore://reference/instructions", mime_type="application/json")
    def resource_instructions() -> str:
        """Complete Do-more Designer 2.11.1 instruction catalog (mnemonics, categories, syntax, 2.11 ENCRYPT/DECRYPT)."""
        return json.dumps(ALL_INSTRUCTIONS, indent=2)

    @mcp.resource("domore://reference/system-elements", mime_type="application/json")
    def resource_system_elements() -> str:
        """Do-more built-in memory blocks, system status bits/registers (ST/DST/SDT), keyboard shortcuts, and Modbus sandbox map."""
        return json.dumps(
            {
                "memory_blocks": MEMORY_BLOCKS,
                "system_elements": SYSTEM_ELEMENTS,
                "modbus_map": MODBUS_MAP_INFO,
                "keyboard_shortcuts": DESIGNER_SHORTCUTS,
            },
            indent=2,
        )

    @mcp.resource("domore://state/environment", mime_type="application/json")
    def resource_environment() -> str:
        """Live snapshot of discovered Do-more Designer 2.11.1 installation and safety configuration."""
        return json.dumps(
            {
                "installation": controller.get_installation(refresh=False).model_dump(),
                "safety": safety.get_status(),
            },
            indent=2,
        )

    # =======================================================================
    # MCP PROMPTS (Repeatable Industrial Automation Playbooks)
    # =======================================================================

    @mcp.prompt()
    def program_brx_plc(
        goal: str,
        cpu_model: str = "BX-DM1E-18ED23-D",
        existing_project_path: str = "",
    ) -> str:
        """End-to-end engineering playbook for programming a BRX PLC in Do-more Designer 2.11.1."""
        return (
            f"Design, validate, simulate, and deploy a Do-more Designer 2.11.1 BRX PLC program.\n"
            f"Target CPU: {cpu_model}\n"
            f"Existing Project: {existing_project_path or '(create new project)'}\n"
            f"Control Requirement:\n{goal}\n\n"
            "Follow this exact sequence:\n"
            "1. Call `dmd_discover_environment` and `dmd_get_state`.\n"
            "2. If modifying an existing project, export it first (`dmd_export_project`) to inspect existing I/O and tags.\n"
            "3. Design clean, modular Do-more code-blocks ($Main + Programs/Tasks/Stages) and meaningful Element Documentation (1-16 char nicknames, no dots).\n"
            "4. Build a validated `.txt` snippet via `dmd_build_instruction_snippet` and confirm 0 errors in `dmd_validate_mnemonics`.\n"
            "5. Insert via `dmd_insert_instructions_from_file` (preserves BRX SYS_CONFIG) and run `dmd_accept_and_check` until Output Window reports 0 errors.\n"
            "6. Test in Do-more Simulator (`dmd_launch_simulator`) and verify I/O/registers via `plc_modbus_read` / `dmd_screenshot`.\n"
            "7. Only after user approval and safety check, download to the physical BRX PLC with `dmd_download_to_plc(..., confirm_live_plc=True)`."
        )

    @mcp.prompt()
    def configure_brx_hardware(requirements: str) -> str:
        """Guided workflow for configuring BRX CPU, POM (e.g. BX-P-OPCUA/ECOMEX), I/O, Memory, REST API, and Modbus TCP."""
        return (
            f"Configure BRX PLC hardware & System Configuration in Do-more Designer 2.11.1:\n{requirements}\n\n"
            "Procedure:\n"
            "1. Open the target `.dmd` project (`dmd_open_project` or `dmd_new_project`).\n"
            "2. Call `dmd_open_system_config` for each needed section (`cpu`, `io`, `brx_onboard_io`, `memory`, `device`, `modbus_scanner`, `eip_scanner`).\n"
            "3. Use `dmd_inspect_ui` and `dmd_screenshot` to verify control labels/states before interacting via `dmd_ui_action`.\n"
            "4. Save the project (`Ctrl+S`), run `dmd_accept_and_check`, and verify that System Configuration changes are downloaded in PROGRAM mode."
        )

    @mcp.prompt()
    def troubleshoot_brx_plc(plc_ip: str, symptom: str) -> str:
        """Live diagnostic playbook combining BRX REST API diagnostics, Output Window, and DMLogger capture."""
        return (
            f"Troubleshoot BRX PLC at {plc_ip}.\nSymptom: {symptom}\n\n"
            "Steps:\n"
            "1. Run `plc_probe_network` and `plc_get_diagnostics` to check PLC mode, scan time, I/O errors ($IOError/$IOMasterErrors), battery, math flags, and $LastError0..3.\n"
            "2. Read relevant tags/structures via `plc_rest_read` and Modbus buffers via `plc_modbus_read`.\n"
            "3. If DMLOGGER instructions exist in the program, start `plc_dmlogger_control(action='start')` and inspect live log stream.\n"
            "4. Check Do-more Designer's Output Window (`dmd_read_output_window`) and capture screenshots (`dmd_screenshot`) if online."
        )

    return mcp


def main(argv: list[str] | None = None) -> None:
    """CLI entrypoint for `domore-designer-mcp`."""
    parser = argparse.ArgumentParser(
        prog="domore-designer-mcp",
        description="Windows 11 MCP Server for AutomationDirect Do-more Designer 2.11.x & BRX PLCs.",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
        help="MCP transport protocol (default: stdio; use streamable-http for elevated Windows 11 bridge).",
    )
    parser.add_argument("--host", default="127.0.0.1", help="HTTP bind host (streamable-http only).")
    parser.add_argument("--port", type=int, default=8765, help="HTTP bind port (streamable-http only).")
    parser.add_argument("--designer-exe", default=None, help="Explicit path to DmDesigner.exe (2.11.x).")
    parser.add_argument("--plc-ip", default=None, help="Default BRX PLC IP address.")
    parser.add_argument("--read-only", action="store_true", help="Lock server in read-only audit mode.")
    parser.add_argument(
        "--no-confirm",
        action="store_true",
        help="Disable confirm_live_plc interlock (for isolated lab/bench PLCs only).",
    )
    args = parser.parse_args(argv)

    cfg = ServerConfig.from_env()
    if args.designer_exe:
        cfg.designer_exe = args.designer_exe
    if args.plc_ip:
        cfg.default_plc_ip = args.plc_ip
    if args.read_only:
        cfg.read_only_mode = True
    if args.no_confirm:
        cfg.require_live_plc_confirmation = False

    mcp = create_server(cfg, host=args.host, port=args.port)
    logger.info(
        "Starting Do-more Designer 2.11.x MCP Server (transport=%s, read_only=%s, require_confirm=%s)",
        args.transport,
        cfg.read_only_mode,
        cfg.require_live_plc_confirmation,
    )
    mcp.run(transport=args.transport)


if __name__ == "__main__":
    main()
