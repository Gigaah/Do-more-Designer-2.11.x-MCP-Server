"""Tests for Windows 11 Do-more 2.11 SmartInstaller, installer_verify scorecard, config merger & .cmd bundle."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

from domore_designer_mcp.installer_verify import (
    evaluate_domore_version,
    evaluate_windows_version,
    merge_mcp_client_config,
    run_full_verification,
)


def test_evaluate_windows_version() -> None:
    assert evaluate_windows_version(system_name="Windows", version_str="10.0.22631")["status"] == "pass"
    assert evaluate_windows_version(system_name="Windows", version_str="10.0.19045")["status"] == "warn"
    assert evaluate_windows_version(system_name="Linux", version_str="6.8")["status"] == "warn"


def test_evaluate_domore_version() -> None:
    ok_2112 = evaluate_domore_version(
        "2.11.2.75",
        designer_exe=r"C:\Program Files (x86)\Do-more\Designer2_11\Bin\DmDesigner.exe",
    )
    assert ok_2112["status"] == "pass"
    old_210 = evaluate_domore_version(
        "2.10.4.0",
        designer_exe=r"C:\Program Files (x86)\Do-more\Designer2_10\Bin\DmDesigner.exe",
    )
    assert old_210["status"] == "warn"
    missing = evaluate_domore_version(None, designer_exe=None)
    assert missing["status"] == "warn"


def test_merge_mcp_client_config_coexists_with_ea7_and_ea9_no_bom(tmp_path: Path) -> None:
    cfg = tmp_path / "mcp_config.json"
    cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "fusion": {"serverUrl": "http://127.0.0.1:27182/mcp"},
                    "cmore-programmer": {"command": "python_ea7"},
                    "cmore-ea9-programmer": {"command": "python_ea9"},
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    res = merge_mcp_client_config(
        cfg,
        server_name="domore-designer-brx",
        entry={"command": r"C:\venv\python.exe", "args": ["-m", "domore_designer_mcp.server"]},
    )
    assert res["updated"] is True
    assert res["backup_path"] is not None
    raw = cfg.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")  # strictly UTF-8 without BOM
    loaded = json.loads(raw.decode("utf-8"))
    assert "fusion" in loaded["mcpServers"]
    assert "cmore-programmer" in loaded["mcpServers"]
    assert "cmore-ea9-programmer" in loaded["mcpServers"]
    assert "domore-designer-brx" in loaded["mcpServers"]


def test_full_verification_live_92_tool_selftest() -> None:
    report = run_full_verification(skip_selftest=False)
    assert report["ok"] is True
    assert report["summary"]["failed"] == 0
    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["mcp_stdio_selftest"]["tools"] == 92
    assert by_name["mcp_stdio_selftest"]["resources"] == 7
    assert by_name["mcp_stdio_selftest"]["prompts"] == 4


def test_all_92_tool_names_satisfy_antigravity_64_char_limit() -> None:
    import asyncio

    from domore_designer_mcp.server import mcp

    tools = asyncio.run(mcp.list_tools())
    assert len(tools) == 92
    assert all(len("mcp_domore-designer-brx_" + t.name) <= 64 for t in tools), [
        (t.name, len("mcp_domore-designer-brx_" + t.name))
        for t in tools
        if len("mcp_domore-designer-brx_" + t.name) > 64
    ]
    tool_names = {t.name for t in tools}
    for renamed in (
        "dmd_configure_project_options",
        "dmd_configure_analog_and_temp",
        "dmd_configure_tdo_and_camming",
        "dmd_configure_hw_interrupt_triggers",
        "dmd_configure_modbus_and_peerlink",
        "dmd_configure_eth_security_whitelists",
        "dmd_manage_code_blocks_and_order",
        "dmd_manage_element_docs_and_consts",
        "dmd_control_blocks_and_stages_online",
    ):
        assert renamed in tool_names, f"Missing renamed tool: {renamed}"


def test_single_file_cmd_bundle_integrity(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(repo_root / "scripts"))
    import build_installer_bundle as bib

    out = bib.build_all(repo_root, dist_dir=tmp_path)
    cmd_path = Path(out["single_file_installer"]["path"])
    notes_path = Path(out["revision_notes_and_hashes_file"])

    assert cmd_path.name == f"DoMore-Designer-2.11.x-MCP-Installer{bib.RELEASE_VERSION}.cmd"
    assert cmd_path.is_file()
    assert notes_path.is_file()
    assert list(tmp_path.glob("*.zip")) == []

    cmd_text = cmd_path.read_bytes().decode("ascii")
    assert "\r\n" in cmd_text
    assert cmd_text.count(bib.PAYLOAD_BEGIN) == 1
    assert cmd_text.count(bib.PAYLOAD_END) == 1

    b64_part = cmd_text.split(bib.PAYLOAD_BEGIN, 1)[1].split(bib.PAYLOAD_END, 1)[0]
    zip_bytes = base64.b64decode("".join(b64_part.splitlines()))
    payload_sha = hashlib.sha256(zip_bytes).hexdigest()
    assert payload_sha == out["single_file_installer"]["embedded_payload_sha256"]

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "INSTALL.bat" in names
        assert "scripts/SmartInstaller.ps1" in names
        assert "src/domore_designer_mcp/server.py" in names
        assert "src/domore_designer_mcp/installer_verify.py" in names

    notes_text = notes_path.read_bytes().decode("ascii")
    assert out["single_file_installer"]["sha256"] in notes_text
    assert payload_sha in notes_text


def test_powershell_scripts_parse_cleanly() -> None:
    if sys.platform != "win32":
        return
    repo_root = Path(__file__).resolve().parent.parent
    for rel in ("scripts/SmartInstaller.ps1", "install_windows.ps1", "start_http_bridge.ps1"):
        ps_file = repo_root / rel
        cmd = (
            f"$errs=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('{ps_file}', [ref]$null, [ref]$errs); "
            "if ($errs.Count -gt 0) { $errs | ForEach-Object { Write-Error $_.Message }; exit 1 }"
        )
        proc = subprocess.run(["powershell.exe", "-NoProfile", "-Command", cmd], capture_output=True, text=True)
        assert proc.returncode == 0, f"PowerShell syntax error in {rel}: {proc.stderr}"
