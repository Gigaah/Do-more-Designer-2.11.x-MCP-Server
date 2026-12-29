"""Phase 2 Gate: Verify MXPRJ .dmd header parser, Element Doc / Memory CSV, .mdp, .eds & INI."""

from __future__ import annotations

from pathlib import Path

import pytest

from domore_designer_mcp.dmd_csv_profiles import (
    generate_and_parse_memory_csv,
    generate_element_doc_csv,
    list_projects,
    manage_eds_repository,
    manage_ini_file,
    manage_modbus_profiles,
    parse_dmd_header,
    parse_element_doc_csv,
)


def test_mxprj_dmd_header_and_list_projects() -> None:
    dmd = Path(r"C:\Users\Public\Documents\Do-more\Designer2_11\Projects\test.dmd")
    if not dmd.is_file():
        pytest.skip(f"Requires a Windows Do-more Designer 2.11 install with {dmd}")
    hdr = parse_dmd_header(dmd)
    assert hdr["plc_type"] == "BX-DM1E-x"
    assert hdr["dm_version"] == "0x020B0000"
    assert hdr["has_export_txt"] is True

    listing = list_projects()
    assert listing["ok"] is True
    assert listing["count"] >= 1


def test_element_doc_and_memory_csv_roundtrip(tmp_path: Path) -> None:
    doc_csv = tmp_path / "doc.csv"
    gen = generate_element_doc_csv(
        str(doc_csv),
        [
            {"element": "C0", "nickname": "StartBtn", "description": "Cycle Start"},
            {"element": "SC0", "nickname": "MaxSpeed", "extra_info": "100", "description": "Const"},
        ],
    )
    assert gen["ok"] is True
    parsed = parse_element_doc_csv(str(doc_csv))
    assert parsed["ok"] is True
    assert parsed["record_count"] == 2
    # SC0 must have flags=None (4-column format)
    assert parsed["parsed_records"][1]["flags"] is None

    mem_csv = tmp_path / "mem.csv"
    mgen = generate_and_parse_memory_csv(
        "generate",
        str(mem_csv),
        records=[{"element": "D0", "value": 42}, {"element": "C0", "value": [1, 0, 1, 0, 0, 0, 0, 1]}],
        udt_schema="BatchUDT",
    )
    assert mgen["ok"] is True
    mparsed = generate_and_parse_memory_csv("parse", str(mem_csv))
    assert mparsed["ok"] is True
    assert mparsed["udt_schema"] == "BatchUDT"
    assert mparsed["record_count"] == 2


def test_mdp_and_eds_profiles(tmp_path: Path) -> None:
    mdp_list = manage_modbus_profiles("list")
    assert mdp_list["ok"] is True
    if not mdp_list["profiles"]:
        pytest.skip("Requires Do-more Designer 2.11 installed Modbus .mdp / .eds profiles (Windows)")
    assert len(mdp_list["profiles"]) >= 17

    gs20 = manage_modbus_profiles("parse", profile_name="DuraPulse GS20")
    assert gs20["ok"] is True
    assert "Profile" in gs20["parsed_profile"]

    custom_mdp = tmp_path / "CustomDrive.mdp"
    created = manage_modbus_profiles(
        "create",
        profile_name=str(custom_mdp),
        profile_spec={"name": "CustomDrive", "comms": [{"fc": 3, "start_offset": 0, "count": 2}]},
    )
    assert created["ok"] is True
    assert custom_mdp.is_file()

    eds_list = manage_eds_repository("list")
    assert eds_list["ok"] is True
    assert len(eds_list["eds_files"]) >= 20
    first_eds = eds_list["eds_files"][0]["path"]
    parsed_eds = manage_eds_repository("parse_eds", eds_path=first_eds)
    assert parsed_eds["ok"] is True
    assert isinstance(parsed_eds["parsed_device_info"], dict)


def test_ini_read_and_isolated_write(tmp_path: Path) -> None:
    tmp_ini = tmp_path / "DmDesigner2_11.INI"
    raw_content = (
        "[OPTIONS]\r\n"
        ";Keep comments intact\r\n"
        "AutoSaveExport=0\r\n"
        "\r\n"
        "[PROJECTS]\r\n"
        r"C:\Users\Public\Documents\Do-more\Designer2_11\Projects\test.dmd=1" + "\r\n"
        r"C:\Users\Public\Documents\Do-more\Designer2_11\Projects\Sencorp_303300297_BRX.dmd=1" + "\r\n"
    )
    tmp_ini.write_text(raw_content, encoding="latin1")
    rd_all = manage_ini_file("read_ini", ini_path_override=str(tmp_ini))
    assert rd_all["ok"] is True
    assert len(rd_all["after"]["PROJECTS"]) == 2

    res = manage_ini_file("set_ini", ini_path_override=str(tmp_ini), section="OPTIONS", key="AutoSaveExport", value="1")
    assert res["ok"] is True
    assert res["before"] == "0"
    assert res["after"] == "1"

    updated_raw = tmp_ini.read_text(encoding="latin1")
    assert ";Keep comments intact" in updated_raw
    assert r"C:\Users\Public\Documents\Do-more\Designer2_11\Projects\test.dmd=1" in updated_raw
    assert r"C:\Users\Public\Documents\Do-more\Designer2_11\Projects\Sencorp_303300297_BRX.dmd=1" in updated_raw

    # Also verify reading real VirtualStore / system DmDesigner2_11.INI never raises DuplicateOptionError
    live_ini = manage_ini_file("read_ini")
    assert live_ini["ok"] is True
