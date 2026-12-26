"""Post-install verification, Windows 11 / Do-more Designer 2.11.1 version checks, and safe AI client config merger.

Invoked automatically at the end of the Windows 11 Guided Smart Installer (and usable standalone via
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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .config import ServerConfig, discover_designer_installation, is_process_elevated
from .plc_comm import probe_brx_network

AUTOMATIONDIRECT_DOWNLOAD_URL = "https://www.automationdirect.com/do-more/brx/software"
EXPECTED_TOOL_COUNT = 47
EXPECTED_RESOURCE_COUNT = 4
EXPECTED_PROMPT_COUNT = 3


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
                f"Running on {sys_name} (non-Windows). Offline mnemonic tools and direct BRX network "
                "protocols work here, while Do-more Designer UI automation requires Windows 11."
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
            "message": (
                f"Windows 10 Build {build} detected. Server should work, though Windows 11 "
                "(Build 22000+) is the primary tested environment."
            ),
        }
    return {
        "name": "windows_version",
        "status": "fail",
        "os": f"Windows ({ver_str})",
        "build": build,
        "is_windows_11": False,
        "message": f"Unsupported Windows version ({ver_str}). Windows 11 (Build 22000+) is required.",
    }


def evaluate_designer_version(
    detected_version: str | None,
    *,
    designer_exe: str | None = None,
    target_version: str = "2.11.x",
) -> dict[str, Any]:
    """Classify discovered Do-more Designer PE file version against target 2.11.x."""
    if not designer_exe:
        return {
            "name": "domore_designer",
            "status": "warn",
            "detected_version": None,
            "target_version": target_version,
            "designer_exe": None,
            "message": (
                f"Do-more Designer {target_version} (DmDesigner.exe) was not found. "
                f"Install free Do-more Designer {target_version} from {AUTOMATIONDIRECT_DOWNLOAD_URL} "
                "or set DMD_EXE_PATH."
            ),
        }

    if not detected_version:
        return {
            "name": "domore_designer",
            "status": "warn",
            "detected_version": None,
            "target_version": target_version,
            "designer_exe": designer_exe,
            "message": (
                f"Found DmDesigner.exe at {designer_exe}, but PE FileVersion could not be read "
                "(normal on non-Windows hosts; verify version 2.11.x on Windows 11)."
            ),
        }

    norm = detected_version.strip()
    parts = [int(x) for x in re.findall(r"\d+", norm)]
    target_parts = [int(x) for x in re.findall(r"\d+", target_version)]
    maj_min = tuple(parts[:2]) if len(parts) >= 2 else (0, 0)
    t_maj_min = tuple(target_parts[:2]) if len(target_parts) >= 2 else (2, 11)

    if maj_min == t_maj_min:
        return {
            "name": "domore_designer",
            "status": "pass",
            "detected_version": norm,
            "target_version": target_version,
            "designer_exe": designer_exe,
            "message": f"Do-more Designer {target_version} verified (v{norm}) at {designer_exe}.",
        }
    if maj_min > t_maj_min:
        return {
            "name": "domore_designer",
            "status": "warn",
            "detected_version": norm,
            "target_version": target_version,
            "designer_exe": designer_exe,
            "message": (
                f"Newer Do-more Designer {norm} detected (expected {target_version}). "
                "Run `domore-mcp-doctor --calibrate` if any UI dialog labels changed."
            ),
        }
    return {
        "name": "domore_designer",
        "status": "warn",
        "detected_version": norm,
        "target_version": target_version,
        "designer_exe": designer_exe,
        "message": (
            f"Older Do-more Designer {norm} detected; expected {target_version}. "
            "2.11.x features (BX-P-OPCUA POM, ENCRYPT/DECRYPT, Sparkplug B, .lnk shortcuts) "
            f"require upgrading to {target_version}: {AUTOMATIONDIRECT_DOWNLOAD_URL}"
        ),
    }


def check_python_dependencies(*, expect_opcua: bool = False) -> dict[str, Any]:
    """Verify all required (and Windows-specific / optional) Python packages import cleanly."""
    required = [
        ("mcp", "mcp.server.fastmcp"),
        ("pydantic", "pydantic"),
        ("httpx", "httpx"),
        ("pillow", "PIL.Image"),
        ("domore_designer_mcp", "domore_designer_mcp.server"),
    ]
    if sys.platform == "win32":
        required.extend(
            [
                ("pywinauto", "pywinauto"),
                ("pywin32", "win32gui"),
                ("comtypes", "comtypes"),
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

    opcua_status: str = "not_installed"
    try:
        importlib.import_module("asyncua")
        opcua_status = "installed"
    except Exception:
        if expect_opcua:
            missing.append("asyncua (requested for Do-more 2.11 BX-P-OPCUA)")

    status = "pass" if not missing else "fail"
    return {
        "name": "python_dependencies",
        "status": status,
        "python_version": platform.python_version(),
        "python_executable": sys.executable,
        "installed": installed,
        "opcua": opcua_status,
        "missing": missing,
        "message": (
            f"All {len(installed)} required Python packages verified (OPC UA: {opcua_status})."
            if status == "pass"
            else f"Missing or broken Python packages: {', '.join(missing)}"
        ),
    }


def check_designer_runasadmin(designer_exe: str | None) -> dict[str, Any]:
    """Check Windows AppCompatFlags Registry for RUNASADMIN compatibility layer on DmDesigner.exe."""
    if sys.platform != "win32" or not designer_exe:
        return {"run_as_admin_flagged": False, "details": None}
    try:
        import winreg

        norm_target = str(Path(designer_exe)).lower()
        layer_keys = [
            (
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers",
            ),
            (
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers",
            ),
        ]
        for hive, subkey in layer_keys:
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
                            return {
                                "run_as_admin_flagged": True,
                                "details": f"AppCompatFlags={val_data!r}",
                            }
            except OSError:
                continue
    except Exception:
        pass
    return {"run_as_admin_flagged": False, "details": None}


async def _run_mcp_stdio_selftest_async(timeout_seconds: float = 20.0) -> dict[str, Any]:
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

                lookup = await session.call_tool("dmd_lookup_instruction", {"query": "ENCRYPT"})
                val = await session.call_tool(
                    "dmd_validate_mnemonics",
                    {
                        "mnemonic_text": (
                            "PLC BX-DM1E-18ED23-D\n$PRGRM $Main\nSTR X0\nOUT Y0\nEND\n$PGMEND $Main\n"
                        )
                    },
                )
                val_data = json.loads(val.content[0].text)
                lookup_data = json.loads(lookup.content[0].text)

                tool_count = len(tools_resp.tools)
                res_count = len(res_resp.resources)
                prompt_count = len(prompts_resp.prompts)
                ok = (
                    tool_count == EXPECTED_TOOL_COUNT
                    and res_count == EXPECTED_RESOURCE_COUNT
                    and prompt_count == EXPECTED_PROMPT_COUNT
                    and not lookup.isError
                    and not val.isError
                    and val_data.get("valid") is True
                    and any(m.get("mnemonic") == "ENCRYPT" for m in lookup_data.get("matches", []))
                )
                return {
                    "name": "mcp_stdio_selftest",
                    "status": "pass" if ok else "fail",
                    "server_name": init.serverInfo.name,
                    "tools": tool_count,
                    "resources": res_count,
                    "prompts": prompt_count,
                    "mnemonic_check_valid": val_data.get("valid"),
                    "message": (
                        f"Live MCP stdio handshake PASSED: {tool_count} tools, "
                        f"{res_count} resources, {prompt_count} prompts verified."
                        if ok
                        else f"MCP self-test mismatch: tools={tool_count}, resources={res_count}, prompts={prompt_count}."
                    ),
                }

    return await asyncio.wait_for(_probe(), timeout=timeout_seconds)


def run_live_mcp_selftest(timeout_seconds: float = 20.0) -> dict[str, Any]:
    """Spawn the MCP server over real stdio and verify JSON-RPC initialization + tool execution."""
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
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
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
    # Always write clean UTF-8 without BOM so Electron/Node/Python MCP clients parse cleanly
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
    expect_opcua: bool = False,
    skip_selftest: bool = False,
) -> dict[str, Any]:
    """Run complete post-install readiness verification and return structured scorecard."""
    cfg = ServerConfig.from_env()
    if designer_exe:
        cfg.designer_exe = designer_exe
    if plc_ip:
        cfg.default_plc_ip = plc_ip

    install = discover_designer_installation(cfg)
    checks: list[dict[str, Any]] = []

    checks.append(evaluate_windows_version())
    checks.append(check_python_dependencies(expect_opcua=expect_opcua))
    checks.append(
        evaluate_designer_version(
            install.designer_version,
            designer_exe=install.designer_exe,
            target_version="2.11.x",
        )
    )

    # Companion tools & INI check
    companions = {
        "DmSim.exe": install.simulator_exe,
        "NetEdit3.exe": install.netedit_exe,
        "DMLoader.exe": install.dmloader_exe,
        "DmLogger.exe": install.dmlogger_exe,
        "DmDesigner INI": install.ini_path,
        "Projects Dir": install.projects_dir,
    }
    found_companions = {k: v for k, v in companions.items() if v}
    checks.append(
        {
            "name": "designer_companions",
            "status": "pass" if install.simulator_exe and install.projects_dir else "warn",
            "found": found_companions,
            "missing": [k for k, v in companions.items() if not v],
            "message": (
                f"Found {len(found_companions)}/{len(companions)} Do-more companion tools/folders."
            ),
        }
    )

    # UIPI / RUNASADMIN check
    runas = check_designer_runasadmin(install.designer_exe)
    checks.append(
        {
            "name": "uipi_elevation",
            "status": "warn" if runas["run_as_admin_flagged"] else "pass",
            "current_process_elevated": is_process_elevated(),
            **runas,
            "message": (
                "DmDesigner.exe is flagged 'Run as administrator' - use the Elevated HTTP Bridge "
                "(start_http_bridge.ps1) or clear 'Run as administrator' on DmDesigner.exe."
                if runas["run_as_admin_flagged"]
                else "No RUNASADMIN UIPI conflict detected on DmDesigner.exe."
            ),
        }
    )

    # Live MCP stdio protocol self-test
    if not skip_selftest:
        checks.append(run_live_mcp_selftest())

    # Optional BRX PLC network reachability check
    target_ip = plc_ip or cfg.default_plc_ip
    if target_ip:
        probe = probe_brx_network(target_ip, timeout=1.5)
        svcs = probe["services"]
        any_open = any(svcs[k]["open"] for k in ("http_rest", "modbus_tcp", "opc_ua_2_11"))
        checks.append(
            {
                "name": "brx_plc_network",
                "status": "pass" if any_open else "warn",
                "probe": probe,
                "message": (
                    f"BRX PLC at {target_ip} responded "
                    f"(REST={svcs['http_rest']['open']}, Modbus={svcs['modbus_tcp']['open']}, OPCUA={svcs['opc_ua_2_11']['open']})."
                    if any_open
                    else f"BRX PLC at {target_ip} did not answer ports 80/502/4840 right now (ensure PLC is powered and reachable)."
                ),
            }
        )

    statuses = [c["status"] for c in checks]
    if "fail" in statuses:
        overall = "ACTION_REQUIRED"
    elif "warn" in statuses:
        overall = "READY_WITH_WARNINGS"
    else:
        overall = "READY"

    return {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "overall_status": overall,
        "installation": install.model_dump(),
        "checks": checks,
    }


def _format_scorecard(report: dict[str, Any]) -> str:
    lines = [
        "",
        "========================================================================",
        f"  Do-more Designer 2.11.x MCP Readiness Scorecard: {report['overall_status']}",
        "========================================================================",
    ]
    icons = {"pass": "[PASS]", "warn": "[WARN]", "fail": "[FAIL]"}
    for chk in report["checks"]:
        badge = icons.get(chk["status"], "[INFO]")
        lines.append(f"  {badge} {chk['name']}: {chk['message']}")
    lines.append("========================================================================")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="domore-mcp-verify",
        description="Post-install verifier and safe AI client config merger for Do-more Designer 2.11.x MCP.",
    )
    parser.add_argument("--designer-exe", default=None, help="Explicit path to DmDesigner.exe.")
    parser.add_argument("--plc-ip", default=None, help="Optional BRX PLC IP to probe.")
    parser.add_argument(
        "--expect-opcua", action="store_true", help="Require asyncua (OPC UA 2.11) in dependency check."
    )
    parser.add_argument(
        "--skip-selftest", action="store_true", help="Skip spawning live MCP stdio handshake."
    )
    parser.add_argument("--json-out", default=None, help="Write full JSON verification report to file.")
    parser.add_argument(
        "--json", action="store_true", help="Print JSON report to stdout instead of formatted scorecard."
    )
    # Safe client config merge mode (eliminates PowerShell 5.1 UTF-8 BOM / -AsHashtable pitfalls)
    parser.add_argument(
        "--merge-client-config",
        default=None,
        help="Path to AI client mcp_config.json / claude_desktop_config.json to update cleanly.",
    )
    parser.add_argument("--server-name", default="domore-designer-brx")
    parser.add_argument("--python-exe", default=None, help="Venv python.exe path for stdio client entry.")
    parser.add_argument("--http-url", default=None, help="Streamable HTTP URL instead of stdio entry.")
    args = parser.parse_args(argv)

    if args.merge_client_config:
        if args.http_url:
            entry: dict[str, Any] = {"url": args.http_url}
        else:
            py_cmd = args.python_exe or sys.executable
            entry = {
                "command": py_cmd,
                "args": ["-m", "domore_designer_mcp.server"],
            }
            env_map: dict[str, str] = {
                "DMD_REQUIRE_CONFIRM": "true",
                "DMD_AUTO_BACKUP": "true",
            }
            if args.plc_ip:
                env_map["BRX_PLC_IP"] = args.plc_ip
            if args.designer_exe:
                env_map["DMD_EXE_PATH"] = args.designer_exe
            entry["env"] = env_map
        merged = merge_mcp_client_config(
            args.merge_client_config,
            server_name=args.server_name,
            entry=entry,
        )
        print(json.dumps(merged, indent=2))
        return

    report = run_full_verification(
        designer_exe=args.designer_exe,
        plc_ip=args.plc_ip,
        expect_opcua=args.expect_opcua,
        skip_selftest=args.skip_selftest,
    )
    if args.json_out:
        out_p = Path(args.json_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(_format_scorecard(report))

    if report["overall_status"] == "ACTION_REQUIRED":
        sys.exit(1)


if __name__ == "__main__":
    main()
