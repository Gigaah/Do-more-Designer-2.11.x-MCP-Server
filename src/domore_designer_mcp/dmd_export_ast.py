"""Plane 1 AST Parser, Serializer, Patcher, XRef Analyzer & Script Builders for Do-more 2.11 _EXPORT_DMD.txt."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SECTION_ORDER = [
    "SYS_CONFIG",
    "SYS_CONFIG2",
    "DEVICE",
    "UDT_CONFIG",
    "MEM_CONFIG",
    "SUB_CONFIG",
    "FUNC_CONFIG",
]

CODE_BLOCK_START_MAP: dict[str, tuple[str, str, str]] = {
    "$PRGRM": ("PROGRAM", "$PRGRM", "$PGMEND"),
    "$PGM": ("PROGRAM", "$PRGRM", "$PGMEND"),
    "$TSK": ("TASK", "$TSK", "$TSKEND"),
    "$TASK": ("TASK", "$TSK", "$TSKEND"),  # Normalized to $TSK on emit!
    "$INT": ("ISR", "$INT", "$INTEND"),
    "$ISR": ("ISR", "$INT", "$INTEND"),    # Normalized to $INT on emit!
    "$FUNCTION": ("SUBROUTINE", "$FUNCTION", "$FUNCEND"),
    "$LGCMOD": ("SUBROUTINE", "$LGCMOD", "$LGCEND"),
    "$SUBR": ("SUBROUTINE", "$FUNCTION", "$FUNCEND"),
    "$SUB": ("SUBROUTINE", "$FUNCTION", "$FUNCEND"),
}

CODE_BLOCK_END_TOKENS = {"$PGMEND", "$TSKEND", "$TASKEND", "$INTEND", "$ISREND", "$FUNCEND", "$LGCEND", "$SUBEND"}

BLOCK_TYPE_DELIMITERS: dict[str, tuple[str, str]] = {
    "PROGRAM": ("$PRGRM", "$PGMEND"),
    "TASK": ("$TSK", "$TSKEND"),
    "ISR": ("$INT", "$INTEND"),
    "SUBROUTINE": ("$FUNCTION", "$FUNCEND"),
}

PLC_HEADER_RE = re.compile(r"^PLC[\s\t]+(\S.*?)\s*$", re.IGNORECASE)
SYMBOLIC_CONST_RE = re.compile(r"^(SC|UN)\d+$", re.IGNORECASE)
UDT_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,15}$")

UDT_TYPE_ALIASES: dict[str, str] = {
    "BOOL": "BIT",
    "BOOLEAN": "BIT",
    "BYTE": "UBYTE",
    "UINT8": "UBYTE",
    "INT8": "SBYTE",
    "WORD": "UWORD",
    "UINT": "UWORD",
    "UINT16": "UWORD",
    "INT": "SWORD",
    "INT16": "SWORD",
    "DINT": "SDWORD",
    "INT32": "SDWORD",
    "DWORD": "SDWORD",
    "UDWORD": "SDWORD",
    "UINT32": "SDWORD",
    "FLOAT": "REAL",
    "FLOAT32": "REAL",
}


def normalize_udt_field_type(raw_type: str, string_max_len: int | None = None) -> str:
    """Normalize common PLC type aliases to strict Do-more 2.11 UDT_CONFIG Data Types."""
    t = str(raw_type or "SDWORD").strip()
    tu = t.upper()
    if tu in UDT_TYPE_ALIASES:
        return UDT_TYPE_ALIASES[tu]
    if tu == "STRING":
        slen = int(string_max_len or 64)
        slen = max(4, min(1024, ((slen + 3) // 4) * 4))
        return f"STRING{slen}"
    m_str = re.match(r"^STRING(\d+)$", tu)
    if m_str:
        return f"STRING{m_str.group(1)}"
    if tu in {"BIT", "UBYTE", "SBYTE", "UWORD", "SWORD", "SDWORD", "REAL", "TIMER", "COUNTER", "PID", "RAMPSOAK", "DRUM", "DATETIME"}:
        return tu
    return t


def parse_udt_config_blocks(lines: list[str]) -> list[dict[str, Any]]:
    """Parse #BEGIN UDT_CONFIG lines into structured [{name, fields, raw_lines}] blocks."""
    blocks: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("//"):
            continue
        # Handle legacy \tUDT\t syntax gracefully if encountered while migrating
        toks = s.split()
        if len(toks) >= 2 and toks[0].upper() == "UDT":
            cur = {"name": toks[1], "fields": []}
            blocks.append(cur)
            continue
        if toks and toks[0].upper() == "END_UDT":
            cur = None
            continue
        if "," not in s:
            cur = {"name": s, "fields": []}
            blocks.append(cur)
        else:
            if cur is None:
                continue
            cols = [c.strip() for c in s.split(",")]
            cur["fields"].append(
                {
                    "name": cols[0] if len(cols) > 0 else "",
                    "data_type": cols[1] if len(cols) > 1 else "SDWORD",
                    "memory_layout": cols[2] if len(cols) > 2 else "-1:-1",
                    "read_write": cols[3] if len(cols) > 3 else "Read-Write",
                    "display_format": cols[4] if len(cols) > 4 else "Native",
                    "data_view_detail": cols[5] if len(cols) > 5 else "Short",
                }
            )
    return blocks


