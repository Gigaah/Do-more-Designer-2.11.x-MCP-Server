"""Post-install verification, Windows 11 / Do-more 2.11.2 checks, and safe AI client config merger.

Invoked automatically at Stage 6 of the Windows 11 Guided Smart Installer (and usable standalone via
`domore-mcp-verify` or `python -m domore_designer_mcp.installer_verify`).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import platform
import re
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .config import ServerConfig, discover_environment, is_process_elevated
from .knowledge import (
    get_hardware_kb,
    get_instructions_kb,
    get_system_nicknames_kb,
    get_win32_resource_map_kb,
)

AUTOMATIONDIRECT_DOMORE_URL = "https://www.automationdirect.com/do-more/brx/software"
EXPECTED_TOOL_COUNT = 92
EXPECTED_RESOURCE_COUNT = 7
EXPECTED_PROMPT_COUNT = 4


def evaluate_windows_version(
    *,
    system_name: str | None = None,
    version_str: str | None = None,
) -> dict[str, Any]:
    """Evaluate whether the host OS meets the Windows 11 target (build >= 22000)."""
    sys_name = system_name if system_name is not None else platform.system()
    ver_str = version_str if version_str is not None else platform.version()

    if sys_name.lower() != "windows":
        return {
            "name": "windows_version",
            "status": "warn",
            "os": f"{sys_name} {ver_str}",
            "build": None,
            "is_windows_11": False,
            "message": (
                f"Running on {sys_name} (non-Windows). Plane 1 & Plane 4 tools work here, "
                "while Do-more Designer DmDesigner.exe UI automation requires Windows 11."
            ),
        }

    parts = [int(x) for x in re.findall(r"\d+", ver_str)]
    major = parts[0] if len(parts) >= 1 else 0
    build = parts[2] if len(parts) >= 3 else (parts[-1] if parts else 0)

    if major >= 10 and build >= 22000:
        return {
            "name": "windows_version",
            "status": "pass",
            "os": f"Windows 11 (Build {build})",
            "build": build,
            "is_windows_11": True,
            "message": f"Windows 11 Build {build} verified.",
        }
    if major >= 10 and build >= 10240:
        return {
            "name": "windows_version",
            "status": "warn",
            "os": f"Windows 10 (Build {build})",
            "build": build,
            "is_windows_11": False,
            "message": f"Windows 10 Build {build} detected; Windows 11 (Build 22000+) is recommended.",
        }
    return {
        "name": "windows_version",
        "status": "fail",
        "os": f"Windows ({ver_str})",
        "build": build,
        "is_windows_11": False,
        "message": f"Unsupported Windows version ({ver_str}). Windows 11 (Build 22000+) is required.",
    }


def evaluate_domore_version(
    detected_version: str | None,
    *,
    designer_exe: str | None = None,
    target_version: str = "2.11",
) -> dict[str, Any]:
    """Classify discovered DmDesigner.exe PE file version against Do-more Designer 2.11.x."""
    if not designer_exe:
        return {
            "name": "domore_software",
            "status": "warn",
            "detected_version": None,
            "target_version": target_version,
            "designer_exe": None,
            "message": (
                f"Do-more Designer 2.11.x (DmDesigner.exe) was not found. "
                f"Install from {AUTOMATIONDIRECT_DOMORE_URL} or set DMD_EXE_PATH."
            ),
        }

    if not detected_version:
        return {
            "name": "domore_software",
            "status": "warn",
            "detected_version": None,
            "target_version": target_version,
            "designer_exe": designer_exe,
            "message": f"Found DmDesigner.exe at {designer_exe}, but PE FileVersion could not be read.",
        }

    norm = detected_version.strip()
    parts = [int(x) for x in re.findall(r"\d+", norm)]
    major = parts[0] if len(parts) >= 1 else 0
    minor = parts[1] if len(parts) >= 2 else 0
    if major == 2 and minor == 11:
        return {
            "name": "domore_software",
            "status": "pass",
            "detected_version": norm,
            "target_version": target_version,
            "designer_exe": designer_exe,
            "message": f"Do-more Designer 2.11.x verified (v{norm}) at {designer_exe}.",
        }
    return {
        "name": "domore_software",
        "status": "warn",
        "detected_version": norm,
        "target_version": target_version,
        "designer_exe": designer_exe,
        "message": f"Do-more Designer v{norm} detected at {designer_exe} (target: 2.11.x).",
    }


def check_python_dependencies() -> dict[str, Any]:
    """Verify all required Python, wire protocol, and Windows 11 UIA packages import cleanly."""
    required = [
        ("mcp", "mcp.server.fastmcp"),
        ("pydantic", "pydantic"),
        ("pillow", "PIL.Image"),
        ("psutil", "psutil"),
        ("httpx", "httpx"),
        ("pymodbus", "pymodbus"),
        ("asyncua", "asyncua"),
        ("paho_mqtt", "paho.mqtt.client"),
        ("protobuf", "google.protobuf"),
        ("cryptography", "cryptography"),
        ("domore_designer_mcp", "domore_designer_mcp.server"),
    ]
    if sys.platform == "win32":
        required.extend(
            [
                ("pywinauto", "pywinauto"),
                ("pywin32", "win32gui"),
            ]
        )

    installed: dict[str, str] = {}
    missing: list[str] = []
    for label, mod_name in required:
        try:
            mod = importlib.import_module(mod_name)
            top = importlib.import_module(mod_name.split(".")[0])
            ver = getattr(top, "__version__", getattr(mod, "__version__", "ok"))
            installed[label] = str(ver)
        except Exception as exc:
            missing.append(f"{label} ({exc})")

    status = "pass" if not missing else "fail"
    return {
        "name": "python_dependencies",
        "status": status,
        "python_version": platform.python_version(),
        "python_executable": sys.executable,
        "installed": installed,
        "missing": missing,
        "message": (
            f"All {len(installed)} required Python packages verified."
            if status == "pass"
            else f"Missing or broken Python packages: {', '.join(missing)}"
        ),
    }


def check_knowledge_bases() -> dict[str, Any]:
    """Verify all 7 auto-extracted Do-more 2.11.2 JSON Knowledge Bases."""
    brx_models = get_hardware_kb().get("total_models", 0)
    pub_insts = get_instructions_kb().get("public_instruction_count", 0)
    sys_nicks = get_system_nicknames_kb().get("count", 0)
    wres = get_win32_resource_map_kb()
    wm_cmds = len(wres.get("wm_commands", {}))
    dialogs = len(wres.get("dialog_ids", {}))

    ok = brx_models >= 146 and pub_insts >= 250 and sys_nicks == 175 and wm_cmds >= 90 and dialogs >= 80
    return {
        "name": "knowledge_bases",
        "status": "pass" if ok else "fail",
        "counts": {
            "brx_models": brx_models,
            "public_instructions": pub_insts,
            "system_nicknames": sys_nicks,
            "wm_commands": wm_cmds,
            "dialog_ids": dialogs,
        },
        "message": (
            f"All 7 KBs verified ({brx_models} BX-* models, {pub_insts} instructions, {sys_nicks} $ nicknames)."
            if ok
            else f"KB threshold mismatch: models={brx_models}, insts={pub_insts}, nicks={sys_nicks}."
        ),
    }


def check_domore_runasadmin(designer_exe: str | None) -> dict[str, Any]:
    """Check Windows AppCompatFlags Registry for RUNASADMIN compatibility layer on DmDesigner.exe."""
    if sys.platform != "win32" or not designer_exe:
        return {"run_as_admin_flagged": False, "details": None}
    try:
        import winreg

        norm_target = str(Path(designer_exe)).lower()
        for hive, subkey in [
            (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers"),
        ]:
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    idx = 0
                    while True:
                        try:
                            val_name, val_data, _ = winreg.EnumValue(key, idx)
                            idx += 1
                        except OSError:
                            break
                        if val_name.lower() == norm_target and "runasadmin" in str(val_data).lower():
                            return {"run_as_admin_flagged": True, "details": f"AppCompatFlags={val_data!r}"}
            except OSError:
                continue
    except Exception:
        pass
    return {"run_as_admin_flagged": False, "details": None}


async def _run_mcp_stdio_selftest_async(timeout_seconds: float = 25.0) -> dict[str, Any]:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "domore_designer_mcp.server"],
    )

    async def _probe() -> dict[str, Any]:
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                init = await session.initialize()
                tools_resp = await session.list_tools()
                res_resp = await session.list_resources()
                prompts_resp = await session.list_prompts()

                hw = await session.call_tool("dmd_lookup_brx_hardware_catalog", {"query": "BX-DM1E-36ED23"})
                val = await session.call_tool(
                    "dmd_validate_mnemonics",
                    {"content_or_path": "STR\tX0\nNOT\nOUT\tC0"},
                )
                hw_data = json.loads(hw.content[0].text)
                val_data = json.loads(val.content[0].text)

                tool_count = len(tools_resp.tools)
                oversized_tools = [
                    t.name for t in tools_resp.tools if len(f"mcp_domore-designer-brx_{t.name}") > 64
                ]
                res_count = len(res_resp.resources)
                prompt_count = len(prompts_resp.prompts)
                ok = (
                    tool_count == EXPECTED_TOOL_COUNT
                    and len(oversized_tools) == 0
                    and res_count == EXPECTED_RESOURCE_COUNT
                    and prompt_count == EXPECTED_PROMPT_COUNT
                    and not hw.isError
                    and not val.isError
                    and hw_data.get("ok") is True
                    and hw_data.get("match_count", 0) >= 1
                    and val_data.get("ok") is True
                )
                return {
                    "name": "mcp_stdio_selftest",
                    "status": "pass" if ok else "fail",
                    "server_name": init.serverInfo.name,
                    "tools": tool_count,
                    "resources": res_count,
                    "prompts": prompt_count,
                    "message": (
                        f"Live MCP stdio handshake PASSED: {tool_count} tools, "
                        f"{res_count} resources, {prompt_count} prompts verified."
                        if ok
                        else f"MCP self-test mismatch: tools={tool_count}, resources={res_count}, prompts={prompt_count}."
                    ),
                }

    return await asyncio.wait_for(_probe(), timeout=timeout_seconds)


def run_live_mcp_selftest(timeout_seconds: float = 25.0) -> dict[str, Any]:
    """Spawn the Do-more 2.11 BRX MCP server over real stdio and verify JSON-RPC + tool execution."""
    try:
        return asyncio.run(_run_mcp_stdio_selftest_async(timeout_seconds=timeout_seconds))
    except Exception as exc:
        return {
            "name": "mcp_stdio_selftest",
            "status": "fail",
            "message": f"Live MCP stdio self-test failed: {exc}",
        }


def merge_mcp_client_config(
    config_path: str | Path,
    *,
    server_name: str = "domore-designer-brx",
    entry: dict[str, Any],
    backup: bool = True,
) -> dict[str, Any]:
    """Safely merge an MCP server entry into an AI client JSON config (UTF-8 without BOM)."""
    path = Path(config_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    backup_path: str | None = None
    data: dict[str, Any] = {}
    if path.is_file():
        if backup:
            ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            bkp = path.with_name(f"{path.name}.{ts}.bak")
            shutil.copy2(path, bkp)
            backup_path = str(bkp)
        raw_text = path.read_text(encoding="utf-8-sig", errors="replace").strip()
        if raw_text:
            try:
                loaded = json.loads(raw_text)
                if isinstance(loaded, dict):
                    data = loaded
            except json.JSONDecodeError:
                data = {}

    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
        data["mcpServers"] = servers

    servers[server_name] = entry
    rendered = json.dumps(data, indent=2) + "\n"
    path.write_bytes(rendered.encode("utf-8"))
    return {
        "updated": True,
        "config_path": str(path),
        "backup_path": backup_path,
        "server_name": server_name,
        "entry": entry,
    }


def run_full_verification(
    *,
    designer_exe: str | None = None,
    plc_ip: str | None = None,
    skip_selftest: bool = False,
) -> dict[str, Any]:
    """Run complete post-install readiness verification and return structured scorecard."""
    cfg = ServerConfig.from_env()
    if designer_exe:
        cfg.designer_exe_override = designer_exe

    env = discover_environment(cfg, check_uipi=True, scan_nics=False)
    exes = env["executables"]
    checks: list[dict[str, Any]] = [
        evaluate_windows_version(),
        check_python_dependencies(),
        evaluate_domore_version(env["designer_version"], designer_exe=exes.get("DmDesigner.exe")),
    ]

    companions = {
        "DmSim.exe (Simulator)": exes.get("DmSim.exe"),
        "DMLoader.exe": exes.get("DMLoader.exe"),
        "DmLogger.exe": exes.get("DmLogger.exe"),
        "CSMainDm.exe": exes.get("CSMainDm.exe"),
        "NetEdit3.exe (HAPTools)": exes.get("NetEdit3.exe"),
        "Active INI": env["active_ini_path"] if Path(env["active_ini_path"]).is_file() else None,
        "Projects Dir": env["projects_dir"] if Path(env["projects_dir"]).is_dir() else None,
        "Profiles Dir": env["profiles_dir"] if Path(env["profiles_dir"]).is_dir() else None,
    }
    found = {k: v for k, v in companions.items() if v}
    checks.append(
        {
            "name": "domore_companions",
            "status": "pass" if exes.get("DmSim.exe") and Path(env["projects_dir"]).is_dir() else "warn",
            "found": found,
            "missing": [k for k, v in companions.items() if not v],
            "message": f"Found {len(found)}/{len(companions)} Do-more 2.11 companion tools/folders.",
        }
    )

    checks.append(check_knowledge_bases())

    uipi = check_domore_runasadmin(exes.get("DmDesigner.exe"))
    checks.append(
        {
            "name": "uipi_alignment",
            "status": "warn" if uipi["run_as_admin_flagged"] else "pass",
            "process_elevated": is_process_elevated(),
            "dpi_scale": env["dpi_scale"],
            **uipi,
            "message": (
                "DmDesigner.exe has RUNASADMIN flag; use Elevated HTTP Bridge (port 8765)."
                if uipi["run_as_admin_flagged"]
                else f"Standard unelevated UIPI alignment verified (DPI scale {env['dpi_scale']}x)."
            ),
        }
    )

    if not skip_selftest:
        checks.append(run_live_mcp_selftest())

    failed = [c for c in checks if c["status"] == "fail"]
    warned = [c for c in checks if c["status"] == "warn"]
    return {
        "ok": len(failed) == 0,
        "plc_ip": plc_ip,
        "summary": {
            "passed": sum(1 for c in checks if c["status"] == "pass"),
            "warnings": len(warned),
            "failed": len(failed),
        },
        "checks": checks,
    }


def _print_scorecard(report: dict[str, Any]) -> None:
    print("\n=== Do-more Designer 2.11.2 (BRX) MCP Readiness Scorecard ===")
    for chk in report["checks"]:
        tag = {"pass": "[PASS]", "warn": "[WARN]", "fail": "[FAIL]"}.get(chk["status"], "[INFO]")
        print(f"  {tag:6s} {chk['name']:22s} : {chk['message']}")
    s = report["summary"]
    print(f"  Summary: {s['passed']} passed, {s['warnings']} warnings, {s['failed']} failed\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify Do-more Designer 2.11.2 & BRX PLC MCP Server installation.")
    parser.add_argument("--designer-exe", default=None, help="Explicit path to DmDesigner.exe")
    parser.add_argument("--plc-ip", default=None, help="Default BRX PLC IP address")
    parser.add_argument("--skip-selftest", action="store_true", help="Skip live stdio handshake test")
    parser.add_argument("--json-out", default=None, help="Write JSON scorecard report to this file")
    parser.add_argument("--merge-client-config", default=None, help="Merge MCP config into JSON file")
    parser.add_argument("--server-name", default="domore-designer-brx", help="MCP client config server key")
    parser.add_argument("--python-exe", default=sys.executable, help="Python executable for stdio entry")
    parser.add_argument("--http-url", default=None, help="Configure Streamable HTTP URL instead of stdio")
    args = parser.parse_args(argv)

    if args.merge_client_config:
        if args.http_url:
            cfg_low = args.merge_client_config.lower()
            url_key = "serverUrl" if (".gemini" in cfg_low or "antigravity" in cfg_low) else "url"
            entry: dict[str, Any] = {url_key: args.http_url}
        else:
            env_vars: dict[str, str] = {
                "DMD_REQUIRE_CONFIRM": "true",
                "DMD_AUTO_BACKUP": "true",
            }
            if args.plc_ip:
                env_vars["BRX_PLC_IP"] = args.plc_ip
            if args.designer_exe:
                env_vars["DMD_EXE_PATH"] = args.designer_exe
            entry = {
                "command": args.python_exe,
                "args": ["-m", "domore_designer_mcp.server"],
                "env": env_vars,
            }
        res = merge_mcp_client_config(
            args.merge_client_config,
            server_name=args.server_name,
            entry=entry,
        )
        print(json.dumps(res, indent=2))
        return 0

    report = run_full_verification(
        designer_exe=args.designer_exe,
        plc_ip=args.plc_ip,
        skip_selftest=args.skip_selftest,
    )
    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    _print_scorecard(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
