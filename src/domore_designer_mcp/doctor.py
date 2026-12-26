"""Windows 11 diagnostics, UIA calibration, and MCP config generator CLI (`domore-mcp-doctor`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import ServerConfig, discover_designer_installation, is_process_elevated
from .plc_comm import probe_brx_network
from .win_uia import UIProfile, WindowsUIABackend


def generate_client_configs(
    *,
    python_exe: str,
    plc_ip: str | None = None,
    http_url: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Generate ready-to-paste MCP configs for Antigravity, Claude Desktop, and Cursor."""
    env: dict[str, str] = {}
    if plc_ip:
        env["BRX_PLC_IP"] = plc_ip

    stdio_entry: dict[str, Any] = {
        "command": python_exe,
        "args": ["-m", "domore_designer_mcp.server"],
    }
    if env:
        stdio_entry["env"] = env

    antigravity_cfg = {
        "mcpServers": {
            "domore-designer-brx": (
                {"url": http_url} if http_url else stdio_entry
            )
        }
    }
    claude_cfg = {
        "mcpServers": {
            "domore-designer-brx": stdio_entry
        }
    }
    return {
        "antigravity_mcp_config.json": antigravity_cfg,
        "claude_desktop_config.json": claude_cfg,
    }


def run_doctor(
    *,
    plc_ip: str | None = None,
    calibrate_ui: bool = False,
    print_configs: bool = False,
    http_url: str | None = None,
) -> dict[str, Any]:
    """Run full environment diagnostics for Do-more Designer 2.11.1 on Windows 11."""
    cfg = ServerConfig.from_env()
    install = discover_designer_installation(cfg)
    backend = WindowsUIABackend()
    uia_ok = backend.is_available()

    report: dict[str, Any] = {
        "python": sys.version,
        "python_executable": sys.executable,
        "installation": install.model_dump(),
        "uia_available": uia_ok,
        "elevation": {
            "doctor_elevated": is_process_elevated(),
            "designer_windows": [],
            "uipi_warning": None,
        },
        "plc_probe": None,
        "ui_calibration": None,
    }

    if uia_ok:
        wins = backend.find_windows(process_name="DmDesigner.exe")
        report["elevation"]["designer_windows"] = [w.to_dict() for w in wins]
        if wins and wins[0].elevated and not is_process_elevated():
            report["elevation"]["uipi_warning"] = (
                "UIPI MISMATCH DETECTED: DmDesigner.exe is running Elevated (Administrator), "
                "while this Python process is NOT elevated. Either launch Do-more Designer "
                "normally (unelevated), OR run start_http_bridge.ps1 as Administrator and "
                "connect Antigravity to http://127.0.0.1:8765/mcp."
            )

        if calibrate_ui and wins:
            tree = backend.inspect_tree(wins[0].handle, max_depth=3, max_nodes=120)
            profile = UIProfile(cfg.ui_profile_path)
            profile.data["calibrated_window_title"] = wins[0].title
            profile.data["sample_controls"] = tree[:40]
            profile.save()
            report["ui_calibration"] = {
                "saved_to": str(profile.path),
                "controls_captured": len(tree),
            }

    if plc_ip or cfg.default_plc_ip:
        target_ip = plc_ip or cfg.default_plc_ip
        assert target_ip is not None
        report["plc_probe"] = probe_brx_network(target_ip)

    if print_configs:
        report["client_configs"] = generate_client_configs(
            python_exe=sys.executable,
            plc_ip=plc_ip or cfg.default_plc_ip,
            http_url=http_url,
        )

    return report


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="domore-mcp-doctor",
        description="Verify Windows 11 setup for Do-more Designer 2.11.1 MCP Server.",
    )
    parser.add_argument("--plc-ip", default=None, help="Optional BRX PLC IP to probe.")
    parser.add_argument(
        "--calibrate",
        action="store_true",
        help="Capture live Do-more Designer 2.11.1 UIA control profile into ~/.domore-designer-mcp/ui_profile.json.",
    )
    parser.add_argument(
        "--print-configs",
        action="store_true",
        help="Print ready-to-paste Antigravity / Claude Desktop MCP JSON configs.",
    )
    parser.add_argument(
        "--http-url",
        default=None,
        help="Optional Streamable HTTP bridge URL (e.g. http://127.0.0.1:8765/mcp) for Antigravity config.",
    )
    parser.add_argument("--out", default=None, help="Optional path to save JSON diagnostic report.")
    args = parser.parse_args(argv)

    report = run_doctor(
        plc_ip=args.plc_ip,
        calibrate_ui=args.calibrate,
        print_configs=args.print_configs,
        http_url=args.http_url,
    )
    rendered = json.dumps(report, indent=2)
    print(rendered)
    if args.out:
        Path(args.out).write_text(rendered, encoding="utf-8")


if __name__ == "__main__":
    main()
