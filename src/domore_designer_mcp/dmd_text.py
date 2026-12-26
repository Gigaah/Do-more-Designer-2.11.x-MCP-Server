"""Parser, builder, patcher, and static validator for Do-more Designer 2.11.1 text formats.

Supports:
- Full Project Export / Import (.txt, including <project>_EXPORT_DMD.txt)
- Preserving opaque #BEGIN SYS_CONFIG and #BEGIN MEM_CONFIG blocks byte-for-byte
- Tools -> Insert Instructions from File (.txt snippets for code-blocks or rungs)
- File -> Import / Export -> Element Documentation (.csv / .txt)
- File -> Import / Export -> Memory Data (.csv)
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from typing import Any

from .knowledge import (
    ALL_INSTRUCTIONS,
    CONTACT_COMBINERS,
    CONTACT_STARTERS,
    MEMORY_BLOCKS,
    OUTPUT_AND_BOX_INSTRUCTIONS,
    REJECTED_MNEMONICS,
)

# Code-block directive pairs used in Do-more Designer Project Export files
CODE_BLOCK_START_MAP: dict[str, tuple[str, str]] = {
    "$PRGRM": ("PROGRAM", "$PGMEND"),
    "$PGM": ("PROGRAM", "$PGMEND"),
    "$TASK": ("TASK", "$TSKEND"),
    "$SUBR": ("SUBROUTINE", "$SUBEND"),
    "$SUB": ("SUBROUTINE", "$SUBEND"),
    "$ISR": ("ISR", "$ISREND"),
}

CODE_BLOCK_END_TOKENS: set[str] = {
    "$PGMEND",
    "$TSKEND",
    "$TASKEND",
    "$SUBEND",
    "$ISREND",
}

BLOCK_TYPE_TO_DIRECTIVES: dict[str, tuple[str, str]] = {
    "PROGRAM": ("$PRGRM", "$PGMEND"),
    "TASK": ("$TASK", "$TSKEND"),
    "SUBROUTINE": ("$SUBR", "$SUBEND"),
    "ISR": ("$ISR", "$ISREND"),
}

# Instructions that accept multiple ladder input legs (multiple STR stacks on one rung)
MULTI_LEG_INSTRUCTIONS: dict[str, tuple[int, int]] = {
    "TMRA": (1, 2),
    "TMRADOWN": (1, 2),
    "TMRAG": (1, 2),
    "CNT": (1, 2),
    "CNTDN": (1, 2),
    "UDC": (1, 3),
    "UDCG": (1, 3),
    "SR": (1, 3),
    "DRUM": (1, 3),
    "RAMPSOAK": (1, 3),
    "TIMEPROP": (1, 2),
    "AXHOME": (1, 2),
    "AXPOSTRAP": (1, 2),
    "AXPOSSCRV": (1, 2),
    "AXVEL": (1, 2),
    "AXJOG": (1, 2),
}

UNCONDITIONAL_INSTRUCTIONS: set[str] = {
    "NOP",
    "END",
    "SG",
    "SGCONVRG",
    "LABEL",
    "NEXT",
    "WEND",
    "RET",
}

PROGRAM_ONLY_INSTRUCTIONS: set[str] = {
    "SG",
    "JMP",
    "JMPI",
    "SGDIVRG",
    "SGCONVRG",
}

SUBROUTINE_ONLY_INSTRUCTIONS: set[str] = {
    "RET",
    "RETC",
}

NICKNAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,15}$")
ELEMENT_ID_RE = re.compile(
    r"^([A-Za-z]{1,4})(\d+)(?::([A-Za-z0-9]+))?(?:\.([A-Za-z_][A-Za-z0-9_]*))?$"
)
CAST_OPERAND_RE = re.compile(
    r"^([A-Za-z]{1,4})(?:(\d+)|\[([^\]]+)\]):([A-Za-z0-9]+)$"
)
CAST_GRAMMAR_RE = re.compile(r"^(U|S|R)?(B|W|D)?(\d+)?$")
ARRAY_OPERAND_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\[([^\]]*)\]")
ARRAY_INDEX_EXPR_RE = re.compile(r"^([A-Za-z]+)(\d+)(?:([+-])(\d+))?$")


@dataclass
class ElementDocRecord:
    """Single row inside #BEGIN ELEMENT_DOC or Element Documentation CSV."""

    element: str
    nickname: str = ""
    extra_info: str = ""
    description: str = ""
    flags: str | None = None  # e.g. "FLAGS = REST_READONLY" in 5-column export format

    def to_csv_line(self, include_flags: bool = True) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf, quoting=csv.QUOTE_ALL, lineterminator="")
        if include_flags and self.flags:
            writer.writerow(
                [self.element, self.flags, self.nickname, self.extra_info, self.description]
            )
        else:
            writer.writerow([self.element, self.nickname, self.extra_info, self.description])
        return buf.getvalue()

    def to_dict(self) -> dict[str, Any]:
        return {
            "element": self.element,
            "nickname": self.nickname,
            "extra_info": self.extra_info,
            "description": self.description,
            "flags": self.flags,
        }


@dataclass
class Rung:
    """Represents a single ladder rung in mnemonic text form."""

    instructions: list[str] = field(default_factory=list)
    comment: str | None = None
    rung_label: str | None = None
    offset_label: str | None = None
    comment_section: str = "COMMENT"

    def to_dict(self, index: int) -> dict[str, Any]:
        return {
            "rung_number": index,
            "rung_label": self.rung_label,
            "offset_label": self.offset_label,
            "comment": self.comment,
            "instructions": list(self.instructions),
        }


@dataclass
class CodeBlock:
    """A Do-more code-block (Program, Task, Subroutine, or ISR)."""

    name: str
    block_type: str = "PROGRAM"  # PROGRAM, TASK, SUBROUTINE, ISR
    start_directive: str = "$PRGRM"
    end_directive: str = "$PGMEND"
    header_args: list[str] = field(default_factory=list)
    rungs: list[Rung] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "block_type": self.block_type,
            "start_directive": self.start_directive,
            "end_directive": self.end_directive,
            "header_args": list(self.header_args),
            "rung_count": len(self.rungs),
            "comment_count": sum(1 for r in self.rungs if r.comment),
            "rungs": [r.to_dict(i + 1) for i, r in enumerate(self.rungs)],
        }


@dataclass
class RawSection:
    """Opaque #BEGIN <NAME> ... #END section preserved verbatim on round-trip."""

    name: str
    lines: list[str] = field(default_factory=list)
    preceding_comments: list[str] = field(default_factory=list)


@dataclass
class DoMoreProjectExport:
    """In-memory representation of a Do-more Designer Project Export (.txt)."""

    header_comments: list[str] = field(default_factory=list)
    plc_model: str = "BX-DM1E-18ED23-D"
    raw_sections: list[RawSection] = field(default_factory=list)
    code_blocks: list[CodeBlock] = field(default_factory=list)
    element_docs: list[ElementDocRecord] = field(default_factory=list)
    has_sys_config: bool = False
    has_mem_config: bool = False

    def get_block(self, name: str) -> CodeBlock | None:
        for blk in self.code_blocks:
            if blk.name.lower() == name.lower():
                return blk
        return None

    def to_summary_dict(self, include_rungs: bool = True) -> dict[str, Any]:
        total_rungs = sum(len(b.rungs) for b in self.code_blocks)
        total_comments = sum(1 for b in self.code_blocks for r in b.rungs if r.comment)
        return {
            "plc_model": self.plc_model,
            "cpu_model": self.plc_model,
            "header_comments": list(self.header_comments),
            "has_sys_config": self.has_sys_config,
            "has_mem_config": self.has_mem_config,
            "raw_sections": [
                {"name": s.name, "line_count": len(s.lines)} for s in self.raw_sections
            ],
            "code_block_count": len(self.code_blocks),
            "rung_count": total_rungs,
            "comment_count": total_comments,
            "code_blocks": [
                b.to_dict()
                if include_rungs
                else {
                    "name": b.name,
                    "block_type": b.block_type,
                    "rung_count": len(b.rungs),
                    "comment_count": sum(1 for r in b.rungs if r.comment),
                }
                for b in self.code_blocks
            ],
            "element_doc_count": len(self.element_docs),
            "element_docs": [d.to_dict() for d in self.element_docs],
        }


