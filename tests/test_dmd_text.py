"""Tests for Do-more Designer 2.11.x text export/import parser, compiler validator, snippets, and CSV generators."""

from __future__ import annotations

from domore_designer_mcp.dmd_text import (
    build_instruction_snippet,
    ensure_mem_config_heap_items,
    escape_domore_string,
    generate_element_doc_csv,
    generate_memory_data_csv,
    parse_element_doc_csv,
    parse_project_export,
    serialize_project_export,
    validate_mnemonics,
)

SAMPLE_EXPORT = """\
// Do-more Designer 2.11.2 Project Export
PLC BX-DM1E-18ED23-D

#BEGIN SYS_CONFIG
// Do not modify SYS_CONFIG block!
000102030405060708090A0B0C0D0E0F
DEADBEEFCAFEBABE1122334455667788
#END

#BEGIN MEM_CONFIG
// Custom user memory block
MyBlock 100 16
#END

$PRGRM $Main
// Rung 1
// Address 0
#BEGIN COMMENT
"Motor start/stop seal-in circuit"
#END
STR X0
OR Y0
ANDN X1
OUT Y0
STR Y0
TMR T0 5000
STR T0.Done
OUT C0
STR ST1
ENCRYPT D0 D10 K16
END
$PGMEND $Main

$TASK FastPoll
STR ST1
INC D0
END
$TSKEND FastPoll

#BEGIN ELEMENT_DOC
"X0","StartPB","TB1-1","Momentary start button"
"X1","FLAGS = REST_READONLY","StopPB","TB1-2","Normally closed stop button"
"Y0","MotorRun","TB2-1","Main motor contactor"
"T0","RunDelay","","5-second startup delay"
"SK","MaxSpeed","RPM","1800"
"UB","SpareFlag","","Unassigned bit example"
#END
"""


def test_parse_and_roundtrip_preserves_sys_config_and_injects_heap_items() -> None:
    proj = parse_project_export(SAMPLE_EXPORT)
    assert proj.plc_model == "BX-DM1E-18ED23-D"
    assert proj.has_sys_config is True
    assert proj.has_mem_config is True
    sys_sec = next(s for s in proj.raw_sections if s.name == "SYS_CONFIG")
    assert "DEADBEEFCAFEBABE1122334455667788" in "\n".join(sys_sec.lines)
    assert len(proj.code_blocks) == 2

    main = proj.get_block("$Main")
    assert main is not None
    assert main.block_type == "PROGRAM"
    assert len(main.rungs) >= 4
    # Outer double quotes are stripped on parse so round-tripping never double-quotes
    assert main.rungs[0].comment == "Motor start/stop seal-in circuit"

    task = proj.get_block("FastPoll")
    assert task is not None
    assert task.block_type == "TASK"

    assert len(proj.element_docs) == 6
    x1 = next(d for d in proj.element_docs if d.element == "X1")
    assert x1.flags == "FLAGS = REST_READONLY"
    assert x1.nickname == "StopPB"
    assert x1.extra_info == "TB1-2"
    assert x1.description == "Normally closed stop button"

    # Serialize back: SYS_CONFIG preserved verbatim, COMMENT line quoted, FastPoll TASK heap item injected
    rendered = serialize_project_export(proj)
    assert "000102030405060708090A0B0C0D0E0F" in rendered
    assert "DEADBEEFCAFEBABE1122334455667788" in rendered
    assert "MyBlock 100 16" in rendered
    assert "\tFastPoll\tTASK\t\t0" in rendered
    assert '"Motor start/stop seal-in circuit"' in rendered
    assert '""Motor start/stop seal-in circuit""' not in rendered
    assert '"FLAGS = REST_READONLY"' in rendered

    # Serialized output passes full compiler validation with 0 errors
    val = validate_mnemonics(rendered, require_mem_config=True)
    assert val["valid"] is True, val["errors"]

    reparsed = parse_project_export(rendered)
    reparsed_sys = next(s for s in reparsed.raw_sections if s.name == "SYS_CONFIG")
    reparsed_mem = next(s for s in reparsed.raw_sections if s.name == "MEM_CONFIG")
    assert reparsed_sys.lines == sys_sec.lines
    assert reparsed.get_block("$Main").rungs[0].comment == "Motor start/stop seal-in circuit"

    # Second round-trip is 100% idempotent
    rendered2 = serialize_project_export(reparsed)
    reparsed2 = parse_project_export(rendered2)
    mem2 = next(s for s in reparsed2.raw_sections if s.name == "MEM_CONFIG")
    assert mem2.lines == reparsed_mem.lines


