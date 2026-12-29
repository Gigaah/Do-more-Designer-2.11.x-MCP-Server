"""Knowledge Base loader and deterministic BRX I/O mapping & power budget engine."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

KB_DIR = Path(__file__).resolve().parent / "kb"


@lru_cache(maxsize=16)
def load_kb(filename: str) -> dict[str, Any]:
    """Load one of the 7 JSON Knowledge Bases from src/domore_designer_mcp/kb/."""
    path = KB_DIR / filename
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def get_hardware_kb() -> dict[str, Any]:
    return load_kb("brx_hardware_kb.json")


def get_instructions_kb() -> dict[str, Any]:
    return load_kb("instructions_kb.json")


def get_compiler_rules_kb() -> dict[str, Any]:
    return load_kb("compiler_rules_kb.json")


def get_system_nicknames_kb() -> dict[str, Any]:
    return load_kb("system_nicknames_kb.json")


def get_program_check_rules_kb() -> dict[str, Any]:
    return load_kb("program_check_rules_kb.json")


def get_win32_resource_map_kb() -> dict[str, Any]:
    return load_kb("win32_resource_map_kb.json")


def get_profiles_and_csv_kb() -> dict[str, Any]:
    return load_kb("profiles_and_csv_kb.json")


def lookup_brx_hardware(
    *,
    query: str | None = None,
    category: str = "all",
    check_rack_power_budget: list[str] | None = None,
) -> dict[str, Any]:
    """Search the 146+ BX-* hardware catalog and optionally compute 24VDC rack power budget."""
    kb = get_hardware_kb()
    models: dict[str, dict[str, Any]] = kb.get("models", {})
    cat_norm = (category or "all").strip().lower()
    q_norm = (query or "").strip().lower()

    matches: list[dict[str, Any]] = []
    for part, info in models.items():
        if cat_norm != "all" and info.get("category", "").lower() != cat_norm:
            continue
        if q_norm:
            blob = f"{part} {info.get('category', '')} {info.get('description', '')}".lower()
            if q_norm not in blob:
                continue
        matches.append(info)

    budget: dict[str, Any] | None = None
    if check_rack_power_budget:
        total_ma = 0
        breakdown: list[dict[str, Any]] = []
        unknown: list[str] = []
        for mod in check_rack_power_budget:
            key = mod.strip().upper()
            info = models.get(key)
            if not info:
                unknown.append(key)
                continue
            ma = int(info.get("power_24vdc_ma", 0))
            total_ma += ma
            breakdown.append({"part_number": key, "power_24vdc_ma": ma})
        budget = {
            "modules": breakdown,
            "unknown_modules": unknown,
            "total_24vdc_ma": total_ma,
            "within_standard_300ma_bus": total_ma <= 300,
            "within_high_power_1200ma_bus": total_ma <= 1200,
        }

    return {
        "ok": True,
        "total_catalog_models": len(models),
        "match_count": len(matches),
        "matches": matches[:100],
        "power_budget_summary": budget,
    }


def lookup_instruction_set(
    query: str,
    *,
    category: str | None = None,
    cpu_filter: str = "BRX",
) -> dict[str, Any]:
    """Search the Do-more 2.11.2 instruction catalog."""
    kb = get_instructions_kb()
    q_norm = (query or "").strip().lower()
    cat_norm = (category or "").strip().lower()
    cpu_norm = (cpu_filter or "BRX").strip().upper()

    matches: list[dict[str, Any]] = []
    for inst in kb.get("instructions", []):
        if cat_norm and cat_norm not in inst.get("category", "").lower():
            continue
        if cpu_norm == "DM-SIM" and not inst.get("supports_sim", True):
            continue
        if q_norm:
            blob = f"{inst.get('mnemonic', '')} {inst.get('title', '')} {inst.get('category', '')} {inst.get('notes', '')}".lower()
            if q_norm not in blob:
                continue
        matches.append(inst)

    return {
        "ok": True,
        "query": query,
        "match_count": len(matches),
        "matches": matches[:60],
    }


def _fmt_range(prefix: str, start: int, count: int) -> str | None:
    if count <= 0:
        return None
    if count == 1:
        return f"{prefix}{start}"
    return f"{prefix}{start}..{prefix}{start + count - 1}"


def compute_brx_io_mappings(
    cpu_model: str,
    rack_modules: list[str] | None = None,
    manual_overrides: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Deterministically compute exact BRX Local Base X/Y/WX/WY/RX/RY I/O address mappings."""
    kb = get_hardware_kb()
    models: dict[str, dict[str, Any]] = kb.get("models", {})
    cpu_key = (cpu_model or "BX-DM1E-36ED23").strip().upper()
    cpu_info = models.get(cpu_key)

    if cpu_info is None:
        # Infer from part number pattern
        if "36" in cpu_key:
            cpu_info = {"x_bits": 24, "x_used": 20, "y_bits": 16, "y_used": 16, "wx_words": 4, "wy_words": 2, "onboard_reserved_x_bits": 4}
        elif "18" in cpu_key:
            cpu_info = {"x_bits": 16, "x_used": 10, "y_bits": 8, "y_used": 8, "wx_words": 1, "wy_words": 1, "onboard_reserved_x_bits": 0}
        elif "10" in cpu_key:
            cpu_info = {"x_bits": 8, "x_used": 6, "y_bits": 8, "y_used": 4, "wx_words": 1, "wy_words": 0, "onboard_reserved_x_bits": 0}
        else:
            cpu_info = {"x_bits": 0, "x_used": 0, "y_bits": 0, "y_used": 0, "wx_words": 0, "wy_words": 0, "onboard_reserved_x_bits": 0}

    overrides_by_slot = {int(o["slot"]): o for o in (manual_overrides or []) if "slot" in o}

    next_x = 0
    next_y = 0
    next_wx = 0
    next_wy = 0
    mappings: list[dict[str, Any]] = []

    # Slot 0: CPU onboard I/O
    cx_stride = int(cpu_info.get("x_bits", 0))
    cx_used = int(cpu_info.get("x_used", cx_stride))
    cy_stride = int(cpu_info.get("y_bits", 0))
    cy_used = int(cpu_info.get("y_used", cy_stride))
    cwx = int(cpu_info.get("wx_words", 0))
    cwy = int(cpu_info.get("wy_words", 0))
    res_x = int(cpu_info.get("onboard_reserved_x_bits", 0))

    cpu_notes = ""
    if res_x > 0:
        cpu_notes = f"X20..X23 reserved onboard analog status bits -> Expansion Slot 1 starts at X{cx_stride}"

    mappings.append(
        {
            "slot": 0,
            "module": cpu_key,
            "x_range": _fmt_range("X", 0, cx_used),
            "y_range": _fmt_range("Y", 0, cy_used),
            "wx_range": _fmt_range("WX", 0, cwx),
            "wy_range": _fmt_range("WY", 0, cwy),
            "rx_range": _fmt_range("RX", 0, cwx),
            "ry_range": _fmt_range("RY", 0, cwy),
            "notes": cpu_notes,
        }
    )
    next_x += cx_stride
    next_y += cy_stride
    next_wx += cwx
    next_wy += cwy

    # Expansion Slots 1..N
    for idx, raw_mod in enumerate(rack_modules or [], start=1):
        mod_key = raw_mod.strip().upper()
        info = models.get(mod_key, {"x_bits": 0, "x_used": 0, "y_bits": 0, "y_used": 0, "wx_words": 0, "wy_words": 0})
        ov = overrides_by_slot.get(idx, {})

        xs = int(ov.get("x_start", next_x))
        ys = int(ov.get("y_start", next_y))
        wxs = int(ov.get("wx_start", next_wx))
        wys = int(ov.get("wy_start", next_wy))

        xb = int(info.get("x_bits", 0))
        xu = int(info.get("x_used", xb)) or xb
        yb = int(info.get("y_bits", 0))
        yu = int(info.get("y_used", yb)) or yb
        wx = int(info.get("wx_words", 0))
        wy = int(info.get("wy_words", 0))

        notes = ""
        if xb > xu:
            notes = f"{xu}-pt input with {xb}-bit stride (X{xs + xu}..X{xs + xb - 1} unused)"
        elif yb > yu:
            notes = f"{yu}-pt output with {yb}-bit stride (Y{ys + yu}..Y{ys + yb - 1} unused)"

        mappings.append(
            {
                "slot": idx,
                "module": mod_key,
                "x_range": _fmt_range("X", xs, xu) if xb > 0 else None,
                "y_range": _fmt_range("Y", ys, yu) if yb > 0 else None,
                "wx_range": _fmt_range("WX", wxs, wx),
                "wy_range": _fmt_range("WY", wys, wy),
                "rx_range": _fmt_range("RX", wxs, wx),
                "ry_range": _fmt_range("RY", wys, wy),
                "notes": notes,
            }
        )
        next_x = max(next_x, xs + xb)
        next_y = max(next_y, ys + yb)
        next_wx = max(next_wx, wxs + wx)
        next_wy = max(next_wy, wys + wy)

    return {
        "ok": True,
        "cpu_model": cpu_key,
        "mappings": mappings,
        "next_free": {"X": next_x, "Y": next_y, "WX": next_wx, "WY": next_wy},
    }
