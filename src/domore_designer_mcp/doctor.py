"""Diagnostic CLI (`domore-mcp-doctor`) for Do-more Designer 2.11.2 & BRX PLC MCP Server."""

from __future__ import annotations

import json
import sys

from .config import ServerConfig, discover_environment
from .knowledge import (
    get_hardware_kb,
    get_instructions_kb,
    get_profiles_and_csv_kb,
    get_program_check_rules_kb,
    get_system_nicknames_kb,
    get_win32_resource_map_kb,
)
from .safety import SafetyManager


def main() -> int:
    cfg = ServerConfig.from_env()
    env = discover_environment(cfg)
    safety = SafetyManager(cfg)
    report = {
        "environment": env,
        "safety": safety.get_status(tail_audit_entries=5),
        "kb_summary": {
            "brx_hardware_models": get_hardware_kb().get("total_models", 0),
            "public_instructions": get_instructions_kb().get("public_instruction_count", 0),
            "system_nicknames": get_system_nicknames_kb().get("count", 0),
            "program_check_rules": get_program_check_rules_kb().get("count", 0),
            "wm_commands": len(get_win32_resource_map_kb().get("wm_commands", {})),
            "dialog_ids": len(get_win32_resource_map_kb().get("dialog_ids", {})),
            "mdp_profiles": get_profiles_and_csv_kb().get("mdp_count", 0),
            "eds_files": get_profiles_and_csv_kb().get("eds_count", 0),
        },
        "python_version": sys.version,
    }
    print(json.dumps(report, indent=2))
    return 0 if env["executables"].get("DmDesigner.exe") else 1


if __name__ == "__main__":
    raise SystemExit(main())