def test_p1_1_inv_rejected_and_not_accepted() -> None:
    bad_inv = "PLC BX-DM1E-36ED23\n$PRGRM $Main\nSTR X0\nINV\nOUT Y0\nEND\n$PGMEND $Main\n"
    res_bad = validate_mnemonics(bad_inv)
    assert res_bad["valid"] is False
    assert any(
        e["code"] == "E_REJECTED_MNEMONIC" and "use NOT instead" in e["message"]
        for e in res_bad["errors"]
    )

    good_not = (
        "PLC BX-DM1E-36ED23\n$PRGRM $Main\n"
        "STR X0\nNOT\nOUT Y0\n"
        "STR X1\nOUT Y1\nNOT\nOUT Y2\n"
        "END\n$PGMEND $Main\n"
    )
    res_good = validate_mnemonics(good_not)
    assert res_good["valid"] is True, res_good["errors"]
    assert res_good["rung_count"] == 3  # Rung 1, Rung 2 (with post-output NOT), END


def test_p1_2_strict_element_cast_grammar() -> None:
    # Valid casts: format-only (:S, :U), narrowing with offset (:UB0, :UB1, :UW0, :0..:15),
    # and widening (:SD, :UD, :R, byte-aligned C0:UB, X8:UW)
    valid_casts = """\
PLC BX-DM1E-36ED23
$PRGRM $Main
STR ST1
MOVE V133:S D0
MOVE N10:U D1
MOVE V3000:UB0 V10
MOVE V3000:UB1 V11
MOVE D10:UW0 V12
MOVE D10:UW1 V13
MOVE V0:SD D2
MOVE V2:UD D3
MOVE V4:R R0
MOVE C0:UB V14
MOVE X8:UW V15
OUT V100:0
OUT V100:15
OUT D20:31
END
$PGMEND $Main
"""
    ok = validate_mnemonics(valid_casts)
    assert ok["valid"] is True, ok["errors"]

    # Invalid casts rejected by Do-more Designer KBDmR.dll
    invalid_casts = """\
PLC BX-DM1E-36ED23
$PRGRM $Main
STR ST1
MOVE V133:SW D0
MOVE WX0:SW D1
MOVE D0:SD D2
MOVE V3000:UB V10
MOVE D10:UW V11
MOVE V3000:UB2 V12
OUT V100:16
MOVE C3:UB V13
END
$PGMEND $Main
"""
    bad = validate_mnemonics(invalid_casts)
    assert bad["valid"] is False
    by_op = {e.get("operand"): e["code"] for e in bad["errors"]}
    assert by_op["V133:SW"] == "E_CAST_REDUNDANT_SIZE"
    assert by_op["WX0:SW"] == "E_CAST_REDUNDANT_SIZE"
    assert by_op["D0:SD"] == "E_CAST_REDUNDANT_SIZE"
    assert by_op["V3000:UB"] == "E_CAST_MISSING_OFFSET"
    assert by_op["D10:UW"] == "E_CAST_MISSING_OFFSET"
    assert by_op["V3000:UB2"] == "E_CAST_OFFSET_RANGE"
    assert by_op["V100:16"] == "E_CAST_OFFSET_RANGE"
    assert by_op["C3:UB"] == "E_CAST_BIT_ALIGNMENT"


def test_p1_3_quoted_comment_and_fmt_comment() -> None:
    unquoted = """\
PLC BX-DM1E-36ED23
$PRGRM $Main
#BEGIN COMMENT
Unquoted comment line causes Designer import error
#END
STR X0
OUT Y0
END
$PGMEND $Main
"""
    bad = validate_mnemonics(unquoted)
    assert bad["valid"] is False
    assert any(e["code"] == "E_UNQUOTED_COMMENT_LINE" for e in bad["errors"])

    fmt_src = """\
PLC BX-DM1E-36ED23
$PRGRM $Main
#BEGIN FMT_COMMENT
"Line 1 with $"quoted$" text in $Main"
"Line 2"
#END
STR X0
OUT Y0
END
$PGMEND $Main
"""
    assert validate_mnemonics(fmt_src)["valid"] is True
    proj = parse_project_export(fmt_src)
    rung0 = proj.get_block("$Main").rungs[0]
    assert rung0.comment == 'Line 1 with "quoted" text in $Main\nLine 2'
    assert rung0.comment_section == "FMT_COMMENT"

    serialized = serialize_project_export(proj)
    assert "#BEGIN FMT_COMMENT" in serialized
    assert '"Line 1 with $"quoted$" text in $Main"' in serialized
    assert validate_mnemonics(serialized)["valid"] is True


