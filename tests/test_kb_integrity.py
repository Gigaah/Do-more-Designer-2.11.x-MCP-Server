"""Phase 1 Gate: Verify all 7 auto-extracted Do-more 2.11.2 Knowledge Bases & BRX I/O mapping rules."""

from __future__ import annotations

import sys

import pytest

from domore_designer_mcp.config import discover_environment
from domore_designer_mcp.knowledge import (
    compute_brx_io_mappings,
    get_compiler_rules_kb,
    get_hardware_kb,
    get_instructions_kb,
    get_profiles_and_csv_kb,
    get_program_check_rules_kb,
    get_system_nicknames_kb,
    get_win32_resource_map_kb,
    lookup_brx_hardware,
    lookup_instruction_set,
)


def test_brx_hardware_kb_completeness() -> None:
    kb = get_hardware_kb()
    assert kb["total_models"] >= 146
    models = kb["models"]
    for required in [
        "BX-DM1E-36ED23",
        "BX-DM1E-18ED23-D",
        "BX-DM1E-10ED13-D",
        "DM-SIM",
        "BX-P-OPCUA",
        "BX-P-SPARK",
        "BX-P-ECOMEX",
        "BX-P-ECOMLT",
        "BX-P-SER",
        "BX-P-USB-B",
        "BX-P-USB-C",
        "BX-16TD2W",
        "BX-16TDY2",
        "BX-16NN",
        "BX-16NG",
        "BX-HSIO4",
        "BX-SERIO",
        "BX-04UT",
        "BX-08UT",
    ]:
        assert required in models, f"Missing required BRX model: {required}"

    res = lookup_brx_hardware(query="BX-P-", category="pom", check_rack_power_budget=["BX-16ND3", "BX-16TD2W"])
    assert res["ok"] is True
    assert res["match_count"] >= 7
    assert res["power_budget_summary"]["total_24vdc_ma"] > 0


def test_system_nicknames_kb_exact_175() -> None:
    kb = get_system_nicknames_kb()
    assert kb["count"] == 175
    by_el = kb["by_element"]
    assert by_el["DST0"]["nickname"] == "$ScanCounter"
    assert by_el["DST73"]["nickname"] == "$EthSecrtyPolicy"
    assert by_el["DST80"]["nickname"] == "$POMProtoInfo0"
    assert by_el["DST414"]["nickname"] == "$CryptoAuthErr"
    assert by_el["ST36"]["nickname"] == "$EnableMsgDump"
    assert by_el["ST156"]["nickname"] == "$QueueFull"
    assert by_el["SDT0"]["nickname"] == "$Now"
    assert len(kb["builtin_structures"]) == 14


def test_instructions_and_compiler_kbs() -> None:
    ikb = get_instructions_kb()
    assert ikb["raw_mnemonic_count"] >= 500
    assert ikb["public_instruction_count"] >= 250
    for mnem in ("NOT", "STREXPE", "ENCRYPT", "DECRYPT", "AXSCRIPT", "JSONBUILD", "MQTTPUB"):
        res = lookup_instruction_set(mnem)
        assert any(m["mnemonic"] == mnem for m in res["matches"]), f"Missing {mnem}"

    ckb = get_compiler_rules_kb()
    assert ckb["rejected_mnemonics"]["INV"] == "NOT"
    assert "REST_READWRITE" in ckb["element_doc_flags"]["forbidden_flags"]
    assert ckb["code_block_delimiters"]["TASK"] == ["$TSK", "$TSKEND"]


def test_win32_resource_map_and_rules_and_profiles() -> None:
    wkb = get_win32_resource_map_kb()
    cmds = wkb["wm_commands"]
    assert cmds["import_project"] == 36875
    assert cmds["export_project"] == 36878
    assert cmds["program_check"] == 37114
    assert cmds["system_configuration"] == 37162
    assert cmds["opcua_monitor"] == 37489
    assert cmds["sparkplug_b_monitor"] == 37482
    assert cmds["export_cmore_tags"] == 37490
    assert wkb["dialog_ids"]["IDD_SYSTEM_CONFIG"] == 20202
    assert wkb["dialog_ids"]["IDD_HTTP_SERVER"] == 20847

    rkb = get_program_check_rules_kb()
    assert "E089" in rkb["by_id"]
    assert "W83" in rkb["by_id"]
    assert "W88" in rkb["by_id"]

    pkb = get_profiles_and_csv_kb()
    assert pkb["mdp_count"] >= 17
    assert pkb["eds_count"] >= 20


def test_brx_36pt_io_mapping_and_12pt_stride() -> None:
    res = compute_brx_io_mappings("BX-DM1E-36ED23", ["BX-12ND3", "BX-16ND3", "BX-12TA", "BX-08TD2"])
    assert res["ok"] is True
    slots = res["mappings"]
    # Slot 0: 36-pt CPU reserves X20..X23 -> Slot 1 starts at X24!
    assert slots[0]["x_range"] == "X0..X19"
    assert slots[1]["x_range"] == "X24..X35"  # 12-pt uses X24..X35 with 16-bit stride -> next is X40!
    assert slots[2]["x_range"] == "X40..X55"
    assert slots[3]["y_range"] == "Y16..Y27"  # 12-pt output with 16-bit stride -> next is Y32!
    assert slots[4]["y_range"] == "Y32..Y39"


def test_discover_environment() -> None:
    env = discover_environment()
    assert env["ok"] is True
    if sys.platform != "win32" or env["executables"].get("DmDesigner.exe") is None:
        pytest.skip("Requires a Windows Do-more Designer 2.11 install (DmDesigner.exe / DmSim.exe)")
    assert env["executables"]["DmDesigner.exe"] is not None
    assert env["executables"]["DmSim.exe"] is not None
