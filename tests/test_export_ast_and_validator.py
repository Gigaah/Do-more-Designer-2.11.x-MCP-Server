"""Phase 2 Gate: Round-trip AST parsing/patching on real 14k-line BRX exports & 2.11 static compiler validator."""

from __future__ import annotations

from pathlib import Path

import pytest

from domore_designer_mcp.dmd_export_ast import (
    build_axscript_sequence,
    build_print_or_json_script,
    parse_project_export,
    patch_project_export,
    search_and_xref_ast,
)
from domore_designer_mcp.dmd_validator import validate_mnemonics

_DESIGNER_PROJECTS_DIR = Path(r"C:\Users\Public\Documents\Do-more\Designer2_11\Projects")
_FIXTURES_DIR = Path(__file__).parent / "fixtures"
# Prefer the real Designer 2.11 Projects folder (Windows); fall back to the hermetic CI fixture copy.
PROJECTS_DIR = _DESIGNER_PROJECTS_DIR if (_DESIGNER_PROJECTS_DIR / "test_EXPORT_DMD.txt").is_file() else _FIXTURES_DIR


def test_roundtrip_real_14k_line_brx_export_preserves_sys_config(tmp_path: Path) -> None:
    src = _DESIGNER_PROJECTS_DIR / "Sencorp_303300297_BRX_EXPORT_DMD.txt"
    if not src.is_file():
        pytest.skip(f"Requires the real 14k-line BRX customer export (not redistributed): {src}")
    orig_text = src.read_text(encoding="latin1")
    ast = parse_project_export(orig_text)
    assert ast.cpu_model == "BX-DM1E-36ED23"
    assert ast.has_sys_config
    assert len(ast.code_blocks) >= 1

    out_txt = tmp_path / "patched_brx.txt"
    res = patch_project_export(
        str(src),
        str(out_txt),
        add_or_replace_blocks={
            "MyCustomTask": {
                "block_type": "TASK",
                "rungs": [{"comment": 'Task "A" rung', "instructions": ["STR\tX0", "NOT", "OUT\tC900"]}],
            }
        },
        upsert_element_docs=[
            {
                "element": "C900",
                "nickname": "TaskOutBit",
                "flags": "FLAGS = REST_READONLY SPARK_READONLY OPCUA_READWRITE",
                "description": "Test IIoT bit",
            }
        ],
    )
    assert res["ok"] is True
    assert res["preserved_sys_config"] is True
    patched_text = out_txt.read_text(encoding="utf-8")
    # Verify Task uses $TSK (NOT $TASK), quoted comment with $", and auto-injected TASK heap item
    assert "$TSK\tMyCustomTask" in patched_text
    assert "$TSKEND\tMyCustomTask" in patched_text
    assert "\tMyCustomTask\tTASK\t\t0" in patched_text
    assert '"Task $"A$" rung"' in patched_text

    val = validate_mnemonics(patched_text)
    assert val["ok"] is True, f"Unexpected validation errors: {val['errors']}"


def test_roundtrip_test_export_dmd(tmp_path: Path) -> None:
    src = PROJECTS_DIR / "test_EXPORT_DMD.txt"
    assert src.is_file()
    ast = parse_project_export(src.read_text(encoding="utf-8", errors="replace"))
    assert ast.cpu_model == "BX-DM1E-18ED13-D"
    assert ast.has_sys_config
    xref = search_and_xref_ast(ast, "Y4", action="xref")
    assert xref["ok"] is True
    assert xref["usage_summary"]["writes"] >= 1


def test_validator_catches_all_2_11_compiler_errors() -> None:
    bad_export = "\r\n".join(
        [
            "PLC BX-DM1E-36ED23",
            "#BEGIN MEM_CONFIG",
            "\tC\tBIT\tdecimal\t2048",
            "#END",
            "$PRGRM\t$Main",
            "#BEGIN COMMENT",
            "Unquoted comment line",
            "#END",
            "STR\tX0",
            "INV",
            "MOVE\tV133:SW\tV3000:UB",
            "MOVE\tV[V100 + 1]\tD0",
            "STREAMIN\t@IntSerial\t0x10\tSL0",
            "OUT\tC0",
            "$PGMEND\t$Main",
            "$TASK\tBadTask",
            "STR\tC0",
            "OUT\tC1",
            "$TSKEND\tBadTask",
            "#BEGIN ELEMENT_DOC",
            '"C0","FLAGS = REST_READWRITE SPARK_DISABLED OPCUA_DISABLED","BadFlag","",""',
            "#END",
        ]
    )
    val = validate_mnemonics(bad_export)
    assert val["ok"] is False
    codes = {e["code"] for e in val["errors"]}
    for expected in (
        "COMMENT_QUOTE",
        "REJECTED_INV",
        "REDUNDANT_CAST",
        "NARROW_CAST_OFFSET",
        "ARRAY_SPACE",
        "STREAMIN_HEX",
        "BAD_TASK_DIRECTIVE",
        "MISSING_HEAP_ITEM",
        "REST_READWRITE",
    ):
        assert expected in codes, f"Validator failed to catch {expected}; got {codes}"