def test_p1_4_mem_config_heap_items() -> None:
    missing_heap = """\
PLC BX-DM1E-36ED23
#BEGIN MEM_CONFIG
#END
$PRGRM $Main
STR ST1
RUN AutoSeq
ENTASK FastScan
END
$PGMEND $Main

$PRGRM AutoSeq
SG S0
STR AutoSeq.S0
OUT C0
END
$PGMEND AutoSeq

$TASK FastScan
STR ST1
INC D0
END
$TSKEND FastScan
"""
    bad = validate_mnemonics(missing_heap)
    assert bad["valid"] is False
    missing_blocks = {
        e["block_name"]
        for e in bad["errors"]
        if e["code"] == "E_MISSING_MEM_CONFIG_HEAP_ITEM"
    }
    assert missing_blocks == {"AutoSeq", "FastScan"}

    # Auto-fix via parse + ensure_mem_config_heap_items + serialize
    proj = parse_project_export(missing_heap)
    added = ensure_mem_config_heap_items(proj, create_if_missing=True)
    assert len(added) == 2
    fixed_txt = serialize_project_export(proj)
    assert "\tAutoSeq\tPROGRAM\t\t0" in fixed_txt
    assert "\tFastScan\tTASK\t\t0" in fixed_txt
    assert validate_mnemonics(fixed_txt, require_mem_config=True)["valid"] is True


def test_p1_5_multi_output_rungs_stay_grouped_and_valid() -> None:
    src = """\
PLC BX-DM1E-36ED23
$PRGRM $Main
STR ST1
MOVE 0 V1
MOVE 0 V2
MOVE 0 V3
STR X0
OUT C10
OUT C11
AND X1
OUT C12
NOT
OUT C13
END
$PGMEND $Main
"""
    val = validate_mnemonics(src)
    assert val["valid"] is True, val["errors"]
    assert val["rung_count"] == 3  # Rung 1 (3 MOVEs), Rung 2 (4 OUTs), Rung 3 (END)

    proj = parse_project_export(src)
    rungs = proj.get_block("$Main").rungs
    assert len(rungs) == 3
    assert rungs[0].instructions == ["STR ST1", "MOVE 0 V1", "MOVE 0 V2", "MOVE 0 V3"]
    assert rungs[1].instructions == [
        "STR X0",
        "OUT C10",
        "OUT C11",
        "AND X1",
        "OUT C12",
        "NOT",
        "OUT C13",
    ]


def test_p1_6_array_subscripts_streamin_hex_and_strprint_semicolon() -> None:
    good = """\
PLC BX-DM1E-36ED23
$PRGRM $Main
STR ST1
MOVE V[V100] D0
MOVE V[V100+63]:S D1
MATH D2 "V[V100 + 1] * 2"
STREAMIN @IntSerial 128 0x1000 SS0 C0 C1
STRPRINT SS1 0 "Temp=$3B100"
END
$PGMEND $Main
"""
    ok = validate_mnemonics(good)
    assert ok["valid"] is True, ok["errors"]
    assert ok["warning_count"] == 0

    bad = """\
PLC BX-DM1E-36ED23
$PRGRM $Main
STR ST1
MOVE V[V2943 + 1] D0
MOVE V[D10] D1
MOVE V[V100+64] D2
MOVE V[V100-1] D3
STREAMIN @IntSerial 0x0 1000 SS0 C0 C1
STRPRINT SS1 0 "A;B"
END
$PGMEND $Main
"""
    res = validate_mnemonics(bad)
    assert res["valid"] is False
    err_codes = [e["code"] for e in res["errors"]]
    assert "E_ARRAY_SUBSCRIPT_WHITESPACE" in err_codes
    assert "E_ARRAY_INDEX_NOT_V" in err_codes
    assert err_codes.count("E_ARRAY_DISPLACEMENT_RANGE") == 2
    assert "E_STREAMIN_HEX_LENGTH" in err_codes
    warn_codes = [w["code"] for w in res["warnings"]]
    assert "W_STRPRINT_UNESCAPED_SEMICOLON" in warn_codes


def test_validate_mnemonics_valid_program_and_multileg() -> None:
    text = """\
PLC BX-DM1E-36ED23-D
$PRGRM $Main
SG S0
STR X0
STR X1
CNT CT0 10
STR X2
STR X3
STR X4
UDC CT1 100
STR CT0.Done
JMP S1
SG S1
STR ST1
DECRYPT D10 D20 K16
END
$PGMEND $Main
"""
    res = validate_mnemonics(text)
    assert res["valid"] is True, f"Unexpected validation errors: {res['errors']}"
    assert res["error_count"] == 0
    assert res["rung_count"] >= 4