def _tokenize_instruction_line(line: str) -> list[str]:
    """Split a mnemonic instruction line preserving double-quoted tokens."""
    tokens: list[str] = []
    cur: list[str] = []
    in_quotes = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == '"':
            # Handle Do-more $" escaped quote inside string literal
            if in_quotes and i > 0 and line[i - 1] == "$":
                cur.append(ch)
            else:
                in_quotes = not in_quotes
                cur.append(ch)
        elif ch in (" ", "\t") and not in_quotes:
            if cur:
                tokens.append("".join(cur))
                cur = []
        else:
            cur.append(ch)
        i += 1
    if cur:
        tokens.append("".join(cur))
    return tokens


def parse_element_doc_line(line: str) -> ElementDocRecord | None:
    """Parse one CSV line from #BEGIN ELEMENT_DOC or Element Documentation CSV."""
    stripped = line.strip()
    if not stripped or stripped.startswith("//"):
        return None
    row = next(csv.reader([stripped]))
    if not row:
        return None
    cleaned = [cell.strip() for cell in row]
    element = cleaned[0]
    if not element:
        return None

    # 5-column export format: "C0","FLAGS = REST_READONLY","Nick","Extra","Desc"
    if len(cleaned) >= 2 and cleaned[1].upper().startswith("FLAGS"):
        flags = cleaned[1]
        nickname = cleaned[2] if len(cleaned) > 2 else ""
        extra = cleaned[3] if len(cleaned) > 3 else ""
        desc = cleaned[4] if len(cleaned) > 4 else ""
        return ElementDocRecord(
            element=element,
            nickname=nickname,
            extra_info=extra,
            description=desc,
            flags=flags,
        )

    nickname = cleaned[1] if len(cleaned) > 1 else ""
    extra = cleaned[2] if len(cleaned) > 2 else ""
    # Multiple trailing description columns represent hard line breaks in Do-more CSV
    desc = "\n".join(cleaned[3:]) if len(cleaned) > 3 else ""
    return ElementDocRecord(
        element=element,
        nickname=nickname,
        extra_info=extra,
        description=desc,
    )


def _unquote_comment_line(line: str) -> str:
    """Strip outer Do-more double quotes from a #BEGIN COMMENT / FMT_COMMENT line."""
    s = line.strip()
    if len(s) >= 2 and s.startswith('"') and s.endswith('"'):
        return s[1:-1].replace('$"', '"')
    return s


def _quote_comment_line(line: str) -> str:
    """Wrap a #BEGIN COMMENT / FMT_COMMENT line in Do-more double quotes, escaping internal '\"' as '$\"'."""
    escaped = re.sub(r'(?<!\$)"', '$"', line)
    return f'"{escaped}"'


def parse_mem_config_heap_items(lines: list[str]) -> set[tuple[str, str]]:
    """Extract declared (name_lower, block_type_upper) PROGRAM/TASK heap items from #BEGIN MEM_CONFIG."""
    declared: set[tuple[str, str]] = set()
    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("//"):
            continue
        parts = s.split()
        if len(parts) >= 2 and parts[1].upper() in ("PROGRAM", "TASK"):
            declared.add((parts[0].strip('"').lower(), parts[1].upper()))
    return declared


def _required_heap_items(code_blocks: list[CodeBlock]) -> list[tuple[str, str]]:
    """Return ordered unique (name, block_type) heap items required in #BEGIN MEM_CONFIG."""
    seen: set[tuple[str, str]] = set()
    required: list[tuple[str, str]] = []
    for blk in code_blocks:
        btype = blk.block_type.upper()
        if btype == "PROGRAM" and blk.name.lower() != "$main":
            key = (blk.name.lower(), "PROGRAM")
            if key not in seen:
                seen.add(key)
                required.append((blk.name, "PROGRAM"))
        elif btype == "TASK":
            key = (blk.name.lower(), "TASK")
            if key not in seen:
                seen.add(key)
                required.append((blk.name, "TASK"))
    return required


def ensure_mem_config_heap_items(
    project: DoMoreProjectExport,
    *,
    create_if_missing: bool = False,
) -> list[str]:
    """Ensure #BEGIN MEM_CONFIG contains '\\t<Name>\\t<PROGRAM|TASK>\\t\\t0' for all custom blocks."""
    required = _required_heap_items(project.code_blocks)
    if not required:
        return []

    mem_sec = next((s for s in project.raw_sections if s.name == "MEM_CONFIG"), None)
    if mem_sec is None:
        if not create_if_missing:
            return []
        new_lines = [f"\t{name}\t{btype}\t\t0" for name, btype in required]
        new_sec = RawSection(name="MEM_CONFIG", lines=new_lines)
        sys_idx = next(
            (idx for idx, s in enumerate(project.raw_sections) if s.name == "SYS_CONFIG"),
            -1,
        )
        project.raw_sections.insert(sys_idx + 1, new_sec)
        project.has_mem_config = True
        return new_lines

    declared = parse_mem_config_heap_items(mem_sec.lines)
    added: list[str] = []
    for name, btype in required:
        if (name.lower(), btype) not in declared:
            entry = f"\t{name}\t{btype}\t\t0"
            mem_sec.lines.append(entry)
            declared.add((name.lower(), btype))
            added.append(entry)
    return added


def _group_lines_into_rungs(entries: list[tuple[str, Any]]) -> list[Rung]:
    """Group parsed code-block entries (comments, annotations, instructions) into Rungs."""
    rungs: list[Rung] = []
    cur = Rung()
    has_seen_output = False
    has_seen_unconditional = False

    def flush() -> None:
        nonlocal cur, has_seen_output, has_seen_unconditional
        if cur.instructions or cur.comment:
            rungs.append(cur)
        cur = Rung()
        has_seen_output = False
        has_seen_unconditional = False

    for kind, payload in entries:
        if kind == "rung_label":
            if cur.instructions:
                flush()
            cur.rung_label = payload
        elif kind == "offset_label":
            cur.offset_label = payload
        elif kind == "comment":
            if cur.instructions:
                flush()
            if isinstance(payload, tuple):
                c_text, c_sec = payload
            else:
                c_text, c_sec = str(payload), "COMMENT"
            if not cur.comment:
                cur.comment = c_text
                cur.comment_section = c_sec
            elif c_sec == cur.comment_section:
                cur.comment = f"{cur.comment}\n{c_text}"
            elif cur.comment_section == "FMT_COMMENT" and c_sec == "COMMENT":
                # Prefer clean plain-text COMMENT if Designer emitted both FMT_COMMENT and COMMENT
                cur.comment = c_text
                cur.comment_section = "COMMENT"
        elif kind == "instruction":
            tokens = _tokenize_instruction_line(payload)
            mnem = tokens[0].upper() if tokens else ""
            # Multi-output rungs (e.g. STR X0 / OUT Y0 / OUT Y1 or STR X0 / OUT Y0 / NOT / OUT Y1)
            # stay in the SAME rung; only flush after an output when a new starter (STR*) or
            # standalone structural/unconditional instruction begins a new rung.
            if cur.instructions and (
                has_seen_unconditional
                or mnem in UNCONDITIONAL_INSTRUCTIONS
                or (
                    has_seen_output
                    and (mnem in CONTACT_STARTERS or mnem in ("FOR", "WHILE"))
                )
            ):
                flush()
            cur.instructions.append(payload)
            if mnem in UNCONDITIONAL_INSTRUCTIONS:
                has_seen_unconditional = True
                has_seen_output = True
            elif mnem in OUTPUT_AND_BOX_INSTRUCTIONS:
                has_seen_output = True

    flush()
    return rungs


