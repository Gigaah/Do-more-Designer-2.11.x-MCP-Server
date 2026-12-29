"""Plane 1 File Engines: MXPRJ .dmd headers, Element Doc / C-more 2.11 / Memory CSV, .mdp, .eds & VirtualStore INI."""

from __future__ import annotations

import configparser
import csv
import io
import re
import struct
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import resolve_active_ini_path
from .dmd_export_ast import ElementDocRecord, parse_element_doc_line
from .safety import SafetyManager

MXPRJ_MAGIC = b"MXPRJ\x01\x01"


# ---------------------------------------------------------------------------
# 1. Binary .dmd MXPRJ Header Parser
# ---------------------------------------------------------------------------

def parse_dmd_header(dmd_path: str | Path) -> dict[str, Any]:
    """Parse PLCType, LinkName, Description, DMVersion from binary MXPRJ .dmd header without launching Designer."""
    p = Path(dmd_path)
    meta: dict[str, Any] = {
        "path": str(p),
        "name": p.name,
        "plc_type": None,
        "link_name": None,
        "dm_version": None,
        "description": "",
        "has_export_txt": p.with_name(f"{p.stem}_EXPORT_DMD.txt").is_file(),
        "has_cmore_csv": p.with_name(f"{p.stem}_EXPORT_CMORE.csv").is_file(),
        "modified_utc": datetime.fromtimestamp(p.stat().st_mtime, tz=UTC).isoformat() if p.is_file() else None,
    }
    if not p.is_file():
        return meta
    raw = p.read_bytes()[:512]
    if not raw.startswith(MXPRJ_MAGIC) or len(raw) < 17:
        return meta
    hdr_len = struct.unpack_from("<H", raw, 15)[0]
    hdr_text = raw[17 : 17 + hdr_len].decode("latin1", errors="replace")
    for line in hdr_text.splitlines():
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        kl = k.strip().lower()
        val = v.strip()
        if kl == "plctype":
            meta["plc_type"] = val
        elif kl == "linkname":
            meta["link_name"] = val
        elif kl == "description":
            meta["description"] = val
        elif kl == "dmversion":
            meta["dm_version"] = val
    return meta


def list_projects(
    directory: str | None = None,
    *,
    default_projects_dir: str = r"C:\Users\Public\Documents\Do-more\Designer2_11\Projects",
    include_examples: bool = False,
    include_backups: bool = False,
) -> dict[str, Any]:
    root = Path(directory or default_projects_dir)
    if not root.is_dir():
        return {"ok": True, "directory": str(root), "projects": []}

    dmd_files: list[Path] = sorted(root.glob("*.dmd"))
    if include_examples and (root / "Examples").is_dir():
        dmd_files.extend(sorted((root / "Examples").rglob("*.dmd")))
    if include_backups and (root / "Backup").is_dir():
        dmd_files.extend(sorted((root / "Backup").rglob("*.dmd")))

    return {
        "ok": True,
        "directory": str(root),
        "count": len(dmd_files),
        "projects": [parse_dmd_header(p) for p in dmd_files],
    }


# ---------------------------------------------------------------------------
# 2. Element Documentation CSV
# ---------------------------------------------------------------------------

def parse_element_doc_csv(csv_path: str) -> dict[str, Any]:
    p = Path(csv_path)
    if not p.is_file():
        return {"ok": False, "error": f"CSV not found: {p}"}
    records: list[dict[str, Any]] = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        rec = parse_element_doc_line(line)
        if rec is not None:
            records.append(rec.to_dict())
    return {"ok": True, "csv_path": str(p), "record_count": len(records), "parsed_records": records}