def test_validate_mnemonics_catches_errors() -> None:
    bad_text = """\
PLC BX-DM1E-18ED23-D
$TASK BadTask
SG S0
STR X0
ANDSTR
FOOBAR_UNKNOWN D0
STR X1
STR X2
OUT Y0
END
$TSKEND BadTask

#BEGIN ELEMENT_DOC
"X0","Bad.Dot","","Dot not allowed"
"X1","DupName","","First"
"X2","DupName","","Duplicate"
"Y0","C10","","Collides with built-in C10"
#END
"""
    res = validate_mnemonics(bad_text)
    assert res["valid"] is False
    codes = {e["code"] for e in res["errors"]}
    assert "E_STAGE_IN_NON_PROGRAM" in codes
    assert "E_STACK_UNDERFLOW" in codes
    assert "E_UNKNOWN_MNEMONIC" in codes
    assert "E_EXTRA_STACK_BRANCH" in codes
    assert "E_NICKNAME_SYNTAX" in codes
    assert "E_DUPLICATE_NICKNAME" in codes
    assert "E_NICKNAME_COLLISION" in codes


def test_build_instruction_snippet_modes() -> None:
    rungs_res = build_instruction_snippet(
        plc_model="BX-DM1E-18ED23-D",
        rungs=[
            {"comment": "Latch pump", "instructions": ["STR X0", "OR Y0", "ANDN X1", "OUT Y0"]},
        ],
        element_docs=[
            {"element": "X0", "nickname": "PumpStart", "description": "Pump start PB"},
        ],
    )
    assert rungs_res["import_mode"] == "as_rungs"
    assert rungs_res["validation"]["valid"] is True
    assert "$PRGRM" not in rungs_res["text"]
    assert '"Latch pump"' in rungs_res["text"]
    assert "STR X0" in rungs_res["text"]
    assert "#BEGIN ELEMENT_DOC" in rungs_res["text"]

    blk_res = build_instruction_snippet(
        plc_model="BX-DM1E-18ED23-D",
        code_blocks=[
            {
                "name": "AlarmScan",
                "block_type": "TASK",
                "rungs": [{"instructions": ["STR X5", "SET C100"]}],
            }
        ],
    )
    assert blk_res["import_mode"] == "as_code_blocks"
    assert blk_res["validation"]["valid"] is True
    assert "$TASK AlarmScan" in blk_res["text"]
    assert "$TSKEND AlarmScan" in blk_res["text"]


def test_element_doc_csv_roundtrip() -> None:
    gen = generate_element_doc_csv(
        [
            {"element": "X0", "nickname": "StartBtn", "extra_info": "IN0", "description": "Start"},
            {
                "element": "D0",
                "nickname": "BatchCount",
                "extra_info": "",
                "description": "Parts counted",
                "flags": "FLAGS = REST_READONLY",
            },
        ]
    )
    assert gen["valid"] is True
    assert gen["record_count"] == 2
    parsed = parse_element_doc_csv(gen["csv_text"])
    assert len(parsed) == 2
    assert parsed[0]["nickname"] == "StartBtn"
    assert parsed[1]["flags"] == "FLAGS = REST_READONLY"


def test_memory_data_csv_rules_and_escaping() -> None:
    assert escape_domore_string('Line1\r\n"100$"') == '"Line1$N$"100$$$""'

    ok = generate_memory_data_csv(
        [
            {"start_element": "C0", "values": [1, 0, 1, 0, 0, 0, 1, 1]},
            {"start_element": "D10", "values": [100, -25, 0]},
            {"start_element": "R0", "values": [3.14, -0.5]},
            {"start_element": "SS0", "values": ['Hello "BRX"', "100% $OK"]},
        ]
    )
    assert ok["valid"] is True, f"Unexpected errors: {ok['errors']}"
    assert "C0,1,0,1,0,0,1,1" in ok["csv_text"] or "C0,1,0,1,0,0,0,1,1" in ok["csv_text"]
    assert "D10,100,-25,0" in ok["csv_text"]
    assert 'SS0,"Hello $"BRX$"","100% $$OK"' in ok["csv_text"]

    bad = generate_memory_data_csv(
        [
            {"start_element": "C3", "values": [1, 0, 1]},
            {"start_element": "D0", "values": [1.5]},
            {"start_element": "T0", "values": [100]},
            {"start_element": "D0:UB0", "values": [1]},
        ]
    )
    assert bad["valid"] is False
    assert len(bad["errors"]) >= 5