PLC_HEADER_RE = re.compile(r"^PLC[\s\t]+(\S.*?)\s*$", re.IGNORECASE)
COMMENT_PLC_RE = re.compile(
    r"^//\s*(?:PLC|CPU(?:\s+Model)?)\s*[:=]\s*([A-Za-z0-9_-]+)", re.IGNORECASE
)


def parse_project_export(text: str) -> DoMoreProjectExport:
    """Parse a Do-more Designer Project Export (.txt) or mnemonic snippet."""
    proj = DoMoreProjectExport()
    lines = text.splitlines()
    i = 0
    n = len(lines)
    seen_plc = False
    pending_comments: list[str] = []

    current_block_meta: tuple[str, str, str, str, list[str]] | None = None
    current_block_entries: list[tuple[str, Any]] = []

    def finalize_block() -> None:
        nonlocal current_block_meta, current_block_entries
        if current_block_meta is None:
            if current_block_entries:
                rungs = _group_lines_into_rungs(current_block_entries)
                if rungs:
                    proj.code_blocks.append(
                        CodeBlock(
                            name="$Main",
                            block_type="PROGRAM",
                            start_directive="$PRGRM",
                            end_directive="$PGMEND",
                            rungs=rungs,
                        )
                    )
            current_block_entries = []
            return

        name, btype, start_dir, end_dir, hargs = current_block_meta
        rungs = _group_lines_into_rungs(current_block_entries)
        proj.code_blocks.append(
            CodeBlock(
                name=name,
                block_type=btype,
                start_directive=start_dir,
                end_directive=end_dir,
                header_args=hargs,
                rungs=rungs,
            )
        )
        current_block_meta = None
        current_block_entries = []

    while i < n:
        raw_line = lines[i]
        stripped = raw_line.strip()
        i += 1

        if not stripped:
            continue

        # Comment lines
        if stripped.startswith("//"):
            if not seen_plc:
                proj.header_comments.append(stripped)
                cm = COMMENT_PLC_RE.match(stripped)
                if cm:
                    proj.plc_model = cm.group(1).strip()
            elif current_block_meta is not None or current_block_entries:
                if stripped.lower().startswith("// rung"):
                    current_block_entries.append(("rung_label", stripped))
                elif stripped.lower().startswith("// offset") or stripped.lower().startswith(
                    "// address"
                ):
                    current_block_entries.append(("offset_label", stripped))
                elif stripped.lower().startswith("// end of code block"):
                    pass
                else:
                    pending_comments.append(stripped)
            else:
                pending_comments.append(stripped)
            continue

        # PLC <model> header (supports both space "PLC BX-..." and authentic Designer tab "PLC\tBX-...")
        plc_m = PLC_HEADER_RE.match(stripped) if current_block_meta is None else None
        if plc_m:
            proj.plc_model = plc_m.group(1).strip()
            seen_plc = True
            continue

        # #BEGIN <SECTION> ... #END
        if stripped.upper().startswith("#BEGIN"):
            parts = stripped.split(None, 1)
            sec_name = parts[1].strip().upper() if len(parts) > 1 else "UNKNOWN"
            sec_lines: list[str] = []
            while i < n:
                sub = lines[i]
                i += 1
                if sub.strip().upper() == "#END":
                    break
                sec_lines.append(sub)

            if sec_name == "ELEMENT_DOC":
                for dline in sec_lines:
                    rec = parse_element_doc_line(dline)
                    if rec is not None:
                        proj.element_docs.append(rec)
            elif sec_name in ("COMMENT", "FMT_COMMENT", "RUNG_COMMENT"):
                unquoted_lines = [_unquote_comment_line(ln) for ln in sec_lines]
                comment_text = "\n".join(unquoted_lines).strip("\r\n")
                if comment_text.strip():
                    target_sec = "FMT_COMMENT" if sec_name == "FMT_COMMENT" else "COMMENT"
                    current_block_entries.append(("comment", (comment_text, target_sec)))
            else:
                if sec_name == "SYS_CONFIG":
                    proj.has_sys_config = True
                elif sec_name == "MEM_CONFIG":
                    proj.has_mem_config = True
                proj.raw_sections.append(
                    RawSection(
                        name=sec_name,
                        lines=sec_lines,
                        preceding_comments=pending_comments,
                    )
                )
            pending_comments = []
            continue

        # Code block start directives ($PRGRM, $TASK, $SUBR, $ISR)
        tokens = _tokenize_instruction_line(stripped)
        first_up = tokens[0].upper() if tokens else ""

        if first_up in CODE_BLOCK_START_MAP:
            finalize_block()
            btype, end_dir = CODE_BLOCK_START_MAP[first_up]
            bname = tokens[1] if len(tokens) > 1 else "$Main"
            hargs = tokens[2:] if len(tokens) > 2 else []
            current_block_meta = (bname, btype, first_up, end_dir, hargs)
            pending_comments = []
            continue

        # Code block end directives ($PGMEND, $TSKEND, $SUBEND, $ISREND)
        if first_up in CODE_BLOCK_END_TOKENS:
            finalize_block()
            pending_comments = []
            continue

        # Normal mnemonic instruction
        seen_plc = True
        if pending_comments:
            # Attach non-boilerplate comments if inside a block
            useful = [
                c
                for c in pending_comments
                if not c.lower().startswith("// beginning of code block")
            ]
            if useful:
                current_block_entries.append(("comment", ("\n".join(useful), "COMMENT")))
            pending_comments = []
        current_block_entries.append(("instruction", stripped))

    finalize_block()
    return proj


