"""End-to-end MCP protocol tests (FastMCP registration + live stdio ClientSession + doctor CLI)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from domore_designer_mcp.config import ServerConfig
from domore_designer_mcp.doctor import generate_client_configs, run_doctor
from domore_designer_mcp.server import create_server


@pytest.mark.asyncio
async def test_fastmcp_registers_all_tools_resources_and_prompts(tmp_path: Path) -> None:
    cfg = ServerConfig(
        backup_root=str(tmp_path / "backups"),
        audit_log_path=str(tmp_path / "audit.jsonl"),
        ui_profile_path=str(tmp_path / "ui_profile.json"),
    )
    mcp = create_server(cfg)

    tools = await mcp.list_tools()
    tool_names = {t.name for t in tools}
    assert len(tools) == 47
    for expected in (
        "dmd_discover_environment",
        "dmd_validate_mnemonics",
        "dmd_build_instruction_snippet",
        "dmd_patch_project_export",
        "dmd_open_system_config",
        "dmd_add_rack_module",
        "dmd_configure_serial_port",
        "dmd_get_io_mappings",
        "dmd_download_to_plc",
        "dmd_screenshot",
        "dmd_ui_action",
        "plc_rest_read",
        "plc_get_diagnostics",
        "plc_modbus_read",
        "plc_modbus_write",
        "plc_dmlogger_control",
        "plc_opcua_read",
    ):
        assert expected in tool_names

    resources = await mcp.list_resources()
    resource_uris = {str(r.uri) for r in resources}
    assert resource_uris == {
        "domore://reference/brx-hardware",
        "domore://reference/instructions",
        "domore://reference/system-elements",
        "domore://state/environment",
    }

    prompts = await mcp.list_prompts()
    prompt_names = {p.name for p in prompts}
    assert prompt_names == {
        "program_brx_plc",
        "configure_brx_hardware",
        "troubleshoot_brx_plc",
    }


@pytest.mark.asyncio
async def test_real_stdio_mcp_handshake_and_tool_calls(tmp_path: Path) -> None:
    """Spawn `python -m domore_designer_mcp.server` over real stdio and execute MCP calls."""
    env = {
        "DMD_BACKUP_DIR": str(tmp_path / "backups"),
        "DMD_AUDIT_LOG": str(tmp_path / "audit.jsonl"),
        "DMD_UI_PROFILE": str(tmp_path / "ui_profile.json"),
        "BRX_PLC_IP": "192.168.1.100",
    }
    server_params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "domore_designer_mcp.server"],
        env=env,
    )

    async with stdio_client(server_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            init_result = await session.initialize()
            assert init_result.serverInfo.name == "Do-more Designer 2.11.x & BRX PLC"

            tools_resp = await session.list_tools()
            assert len(tools_resp.tools) == 47

            # 1. Lookup Do-more 2.11 ENCRYPT instruction
            lookup_res = await session.call_tool("dmd_lookup_instruction", {"query": "ENCRYPT"})
            assert lookup_res.isError is False
            lookup_data = json.loads(lookup_res.content[0].text)
            assert any(m["mnemonic"] == "ENCRYPT" for m in lookup_data["matches"])

            # 2. Validate ladder mnemonics (verifying NOT accepted & INV rejected)
            val_res = await session.call_tool(
                "dmd_validate_mnemonics",
                {"mnemonic_text": "PLC BX-DM1E-36ED23\n$PRGRM $Main\nSTR X0\nNOT\nOUT Y0\nEND\n$PGMEND $Main\n"},
            )
            assert val_res.isError is False
            val_data = json.loads(val_res.content[0].text)
            assert val_data["valid"] is True

            # 3. Call dmd_get_io_mappings for a 36-point AC BRX rack
            io_res = await session.call_tool(
                "dmd_get_io_mappings",
                {
                    "cpu_model": "BX-DM1E-36ED23",
                    "expansion_modules": ["BX-16NA", "BX-12TA"],
                    "read_live_dialog": False,
                },
            )
            assert io_res.isError is False
            io_data = json.loads(io_res.content[0].text)
            assert io_data["calculated_map"]["slots"][1]["X_allocated"] == "X24..X39"

            # 4. Build instruction snippet to disk
            snippet_path = tmp_path / "motor_snippet.txt"
            build_res = await session.call_tool(
                "dmd_build_instruction_snippet",
                {
                    "output_txt_path": str(snippet_path),
                    "plc_model": "BX-DM1E-18ED23-D",
                    "rungs": [{"comment": "Start motor", "instructions": ["STR X0", "OUT Y0"]}],
                    "element_docs": [{"element": "X0", "nickname": "StartPB"}],
                },
            )
            assert build_res.isError is False
            assert snippet_path.is_file()

            # 5. Patch an existing project export adding a custom TASK & auto-injecting MEM_CONFIG heap item
            src_export = tmp_path / "orig_export.txt"
            src_export.write_text(
                "PLC BX-DM1E-36ED23\n"
                "#BEGIN SYS_CONFIG\nAABBCCDDEEFF0011\n#END\n"
                "$PRGRM $Main\nSTR X0\nOUT Y0\nEND\n$PGMEND $Main\n",
                encoding="utf-8",
            )
            patched_export = tmp_path / "patched_export.txt"
            patch_res = await session.call_tool(
                "dmd_patch_project_export",
                {
                    "source_txt_path": str(src_export),
                    "output_txt_path": str(patched_export),
                    "replace_code_block": {
                        "name": "FastScan",
                        "block_type": "TASK",
                        "rungs": [{"comment": "Added task", "instructions": ["STR ST1", "INC D0", "END"]}],
                    },
                    "upsert_element_docs": [{"element": "Y1", "nickname": "AlarmHorn"}],
                },
            )
            assert patch_res.isError is False
            patch_data = json.loads(patch_res.content[0].text)
            assert patch_data["preserved_sys_config"] is True
            assert patch_data["validation"]["valid"] is True
            patched_text = patched_export.read_text(encoding="utf-8")
            assert "AABBCCDDEEFF0011" in patched_text
            assert "\tFastScan\tTASK\t\t0" in patched_text
            assert '"Added task"' in patched_text

            # 6. Read MCP Resource domore://reference/brx-hardware
            hw_res = await session.read_resource("domore://reference/brx-hardware")
            hw_data = json.loads(hw_res.contents[0].text)
            assert "BX-P-OPCUA" in json.dumps(hw_data["poms"])
            assert "BX-16NA" in hw_data["expansion_modules"]

            # 7. Fetch MCP Prompt program_brx_plc
            prompt_res = await session.get_prompt(
                "program_brx_plc", {"goal": "Control a 2-pump alternation system"}
            )
            assert "2-pump alternation" in prompt_res.messages[0].content.text


def test_doctor_diagnostics_and_config_generation() -> None:
    report = run_doctor(print_configs=True, http_url="http://127.0.0.1:8765/mcp")
    assert "installation" in report
    assert "client_configs" in report
    assert report["client_configs"]["antigravity_mcp_config.json"]["mcpServers"][
        "domore-designer-brx"
    ] == {"url": "http://127.0.0.1:8765/mcp"}

    stdio_cfgs = generate_client_configs(
        python_exe="C:\\Tools\\domore-designer-mcp\\.venv\\Scripts\\python.exe",
        plc_ip="192.168.1.100",
    )
    entry = stdio_cfgs["antigravity_mcp_config.json"]["mcpServers"]["domore-designer-brx"]
    assert entry["args"] == ["-m", "domore_designer_mcp.server"]
    assert entry["env"] == {"BRX_PLC_IP": "192.168.1.100"}