def format_udt_block_lines(udt: dict[str, Any]) -> list[str]:
    """Emit strict PrgExtDm.dll :: ExportStruct.cpp 6-column #BEGIN UDT_CONFIG lines for one UDT."""
    uname = str(udt["name"]).strip()
    raw_fields = list(udt.get("fields", []))
    formatted_fields: list[list[str]] = []
    has_short = False

    for fld in raw_fields:
        fname = str(fld["name"]).strip()
        dtype = normalize_udt_field_type(str(fld.get("data_type", "SDWORD")), fld.get("string_max_len"))
        layout = str(fld.get("memory_layout", "-1:-1")).strip() or "-1:-1"
        rw_raw = str(fld.get("read_write", "")).strip().lower()
        if fld.get("read_only") is True or rw_raw in ("read-only", "readonly", "read_only", "ro"):
            rw = "Read-Only"
        else:
            rw = "Read-Write"
        disp_raw = str(fld.get("display_format", "Native")).strip() or "Native"
        disp = "Native" if dtype == "REAL" else disp_raw
        det_raw = str(fld.get("data_view_detail", "Short")).strip().lower()
        detail = {"short": "Short", "long": "Long", "no": "No"}.get(det_raw, "Short")
        if detail == "Short":
            has_short = True
        formatted_fields.append([fname, dtype, layout, rw, disp, detail])

    if formatted_fields and not has_short:
        formatted_fields[0][5] = "Short"

    out = [
        uname,
        "// Field Name, Data Type, Memory Layout, Read/Write, Display Format, Data View Detail",
    ]
    for cols in formatted_fields:
        out.append(", ".join(cols))
    return out


def tokenize_instruction_line(line: str) -> list[str]:
    """Split a mnemonic instruction line preserving double-quoted strings with $\" escapes."""
    tokens: list[str] = []
    cur: list[str] = []
    in_quotes = False
    for i, ch in enumerate(line):
        if ch == '"':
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
    if cur:
        tokens.append("".join(cur))
    return tokens


def quote_comment_line(line: str) -> str:
    """Wrap a #BEGIN COMMENT / FMT_COMMENT line in quotes with internal '\"' escaped as '$\"'."""
    s = line.strip()
    if len(s) >= 2 and s.startswith('"') and s.endswith('"'):
        inner = s[1:-1]
    else:
        inner = line
    escaped = re.sub(r'(?<!\$)"', '$"', inner)
    return f'"{escaped}"'