def generate_element_doc_csv(csv_path: str, records: list[dict[str, Any]]) -> dict[str, Any]:
    p = Path(csv_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    for r in records:
        rec = ElementDocRecord(
            element=str(r["element"]),
            nickname=str(r.get("nickname", "")),
            extra_info=str(r.get("extra_info", "")),
            description=str(r.get("description", "")),
            flags=r.get("flags", "FLAGS = REST_READONLY SPARK_DISABLED OPCUA_DISABLED"),
        )
        lines.append(rec.to_csv_line())
    p.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8", newline="")
    return {"ok": True, "csv_path": str(p), "record_count": len(lines)}


# ---------------------------------------------------------------------------
# 3. Memory Data CSV (2.11: Bit byte-aligned, Numeric, String, Shared-UDT)
# ---------------------------------------------------------------------------

BIT_BLOCK_RE = re.compile(r"^(X|Y|C|GX|GY|MC|MI|DLX|DLY|DLC)(\d+)$", re.IGNORECASE)


def generate_and_parse_memory_csv(
    action: str,
    csv_path: str,
    *,
    records: list[dict[str, Any]] | None = None,
    udt_schema: str | None = None,
) -> dict[str, Any]:
    p = Path(csv_path)
    act = action.strip().lower()
    errors: list[str] = []

    if act == "generate":
        p.parent.mkdir(parents=True, exist_ok=True)
        recs = records or []
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\r\n")
        if udt_schema:
            writer.writerow(["#UDT_SCHEMA", udt_schema])
        for idx, rec in enumerate(recs, start=1):
            el = str(rec.get("element", "")).strip()
            val = rec.get("value", 0)
            bm = BIT_BLOCK_RE.match(el)
            if bm and rec.get("count") and int(rec["count"]) % 8 != 0:
                errors.append(f"Record {idx} ({el}): Bit block count must be a multiple of 8 (got {rec['count']}).")
            if isinstance(val, list):
                writer.writerow([el, *val])
            else:
                writer.writerow([el, val])
        p.write_text(buf.getvalue(), encoding="utf-8", newline="")
        return {
            "ok": len(errors) == 0,
            "csv_path": str(p),
            "record_count": len(recs),
            "validation_errors": errors,
            "parsed_records": recs,
        }

    if act in ("parse", "validate"):
        if not p.is_file():
            return {"ok": False, "csv_path": str(p), "record_count": 0, "validation_errors": [f"File not found: {p}"], "parsed_records": []}
        parsed: list[dict[str, Any]] = []
        schema_seen: str | None = None
        with p.open("r", encoding="utf-8", errors="replace", newline="") as fh:
            reader = csv.reader(fh)
            for lno, row in enumerate(reader, start=1):
                if not row or not any(c.strip() for c in row):
                    continue
                if row[0].strip().startswith("//"):
                    continue
                if row[0].strip().upper() == "#UDT_SCHEMA":
                    schema_seen = row[1].strip() if len(row) > 1 else None
                    continue
                el = row[0].strip()
                vals = row[1:]
                bm = BIT_BLOCK_RE.match(el)
                if bm and len(vals) > 1 and len(vals) % 8 != 0:
                    errors.append(f"Line {lno} ({el}): Bit range has {len(vals)} values (must be multiple of 8).")
                parsed.append({"element": el, "values": vals})
        return {
            "ok": len(errors) == 0,
            "csv_path": str(p),
            "udt_schema": schema_seen,
            "record_count": len(parsed),
            "validation_errors": errors,
            "parsed_records": parsed,
        }

    return {"ok": False, "csv_path": str(p), "record_count": 0, "validation_errors": [f"Unsupported action: {action}"], "parsed_records": []}


# ---------------------------------------------------------------------------
# 4. .mdp Modbus Device Profiles
# ---------------------------------------------------------------------------

def manage_modbus_profiles(
    action: str,
    *,
    profiles_dir: str = r"C:\Users\Public\Documents\Do-more\Profiles",
    profile_name: str | None = None,
    profile_spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    root = Path(profiles_dir)
    act = action.strip().lower()

    if act == "list":
        files = sorted(root.glob("*.mdp")) if root.is_dir() else []
        return {
            "ok": True,
            "profiles": [{"name": f.stem, "file": f.name, "path": str(f)} for f in files],
            "parsed_profile": None,
            "file_path": None,
        }

    if act == "parse":
        if not profile_name:
            return {"ok": False, "error": "profile_name is required for parse"}
        p = Path(profile_name)
        if not p.is_file():
            p = root / (profile_name if profile_name.lower().endswith(".mdp") else f"{profile_name}.mdp")
        if not p.is_file():
            return {"ok": False, "error": f"Modbus profile not found: {p}"}
        sections: dict[str, dict[str, str]] = {}
        cur_sec = "Profile"
        for raw in p.read_text(encoding="latin1", errors="replace").splitlines():
            # Strip $ inline comments
            clean = raw.split("$", 1)[0].strip()
            if not clean:
                continue
            if clean.startswith("[") and clean.endswith("]"):
                cur_sec = clean[1:-1].strip()
                sections.setdefault(cur_sec, {})
            elif "=" in clean:
                k, v = clean.split("=", 1)
                sections.setdefault(cur_sec, {})[k.strip()] = v.strip().rstrip(";").strip().strip('"')
        return {"ok": True, "profiles": [], "parsed_profile": sections, "file_path": str(p)}

    if act in ("create", "generate_from_device"):
        spec = profile_spec or {}
        pname = profile_name or spec.get("name", "CustomDevice")
        p = Path(pname) if pname.lower().endswith(".mdp") and Path(pname).is_absolute() else (root / f"{pname}.mdp")
        p.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "[Profile]",
            f'\tName = "{spec.get("name", p.stem)}";',
            f'\tDescription = "{spec.get("description", "Generated by Do-more 2.11 MCP")}";',
            f'\tVersion = {spec.get("version", "1.1")};',
            f'\tReadInterval = {spec.get("read_interval", 100)};',
            f'\tWriteInterval = {spec.get("write_interval", 250)};',
            "",
        ]
        for idx, comm in enumerate(spec.get("comms", []), start=1):
            lines.append(f"[Comm{idx}]")
            lines.append(f'\tComm = {comm.get("fc", 3)},{comm.get("start_offset", 0)},{comm.get("count", 1)};')
            for fidx, fld in enumerate(comm.get("fields", []), start=1):
                lines.append(
                    f'\tField{fidx} = "{fld.get("dest", "")}",{fld.get("offset", 0)},'
                    f'{fld.get("word_swap", 0)},{fld.get("byte_swap", 0)},{fld.get("data_type", 0)},'
                    f'{fld.get("len", 1)},{fld.get("scale", 0)},"{fld.get("field_name", f"Field{fidx}")}";'
                )
            lines.append("")
        p.write_text("\r\n".join(lines), encoding="utf-8", newline="")
        return {"ok": True, "profiles": [], "parsed_profile": spec, "file_path": str(p)}

    return {"ok": False, "error": f"Unsupported action: {action}"}


# ---------------------------------------------------------------------------
# 5. ODVA .eds EtherNet/IP Repository
# ---------------------------------------------------------------------------

def manage_eds_repository(
    action: str,
    *,
    profiles_dir: str = r"C:\Users\Public\Documents\Do-more\Profiles",
    eds_path: str | None = None,
    vendor_filter: str | None = None,
) -> dict[str, Any]:
    eds_root = Path(profiles_dir) / "EDS"
    act = action.strip().lower()

    if act == "list":
        files: list[dict[str, str]] = []
        if eds_root.is_dir():
            for p in sorted(eds_root.rglob("*")):
                if p.is_file() and p.suffix.lower() == ".eds":
                    rel = p.relative_to(eds_root)
                    vendor = rel.parts[0] if len(rel.parts) > 1 else "Unknown"
                    if vendor_filter and vendor_filter.lower() not in vendor.lower():
                        continue
                    files.append({"file": p.name, "vendor": vendor, "path": str(p)})
        return {"ok": True, "eds_files": files, "parsed_device_info": None, "assemblies": [], "connections": []}

    if act == "parse_eds":
        if not eds_path or not Path(eds_path).is_file():
            return {"ok": False, "error": f"EDS file not found: {eds_path}"}
        txt = Path(eds_path).read_text(encoding="latin1", errors="replace")
        sec_map: dict[str, dict[str, str]] = {}
        cur = ""
        for raw in txt.splitlines():
            clean = raw.split("$", 1)[0].strip()
            if not clean:
                continue
            if clean.startswith("[") and clean.endswith("]"):
                cur = clean[1:-1].strip()
                sec_map.setdefault(cur, {})
            elif "=" in clean and cur:
                k, v = clean.split("=", 1)
                sec_map[cur][k.strip()] = v.strip().rstrip(";").strip().strip('"')
        assemblies = [{"key": k, "value": v} for k, v in sec_map.get("Assembly", {}).items()]
        connections = [{"key": k, "value": v} for k, v in sec_map.get("Connection Manager", {}).items()]
        return {
            "ok": True,
            "eds_files": [],
            "parsed_device_info": sec_map.get("Device", {}),
            "assemblies": assemblies,
            "connections": connections,
        }

    if act == "import_eds":
        if not eds_path or not Path(eds_path).is_file():
            return {"ok": False, "error": f"Source EDS not found: {eds_path}"}
        src = Path(eds_path)
        dst_dir = eds_root / (vendor_filter or "Imported")
        dst_dir.mkdir(parents=True, exist_ok=True)
        dst = dst_dir / src.name
        dst.write_bytes(src.read_bytes())
        return {"ok": True, "eds_files": [{"file": dst.name, "vendor": dst_dir.name, "path": str(dst)}], "parsed_device_info": None, "assemblies": [], "connections": []}

    return {"ok": False, "error": f"Unsupported action: {action}"}


# ---------------------------------------------------------------------------
# 6. VirtualStore-Aware DmDesigner2_11.INI Manager
# ---------------------------------------------------------------------------

def _patch_ini_lines(raw_text: str, section: str, key: str, value: str) -> str:
    """Line-level INI section/key patcher preserving untouched sections (e.g. [PROJECTS] MRU paths) and comments."""
    lines = raw_text.splitlines()
    sec_low = section.strip().lower()
    key_low = key.strip().lower()
    in_target_sec = False
    sec_found = False
    key_updated = False
    insert_idx = len(lines)

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_target_sec and not key_updated:
                insert_idx = idx
                while insert_idx > 0 and not lines[insert_idx - 1].strip():
                    insert_idx -= 1
                break
            cur_name = stripped[1:-1].strip().lower()
            in_target_sec = cur_name == sec_low
            if in_target_sec:
                sec_found = True
            continue

        if in_target_sec and stripped and not stripped.startswith((";", "#")) and "=" in line:
            k_part = line.split("=", 1)[0].strip()
            if k_part.lower() == key_low:
                lines[idx] = f"{key}={value}"
                key_updated = True
                break

    if sec_found and not key_updated:
        if in_target_sec:
            insert_idx = len(lines)
            while insert_idx > 0 and not lines[insert_idx - 1].strip():
                insert_idx -= 1
        lines.insert(insert_idx, f"{key}={value}")
    elif not sec_found:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"[{section}]")
        lines.append(f"{key}={value}")

    return "\r\n".join(lines) + "\r\n"