def test_axscript_and_print_json_builders() -> None:
    ax = build_axscript_sequence("Axis0", [], template="blended_move")
    assert ax["ok"] is True
    assert "AXSCRIPT\t@Axis0" in ax["axscript_mnemonic"]

    jb = build_print_or_json_script("jsonbuild", {"dest": "SL0", "fields": {"temp": "R0", "ok": "C0"}})
    assert jb["ok"] is True
    assert "JSONBUILD\tSL0" in jb["mnemonic_line"]


def test_udt_config_6_column_grammar_and_validator(tmp_path: Path) -> None:
    src = PROJECTS_DIR / "test_EXPORT_DMD.txt"
    out_txt = tmp_path / "udt_patched.txt"
    res = patch_project_export(
        str(src),
        str(out_txt),
        add_udts=[
            {
                "name": "SkidTelemetry",
                "fields": [
                    {"name": "Setpoint", "data_type": "FLOAT"},
                    {"name": "ActTemp", "data_type": "REAL", "data_view_detail": "Short"},
                    {"name": "AlarmWord", "data_type": "UWORD", "data_view_detail": "Long"},
                    {"name": "BatchTag", "data_type": "STRING", "string_max_len": 32, "data_view_detail": "No"},
                ],
            }
        ],
    )
    assert res["ok"] is True
    txt = out_txt.read_text(encoding="utf-8")
    parsed = parse_project_export(txt)
    assert "UDT_CONFIG" in parsed.sections
    udt_sec_text = "\n".join(parsed.sections["UDT_CONFIG"].lines)
    assert "\tUDT\t" not in udt_sec_text
    assert "\tUDT\tSkidTelemetry" not in txt
    assert "END_UDT" not in txt
    assert b"SkidTelemetry\r\n" in out_txt.read_bytes()
    assert "Setpoint, REAL, -1:-1, Read-Write, Native, Short" in txt
    assert "AlarmWord, UWORD, -1:-1, Read-Write, Native, Long" in txt
    assert "BatchTag, STRING32, -1:-1, Read-Write, Native, No" in txt

    val = validate_mnemonics(txt)
    assert val["ok"] is True, f"Valid 6-column UDT failed validation: {val['errors']}"

    bad_udt = "\r\n".join(
        [
            "PLC BX-DM1E-36ED23",
            "#BEGIN UDT_CONFIG",
            "TooLongUdtName123",
            "Setpoint, REAL, -1:-1, Read-Write, Hex/BCD, Long",
            "BadStr, STRING, -1:-1, Read-Write, Native, No",
            "#END",
            "$PRGRM\t$Main",
            "STR\tX0",
            "OUT\tC0",
            "$PGMEND\t$Main",
        ]
    )
    bad_val = validate_mnemonics(bad_udt)
    assert bad_val["ok"] is False
    codes = {e["code"] for e in bad_val["errors"]}
    assert "UDT_NAME_LEN" in codes
    assert "UDT_REAL_DISPLAY_FMT" in codes
    assert "UDT_STRING_LEN" in codes
    assert "UDT_NO_SHORT_FIELD" in codes


def test_search_replace_and_plane1_tools_persist_to_disk(tmp_path: Path) -> None:
    from domore_designer_mcp.safety import SafetyManager
    from domore_designer_mcp.server import (
        dmd_configure_iiot_element_exposure,
        dmd_manage_udt_schemas,
        dmd_search_replace_and_xref,
    )

    src = PROJECTS_DIR / "test_EXPORT_DMD.txt"
    work_txt = tmp_path / "work_EXPORT_DMD.txt"
    work_txt.write_bytes(src.read_bytes())

    safety = SafetyManager()
    safety.backup_dir = tmp_path / "backups"

    rep = dmd_search_replace_and_xref(
        action="replace",
        element_or_instruction="Y4",
        replace_with="Y5",
        export_txt_path=str(work_txt),
    )
    assert rep["ok"] is True
    assert rep["persisted"] is True
    assert "Y5" in work_txt.read_text(encoding="utf-8")

    udt_res = dmd_manage_udt_schemas(
        action="create",
        udt_name="PumpUDT",
        fields=[
            {"name": "SpeedRPM", "data_type": "REAL"},
            {"name": "Running", "data_type": "BOOL"},
        ],
        apply_via_import=True,
        export_txt_path=str(work_txt),
    )
    assert udt_res["ok"] is True
    assert "PumpUDT" in work_txt.read_text(encoding="utf-8")
    assert "SpeedRPM, REAL, -1:-1, Read-Write, Native, Short" in work_txt.read_text(encoding="utf-8")

    iiot_res = dmd_configure_iiot_element_exposure(
        mappings=[{"element": "C10", "nickname": "PumpRun", "rest": "REST_READONLY", "opcua": "OPCUA_READWRITE", "sparkplug": "SPARK_READONLY"}],
        apply_via_import=True,
        export_txt_path=str(work_txt),
    )
    assert iiot_res["ok"] is True
    assert "PumpRun" in work_txt.read_text(encoding="utf-8")
    assert "OPCUA_READWRITE" in work_txt.read_text(encoding="utf-8")