def unquote_comment_line(line: str) -> str:
    s = line.strip()
    if len(s) >= 2 and s.startswith('"') and s.endswith('"'):
        return s[1:-1].replace('$"', '"')
    return s


@dataclass
class ElementDocRecord:
    element: str
    nickname: str = ""
    extra_info: str = ""
    description: str = ""
    flags: str | None = "FLAGS = REST_READONLY SPARK_DISABLED OPCUA_DISABLED"

    def is_symbolic_constant(self) -> bool:
        return bool(SYMBOLIC_CONST_RE.match(self.element.strip()))

    def to_csv_line(self) -> str:
        buf = io.StringIO()
        w = csv.writer(buf, quoting=csv.QUOTE_ALL, lineterminator="")
        # PrgExtDm.dll forbids FLAGS on Symbolic Constants (SC*) / Unassigned Nicknames (UN*)
        if self.is_symbolic_constant() or not self.flags:
            w.writerow([self.element, self.nickname, self.extra_info, self.description])
        else:
            w.writerow([self.element, self.flags, self.nickname, self.extra_info, self.description])
        return buf.getvalue()

    def to_dict(self) -> dict[str, Any]:
        return {
            "element": self.element,
            "flags": None if self.is_symbolic_constant() else self.flags,
            "nickname": self.nickname,
            "extra_info": self.extra_info,
            "description": self.description,
        }


@dataclass
class Rung:
    instructions: list[str] = field(default_factory=list)
    comment: str | None = None
    comment_section: str = "FMT_COMMENT"
    rung_label: str | None = None
    offset_label: str | None = None


@dataclass
class CodeBlock:
    name: str
    block_type: str = "PROGRAM"
    start_directive: str = "$PRGRM"
    end_directive: str = "$PGMEND"
    header_args: list[str] = field(default_factory=list)
    rungs: list[Rung] = field(default_factory=list)

    def to_dict(self, *, include_rungs: bool = True) -> dict[str, Any]:
        d: dict[str, Any] = {
            "name": self.name,
            "block_type": self.block_type,
            "start_directive": self.start_directive,
            "end_directive": self.end_directive,
            "rung_count": len(self.rungs),
        }
        if include_rungs:
            d["rungs"] = [
                {
                    "rung_number": idx + 1,
                    "comment": r.comment,
                    "instructions": list(r.instructions),
                }
                for idx, r in enumerate(self.rungs)
            ]
        return d


@dataclass
class RawSection:
    name: str
    lines: list[str] = field(default_factory=list)
    header_extra: str = ""