def manage_ini_file(
    action: str,
    *,
    safety: SafetyManager | None = None,
    ini_path_override: str | None = None,
    section: str | None = None,
    key: str | None = None,
    value: str | None = None,
) -> dict[str, Any]:
    ini_path = Path(ini_path_override) if ini_path_override else resolve_active_ini_path()[0]
    cp = configparser.ConfigParser(interpolation=None, strict=False, delimiters=("=",))
    cp.optionxform = str  # type: ignore[assignment]
    if ini_path.is_file():
        cp.read(ini_path, encoding="latin1")

    if action == "read_ini":
        if section and key:
            val = cp.get(section, key, fallback=None)
            return {"ok": True, "ini_path": str(ini_path), "backup_path": None, "before": val, "after": val, "restart_required": False}
        if section:
            data = dict(cp.items(section)) if cp.has_section(section) else {}
            return {"ok": True, "ini_path": str(ini_path), "backup_path": None, "before": data, "after": data, "restart_required": False}
        all_data = {s: dict(cp.items(s)) for s in cp.sections()}
        return {"ok": True, "ini_path": str(ini_path), "backup_path": None, "before": all_data, "after": all_data, "restart_required": False}

    if action == "set_ini":
        if not section or not key or value is None:
            return {"ok": False, "error": "section, key, and value are required for set_ini"}
        before = cp.get(section, key, fallback=None)
        backup = safety.backup_file(ini_path, reason="pre_ini_edit") if safety else None
        raw_existing = ini_path.read_text(encoding="latin1", errors="replace") if ini_path.is_file() else ""
        patched_text = _patch_ini_lines(raw_existing, section, key, str(value))
        ini_path.parent.mkdir(parents=True, exist_ok=True)
        ini_path.write_bytes(patched_text.encode("latin1", errors="replace"))
        return {
            "ok": True,
            "ini_path": str(ini_path),
            "backup_path": backup,
            "before": before,
            "after": str(value),
            "restart_required": True,
        }

    return {"ok": False, "error": f"Unsupported INI action: {action}"}