def serialize_project_export(
    project: DoMoreProjectExport,
    *,
    include_code_block_delimiters: bool = True,
    include_rung_annotations: bool = True,
    include_sys_config: bool = True,
    include_element_doc: bool = True,
    ensure_heap_items: bool | None = None,
    delimiter: str = " ",
) -> str:
    """Serialize a DoMoreProjectExport back to authentic Do-more Designer 2.11.x .txt format."""
    out: list[str] = []

    if project.header_comments:
        out.extend(project.header_comments)
    else:
        out.append("// Generated by Do-more Designer 2.11.x MCP Server")

    out.append(f"PLC {project.plc_model}")
    out.append("")

    if ensure_heap_items is None:
        ensure_heap_items = bool(
            include_code_block_delimiters
            and (project.has_mem_config or project.has_sys_config or include_sys_config)
        )
    required_heaps = _required_heap_items(project.code_blocks) if ensure_heap_items else []
    emitted_mem_config = False

    # Emit preserved opaque sections (SYS_CONFIG, MEM_CONFIG, etc.)
    for sec in project.raw_sections:
        if sec.name == "SYS_CONFIG" and not include_sys_config:
            continue
        for c in sec.preceding_comments:
            out.append(c)
        if sec.name == "SYS_CONFIG" and not any(
            "Do not modify" in c for c in sec.preceding_comments
        ):
            out.append("// Do not modify SYS_CONFIG block!")
        out.append(f"#BEGIN {sec.name}")
        out.extend(sec.lines)
        if sec.name == "MEM_CONFIG":
            emitted_mem_config = True
            if required_heaps:
                declared = parse_mem_config_heap_items(sec.lines)
                for hname, htype in required_heaps:
                    if (hname.lower(), htype) not in declared:
                        out.append(f"\t{hname}\t{htype}\t\t0")
                        declared.add((hname.lower(), htype))
        out.append("#END")
        out.append("")

    if required_heaps and not emitted_mem_config:
        out.append("#BEGIN MEM_CONFIG")
        for hname, htype in required_heaps:
            out.append(f"\t{hname}\t{htype}\t\t0")
        out.append("#END")
        out.append("")

    # Emit code blocks
    for blk in project.code_blocks:
        if include_code_block_delimiters:
            out.append(f"// Beginning of Code Block {blk.name}")
            header_parts = [blk.start_directive, blk.name, *blk.header_args]
            out.append(delimiter.join(header_parts))

        for idx, rung in enumerate(blk.rungs, start=1):
            if include_rung_annotations:
                out.append(f"// Rung {blk.name}#{idx}")
            if rung.comment:
                c_sec_name = rung.comment_section if rung.comment_section else "COMMENT"
                out.append(f"#BEGIN {c_sec_name}")
                for cline in rung.comment.splitlines():
                    out.append(_quote_comment_line(cline))
                out.append("#END")
            for instr in rung.instructions:
                if delimiter == "\t":
                    toks = _tokenize_instruction_line(instr)
                    out.append("\t".join(toks))
                else:
                    out.append(instr)

        if include_code_block_delimiters:
            out.append(f"// End of Code Block {blk.name}")
            out.append(f"{blk.end_directive}{delimiter}{blk.name}")
            out.append("")

    # Emit Element Documentation
    if include_element_doc and project.element_docs:
        out.append("#BEGIN ELEMENT_DOC")
        for rec in project.element_docs:
            out.append(rec.to_csv_line(include_flags=True))
        out.append("#END")
        out.append("")

    return "\r\n".join(out)


def is_builtin_element_id(token: str) -> bool:
    """Return True if token matches a built-in Do-more memory element ID (e.g. X0, C12, D5:UB, T0.Acc)."""
    m = ELEMENT_ID_RE.match(token)
    if not m:
        return False
    prefix = m.group(1).upper()
    return prefix in MEMORY_BLOCKS


def validate_element_docs(records: list[ElementDocRecord]) -> list[dict[str, Any]]:
    """Validate Element Documentation entries against official Do-more Designer rules (DMD0215)."""
    issues: list[dict[str, Any]] = []
    seen_nicknames: dict[str, str] = {}

    for idx, rec in enumerate(records, start=1):
        elem = rec.element.strip()
        nick = rec.nickname.strip()
        extra = rec.extra_info
        desc = rec.description

        if not elem:
            issues.append(
                {
                    "severity": "error",
                    "code": "E_EMPTY_ELEMENT",
                    "record": idx,
                    "message": "Element ID cannot be empty.",
                }
            )
            continue

        if nick:
            if "." in nick:
                issues.append(
                    {
                        "severity": "error",
                        "code": "E_NICKNAME_SYNTAX",
                        "record": idx,
                        "element": elem,
                        "nickname": nick,
                        "message": f"Nickname '{nick}' contains a period '.', which is forbidden and corrupts Designer clipboard/import.",
                    }
                )
            elif not NICKNAME_RE.match(nick):
                issues.append(
                    {
                        "severity": "error",
                        "code": "E_NICKNAME_SYNTAX",
                        "record": idx,
                        "element": elem,
                        "nickname": nick,
                        "message": (
                            f"Invalid Nickname '{nick}': must be 1-16 chars, start with a letter or '_', "
                            "and contain only A-Z, a-z, 0-9, '_'."
                        ),
                    }
                )

            if is_builtin_element_id(nick):
                issues.append(
                    {
                        "severity": "error",
                        "code": "E_NICKNAME_COLLISION",
                        "record": idx,
                        "element": elem,
                        "nickname": nick,
                        "message": f"Nickname '{nick}' collides with a built-in PLC Element ID.",
                    }
                )

            low = nick.lower()
            if low in seen_nicknames and seen_nicknames[low].lower() != elem.lower():
                issues.append(
                    {
                        "severity": "error",
                        "code": "E_DUPLICATE_NICKNAME",
                        "record": idx,
                        "element": elem,
                        "nickname": nick,
                        "message": f"Duplicate Nickname '{nick}' (already assigned to {seen_nicknames[low]}).",
                    }
                )
            else:
                seen_nicknames[low] = elem

        if len(extra) > 16:
            issues.append(
                {
                    "severity": "error",
                    "code": "E_EXTRA_INFO_LENGTH",
                    "record": idx,
                    "element": elem,
                    "message": f"Extra Info '{extra}' exceeds 16-character Do-more limit ({len(extra)} chars).",
                }
            )

        if len(desc) > 144:
            issues.append(
                {
                    "severity": "warning",
                    "code": "W_DESCRIPTION_LENGTH",
                    "record": idx,
                    "element": elem,
                    "message": f"Description length ({len(desc)} chars) exceeds standard 144-char limit.",
                }
            )

    return issues


def _base_element_bits(mem_type: str) -> int | None:
    """Return bit width (1, 16, 32) for built-in numeric/bit memory block types."""
    if mem_type == "bit":
        return 1
    if mem_type in ("uword", "sword"):
        return 16
    if mem_type in ("sdword", "real"):
        return 32
    return None