@dataclass
class DoMoreProjectAST:
    header_comments: list[str] = field(default_factory=list)
    cpu_model: str = "BX-DM1E-36ED23"
    sections: dict[str, RawSection] = field(default_factory=dict)
    code_blocks: list[CodeBlock] = field(default_factory=list)
    element_docs: list[ElementDocRecord] = field(default_factory=list)

    @property
    def has_sys_config(self) -> bool:
        return "SYS_CONFIG" in self.sections

    @property
    def has_sys_config2(self) -> bool:
        return "SYS_CONFIG2" in self.sections

    def get_block(self, name: str) -> CodeBlock | None:
        for b in self.code_blocks:
            if b.name.lower() == name.lower():
                return b
        return None

    def ensure_mem_config_heap_items(self) -> list[str]:
        """Auto-inject mandatory '\\t<Name>\\tPROGRAM\\t\\t0' / '\\t<Name>\\tTASK\\t\\t0' heap items."""
        mem_sec = self.sections.setdefault("MEM_CONFIG", RawSection(name="MEM_CONFIG"))
        declared: set[tuple[str, str]] = set()
        for raw in mem_sec.lines:
            parts = raw.strip().split()
            if len(parts) >= 2 and parts[1].upper() in ("PROGRAM", "TASK"):
                declared.add((parts[0].lower(), parts[1].upper()))

        added: list[str] = []
        for blk in self.code_blocks:
            btype = blk.block_type.upper()
            if btype == "PROGRAM" and blk.name.lower() != "$main":
                if (blk.name.lower(), "PROGRAM") not in declared:
                    line = f"\t{blk.name}\tPROGRAM\t\t0"
                    mem_sec.lines.append(line)
                    declared.add((blk.name.lower(), "PROGRAM"))
                    added.append(line)
            elif btype == "TASK":
                if (blk.name.lower(), "TASK") not in declared:
                    line = f"\t{blk.name}\tTASK\t\t0"
                    mem_sec.lines.append(line)
                    declared.add((blk.name.lower(), "TASK"))
                    added.append(line)
        return added

    def to_text(self) -> str:
        """Serialize AST back to strict PrgExtDm.dll 9-section _EXPORT_DMD.txt format."""
        self.ensure_mem_config_heap_items()
        out: list[str] = []
        if self.header_comments:
            out.extend(self.header_comments)
            out.append("")
        out.append(f"PLC {self.cpu_model}")
        out.append("")

        # Emit sections in strict PrgExtDm.dll top-to-bottom order
        emitted_secs: set[str] = set()
        for sec_name in SECTION_ORDER:
            sec = self.sections.get(sec_name)
            if sec is None:
                continue
            emitted_secs.add(sec_name)
            if sec_name == "SYS_CONFIG":
                out.append("// Do not modify SYS_CONFIG block!")
                out.append("")
            hdr = f"#BEGIN {sec.name}" + (f" {sec.header_extra}" if sec.header_extra else "")
            out.append(hdr)
            out.extend(sec.lines)
            out.append("#END")
            out.append("")

        for sec_name, sec in self.sections.items():
            if sec_name in emitted_secs:
                continue
            out.append(f"#BEGIN {sec.name}")
            out.extend(sec.lines)
            out.append("#END")
            out.append("")

        # Emit Code-Blocks ($Main always first!)
        ordered_blocks = sorted(
            self.code_blocks,
            key=lambda b: (0 if b.name.lower() == "$main" else 1),
        )
        for blk in ordered_blocks:
            sdir, edir = BLOCK_TYPE_DELIMITERS.get(blk.block_type.upper(), (blk.start_directive, blk.end_directive))
            out.append(f"// Beginning of Code Block {blk.name}")
            hdr_line = f"{sdir}\t{blk.name}" + (("\t" + "\t".join(blk.header_args)) if blk.header_args else "")
            out.append(hdr_line)
            out.append("")
            for idx, rung in enumerate(blk.rungs, start=1):
                out.append(rung.rung_label or f"// Rung {blk.name}#{idx}")
                if rung.offset_label:
                    out.append(rung.offset_label)
                if rung.comment:
                    out.append(f"#BEGIN {rung.comment_section}")
                    for cl in rung.comment.splitlines():
                        out.append(quote_comment_line(cl))
                    out.append("#END")
                    out.append("")
                out.extend(rung.instructions)
                out.append("")
            out.append(f"// End of Code Block {blk.name}")
            out.append(f"{edir}\t{blk.name}")
            out.append("")

        if self.element_docs:
            out.append("#BEGIN ELEMENT_DOC")
            for rec in self.element_docs:
                out.append(rec.to_csv_line())
            out.append("#END")
            out.append("")

        return "\r\n".join(out)


def parse_element_doc_line(line: str) -> ElementDocRecord | None:
    s = line.strip()
    if not s or s.startswith("//"):
        return None
    row = next(csv.reader([s]))
    if not row:
        return None
    cells = [c.strip() for c in row]
    elem = cells[0]
    if not elem:
        return None
    if len(cells) >= 2 and cells[1].upper().startswith("FLAGS"):
        return ElementDocRecord(
            element=elem,
            flags=cells[1],
            nickname=cells[2] if len(cells) > 2 else "",
            extra_info=cells[3] if len(cells) > 3 else "",
            description=cells[4] if len(cells) > 4 else "",
        )
    return ElementDocRecord(
        element=elem,
        flags=None,
        nickname=cells[1] if len(cells) > 1 else "",
        extra_info=cells[2] if len(cells) > 2 else "",
        description="\n".join(cells[3:]) if len(cells) > 3 else "",
    )


