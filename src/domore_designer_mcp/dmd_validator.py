"""Plane 1 Offline Static Compiler Validator for Do-more Designer 2.11.2 mnemonics & exports."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .dmd_export_ast import parse_element_doc_line, tokenize_instruction_line

CAST_RE = re.compile(r"^([A-Za-z]{1,4})(\d+):([A-Za-z0-9]+)$")
ARRAY_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\[([^\]]*)\]")
STD_INDEX_RE = re.compile(r"^V(\d+)(?:\+(\d+))?$", re.IGNORECASE)
UDT_IDENT_CHARS_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
UDT_LAYOUT_RE = re.compile(r"^(-1:-1|\d+:\d+)$")
UDT_STRING_TYPE_RE = re.compile(r"^STRING(\d+)$")

VALID_UDT_PRIMITIVES = {"BIT", "UBYTE", "SBYTE", "UWORD", "SWORD", "SDWORD", "REAL"}
NESTABLE_BUILTIN_STRUCTS = {"TIMER", "COUNTER", "PID", "RAMPSOAK", "DRUM", "DATETIME"}
NON_NESTABLE_BUILTINS = {"AXIS", "PWM", "TDO", "EIP_ADAPTER", "PROGRAM", "TASK", "FILEHANDLE"}
ALL_BUILTIN_STRUCTS = NESTABLE_BUILTIN_STRUCTS | NON_NESTABLE_BUILTINS | {"STRING"}

VALID_UDT_DISPLAY_FORMATS = {
    "Native", "Hex/BCD", "Binary", "Octal", "Timer", "IP-Address", "Month",
    "Day-of-Week", "Seconds-DHMS", "1970-Epoch", "Time-DateTime", "Date-DateTime",
    "ASCII", "ASCII-Swapped",
}
VALID_UDT_DETAILS = {"Short", "Long", "No"}

VALID_REST_FLAGS = {"REST_READONLY", "REST_DISABLED"}
VALID_SPARK_FLAGS = {"SPARK_DISABLED", "SPARK_READONLY", "SPARK_READWRITE"}
VALID_OPCUA_FLAGS = {"OPCUA_DISABLED", "OPCUA_READONLY", "OPCUA_READWRITE"}

EXPRESSION_MNEMONICS = {
    "MATH",
    "STREXPE", "STREXPNE", "STREXPGE", "STREXPLT", "STREXPGT", "STREXPLE",
    "ANDEXPE", "ANDEXPNE", "ANDEXPGE", "ANDEXPLT", "ANDEXPGT", "ANDEXPLE",
    "OREXPE", "OREXPNE", "OREXPGE", "OREXPLT", "OREXPGT", "OREXPLE",
}

NATIVE_WIDTH_BY_BLOCK = {
    "X": ("BIT", 1), "Y": ("BIT", 1), "C": ("BIT", 1), "GX": ("BIT", 1), "GY": ("BIT", 1),
    "MC": ("BIT", 1), "MI": ("BIT", 1), "ST": ("BIT", 1),
    "V": ("UWORD", 16), "N": ("SWORD", 16), "WX": ("SWORD", 16), "WY": ("SWORD", 16),
    "MHR": ("SWORD", 16), "MIR": ("SWORD", 16),
    "D": ("SDWORD", 32), "DST": ("SDWORD", 32), "R": ("REAL", 32), "RX": ("REAL", 32), "RY": ("REAL", 32),
}


def validate_mnemonics(
    content_or_path: str,
    *,
    is_file_path: bool = False,
    strict_2_11_rules: bool = True,
) -> dict[str, Any]:
    """Run comprehensive offline static validation against Do-more 2.11.2 compiler rules."""
    text = Path(content_or_path).read_text(encoding="utf-8", errors="replace") if is_file_path else content_or_path
    lines = text.splitlines()

    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    def _err(line_no: int, code: str, message: str, suggestion: str = "") -> None:
        errors.append({"line": line_no, "code": code, "message": message, "suggestion": suggestion})

    def _warn(line_no: int, code: str, message: str) -> None:
        warnings.append({"line": line_no, "code": code, "message": message})

    in_section: str | None = None
    seen_sections: list[str] = []
    mem_heap_items: set[tuple[str, str]] = set()
    custom_blocks: list[tuple[int, str, str]] = []
    current_block_type: str | None = None
    opcua_exposed = 0
    spark_exposed = 0
    for_depth = 0
    while_depth = 0

    # UDT_CONFIG state tracking (PrgExtDm.dll :: ExportStruct.cpp rules)
    declared_udts: dict[str, bool] = {}  # lower_name -> contains_nested_struct
    cur_udt_name: str | None = None
    cur_udt_line: int = 0
    cur_udt_fields: set[str] = set()
    cur_udt_short_cnt: int = 0
    cur_udt_has_nested: bool = False

    def _finalize_current_udt() -> None:
        nonlocal cur_udt_name, cur_udt_fields, cur_udt_short_cnt, cur_udt_has_nested
        if cur_udt_name is None:
            return
        if not cur_udt_fields:
            _err(cur_udt_line, "UDT_NO_FIELDS", f"User Data Type '{cur_udt_name}' has no Field lines.")
        elif cur_udt_short_cnt == 0:
            _err(
                cur_udt_line,
                "UDT_NO_SHORT_FIELD",
                f"None of the fields for User Data Type '{cur_udt_name}' has a Data View Detail of 'Short'. At least 1 field must be 'Short'.",
                "Set Data View Detail (column 6) to 'Short' on at least one field.",
            )
        declared_udts[cur_udt_name.lower()] = cur_udt_has_nested
        cur_udt_name = None
        cur_udt_fields = set()
        cur_udt_short_cnt = 0
        cur_udt_has_nested = False

    for line_no, raw in enumerate(lines, start=1):
        s = raw.strip()
        if not s or s.startswith("//"):
            continue

        if s.upper().startswith("#BEGIN"):
            parts = s.split(None, 2)
            sec = parts[1].strip().upper() if len(parts) > 1 else "UNKNOWN"
            extra = parts[2].strip() if len(parts) > 2 else ""
            in_section = sec
            if sec in ("UDT_CONFIG", "MEM_CONFIG") and extra:
                _err(line_no, "SEC_HEADER_EXTRA", f"{sec} section declaration contains extra text ({extra!r}); must be simply '#BEGIN {sec}'.")
            if sec not in ("COMMENT", "FMT_COMMENT"):
                seen_sections.append(sec)
                if sec == "SYS_CONFIG" and any(x in seen_sections[:-1] for x in ("DEVICE", "UDT_CONFIG", "MEM_CONFIG", "ELEMENT_DOC")):
                    _err(line_no, "SEC_ORDER", "#BEGIN SYS_CONFIG must appear before DEVICE/UDT_CONFIG/MEM_CONFIG/ELEMENT_DOC.")
                if sec == "DEVICE" and "MEM_CONFIG" in seen_sections[:-1]:
                    _err(line_no, "SEC_ORDER", "#BEGIN DEVICE must appear before #BEGIN MEM_CONFIG.")
            continue

        if s.upper() == "#END":
            if in_section == "UDT_CONFIG":
                _finalize_current_udt()
            in_section = None
            continue

        # Validate #BEGIN UDT_CONFIG (PrgExtDm.dll :: ExportStruct.cpp 6-column grammar)
        if in_section == "UDT_CONFIG":
            toks_ws = s.split()
            if toks_ws and toks_ws[0].upper() in ("UDT", "END_UDT"):
                _err(
                    line_no,
                    "UDT_LEGACY_SYNTAX",
                    f"Invalid directive '{toks_ws[0]}' in #BEGIN UDT_CONFIG; first line must be bare UDT name followed by 6-column comma-separated field lines.",
                )
                continue
            if "," not in s:
                _finalize_current_udt()
                uname = s
                if len(uname) > 16:
                    _err(line_no, "UDT_NAME_LEN", f"User Data Type Name '{uname}' length is too long ({len(uname)}); maximum length is 16 characters.")
                if not UDT_IDENT_CHARS_RE.match(uname):
                    _err(line_no, "UDT_NAME_INVALID", f"User Data Type Name '{uname}' must contain only letters, digits, and underscores and cannot start with a digit.")
                if uname.upper() in ALL_BUILTIN_STRUCTS:
                    _err(line_no, "UDT_NAME_COLLISION", f"User Data Type Name '{uname}' collides with a Built-In Structure.")
                elif uname.lower() in declared_udts:
                    _err(line_no, "UDT_DUPLICATE", f"Duplicate User Data Type definition '{uname}' in #BEGIN UDT_CONFIG.")
                cur_udt_name = uname
                cur_udt_line = line_no
                cur_udt_fields = set()
                cur_udt_short_cnt = 0
                cur_udt_has_nested = False
            else:
                if cur_udt_name is None:
                    _err(line_no, "UDT_MISSING_NAME", "Expecting a line with just the User Data Type name before any Field lines.")
                    continue
                cols = [c.strip() for c in s.split(",")]
                if len(cols) != 6:
                    _err(
                        line_no,
                        "UDT_FIELD_COLS",
                        f"UDT field line has {len(cols)} column(s); expected 6 comma-separated columns: Field Name, Data Type, Memory Layout, Read/Write, Display Format, Data View Detail.",
                    )
                    continue
                fname, dtype, layout, rw, disp_fmt, detail = cols
                if not fname or len(fname) > 16:
                    _err(line_no, "UDT_FIELD_NAME_LEN", f"Field Name '{fname}' length ({len(fname)}) must be 1..16 characters.")
                elif not UDT_IDENT_CHARS_RE.match(fname):
                    _err(line_no, "UDT_FIELD_NAME_INVALID", f"Field Name '{fname}' contains invalid characters or starts with a digit.")
                elif fname.lower() in cur_udt_fields:
                    _err(line_no, "UDT_DUP_FIELD", f"Duplicate Field Name '{fname}' in UDT '{cur_udt_name}'.")
                cur_udt_fields.add(fname.lower())

                dt_up = dtype.upper()
                m_str = UDT_STRING_TYPE_RE.match(dt_up)
                if dt_up in VALID_UDT_PRIMITIVES:
                    pass
                elif dt_up == "STRING":
                    _err(line_no, "UDT_STRING_LEN", "UDT STRING field requires maximum length (e.g. STRING8 or STRING64, multiple of 4).", "STRING64")
                    cur_udt_has_nested = True
                elif m_str:
                    slen = int(m_str.group(1))
                    if slen < 4 or slen > 1024 or (slen % 4 != 0):
                        _err(line_no, "UDT_STRING_LEN", f"STRING length ({slen}) must be between 4 and 1024 and a multiple of 4.")
                    cur_udt_has_nested = True
                elif dt_up in NESTABLE_BUILTIN_STRUCTS:
                    cur_udt_has_nested = True
                elif dt_up in NON_NESTABLE_BUILTINS:
                    _err(line_no, "UDT_NON_NESTABLE", f"Built-in structure '{dtype}' cannot be nested inside a User Data Type.")
                elif dtype.lower() in declared_udts:
                    if declared_udts[dtype.lower()]:
                        _err(line_no, "UDT_DEEP_NESTING", f"UDT '{dtype}' already contains a nested structure and cannot be nested inside '{cur_udt_name}' (1-level nesting max).")
                    cur_udt_has_nested = True
                else:
                    _err(
                        line_no,
                        "UDT_DATA_TYPE",
                        f"Invalid UDT field Data Type '{dtype}' (must be BIT, UBYTE, SBYTE, UWORD, SWORD, SDWORD, REAL, STRING<N>, TIMER, or a previously declared flat UDT).",
                    )

                if not UDT_LAYOUT_RE.match(layout):
                    _err(line_no, "UDT_LAYOUT", f"Invalid UDT Memory Layout '{layout}' (expected '-1:-1' or '<dword>:<offset>').", "-1:-1")
                if rw not in ("Read-Write", "Read-Only"):
                    _err(line_no, "UDT_READWRITE", f"Invalid UDT Read/Write '{rw}' (must be 'Read-Write' or 'Read-Only').", "Read-Write")
                if disp_fmt not in VALID_UDT_DISPLAY_FORMATS:
                    _err(line_no, "UDT_DISPLAY_FMT", f"Invalid UDT Display Format '{disp_fmt}'.", "Native")
                elif dt_up == "REAL" and disp_fmt != "Native":
                    _err(line_no, "UDT_REAL_DISPLAY_FMT", f"REAL UDT field '{fname}' only supports 'Native' Display Format (got '{disp_fmt}').", "Native")
                if detail not in VALID_UDT_DETAILS:
                    _err(line_no, "UDT_DETAIL", f"Invalid UDT Data View Detail '{detail}' (must be 'Short', 'Long', or 'No').", "Short")
                elif detail == "Short":
                    cur_udt_short_cnt += 1
            continue

        # Validate inside other raw sections
        if in_section in ("SYS_CONFIG", "SYS_CONFIG2", "DEVICE", "SUB_CONFIG", "FUNC_CONFIG"):
            continue

        if in_section == "MEM_CONFIG":
            parts = s.split()
            if len(parts) >= 2 and parts[1].upper() in ("PROGRAM", "TASK"):
                mem_heap_items.add((parts[0].lower(), parts[1].upper()))
            continue

        if in_section in ("COMMENT", "FMT_COMMENT"):
            if not (s.startswith('"') and s.endswith('"')):
                _err(line_no, "COMMENT_QUOTE", f"Comment line must be wrapped in double quotes: {s}", f'"{s}"')
            else:
                inner = s[1:-1]
                if re.search(r'(?<!\$)"', inner):
                    _err(line_no, "COMMENT_ESCAPE", 'Internal double quotes inside comment must be escaped as $"')
            continue

        if in_section == "ELEMENT_DOC":
            rec = parse_element_doc_line(s)
            if rec and rec.flags:
                if rec.is_symbolic_constant():
                    _err(line_no, "SC_FLAGS", f"Symbolic Constant '{rec.element}' does not support FLAGS column.")
                else:
                    flag_body = rec.flags.split("=", 1)[-1].strip()
                    for fl in flag_body.split():
                        fu = fl.upper()
                        if fu == "REST_READWRITE":
                            _err(line_no, "REST_READWRITE", "REST_READWRITE does not exist in Do-more 2.11 (REST API is read-only).", "Use REST_READONLY or REST_DISABLED")
                        elif fu not in (VALID_REST_FLAGS | VALID_SPARK_FLAGS | VALID_OPCUA_FLAGS):
                            _err(line_no, "UNKNOWN_FLAG", f"Unknown ELEMENT_DOC flag '{fl}'.")
                        if fu in ("OPCUA_READONLY", "OPCUA_READWRITE"):
                            opcua_exposed += 1
                        if fu in ("SPARK_READONLY", "SPARK_READWRITE"):
                            spark_exposed += 1
            continue

        if s.upper().startswith("PLC ") or s.upper().startswith("PLC\t"):
            continue

        toks = tokenize_instruction_line(s)
        if not toks:
            continue
        mnem = toks[0].upper()

        # Code block directives
        if mnem == "$TASK":
            _err(line_no, "BAD_TASK_DIRECTIVE", "Invalid task directive '$TASK' (Do-more 2.11 requires '$TSK').", "$TSK\t<Name>")
            current_block_type = "TASK"
            if len(toks) > 1:
                custom_blocks.append((line_no, toks[1], "TASK"))
            continue
        if mnem == "$TSK":
            current_block_type = "TASK"
            if len(toks) > 1:
                custom_blocks.append((line_no, toks[1], "TASK"))
            continue
        if mnem == "$PRGRM":
            current_block_type = "PROGRAM"
            if len(toks) > 1 and toks[1].lower() != "$main":
                custom_blocks.append((line_no, toks[1], "PROGRAM"))
            continue
        if mnem in ("$INT", "$ISR"):
            current_block_type = "ISR"
            continue
        if mnem in ("$PGMEND", "$TSKEND", "$INTEND", "$FUNCEND", "$LGCEND"):
            current_block_type = None
            continue

        # Rejected mnemonics
        if mnem == "INV":
            _err(line_no, "REJECTED_INV", "Mnemonic 'INV' is rejected by Do-more 2.11 compiler.", "Use 'NOT' instead.")
            continue

        # Loop nesting balance
        if mnem == "FOR":
            for_depth += 1
        elif mnem == "NEXT":
            if for_depth <= 0:
                _err(line_no, "UNMATCHED_NEXT", "NEXT without matching FOR.")
            else:
                for_depth -= 1
        elif mnem == "WHILE":
            while_depth += 1
        elif mnem == "WEND":
            if while_depth <= 0:
                _err(line_no, "UNMATCHED_WEND", "WEND without matching WHILE.")
            else:
                while_depth -= 1

        # Stage scoping
        if mnem == "SG" and current_block_type and current_block_type != "PROGRAM":
            _err(line_no, "STAGE_SCOPE", f"Stage instruction 'SG' is only valid inside a $PRGRM block (found in {current_block_type}).")

        # STREAMIN length check (no 0x hex)
        if mnem == "STREAMIN" and len(toks) >= 3 and toks[2].lower().startswith("0x"):
            _err(line_no, "STREAMIN_HEX", "STREAMIN parameter 2 (Length) must be decimal or an element, never 0x hex.")

        # FILE* non-indexed FileHandle
        if mnem.startswith("FILE") and len(toks) >= 2 and "[" in toks[1]:
            _err(line_no, "FILE_INDEXED_HANDLE", f"{mnem} forbids array-indexed FileHandle parameter '{toks[1]}'.")

        # Operand checks (casts & array subscripts)
        is_expr_inst = mnem in EXPRESSION_MNEMONICS
        # Check array subscripts on raw line (stripping quoted strings) so spaces inside [...] are caught!
        unquoted_line = re.sub(r'"(?:[^"$]|\$.)*"', '""', s)
        for am in ARRAY_RE.finditer(unquoted_line):
            inner = am.group(2)
            if " " in inner or "\t" in inner:
                _err(line_no, "ARRAY_SPACE", f"Spaces are forbidden inside array subscript '{am.group(0)}'.", am.group(0).replace(" ", ""))
            elif not is_expr_inst:
                im = STD_INDEX_RE.match(inner.strip())
                if not im:
                    _err(line_no, "ARRAY_INDEX", f"Standard instruction '{mnem}' requires V-register array index (got '{am.group(0)}').")
                elif im.group(2) and int(im.group(2)) > 63:
                    _err(line_no, "ARRAY_DISP", f"Array index displacement +{im.group(2)} exceeds max +63 in '{am.group(0)}'.")

        for tok in toks[1:]:
            if tok.startswith('"') or tok.startswith("@"):
                continue

            # Cast checks (KBDmR.dll rules)
            cm = CAST_RE.match(tok)
            if cm:
                blk, idx_str, cast = cm.group(1).upper(), cm.group(2), cm.group(3).upper()
                if blk in NATIVE_WIDTH_BY_BLOCK:
                    native_type, native_bits = NATIVE_WIDTH_BY_BLOCK[blk]
                    # 1. Redundant width matching base native size
                    if (native_bits == 16 and cast in ("SW", "UW", "W")) or (native_bits == 32 and cast in ("SD", "UD", "D")):
                        short = cast[0] if len(cast) == 2 else ""
                        _err(
                            line_no,
                            "REDUNDANT_CAST",
                            f"Redundant cast width in '{tok}' (base '{blk}' is already {native_bits}-bit).",
                            f"Use '{blk}{idx_str}:{short}'" if short else f"Use '{blk}{idx_str}'",
                        )
                    # 2. Narrowing casts require sub-element offset
                    elif (native_bits == 16 and cast in ("UB", "SB", "B")) or (native_bits == 32 and cast in ("UW", "SW", "W", "UB", "SB", "B")):
                        _err(
                            line_no,
                            "NARROW_CAST_OFFSET",
                            f"Narrowing cast '{tok}' requires a sub-element offset index.",
                            f"Use '{tok}0' or '{tok}1'",
                        )
                    # 3. Bit-block casts must be byte-aligned (base % 8 == 0)
                    elif native_type == "BIT" and cast in ("UB", "SB", "UW", "SW", "UD", "SD", "R") and (int(idx_str) % 8 != 0):
                        _err(line_no, "BIT_CAST_ALIGN", f"Bit-block cast '{tok}' must start on a byte boundary (index % 8 == 0).")

    # Post-pass checks
    if for_depth > 0:
        _err(len(lines), "UNCLOSED_FOR", f"{for_depth} FOR loop(s) missing NEXT.")
    if while_depth > 0:
        _err(len(lines), "UNCLOSED_WHILE", f"{while_depth} WHILE loop(s) missing WEND.")

    if "MEM_CONFIG" in seen_sections:
        for lno, bname, btype in custom_blocks:
            if (bname.lower(), btype) not in mem_heap_items:
                _err(
                    lno,
                    "MISSING_HEAP_ITEM",
                    f"Custom {btype} '{bname}' is missing mandatory heap item '\\t{bname}\\t{btype}\\t\\t0' in #BEGIN MEM_CONFIG.",
                )

    if strict_2_11_rules:
        if opcua_exposed > 500:
            _err(len(lines), "OPCUA_LIMIT", f"OPC UA exposed data points ({opcua_exposed}) exceeds BX-P-OPCUA max limit of 500.")
        if spark_exposed > 300:
            _err(len(lines), "SPARK_LIMIT", f"Sparkplug B exposed tags ({spark_exposed}) exceeds BX-P-SPARK max limit of 300.")
        if opcua_exposed > 450:
            _warn(len(lines), "W84", f"OPC UA exposed points ({opcua_exposed}) approaching 500 limit.")

    return {
        "ok": len(errors) == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "opcua_exposed_count": opcua_exposed,
        "sparkplug_exposed_count": spark_exposed,
    }