def _validate_element_cast(token: str, line_no: int, mnem: str) -> dict[str, Any] | None:
    """Validate Do-more KBDmR.dll element cast grammar (:FormatSizeOffset / :BitOffset)."""
    if token.startswith('"') or ":" not in token:
        return None
    m = CAST_OPERAND_RE.match(token)
    if not m:
        return None

    prefix_raw, idx_str, _arr_expr, cast_raw = m.group(1), m.group(2), m.group(3), m.group(4)
    prefix = prefix_raw.upper()
    meta = MEMORY_BLOCKS.get(prefix)
    if meta is None:
        return None

    mem_type = str(meta["type"])
    base_bits = _base_element_bits(mem_type)
    elem_base = token.rsplit(":", 1)[0]
    if base_bits is None:
        return {
            "line": line_no,
            "code": "E_INVALID_CAST",
            "mnemonic": mnem,
            "operand": token,
            "message": f"Element '{elem_base}' (type {mem_type}) cannot take direct cast ':{cast_raw}'.",
        }

    cast_up = cast_raw.upper()

    # Pure numeric bit-offset cast (:0 .. :15 on 16-bit, :0 .. :31 on 32-bit)
    if cast_up.isdigit():
        bit_offset = int(cast_up)
        if base_bits == 1:
            return {
                "line": line_no,
                "code": "E_INVALID_CAST",
                "mnemonic": mnem,
                "operand": token,
                "message": f"1-bit element '{elem_base}' cannot take bit-offset cast ':{cast_raw}'.",
            }
        if bit_offset >= base_bits:
            return {
                "line": line_no,
                "code": "E_CAST_OFFSET_RANGE",
                "mnemonic": mnem,
                "operand": token,
                "message": (
                    f"Bit cast ':{bit_offset}' out of range for {base_bits}-bit '{elem_base}' "
                    f"(valid: :0..:{base_bits - 1})."
                ),
            }
        return None

    gm = CAST_GRAMMAR_RE.match(cast_up)
    if not gm or not (gm.group(1) or gm.group(2)):
        return {
            "line": line_no,
            "code": "E_INVALID_CAST",
            "mnemonic": mnem,
            "operand": token,
            "message": f"Unrecognized Do-more cast operator ':{cast_raw}' on '{elem_base}'.",
        }

    fmt, size_ch, offset_str = gm.group(1), gm.group(2), gm.group(3)
    offset = int(offset_str) if offset_str is not None else None

    if fmt == "R":
        if size_ch is not None or offset is not None:
            return {
                "line": line_no,
                "code": "E_INVALID_CAST",
                "mnemonic": mnem,
                "operand": token,
                "message": f"Invalid real cast '{token}': IEEE-754 real cast must be '{elem_base}:R'.",
            }
        if mem_type == "real":
            return {
                "line": line_no,
                "code": "E_CAST_REDUNDANT_SIZE",
                "mnemonic": mnem,
                "operand": token,
                "message": f"Redundant real cast '{token}' on 32-bit REAL element '{elem_base}'.",
            }
        if base_bits == 1 and idx_str is not None and int(idx_str) % 8 != 0:
            return {
                "line": line_no,
                "code": "E_CAST_BIT_ALIGNMENT",
                "mnemonic": mnem,
                "operand": token,
                "message": f"Bit-packing cast '{token}' must start on an 8-bit byte boundary (index % 8 == 0).",
            }
        return None

    # Format-only cast (:S or :U) — keeps base width, reinterprets signedness
    if size_ch is None:
        if offset is not None:
            return {
                "line": line_no,
                "code": "E_INVALID_CAST",
                "mnemonic": mnem,
                "operand": token,
                "message": f"Format-only cast '{token}' cannot include an offset without size (B or W).",
            }
        if base_bits == 1:
            return {
                "line": line_no,
                "code": "E_INVALID_CAST",
                "mnemonic": mnem,
                "operand": token,
                "message": (
                    f"1-bit element '{elem_base}' requires a size specifier when casting "
                    f"(e.g. '{elem_base}:UB', '{elem_base}:UW', or '{elem_base}:UD')."
                ),
            }
        return None

    target_bits = {"B": 8, "W": 16, "D": 32}[size_ch]

    # Rule 1: Redundant size matching base element's size (e.g. V133:SW, D0:SD) -> REJECTED by KBDmR.dll
    if target_bits == base_bits:
        suggested_fmt = fmt or ("S" if mem_type in ("sword", "sdword") else "U")
        return {
            "line": line_no,
            "code": "E_CAST_REDUNDANT_SIZE",
            "mnemonic": mnem,
            "operand": token,
            "message": (
                f"Invalid same-size cast '{token}': size '{size_ch}' matches {base_bits}-bit base element "
                f"'{elem_base}'. Use '{elem_base}:{suggested_fmt}' instead (omit '{size_ch}')."
            ),
        }

    # Rule 2: Narrowing cast (target_bits < base_bits) MUST include a valid sub-element offset
    if target_bits < base_bits:
        max_offset = (base_bits // target_bits) - 1
        stem = f"{fmt or 'U'}{size_ch}"
        if offset is None:
            examples = " or ".join(f"'{elem_base}:{stem}{i}'" for i in range(max_offset + 1))
            return {
                "line": line_no,
                "code": "E_CAST_MISSING_OFFSET",
                "mnemonic": mnem,
                "operand": token,
                "message": (
                    f"Missing offset on narrowing cast '{token}': {target_bits}-bit cast on "
                    f"{base_bits}-bit '{elem_base}' requires an explicit offset ({examples})."
                ),
            }
        if offset > max_offset:
            return {
                "line": line_no,
                "code": "E_CAST_OFFSET_RANGE",
                "mnemonic": mnem,
                "operand": token,
                "message": (
                    f"Cast offset '{offset}' out of range in '{token}' "
                    f"(valid: :{stem}0..:{stem}{max_offset})."
                ),
            }
        return None

    # Rule 3: Widening cast (target_bits > base_bits, e.g. V0:SD, V0:UD, C0:UB, X0:UW)
    if offset is not None:
        return {
            "line": line_no,
            "code": "E_INVALID_CAST",
            "mnemonic": mnem,
            "operand": token,
            "message": f"Widening cast '{token}' cannot specify a sub-element offset.",
        }
    if base_bits == 1 and idx_str is not None and int(idx_str) % 8 != 0:
        return {
            "line": line_no,
            "code": "E_CAST_BIT_ALIGNMENT",
            "mnemonic": mnem,
            "operand": token,
            "message": (
                f"Bit-packing cast '{token}' must start on an 8-bit byte boundary "
                "(index % 8 == 0, e.g. C0:UB or C8:UB)."
            ),
        }
    return None


def _preprocess_and_validate_brackets(
    line: str, line_no: int
) -> tuple[str, list[dict[str, Any]]]:
    """Check for whitespace or unclosed brackets inside unquoted [...] array subscripts."""
    errs: list[dict[str, Any]] = []
    out_chars: list[str] = []
    in_quotes = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == '"':
            if in_quotes and i > 0 and line[i - 1] == "$":
                out_chars.append(ch)
            else:
                in_quotes = not in_quotes
                out_chars.append(ch)
            i += 1
            continue

        if not in_quotes and ch == "[":
            close_idx = line.find("]", i + 1)
            if close_idx == -1:
                errs.append(
                    {
                        "line": line_no,
                        "code": "E_ARRAY_SUBSCRIPT_SYNTAX",
                        "message": f"Missing closing ']' in array subscript on line: {line}",
                    }
                )
                out_chars.append(line[i:])
                break
            raw_inside = line[i + 1 : close_idx]
            collapsed = "".join(raw_inside.split())
            if any(ws in raw_inside for ws in (" ", "\t")):
                errs.append(
                    {
                        "line": line_no,
                        "code": "E_ARRAY_SUBSCRIPT_WHITESPACE",
                        "message": (
                            f"Whitespace inside array subscript '[{raw_inside}]' causes Do-more "
                            f"tokenization failure; use '[{collapsed}]' without spaces."
                        ),
                    }
                )
            out_chars.append(f"[{collapsed}]")
            i = close_idx + 1
            continue

        out_chars.append(ch)
        i += 1

    return "".join(out_chars), errs


def _validate_array_subscript(token: str, line_no: int, mnem: str) -> list[dict[str, Any]]:
    """Validate Do-more KBDmR.dll array index rules (V-register only, +0..+63 displacement)."""
    if token.startswith('"') or "[" not in token:
        return []
    m = ARRAY_OPERAND_RE.match(token)
    if not m:
        return []
    expr = m.group(2)
    em = ARRAY_INDEX_EXPR_RE.match(expr)
    if not em:
        return [
            {
                "line": line_no,
                "code": "E_ARRAY_SUBSCRIPT_SYNTAX",
                "mnemonic": mnem,
                "operand": token,
                "message": (
                    f"Invalid array subscript '[{expr}]' in '{token}': expected '[Vn]' or '[Vn+0..63]'."
                ),
            }
        ]

    idx_prefix, _idx_num, op, disp_str = em.group(1).upper(), em.group(2), em.group(3), em.group(4)
    errs: list[dict[str, Any]] = []
    if idx_prefix != "V":
        errs.append(
            {
                "line": line_no,
                "code": "E_ARRAY_INDEX_NOT_V",
                "mnemonic": mnem,
                "operand": token,
                "message": (
                    f"Invalid array index register in '{token}': only unsigned 16-bit V registers "
                    "(V0..Vnnn) are allowed as array index pointers in Do-more Designer."
                ),
            }
        )
    if op == "-" or (disp_str is not None and int(disp_str) > 63):
        errs.append(
            {
                "line": line_no,
                "code": "E_ARRAY_DISPLACEMENT_RANGE",
                "mnemonic": mnem,
                "operand": token,
                "message": (
                    f"Array index displacement '{op or '+'}{disp_str or '0'}' out of range in '{token}': "
                    "constant offset must satisfy 0 <= offset <= 63."
                ),
            }
        )
    return errs


def validate_mnemonics(
    text: str,
    *,
    default_block_type: str = "PROGRAM",
    require_mem_config: bool | None = None,
) -> dict[str, Any]:
    """Statically validate Do-more 2.11.x mnemonic ladder text prior to Designer import."""
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    lines = text.splitlines()

    in_raw_section: str | None = None
    doc_records: list[ElementDocRecord] = []
    mem_config_lines: list[str] = []
    has_mem_config_section = False
    has_sys_config_section = False
    custom_blocks_needing_heap: list[tuple[int, str, str]] = []

    block_type = default_block_type.upper()
    block_name = "$Main"
    stack_depth = 0
    has_active_rung = False
    can_join_prev_rung_rail = False
    instruction_count = 0
    rung_count = 0
    plc_model = ""
    code_blocks_seen: list[str] = []

    for line_no, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if not stripped:
            continue

        up = stripped.upper()
        if in_raw_section is not None:
            if up == "#END":
                in_raw_section = None
            elif in_raw_section in ("COMMENT", "FMT_COMMENT", "RUNG_COMMENT"):
                # Every non-empty line inside #BEGIN COMMENT / FMT_COMMENT MUST be quoted "..."
                if not (len(stripped) >= 2 and stripped.startswith('"') and stripped.endswith('"')):
                    errors.append(
                        {
                            "line": line_no,
                            "code": "E_UNQUOTED_COMMENT_LINE",
                            "message": (
                                f"Unquoted line inside #BEGIN {in_raw_section}: every comment line "
                                'must be enclosed in double quotes ("..."), escaping internal quotes as $".'
                            ),
                        }
                    )
            elif stripped.startswith("//"):
                continue
            elif in_raw_section == "ELEMENT_DOC":
                rec = parse_element_doc_line(stripped)
                if rec:
                    doc_records.append(rec)
            elif in_raw_section == "MEM_CONFIG":
                mem_config_lines.append(raw)
            continue

        if stripped.startswith("//"):
            if not plc_model:
                cm_plc = COMMENT_PLC_RE.match(stripped)
                if cm_plc:
                    plc_model = cm_plc.group(1).strip()
            continue

        if up.startswith("#BEGIN"):
            parts = stripped.split(None, 1)
            in_raw_section = parts[1].strip().upper() if len(parts) > 1 else "UNKNOWN"
            if in_raw_section == "MEM_CONFIG":
                has_mem_config_section = True
            elif in_raw_section == "SYS_CONFIG":
                has_sys_config_section = True
            continue

        m_plc = PLC_HEADER_RE.match(stripped)
        if m_plc:
            if not plc_model:
                plc_model = m_plc.group(1).strip()
            continue

        normalized_line, bracket_errs = _preprocess_and_validate_brackets(stripped, line_no)
        errors.extend(bracket_errs)

        tokens = _tokenize_instruction_line(normalized_line)
        if not tokens:
            continue
        mnem = tokens[0].upper()
        args = tokens[1:]

        if mnem in CODE_BLOCK_START_MAP:
            if stack_depth != 0:
                errors.append(
                    {
                        "line": line_no,
                        "code": "E_UNCLOSED_RUNG",
                        "message": f"Unclosed contact logic stack (depth={stack_depth}) before {mnem} in {block_name}.",
                    }
                )
                stack_depth = 0
            has_active_rung = False
            can_join_prev_rung_rail = False
            block_type = CODE_BLOCK_START_MAP[mnem][0]
            block_name = args[0] if args else "Unnamed"
            code_blocks_seen.append(f"{block_type}:{block_name}")
            if (block_type == "PROGRAM" and block_name.lower() != "$main") or block_type == "TASK":
                custom_blocks_needing_heap.append((line_no, block_name, block_type))
            continue

        if mnem in CODE_BLOCK_END_TOKENS:
            if stack_depth != 0:
                errors.append(
                    {
                        "line": line_no,
                        "code": "E_UNCLOSED_RUNG",
                        "message": f"Unclosed contact logic stack (depth={stack_depth}) at {mnem} in {block_name}.",
                    }
                )
                stack_depth = 0
            has_active_rung = False
            can_join_prev_rung_rail = False
            continue

        if mnem in REJECTED_MNEMONICS:
            errors.append(
                {
                    "line": line_no,
                    "code": "E_REJECTED_MNEMONIC",
                    "mnemonic": mnem,
                    "message": REJECTED_MNEMONICS[mnem],
                }
            )
            continue

        if mnem not in ALL_INSTRUCTIONS:
            errors.append(
                {
                    "line": line_no,
                    "code": "E_UNKNOWN_MNEMONIC",
                    "mnemonic": mnem,
                    "message": f"Unknown Do-more Designer 2.11.x instruction mnemonic '{mnem}'.",
                }
            )
            continue

        instruction_count += 1

        # Operand-level checks (casts, array subscripts, STREAMIN hex length, STRPRINT ';')
        for arg in args:
            cast_err = _validate_element_cast(arg, line_no, mnem)
            if cast_err is not None:
                errors.append(cast_err)
            errors.extend(_validate_array_subscript(arg, line_no, mnem))

        if mnem == "STREAMIN" and len(args) >= 2 and args[1].lower().startswith("0x"):
            errors.append(
                {
                    "line": line_no,
                    "code": "E_STREAMIN_HEX_LENGTH",
                    "mnemonic": mnem,
                    "operand": args[1],
                    "message": (
                        f"STREAMIN parameter 2 (Length='{args[1]}') rejects hexadecimal constants; "
                        "use a decimal integer (e.g. 128) or numeric memory element."
                    ),
                }
            )

        if mnem == "STRPRINT":
            for arg in args:
                if len(arg) >= 2 and arg.startswith('"') and arg.endswith('"') and ";" in arg[1:-1]:
                    warnings.append(
                        {
                            "line": line_no,
                            "code": "W_STRPRINT_UNESCAPED_SEMICOLON",
                            "mnemonic": mnem,
                            "message": (
                                "STRPRINT format string contains literal ';'; escape as '$3B' if Designer "
                                "treats ';' as a format token delimiter."
                            ),
                        }
                    )

        # Code-block placement rules
        if mnem in PROGRAM_ONLY_INSTRUCTIONS and block_type != "PROGRAM":
            errors.append(
                {
                    "line": line_no,
                    "code": "E_STAGE_IN_NON_PROGRAM",
                    "mnemonic": mnem,
                    "message": f"Stage instruction '{mnem}' is only allowed in PROGRAM code-blocks, not {block_type} '{block_name}'.",
                }
            )
        if mnem in SUBROUTINE_ONLY_INSTRUCTIONS and block_type != "SUBROUTINE":
            errors.append(
                {
                    "line": line_no,
                    "code": "E_RET_OUTSIDE_SUB",
                    "mnemonic": mnem,
                    "message": f"'{mnem}' is only valid inside a SUBROUTINE code-block, not {block_type} '{block_name}'.",
                }
            )

        # Stack & parameter checks (with full multi-output rung & post-output combiner support)
        if mnem in CONTACT_STARTERS:
            meta = CONTACT_STARTERS[mnem]
            if not (meta["min_args"] <= len(args) <= meta["max_args"]):
                errors.append(
                    {
                        "line": line_no,
                        "code": "E_ARG_COUNT",
                        "mnemonic": mnem,
                        "message": f"'{mnem}' expects {meta['min_args']}..{meta['max_args']} arguments, got {len(args)}.",
                    }
                )
            if has_active_rung and stack_depth == 0:
                has_active_rung = False
                can_join_prev_rung_rail = True
                stack_depth = 1
            else:
                stack_depth += 1
        elif mnem in CONTACT_COMBINERS:
            meta = CONTACT_COMBINERS[mnem]
            if not (meta["min_args"] <= len(args) <= meta["max_args"]):
                errors.append(
                    {
                        "line": line_no,
                        "code": "E_ARG_COUNT",
                        "mnemonic": mnem,
                        "message": f"'{mnem}' expects {meta['min_args']}..{meta['max_args']} arguments, got {len(args)}.",
                    }
                )
            if mnem in ("ANDSTR", "ORSTR"):
                if stack_depth >= 2:
                    stack_depth -= 1
                elif stack_depth == 1 and can_join_prev_rung_rail:
                    # Sub-branch after an output joined onto the active rung rail
                    has_active_rung = True
                    can_join_prev_rung_rail = False
                else:
                    errors.append(
                        {
                            "line": line_no,
                            "code": "E_STACK_UNDERFLOW",
                            "mnemonic": mnem,
                            "message": f"'{mnem}' requires at least 2 branches on the logic stack (current depth={stack_depth}).",
                        }
                    )
            elif stack_depth == 0:
                if has_active_rung:
                    # Post-output branch continuation (e.g. STR X0 / OUT Y0 / NOT / OUT Y1)
                    stack_depth = 1
                else:
                    errors.append(
                        {
                            "line": line_no,
                            "code": "E_MISSING_STR",
                            "mnemonic": mnem,
                            "message": f"Combiner '{mnem}' appears before any STR* contact starter.",
                        }
                    )
        elif mnem in OUTPUT_AND_BOX_INSTRUCTIONS:
            if mnem in UNCONDITIONAL_INSTRUCTIONS:
                rung_count += 1
                if stack_depth > 0:
                    warnings.append(
                        {
                            "line": line_no,
                            "code": "W_STACK_BEFORE_UNCONDITIONAL",
                            "mnemonic": mnem,
                            "message": f"Unconditional instruction '{mnem}' preceded by open contact stack (depth={stack_depth}).",
                        }
                    )
                stack_depth = 0
                has_active_rung = False
                can_join_prev_rung_rail = False
            elif mnem in MULTI_LEG_INSTRUCTIONS:
                if not has_active_rung:
                    rung_count += 1
                min_legs, max_legs = MULTI_LEG_INSTRUCTIONS[mnem]
                if stack_depth == 0 and not has_active_rung:
                    warnings.append(
                        {
                            "line": line_no,
                            "code": "W_NO_INPUT_LEG",
                            "mnemonic": mnem,
                            "message": f"Instruction '{mnem}' has no preceding contact input leg (use STR ST1 if always enabled).",
                        }
                    )
                elif stack_depth > max_legs:
                    errors.append(
                        {
                            "line": line_no,
                            "code": "E_TOO_MANY_LEGS",
                            "mnemonic": mnem,
                            "message": f"Instruction '{mnem}' accepts at most {max_legs} input legs, found {stack_depth}.",
                        }
                    )
                stack_depth = 0
                has_active_rung = True
                can_join_prev_rung_rail = False
            else:
                if not has_active_rung:
                    rung_count += 1
                if stack_depth == 0 and not has_active_rung:
                    warnings.append(
                        {
                            "line": line_no,
                            "code": "W_NO_INPUT_LEG",
                            "mnemonic": mnem,
                            "message": f"Instruction '{mnem}' has no preceding contact input leg (use STR ST1 if always enabled).",
                        }
                    )
                elif stack_depth > 1:
                    errors.append(
                        {
                            "line": line_no,
                            "code": "E_EXTRA_STACK_BRANCH",
                            "mnemonic": mnem,
                            "message": (
                                f"Output '{mnem}' reached with {stack_depth} unmerged logic branches on stack "
                                "(missing ANDSTR or ORSTR?)."
                            ),
                        }
                    )
                stack_depth = 0
                has_active_rung = True
                can_join_prev_rung_rail = False

    if in_raw_section is not None:
        errors.append(
            {
                "line": len(lines),
                "code": "E_UNCLOSED_SECTION",
                "message": f"Unclosed #BEGIN {in_raw_section} section (missing #END).",
            }
        )

    if stack_depth != 0:
        errors.append(
            {
                "line": len(lines),
                "code": "E_UNCLOSED_RUNG",
                "message": f"End of file reached with {stack_depth} unclosed contact branch(es) and no output coil/box.",
            }
        )

    # Validate #BEGIN MEM_CONFIG heap items for custom PROGRAM (!= $Main) and TASK code-blocks
    enforce_mem_cfg = (
        require_mem_config
        if require_mem_config is not None
        else (has_mem_config_section or has_sys_config_section)
    )
    if enforce_mem_cfg and custom_blocks_needing_heap:
        declared_heaps = parse_mem_config_heap_items(mem_config_lines)
        seen_missing: set[tuple[str, str]] = set()
        for blk_line, bname, btype in custom_blocks_needing_heap:
            key = (bname.lower(), btype)
            if key not in declared_heaps and key not in seen_missing:
                seen_missing.add(key)
                errors.append(
                    {
                        "line": blk_line,
                        "code": "E_MISSING_MEM_CONFIG_HEAP_ITEM",
                        "block_name": bname,
                        "block_type": btype,
                        "message": (
                            f"Custom {btype} code-block '{bname}' requires a heap item entry "
                            f"'\\t{bname}\\t{btype}\\t\\t0' inside #BEGIN MEM_CONFIG ... #END."
                        ),
                    }
                )

    # Validate element docs found in the file
    for doc_issue in validate_element_docs(doc_records):
        if doc_issue["severity"] == "error":
            errors.append(doc_issue)
        else:
            warnings.append(doc_issue)

    return {
        "valid": len(errors) == 0,
        "plc_model": plc_model,
        "cpu_model": plc_model,
        "mem_config_checked": bool(enforce_mem_cfg),
        "error_count": len(errors),
        "warning_count": len(warnings),
        "instruction_count": instruction_count,
        "rung_count": rung_count,
        "code_blocks": code_blocks_seen,
        "element_doc_count": len(doc_records),
        "errors": errors,
        "warnings": warnings,
    }


def build_instruction_snippet(
    *,
    plc_model: str = "BX-DM1E-18ED23-D",
    rungs: list[dict[str, Any]] | None = None,
    code_blocks: list[dict[str, Any]] | None = None,
    element_docs: list[dict[str, Any]] | None = None,
    include_code_block_delimiters: bool = False,
) -> dict[str, Any]:
    """Build and validate a Do-more .txt snippet for Tools -> Insert Instructions from File."""
    proj = DoMoreProjectExport(plc_model=plc_model)

    if code_blocks:
        include_code_block_delimiters = True
        for blk_spec in code_blocks:
            bname = str(blk_spec["name"])
            btype = str(blk_spec.get("block_type", "PROGRAM")).upper()
            start_d, end_d = BLOCK_TYPE_TO_DIRECTIVES.get(btype, ("$PRGRM", "$PGMEND"))
            blk_rungs = [
                Rung(
                    instructions=list(r.get("instructions", [])),
                    comment=r.get("comment"),
                )
                for r in blk_spec.get("rungs", [])
            ]
            proj.code_blocks.append(
                CodeBlock(
                    name=bname,
                    block_type=btype,
                    start_directive=start_d,
                    end_directive=end_d,
                    rungs=blk_rungs,
                )
            )
    elif rungs:
        blk_rungs = [
            Rung(
                instructions=list(r.get("instructions", [])),
                comment=r.get("comment"),
            )
            for r in rungs
        ]
        proj.code_blocks.append(
            CodeBlock(name="$Main", block_type="PROGRAM", rungs=blk_rungs)
        )

    if element_docs:
        for d in element_docs:
            proj.element_docs.append(
                ElementDocRecord(
                    element=str(d["element"]),
                    nickname=str(d.get("nickname", "")),
                    extra_info=str(d.get("extra_info", "")),
                    description=str(d.get("description", "")),
                    flags=d.get("flags"),
                )
            )

    text = serialize_project_export(
        proj,
        include_code_block_delimiters=include_code_block_delimiters,
        include_rung_annotations=False,
        include_sys_config=False,
        include_element_doc=bool(proj.element_docs),
    )
    validation = validate_mnemonics(text)
    return {
        "text": text,
        "validation": validation,
        "import_mode": "as_code_blocks" if include_code_block_delimiters else "as_rungs",
    }


def generate_element_doc_csv(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Generate and validate a Do-more Element Documentation CSV (File -> Import -> Element Doc)."""
    parsed = [
        ElementDocRecord(
            element=str(r["element"]),
            nickname=str(r.get("nickname", "")),
            extra_info=str(r.get("extra_info", "")),
            description=str(r.get("description", "")),
            flags=r.get("flags"),
        )
        for r in records
    ]
    issues = validate_element_docs(parsed)
    errors = [x for x in issues if x["severity"] == "error"]
    csv_lines = [rec.to_csv_line(include_flags=bool(rec.flags)) for rec in parsed]
    return {
        "valid": len(errors) == 0,
        "record_count": len(parsed),
        "issues": issues,
        "csv_text": "\r\n".join(csv_lines) + ("\r\n" if csv_lines else ""),
    }


def parse_element_doc_csv(csv_text: str) -> list[dict[str, Any]]:
    """Parse a Do-more Element Documentation CSV/TXT file into structured records."""
    records: list[dict[str, Any]] = []
    for line in csv_text.splitlines():
        rec = parse_element_doc_line(line)
        if rec is not None:
            records.append(rec.to_dict())
    return records


def escape_domore_string(text: str) -> str:
    """Escape a Python string using Do-more $-based escape sequences (DMD0188)."""
    out = text.replace("$", "$$").replace('"', '$"')
    out = out.replace("\r\n", "$N").replace("\n", "$L").replace("\r", "$R").replace("\t", "$T")
    return f'"{out}"'


def generate_memory_data_csv(ranges: list[dict[str, Any]]) -> dict[str, Any]:
    """Generate and validate a Do-more Import Memory Data CSV file (DMD0188).

    Each range dict: {"start_element": "D0", "values": [10, 20, 30]}
    Enforces Do-more bit byte-alignment/multiple-of-8 rules and numeric type rules.
    """
    errors: list[str] = []
    lines: list[str] = []

    for idx, rng in enumerate(ranges, start=1):
        start_elem = str(rng["start_element"]).strip()
        values = list(rng.get("values", []))
        if not values:
            errors.append(f"Range #{idx} ({start_elem}): values list is empty.")
            continue

        m = ELEMENT_ID_RE.match(start_elem)
        if not m:
            errors.append(f"Range #{idx}: invalid element '{start_elem}'.")
            continue
        prefix = m.group(1).upper()
        start_idx = int(m.group(2))
        if m.group(3) or m.group(4):
            errors.append(
                f"Range #{idx} ({start_elem}): casting operators and structures are NOT allowed in Import Memory Data."
            )
            continue

        meta = MEMORY_BLOCKS.get(prefix)
        if not meta:
            errors.append(f"Range #{idx}: unknown memory block prefix '{prefix}'.")
            continue

        btype = meta["type"]
        if btype.startswith("struct:"):
            errors.append(
                f"Range #{idx} ({start_elem}): structure ranges are NOT allowed in Import Memory Data."
            )
            continue

        if btype == "bit":
            if start_idx % 8 != 0:
                errors.append(
                    f"Range #{idx} ({start_elem}): bit ranges MUST start on a byte boundary (index % 8 == 0)."
                )
            if len(values) % 8 != 0:
                errors.append(
                    f"Range #{idx} ({start_elem}): bit ranges MUST have a multiple of 8 elements (got {len(values)})."
                )
            formatted_vals: list[str] = []
            for v in values:
                if v in (0, 1, False, True, "0", "1"):
                    formatted_vals.append("1" if v in (1, True, "1") else "0")
                else:
                    errors.append(f"Range #{idx} ({start_elem}): invalid bit value {v!r}.")
            lines.append(",".join([start_elem, *formatted_vals]))
        elif btype == "string":
            formatted_strs = [escape_domore_string(str(v)) for v in values]
            lines.append(",".join([start_elem, *formatted_strs]))
        elif btype == "real":
            formatted_nums: list[str] = []
            for v in values:
                try:
                    formatted_nums.append(str(float(v)))
                except (TypeError, ValueError):
                    errors.append(f"Range #{idx} ({start_elem}): invalid real value {v!r}.")
            lines.append(",".join([start_elem, *formatted_nums]))
        else:
            # Integer blocks (V, N, D, WX, WY, MHR, MIR, etc.)
            formatted_ints: list[str] = []
            for v in values:
                if isinstance(v, bool) or isinstance(v, float):
                    errors.append(
                        f"Range #{idx} ({start_elem}): integer block '{prefix}' cannot accept float/bool value {v!r}."
                    )
                else:
                    try:
                        formatted_ints.append(str(int(v)))
                    except (TypeError, ValueError):
                        errors.append(f"Range #{idx} ({start_elem}): invalid integer value {v!r}.")
            lines.append(",".join([start_elem, *formatted_ints]))

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "range_count": len(ranges),
        "csv_text": "\r\n".join(lines) + ("\r\n" if lines else ""),
    }