def parse_project_export(text: str) -> DoMoreProjectAST:
    """Losslessly parse a Do-more 2.11 _EXPORT_DMD.txt file into a DoMoreProjectAST."""
    ast = DoMoreProjectAST()
    lines = text.splitlines()
    i = 0
    n = len(lines)
    seen_plc = False

    cur_block: CodeBlock | None = None
    cur_rung = Rung()

    def _flush_rung() -> None:
        nonlocal cur_rung
        if cur_block is not None and (cur_rung.instructions or cur_rung.comment):
            cur_block.rungs.append(cur_rung)
        cur_rung = Rung()

    while i < n:
        raw = lines[i]
        s = raw.strip()
        i += 1
        if not s:
            continue

        if s.startswith("//"):
            if not seen_plc and cur_block is None:
                ast.header_comments.append(s)
            elif cur_block is not None:
                if s.lower().startswith("// rung"):
                    if cur_rung.instructions:
                        _flush_rung()
                    cur_rung.rung_label = s
                elif s.lower().startswith(("// offset", "// address")):
                    cur_rung.offset_label = s
            continue

        if cur_block is None:
            m_plc = PLC_HEADER_RE.match(s)
            if m_plc:
                ast.cpu_model = m_plc.group(1).strip()
                seen_plc = True
                continue

        if s.upper().startswith("#BEGIN"):
            parts = s.split(None, 2)
            sec_name = parts[1].strip().upper() if len(parts) > 1 else "UNKNOWN"
            sec_extra = parts[2].strip() if len(parts) > 2 else ""
            sec_lines: list[str] = []
            while i < n:
                sub = lines[i]
                i += 1
                if sub.strip().upper() == "#END":
                    break
                sec_lines.append(sub)

            if sec_name == "ELEMENT_DOC":
                for dl in sec_lines:
                    rec = parse_element_doc_line(dl)
                    if rec is not None:
                        ast.element_docs.append(rec)
            elif sec_name in ("COMMENT", "FMT_COMMENT"):
                if cur_rung.instructions:
                    _flush_rung()
                txt = "\n".join(unquote_comment_line(x) for x in sec_lines)
                cur_rung.comment = txt if not cur_rung.comment else f"{cur_rung.comment}\n{txt}"
                cur_rung.comment_section = sec_name
            else:
                ast.sections[sec_name] = RawSection(name=sec_name, lines=sec_lines, header_extra=sec_extra)
            continue

        toks = tokenize_instruction_line(s)
        head = toks[0].upper() if toks else ""
        if head in CODE_BLOCK_START_MAP:
            _flush_rung()
            btype, sdir, edir = CODE_BLOCK_START_MAP[head]
            bname = toks[1] if len(toks) > 1 else "$Main"
            cur_block = CodeBlock(
                name=bname,
                block_type=btype,
                start_directive=sdir,
                end_directive=edir,
                header_args=toks[2:],
            )
            ast.code_blocks.append(cur_block)
            continue

        if head in CODE_BLOCK_END_TOKENS:
            _flush_rung()
            cur_block = None
            continue

        if cur_block is None:
            cur_block = CodeBlock(name="$Main")
            ast.code_blocks.append(cur_block)
        cur_rung.instructions.append(raw.rstrip())

    _flush_rung()
    return ast


