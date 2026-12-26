"""Tests for Windows 11 / Designer 2.11.1 verification, client JSON merger, and installer bundling."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import zipfile
from pathlib import Path

from domore_designer_mcp.installer_verify import (
    EXPECTED_PROMPT_COUNT,
    EXPECTED_RESOURCE_COUNT,
    EXPECTED_TOOL_COUNT,
    check_python_dependencies,
    evaluate_designer_version,
    evaluate_windows_version,
    merge_mcp_client_config,
    run_full_verification,
    run_live_mcp_selftest,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_builder_module():
    spec = importlib.util.spec_from_file_location(
        "build_installer_bundle", REPO_ROOT / "scripts" / "build_installer_bundle.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_evaluate_windows_version_cases() -> None:
    win11 = evaluate_windows_version(system_name="Windows", version_str="10.0.26100")
    assert win11["status"] == "pass"
    assert win11["is_windows_11"] is True
    assert win11["build"] == 26100

    win10 = evaluate_windows_version(system_name="Windows", version_str="10.0.19045")
    assert win10["status"] == "warn"
    assert win10["is_windows_11"] is False

    win7 = evaluate_windows_version(system_name="Windows", version_str="6.1.7601")
    assert win7["status"] == "fail"

    linux = evaluate_windows_version(system_name="Linux", version_str="6.18.0")
    assert linux["status"] == "warn"


def test_evaluate_designer_version_cases() -> None:
    v2111 = evaluate_designer_version(
        "2.11.1.0", designer_exe=r"C:\Do-more\Designer2_11\Bin\DmDesigner.exe"
    )
    assert v2111["status"] == "pass"

    # Real-world Do-more Designer 2.11 PE version (e.g. 2.11.2.75) MUST pass as 2.11.x
    v2112 = evaluate_designer_version(
        "2.11.2.75", designer_exe=r"C:\Program Files (x86)\Do-more\Designer2_11\Bin\DmDesigner.exe"
    )
    assert v2112["status"] == "pass"
    assert "2.11.x" in v2112["message"]

    older = evaluate_designer_version(
        "2.10.3.0", designer_exe=r"C:\Do-more\Designer2_10\Bin\DmDesigner.exe"
    )
    assert older["status"] == "warn"
    assert "BX-P-OPCUA" in older["message"]

    missing = evaluate_designer_version(None, designer_exe=None)
    assert missing["status"] == "warn"
    assert "automationdirect.com" in missing["message"]


def test_merge_mcp_client_config_preserves_siblings_and_strips_bom(tmp_path: Path) -> None:
    cfg_path = tmp_path / "mcp_config.json"

    # Seed existing file WITH UTF-8 BOM and another MCP server
    existing = {"mcpServers": {"other-tool": {"command": "node", "args": ["index.js"]}}}
    cfg_path.write_bytes(b"\xef\xbb\xbf" + json.dumps(existing).encode("utf-8"))

    res = merge_mcp_client_config(
        cfg_path,
        entry={"command": "python.exe", "args": ["-m", "domore_designer_mcp.server"]},
    )
    assert res["updated"] is True
    assert res["backup_path"] is not None
    assert Path(res["backup_path"]).is_file()

    # Written bytes MUST be clean UTF-8 without BOM
    raw = cfg_path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    parsed = json.loads(raw.decode("utf-8"))
    assert "other-tool" in parsed["mcpServers"]
    assert parsed["mcpServers"]["domore-designer-brx"]["command"] == "python.exe"

    # Malformed JSON recovers cleanly while preserving a backup
    bad_path = tmp_path / "broken.json"
    bad_path.write_text("{not valid json", encoding="utf-8")
    res2 = merge_mcp_client_config(bad_path, entry={"url": "http://127.0.0.1:8765/mcp"})
    assert res2["backup_path"] is not None
    parsed2 = json.loads(bad_path.read_text(encoding="utf-8"))
    assert parsed2["mcpServers"]["domore-designer-brx"] == {"url": "http://127.0.0.1:8765/mcp"}


def test_python_deps_and_live_mcp_selftest() -> None:
    deps = check_python_dependencies(expect_opcua=False)
    assert deps["status"] == "pass"

    selftest = run_live_mcp_selftest(timeout_seconds=20.0)
    assert selftest["status"] == "pass", selftest
    assert selftest["tools"] == EXPECTED_TOOL_COUNT
    assert selftest["resources"] == EXPECTED_RESOURCE_COUNT
    assert selftest["prompts"] == EXPECTED_PROMPT_COUNT

    report = run_full_verification(skip_selftest=True)
    assert report["overall_status"] in {"READY", "READY_WITH_WARNINGS"}
    check_names = {c["name"] for c in report["checks"]}
    assert {"windows_version", "python_dependencies", "domore_designer", "uipi_elevation"} <= check_names


def test_build_zip_and_single_file_cmd_self_extraction(tmp_path: Path) -> None:
    builder = _load_builder_module()
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    # Seed a stale legacy .zip to verify V4.0 cleans up retired .zip deliverables
    stale_zip = dist_dir / "DoMore-Designer-2.11.x-MCP-Installer.zip"
    stale_zip.write_bytes(b"STALE")

    out = builder.build_all(REPO_ROOT, dist_dir=dist_dir)

    cmd_path = Path(out["single_file_installer"]["path"])
    notes_path = Path(out["revision_notes_and_hashes_file"])
    assert cmd_path.name == "DoMore-Designer-2.11.x-MCP-InstallerV4.3.cmd"
    assert (
        notes_path.name
        == "DoMore-Designer-2.11.x-MCP-InstallerV4.3-Revision-Notes--And-SHA256-Hashes.txt"
    )
    assert cmd_path.is_file()
    assert notes_path.is_file()
    assert not list(dist_dir.glob("*.zip")), "No standalone .zip should be generated in V4.3"

    # 1. Verify revision notes & SHA-256 history file is pure ASCII + CRLF and lists V4.3..V1.0
    notes_raw = notes_path.read_bytes()
    notes_text = notes_raw.decode("ascii")
    assert "\r\n" in notes_text
    assert "\n" not in notes_text.replace("\r\n", "")
    cmd_sha = out["single_file_installer"]["sha256"]
    expected_payload_sha = out["single_file_installer"]["embedded_payload_sha256"]
    assert cmd_sha in notes_text
    assert expected_payload_sha in notes_text
    assert "VERSION 4.3" in notes_text
    assert "VERSION 4.2" in notes_text
    assert "ed26ea6d376c7f4f71fe8ccb43f0565304546f51dbbfe31da80a2e6d70ec070c" in notes_text
    assert "VERSION 4.1" in notes_text
    assert "d6a4a799326d53d51e08d3fa7df0ff2020acc1f87a05904cc4187172ceb0b7bb" in notes_text
    assert "VERSION 4.0" in notes_text
    assert "e93dbd3bcc1b26bbe81b8b4ce8332432a0787d5d1c7e34891ca1b171639998cc" in notes_text
    assert "VERSION 3.0" in notes_text
    assert "6cc41d93fbb424ff27af4f78630fb3335e599015c29b99b720e5f438e535a743" in notes_text
    assert "VERSION 2.0" in notes_text
    assert "ca47f35a9941d0f58b604f0b11f871642825b2147b0df2d25069a6d49c55638b" in notes_text
    assert "VERSION 1.0" in notes_text
    assert "DoMore-Designer-2.11.1-MCP-Smart-Installer.cmd" in notes_text

    # 2. Simulate exact single-file .cmd self-extractor flow & SHA-256 verification
    cmd_bytes = cmd_path.read_bytes()
    assert hashlib.sha256(cmd_bytes).hexdigest() == cmd_sha
    cmd_text = cmd_bytes.decode("ascii")
    assert "\n" not in cmd_text.replace("\r\n", "")
    assert "Guided Smart" not in cmd_text
    assert "2.11.1" not in cmd_text
    assert "V4.3" in cmd_text

    exit_pos = cmd_text.index("exit /b %DMD_EXIT%")
    begin_pos = cmd_text.index(builder.PAYLOAD_BEGIN)
    end_pos = cmd_text.index(builder.PAYLOAD_END)
    assert exit_pos < begin_pos < end_pos
    assert f'set "DMD_EXPECTED_SHA256={expected_payload_sha}"' in cmd_text

    # Reconstruct embedded ZIP payload exactly as the PowerShell bootstrapper does
    payload_lines: list[str] = []
    in_payload = False
    for line in cmd_text.splitlines():
        if line == builder.PAYLOAD_BEGIN:
            in_payload = True
            continue
        if line == builder.PAYLOAD_END:
            break
        if in_payload:
            payload_lines.append(line)

    decoded_zip = base64.b64decode("".join(payload_lines))
    assert hashlib.sha256(decoded_zip).hexdigest() == expected_payload_sha

    # 3. Inspect embedded ZIP contents, cleanliness, ASCII and CRLF for Windows scripts
    staged_zip = tmp_path / "staged.zip"
    staged_zip.write_bytes(decoded_zip)
    extracted_dir = tmp_path / "extracted"
    with zipfile.ZipFile(staged_zip, "r") as zf:
        names = set(zf.namelist())
        assert "INSTALL.bat" in names
        assert "START_HERE.txt" in names
        assert "scripts/SmartInstaller.ps1" in names
        assert "src/domore_designer_mcp/server.py" in names
        assert "src/domore_designer_mcp/installer_verify.py" in names
        assert not any(".venv" in n or "__pycache__" in n or n.endswith(".pyc") for n in names)

        for script_name in (
            "INSTALL.bat",
            "start_server.bat",
            "install_windows.ps1",
            "start_http_bridge.ps1",
            "scripts/SmartInstaller.ps1",
        ):
            raw_bytes = zf.read(script_name)
            text = raw_bytes.decode("ascii")
            assert "\r\n" in text
            assert "\n" not in text.replace("\r\n", "")
            assert "-AsHashtable" not in text

        installer_ps1 = zf.read("scripts/SmartInstaller.ps1").decode("ascii")
        assert "Guided Smart" not in installer_ps1
        assert "Installer V4.3" in installer_ps1
        assert "Dependency Checks:" in installer_ps1
        assert "2.11.x" in installer_ps1
        assert "Abort Installation" in installer_ps1
        assert "Scroll ALL the way down to the bottom of that page." in installer_ps1
        assert "Download Do-More" in installer_ps1
        assert "[3] Re-scan for Do-more Designer 2.11.x" in installer_ps1
        assert 'Write-Host "Y" -ForegroundColor Green -NoNewline' in installer_ps1
        assert 'Write-Host "N" -ForegroundColor Green -NoNewline' in installer_ps1
        assert "press Enter for default, or type a custom path" in installer_ps1
        assert r"C:\Program Files (x86)\HAPTools" in installer_ps1
        assert "HOW THE MCP SERVER RUNS:" in installer_ps1
        assert "Test & Verify Do-more MCP Server.lnk" in installer_ps1
        assert "|___|_| \\_|____/ |_/_/   \\_\\_____|_____|" in installer_ps1
        assert "Get-CimInstance Win32_Process" in installer_ps1
        assert "already exists (no duplicate created)" in installer_ps1
        assert "Do-more MCP Doctor (Verify & Calibrate).lnk" in installer_ps1

        zf.extractall(extracted_dir)
    assert (extracted_dir / "scripts" / "SmartInstaller.ps1").is_file()
    assert (extracted_dir / "INSTALL.bat").is_file()
    assert (extracted_dir / "src" / "domore_designer_mcp" / "server.py").is_file()