def test_retest_issue5_tab_plc_header_cpu_model_and_comment_count() -> None:
    """Retest Checklist #9: Authentic tab-delimited 'PLC\\tBX-DM1E-36ED23' header + cpu_model & comment_count."""
    authentic_export = (
        "PLC\tBX-DM1E-36ED23\n"
        "#BEGIN SYS_CONFIG\n"
        "01020304\n"
        "#END\n"
        "#BEGIN MEM_CONFIG\n"
        "\tNITP_Server\tPROGRAM\t\t0\n"
        "#END\n"
        "$PRGRM $Main\n"
        "#BEGIN FMT_COMMENT\n"
        '"Main thermoformer cycle control"\n'
        "#END\n"
        "STR ST1\n"
        "RUN NITP_Server\n"
        "#BEGIN FMT_COMMENT\n"
        '"Paired rich + legacy comment block on same rung"\n'
        "#END\n"
        "#BEGIN COMMENT\n"
        '"Paired rich + legacy comment block on same rung"\n'
        "#END\n"
        "STR X0\n"
        "OUT Y0\n"
        "END\n"
        "$PGMEND $Main\n"
        "$PRGRM NITP_Server\n"
        "#BEGIN FMT_COMMENT\n"
        '"NITP RS-485 server stage"\n'
        "#END\n"
        "SG S0\n"
        "STR ST1\n"
        "OUT C0\n"
        "END\n"
        "$PGMEND NITP_Server\n"
        "#BEGIN ELEMENT_DOC\n"
        '"X0","CycleStart","","Start pushbutton"\n'
        "#END\n"
    )

    val = validate_mnemonics(authentic_export, require_mem_config=True)
    assert val["valid"] is True, val["errors"]
    assert val["plc_model"] == "BX-DM1E-36ED23"

    proj = parse_project_export(authentic_export)
    assert proj.plc_model == "BX-DM1E-36ED23"

    summary_no_rungs = proj.to_summary_dict(include_rungs=False)
    assert summary_no_rungs["cpu_model"] == "BX-DM1E-36ED23"
    assert summary_no_rungs["plc_model"] == "BX-DM1E-36ED23"
    assert summary_no_rungs["has_sys_config"] is True
    assert summary_no_rungs["has_mem_config"] is True
    assert summary_no_rungs["element_doc_count"] == 1
    assert summary_no_rungs["rung_count"] == 6
    assert summary_no_rungs["comment_count"] == 3
    by_block = {b["name"]: b for b in summary_no_rungs["code_blocks"]}
    assert by_block["$Main"]["comment_count"] == 2
    assert by_block["NITP_Server"]["comment_count"] == 1
    assert "rungs" not in by_block["$Main"]

    # Ensure paired FMT_COMMENT + COMMENT on rung 1 was not double-appended
    main_rungs = proj.get_block("$Main").rungs
    assert main_rungs[1].comment == "Paired rich + legacy comment block on same rung"


def test_round3_item6_auto_mem_config_validation_when_present() -> None:
    """Round 3 Item 6: require_mem_config=None skips snippet without MEM_CONFIG, auto-checks when MEM_CONFIG present."""
    snippet_only = (
        "$PRGRM NITP_Parser\n"
        "STR ST1\n"
        "OUT C0\n"
        "END\n"
        "$PGMEND NITP_Parser\n"
    )
    res_snippet = validate_mnemonics(snippet_only)  # require_mem_config=None default
    assert res_snippet["valid"] is True
    assert res_snippet["mem_config_checked"] is False

    export_missing_entry = (
        "PLC\tBX-DM1E-36ED23\n"
        "#BEGIN MEM_CONFIG\n"
        "\tNITP_Server\tPROGRAM\t\t0\n"
        "#END\n"
        "$PRGRM $Main\nSTR ST1\nRUN NITP_Parser\nEND\n$PGMEND $Main\n"
        "$PRGRM NITP_Server\nSTR ST1\nOUT C0\nEND\n$PGMEND NITP_Server\n"
        "$PRGRM NITP_Parser\nSTR ST1\nOUT C1\nEND\n$PGMEND NITP_Parser\n"
    )
    res_auto = validate_mnemonics(export_missing_entry)  # require_mem_config=None default!
    assert res_auto["mem_config_checked"] is True
    assert res_auto["valid"] is False
    missing = [
        e["block_name"]
        for e in res_auto["errors"]
        if e["code"] == "E_MISSING_MEM_CONFIG_HEAP_ITEM"
    ]
    assert missing == ["NITP_Parser"]