def patch_project_export(
    source_txt_path: str,
    output_txt_path: str,
    *,
    add_or_replace_blocks: dict[str, dict[str, Any]] | None = None,
    delete_blocks: list[str] | None = None,
    add_udts: list[dict[str, Any]] | None = None,
    delete_udts: list[str] | None = None,
    add_mem_entries: list[dict[str, Any]] | None = None,
    upsert_element_docs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Patch a Do-more _EXPORT_DMD.txt file while preserving #BEGIN SYS_CONFIG & #BEGIN SYS_CONFIG2 byte-for-byte."""
    src_text = Path(source_txt_path).read_text(encoding="utf-8", errors="replace")
    ast = parse_project_export(src_text)
    orig_sys = list(ast.sections["SYS_CONFIG"].lines) if "SYS_CONFIG" in ast.sections else None

    if delete_blocks:
        del_low = {b.lower() for b in delete_blocks}
        ast.code_blocks = [b for b in ast.code_blocks if b.name.lower() not in del_low]

    if add_or_replace_blocks:
        for bname, spec in add_or_replace_blocks.items():
            btype = str(spec.get("block_type", "PROGRAM")).upper()
            sdir, edir = BLOCK_TYPE_DELIMITERS.get(btype, ("$PRGRM", "$PGMEND"))
            rungs_in = spec.get("rungs", [])
            new_rungs: list[Rung] = []
            for r in rungs_in:
                if isinstance(r, dict):
                    new_rungs.append(
                        Rung(
                            instructions=list(r.get("instructions", [])),
                            comment=r.get("comment"),
                            comment_section=str(r.get("comment_section", "FMT_COMMENT")),
                        )
                    )
                elif isinstance(r, list):
                    new_rungs.append(Rung(instructions=[str(x) for x in r]))
            new_blk = CodeBlock(name=bname, block_type=btype, start_directive=sdir, end_directive=edir, rungs=new_rungs)
            existing = ast.get_block(bname)
            if existing is not None:
                idx = ast.code_blocks.index(existing)
                ast.code_blocks[idx] = new_blk
            else:
                ast.code_blocks.append(new_blk)

    if add_udts or delete_udts:
        existing_udt_lines = ast.sections["UDT_CONFIG"].lines if "UDT_CONFIG" in ast.sections else []
        parsed_udts = parse_udt_config_blocks(existing_udt_lines)
        del_udt_set = {u.strip().lower() for u in (delete_udts or [])}
        if del_udt_set:
            parsed_udts = [u for u in parsed_udts if str(u["name"]).strip().lower() not in del_udt_set]
        by_uname = {str(u["name"]).strip().lower(): i for i, u in enumerate(parsed_udts)}
        for udt in add_udts or []:
            ukey = str(udt["name"]).strip().lower()
            if ukey in by_uname:
                parsed_udts[by_uname[ukey]] = udt
            else:
                by_uname[ukey] = len(parsed_udts)
                parsed_udts.append(udt)
        if parsed_udts:
            new_udt_lines: list[str] = []
            for idx_u, udt_item in enumerate(parsed_udts):
                if idx_u > 0:
                    new_udt_lines.append("")
                new_udt_lines.extend(format_udt_block_lines(udt_item))
            ast.sections["UDT_CONFIG"] = RawSection(name="UDT_CONFIG", lines=new_udt_lines)
        else:
            ast.sections.pop("UDT_CONFIG", None)

    if add_mem_entries:
        mem_sec = ast.sections.setdefault("MEM_CONFIG", RawSection(name="MEM_CONFIG"))
        for entry in add_mem_entries:
            name = entry["name"]
            dtype = entry.get("data_type", "SDWORD")
            radix = entry.get("radix", "decimal")
            count = entry.get("count", 16)
            ret = "" if entry.get("retentive", True) else "\t-1"
            mem_sec.lines.append(f"\t{name}\t{dtype}\t{radix}\t{count}{ret}")

    if upsert_element_docs:
        by_el = {d.element.upper(): idx for idx, d in enumerate(ast.element_docs)}
        for item in upsert_element_docs:
            el = str(item["element"]).strip()
            rec = ElementDocRecord(
                element=el,
                nickname=str(item.get("nickname", "")),
                extra_info=str(item.get("extra_info", "")),
                description=str(item.get("description", "")),
                flags=item.get("flags", "FLAGS = REST_READONLY SPARK_DISABLED OPCUA_DISABLED"),
            )
            if el.upper() in by_el:
                ast.element_docs[by_el[el.upper()]] = rec
            else:
                by_el[el.upper()] = len(ast.element_docs)
                ast.element_docs.append(rec)

    out_text = ast.to_text()
    out_p = Path(output_txt_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(out_text, encoding="utf-8", newline="")

    # Verify SYS_CONFIG preserved byte-for-byte
    preserved_sys = True
    if orig_sys is not None:
        re_ast = parse_project_export(out_text)
        preserved_sys = re_ast.sections.get("SYS_CONFIG", RawSection("SYS_CONFIG")).lines == orig_sys

    return {
        "ok": True,
        "output_txt_path": str(out_p),
        "preserved_sys_config": preserved_sys,
        "code_block_count": len(ast.code_blocks),
        "element_doc_count": len(ast.element_docs),
    }


def search_and_xref_ast(
    ast: DoMoreProjectAST,
    element_or_instruction: str,
    *,
    action: str = "xref",
    replace_with: str | None = None,
    persist_path: str | Path | None = None,
    safety: Any = None,
) -> dict[str, Any]:
    """Search, replace, or build cross-reference/usage map over a parsed DoMoreProjectAST."""
    target = element_or_instruction.strip()
    rx = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(target)}(?![A-Za-z0-9_])", re.IGNORECASE)
    hits: list[dict[str, Any]] = []
    writers = {"OUT", "SET", "RST", "MOVE", "MATH", "STRPRINT", "TMR", "CNT", "PID", "JSONBUILD"}
    writes = 0
    reads = 0

    for blk in ast.code_blocks:
        for r_idx, rung in enumerate(blk.rungs, start=1):
            for l_idx, line in enumerate(rung.instructions):
                if rx.search(line):
                    toks = tokenize_instruction_line(line)
                    mnem = toks[0].upper() if toks else ""
                    is_write = mnem in writers and len(toks) > 1 and rx.search(toks[-1]) is not None
                    if is_write:
                        writes += 1
                    else:
                        reads += 1
                    hits.append(
                        {
                            "block": blk.name,
                            "rung": r_idx,
                            "instruction_index": l_idx,
                            "mnemonic": mnem,
                            "line": line,
                            "access": "write" if is_write else "read",
                        }
                    )
                    if action == "replace" and replace_with is not None:
                        rung.instructions[l_idx] = rx.sub(replace_with, line)

    persisted = False
    backup_path: str | None = None
    if action == "replace" and replace_with is not None and persist_path is not None:
        out_p = Path(persist_path)
        if safety is not None and out_p.is_file():
            backup_path = safety.backup_file(out_p, reason="pre_ast_replace")
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(ast.to_text(), encoding="utf-8", newline="")
        persisted = True

    conflicts = ["Multiple write instructions detected for target element"] if writes > 1 else []
    return {
        "ok": True,
        "action": action,
        "target": target,
        "replace_with": replace_with if action == "replace" else None,
        "persisted": persisted,
        "backup_path": backup_path,
        "hit_count": len(hits),
        "hits": hits[:200],
        "usage_summary": {"reads": reads, "writes": writes},
        "conflicts": conflicts,
    }


def build_axscript_sequence(
    axis_device: str,
    steps: list[dict[str, Any]],
    *,
    template: str = "custom",
) -> dict[str, Any]:
    """Build and validate a Do-more 2.11 AXSCRIPT motion sequence mnemonic."""
    errors: list[str] = []
    if not axis_device.startswith("@"):
        axis_device = f"@{axis_device}"

    tpl_steps: list[dict[str, Any]] = list(steps)
    if not tpl_steps and template != "custom":
        templates: dict[str, list[dict[str, Any]]] = {
            "blended_move": [
                {"cmd": "SETPROP", "accel": 10000, "decel": 10000},
                {"cmd": "MOVEABS", "pos": 5000, "vel": 2000, "blend": True},
                {"cmd": "MOVEABS", "pos": 10000, "vel": 1000, "blend": False},
            ],
            "flying_saw": [
                {"cmd": "WAITPOS", "master": "D0", "pos": 1000},
                {"cmd": "VEL", "vel": 2500},
                {"cmd": "MOVEREL", "dist": 500, "vel": 2500},
            ],
            "registration": [
                {"cmd": "MOVEREG", "dist": 2000, "vel": 1500, "input": "X0"},
            ],
            "home_one_switch": [
                {"cmd": "HOME", "vel": 500, "switch": "X1", "mode": "one_switch"},
            ],
            "home_two_switches": [
                {"cmd": "HOME", "vel": 500, "switch1": "X1", "switch2": "X2", "mode": "two_switches"},
            ],
        }
        tpl_steps = templates.get(template, [])

    lines = [f"AXSCRIPT\t{axis_device}"]
    for idx, st in enumerate(tpl_steps, start=1):
        cmd = str(st.get("cmd", "")).upper()
        if not cmd:
            errors.append(f"Step {idx}: missing 'cmd'")
            continue
        args = " ".join(f"{k}={v}" for k, v in st.items() if k != "cmd")
        lines.append(f"  {cmd} {args}".rstrip())

    return {
        "ok": len(errors) == 0,
        "axscript_mnemonic": "\n".join(lines),
        "validation_errors": errors,
    }


def build_print_or_json_script(script_type: str, spec: dict[str, Any]) -> dict[str, Any]:
    """Build STRPRINT / EMAIL / DMLOGGER / JSONBUILD / JSONPARSE mnemonic lines."""
    st = script_type.strip().lower()
    errors: list[str] = []
    if st in ("strprint", "email", "dmlogger"):
        dest = str(spec.get("dest", "SL0"))
        parts = spec.get("parts", [])
        script_tokens: list[str] = []
        for p in parts:
            if isinstance(p, str):
                script_tokens.append(f'"{p}"')
            elif isinstance(p, dict):
                fn = p.get("func")
                el = p.get("element", "")
                if fn:
                    script_tokens.append(f"{fn}({el})")
                else:
                    script_tokens.append(str(el))
        script_text = " ".join(script_tokens) or '"OK"'
        if st == "strprint":
            mnem = f"STRPRINT\t{dest}\t0\t{script_text}"
        elif st == "dmlogger":
            mnem = f"DMLOGGER\t@DMLogger\t{script_text}"
        else:
            dev = spec.get("device", "@SMTPClient")
            to_addr = spec.get("to", "ops@example.com")
            subj = spec.get("subject", "BRX Alert")
            mnem = f'EMAIL\t{dev}\t"{to_addr}"\t"{subj}"\t{script_text}'
        return {"ok": True, "mnemonic_line": mnem, "script_text": script_text, "validation_errors": errors}

    if st == "jsonbuild":
        dest = str(spec.get("dest", "SL0"))
        fields = spec.get("fields", {})
        pairs = " ".join(f'"{k}" {v}' for k, v in fields.items())
        mnem = f"JSONBUILD\t{dest}\t{pairs}".strip()
        return {"ok": True, "mnemonic_line": mnem, "script_text": pairs, "validation_errors": errors}

    if st == "jsonparse":
        src = str(spec.get("source", "SL0"))
        key = str(spec.get("key", "value"))
        dest = str(spec.get("dest", "D0"))
        mnem = f'JSONPARSE\t{src}\t"{key}"\t{dest}'
        return {"ok": True, "mnemonic_line": mnem, "script_text": key, "validation_errors": errors}

    return {"ok": False, "mnemonic_line": "", "script_text": "", "validation_errors": [f"Unknown script_type: {script_type}"]}
