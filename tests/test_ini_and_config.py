"""Tests for DmDesignerIni, ServerConfig, project discovery, BRX hardware catalog, and SafetyManager."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from domore_designer_mcp.config import (
    ServerConfig,
    discover_designer_installation,
    list_designer_projects,
)
from domore_designer_mcp.ini_manager import DmDesignerIni
from domore_designer_mcp.knowledge import (
    BRX_CPU_MODELS,
    BRX_EXPANSION_MODULES,
    MEMORY_BLOCKS,
    calculate_brx_io_map,
)
from domore_designer_mcp.safety import SafetyManager, SafetyViolationError


def test_ini_comment_preserving_read_edit_and_autosave_export(tmp_path: Path) -> None:
    ini_file = tmp_path / "DmDesigner2_11.ini"
    ini_file.write_text(
        "; Header comment preserved\r\n"
        "[SETUP]\r\n"
        "ProgViewInterval=100\r\n"
        ";DataViewInterval=75\r\n"
        "\r\n"
        "[DevEther.Dll]\r\n"
        ";UDPPortNumEnable=1\r\n",
        encoding="utf-8",
    )

    ini = DmDesignerIni(ini_file)
    sections = ini.read_sections()
    assert sections["SETUP"]["active"]["ProgViewInterval"] == "100"
    assert sections["SETUP"]["commented"]["DataViewInterval"] == "75"
    assert sections["DevEther.Dll"]["commented"]["UDPPortNumEnable"] == "1"

    # Default AutoSaveExport in Designer 2.11.x is enabled unless explicitly set to 0
    assert ini.is_auto_save_export_enabled() is True
    ini.enable_auto_save_export(False)
    assert ini.is_auto_save_export_enabled() is False
    ini.enable_auto_save_export(True)
    assert ini.is_auto_save_export_enabled() is True

    ini.enable_custom_udp_port(True)
    ini.set_view_intervals(prog_view_interval_ms=50, data_view_interval_ms=40)
    ini.set("CustomSection", "MyKey", "MyVal")

    raw = ini_file.read_text(encoding="utf-8")
    assert "; Header comment preserved" in raw
    assert ini.get("DevEther.Dll", "UDPPortNumEnable") == "1"
    assert ini.get("SETUP", "ProgViewInterval") == "50"
    assert ini.get("SETUP", "DataViewInterval") == "40"
    assert ini.get("CustomSection", "MyKey") == "MyVal"


def test_config_from_env_and_project_listing_cmore_csv_and_txt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj_dir = tmp_path / "Projects"
    proj_dir.mkdir()
    (proj_dir / "Line1.dmd").write_bytes(b"FAKE_DMD_BINARY")
    (proj_dir / "Line1_EXPORT_DMD.txt").write_text("PLC BX-DM1E-36ED23\n", encoding="utf-8")
    (proj_dir / "Line1_EXPORT_CMORE.csv").write_text("Tag,Address\n", encoding="utf-8")
    (proj_dir / "Line2.dmd").write_bytes(b"FAKE_DMD_2")
    (proj_dir / "Line2_EXPORT_CMORE.txt").write_text("Legacy C-more\n", encoding="utf-8")

    fake_bin = tmp_path / "Bin"
    fake_bin.mkdir()
    fake_exe = fake_bin / "DmDesigner.exe"
    fake_exe.write_bytes(b"MZ")
    (fake_bin / "DmSim.exe").write_bytes(b"MZ")

    monkeypatch.setenv("DMD_EXE_PATH", str(fake_exe))
    monkeypatch.setenv("DMD_PROJECTS_DIR", str(proj_dir))
    monkeypatch.setenv("BRX_PLC_IP", "192.168.10.50")
    monkeypatch.setenv("DMD_REQUIRE_CONFIRM", "true")
    monkeypatch.setenv("DMD_READONLY", "false")

    cfg = ServerConfig.from_env()
    assert cfg.designer_exe == str(fake_exe)
    assert cfg.default_plc_ip == "192.168.10.50"
    assert cfg.require_live_plc_confirmation is True
    assert cfg.read_only_mode is False

    install = discover_designer_installation(cfg)
    assert install.designer_exe == str(fake_exe)
    assert install.simulator_exe == str(fake_bin / "DmSim.exe")
    assert install.projects_dir == str(proj_dir)

    projects = list_designer_projects(proj_dir)
    assert len(projects) == 2
    by_name = {p["name"]: p for p in projects}
    assert by_name["Line1"]["auto_export_txt"] is not None
    assert by_name["Line1"]["cmore_export_csv"].endswith("Line1_EXPORT_CMORE.csv")
    assert by_name["Line1"]["cmore_export_txt"].endswith("Line1_EXPORT_CMORE.csv")
    assert by_name["Line2"]["auto_export_txt"] is None
    assert by_name["Line2"]["cmore_export_csv"].endswith("Line2_EXPORT_CMORE.txt")


def test_p1_7_ac_brx_cpus_gx_gy_and_io_map_calculation() -> None:
    for ac_cpu in (
        "BX-DM1E-36ED23",
        "BX-DM1E-36ED13",
        "BX-DM1E-36ER3",
        "BX-DM1E-18ED23",
        "BX-DM1E-18ER3",
        "BX-DM1E-10ED23",
        "BX-DM1E-10ER3",
    ):
        assert ac_cpu in BRX_CPU_MODELS
        assert BRX_CPU_MODELS[ac_cpu]["power"] == "120-240 VAC"

    assert "GX" in MEMORY_BLOCKS
    assert "GY" in MEMORY_BLOCKS
    assert "BX-16NA" in BRX_EXPANSION_MODULES
    assert "BX-12TA" in BRX_EXPANSION_MODULES
    assert "BX-SERIO" in BRX_EXPANSION_MODULES

    # Critical 36-point BRX CPU rule: X0..X19 discrete + X20..X23 onboard analog status -> Slot 1 starts at X24!
    # And BX-12TA allocates a full 16-bit stride (Y16..Y31, with Y16..Y27 active) so next output starts at Y32!
    io_map = calculate_brx_io_map(
        "BX-DM1E-36ED23",
        ["BX-16NA", "BX-12TA", "BX-08TD2", "BX-08AD-1", "BX-SERIO"],
    )
    slots = {s["slot"]: s for s in io_map["slots"]}
    assert slots[0]["X_physical"] == "X0..X19"
    assert slots[0]["X_analog_status"] == "X20..X23"
    assert slots[1]["X_allocated"] == "X24..X39"
    assert slots[2]["Y_allocated"] == "Y16..Y31"
    assert slots[2]["Y_active"] == "Y16..Y27"
    assert slots[3]["Y_allocated"] == "Y32..Y39"
    assert slots[4]["WX"] == "WX4..WX11"
    assert slots[4]["X_allocated"] == "X40..X63"


def test_safety_manager_interlocks_backups_and_audit(tmp_path: Path) -> None:
    cfg = ServerConfig(
        backup_root=str(tmp_path / "backups"),
        audit_log_path=str(tmp_path / "audit.jsonl"),
        require_live_plc_confirmation=True,
        auto_backup_before_write=True,
        read_only_mode=False,
    )
    safety = SafetyManager(cfg)

    with pytest.raises(SafetyViolationError, match="SAFETY INTERLOCK"):
        safety.check_write_allowed(
            "dmd_download_to_plc", target="192.168.1.100", confirm_live_plc=False
        )

    safety.check_write_allowed("dmd_download_to_plc", target="MySim", confirm_live_plc=False)
    safety.check_write_allowed("plc_modbus_write", target="127.0.0.1", confirm_live_plc=False)
    safety.check_write_allowed("dmd_set_plc_mode", target="DM-SIM", confirm_live_plc=False)

    safety.check_write_allowed(
        "dmd_download_to_plc", target="192.168.1.100", confirm_live_plc=True
    )

    sample = tmp_path / "myproj.dmd"
    sample.write_bytes(b"ORIGINAL_PROJECT_BYTES")
    bpath = safety.backup_file(sample, reason="pre_download")
    assert bpath is not None
    assert Path(bpath).is_file()
    assert Path(bpath).read_bytes() == b"ORIGINAL_PROJECT_BYTES"

    safety.update(read_only_mode=True)
    with pytest.raises(SafetyViolationError, match="READ-ONLY"):
        safety.check_write_allowed(
            "dmd_configure_ini", target="SETUP.x", is_live_plc_action=False
        )
    with pytest.raises(SafetyViolationError, match="READ-ONLY"):
        safety.check_write_allowed(
            "plc_modbus_write", target="127.0.0.1", confirm_live_plc=True
        )

    audit_lines = (tmp_path / "audit.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(audit_lines) >= 4
    parsed = [json.loads(line) for line in audit_lines]
    statuses = {entry["status"] for entry in parsed}
    assert "blocked_needs_confirmation" in statuses
    assert "blocked_readonly" in statuses
    assert "ok" in statuses


def test_retest_issue2_win11_ini_discovery_and_tip_of_the_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #2: Discover DmDesigner2_11.ini across Win11 ProgramData / VirtualStore paths and toggle ShowTipOfDay."""
    fake_bin = tmp_path / "PFx86" / "Do-more" / "Designer2_11" / "Bin"
    fake_bin.mkdir(parents=True)
    fake_exe = fake_bin / "DmDesigner.exe"
    fake_exe.write_bytes(b"MZ")

    prog_data = tmp_path / "ProgramData"
    pd_ini = prog_data / "Do-more" / "Designer2_11" / "Bin" / "DmDesigner2_11.ini"
    pd_ini.parent.mkdir(parents=True)
    pd_ini.write_text("[SETUP]\r\nShowTipOfDay=1\r\n", encoding="utf-8")

    empty_public = tmp_path / "Public"
    empty_public.mkdir()

    monkeypatch.delenv("DMD_INI_PATH", raising=False)
    monkeypatch.setenv("DMD_EXE_PATH", str(fake_exe))
    monkeypatch.setenv("PUBLIC", str(empty_public))
    monkeypatch.setenv("ProgramData", str(prog_data))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppDataRoaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "AppDataLocal"))
    monkeypatch.setenv("WINDIR", str(tmp_path / "Windows"))

    cfg = ServerConfig.from_env()
    install = discover_designer_installation(cfg)
    assert install.ini_path == str(pd_ini)

    ini = DmDesignerIni(pd_ini)
    ini.set_tip_of_the_day(False)
    assert ini.get("SETUP", "ShowTipOfDay") == "0"

    # Also verify VirtualStore\Windows\DmDesigner2_11.ini fallback when ProgramData has no INI
    pd_ini.unlink()
    vs_ini = tmp_path / "AppDataLocal" / "VirtualStore" / "Windows" / "DmDesigner2_11.ini"
    vs_ini.parent.mkdir(parents=True)
    vs_ini.write_text("[SETUP]\r\n", encoding="utf-8")

    install_vs = discover_designer_installation(ServerConfig.from_env())
    assert install_vs.ini_path == str(vs_ini)

