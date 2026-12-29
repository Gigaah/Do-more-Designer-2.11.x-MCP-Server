"""Phase 2 Gate: Round-trip AST parsing/patching on real 14k-line BRX exports & 2.11 static compiler validator."""

from __future__ import annotations

from pathlib import Path

from domore_designer_mcp.dmd_export_ast import (
    build_axscript_sequence,
    build_print_or_json_script,
    parse_project_export,
    patch_project_export,
    search_and_xref_ast,
)
from domore_designer_mcp.dmd_validator import validate_mnemonics

PROJECTS_DIR = Path(r"C:\Users\Public\Documents\Do-more\Designer2_11\Projects")


def test_roundtrip_real_14k_line_brx_export_preserves_sys_config(tmp_path: Path) -> None:
    src = PROJECTS_DIR / "Sencorp_303300297_BRX_EXPORT_DMD.txt"
    assert src.is_file(), f"Missing real BRX export fixture: {src}"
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
