"""Reader and comment-preserving editor for Do-more Designer INI files (e.g. DmDesigner2_11.ini)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


class DmDesignerIni:
    """Comment-preserving parser/editor for DmDesigner2_11.ini / DmDesigner.ini.

    Do-more Designer uses standard Windows INI format with semicolon (`;`) comments
    and sometimes commented-out feature toggles like `;UDPPortNumEnable=1` under
    `[DevEther.Dll]` or `;DataViewInterval=75` under `[SETUP]`.
    """

    SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
    KV_RE = re.compile(r"^\s*(;?)\s*([^=;\s][^=]*?)\s*=\s*(.*?)\s*$")

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def read_sections(self) -> dict[str, dict[str, Any]]:
        """Parse all sections, distinguishing active vs commented-out keys."""
        if not self.path.is_file():
            raise FileNotFoundError(f"Do-more Designer INI file not found: {self.path}")

        sections: dict[str, dict[str, Any]] = {}
        current_section = "__GLOBAL__"
        sections[current_section] = {"active": {}, "commented": {}}

        text = self.path.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            sec_m = self.SECTION_RE.match(line)
            if sec_m:
                current_section = sec_m.group(1).strip()
                sections.setdefault(current_section, {"active": {}, "commented": {}})
                continue
            kv_m = self.KV_RE.match(line)
            if kv_m:
                is_commented = kv_m.group(1) == ";"
                key = kv_m.group(2).strip()
                val = kv_m.group(3).strip()
                bucket = "commented" if is_commented else "active"
                sections[current_section][bucket][key] = val
        return sections

    def get(self, section: str, key: str, default: str | None = None) -> str | None:
        """Get an active key value (case-insensitive section and key lookup)."""
        sections = self.read_sections()
        for sec_name, data in sections.items():
            if sec_name.lower() == section.lower():
                for k, v in data["active"].items():
                    if k.lower() == key.lower():
                        return str(v)
        return default

    def set(self, section: str, key: str, value: str, *, uncomment: bool = True) -> None:
        """Set or update a key inside a section, preserving all unrelated lines & comments."""
        lines: list[str] = []
        if self.path.is_file():
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()

        out: list[str] = []
        in_target_section = False
        section_found = False
        key_written = False
        target_sec_lower = section.lower()
        target_key_lower = key.lower()

        for line in lines:
            sec_m = self.SECTION_RE.match(line)
            if sec_m:
                if in_target_section and not key_written:
                    out.append(f"{key}={value}")
                    key_written = True
                sec_name = sec_m.group(1).strip()
                in_target_section = sec_name.lower() == target_sec_lower
                if in_target_section:
                    section_found = True
                out.append(line)
                continue

            if in_target_section and not key_written:
                kv_m = self.KV_RE.match(line)
                if kv_m and kv_m.group(2).strip().lower() == target_key_lower:
                    is_commented = kv_m.group(1) == ";"
                    if not is_commented or uncomment:
                        out.append(f"{key}={value}")
                        key_written = True
                        continue

            out.append(line)

        if in_target_section and not key_written:
            out.append(f"{key}={value}")
            key_written = True

        if not section_found:
            if out and out[-1].strip() != "":
                out.append("")
            out.append(f"[{section}]")
            out.append(f"{key}={value}")

        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("\r\n".join(out) + "\r\n", encoding="utf-8")

    def enable_custom_udp_port(self, enabled: bool = True) -> dict[str, Any]:
        """Enable or disable UDPPortNumEnable under [DevEther.Dll] for port-forwarded PLCs."""
        self.set("DevEther.Dll", "UDPPortNumEnable", "1" if enabled else "0")
        return {
            "ini_path": str(self.path),
            "section": "DevEther.Dll",
            "key": "UDPPortNumEnable",
            "value": "1" if enabled else "0",
            "note": "Restart Do-more Designer for INI changes to take effect.",
        }

    def set_view_intervals(
        self,
        *,
        prog_view_interval_ms: int | None = None,
        data_view_interval_ms: int | None = None,
    ) -> dict[str, Any]:
        """Configure ProgViewInterval and/or DataViewInterval under [SETUP]."""
        updated: dict[str, str] = {}
        if prog_view_interval_ms is not None:
            self.set("SETUP", "ProgViewInterval", str(max(0, prog_view_interval_ms)))
            updated["ProgViewInterval"] = str(max(0, prog_view_interval_ms))
        if data_view_interval_ms is not None:
            self.set("SETUP", "DataViewInterval", str(max(0, data_view_interval_ms)))
            updated["DataViewInterval"] = str(max(0, data_view_interval_ms))
        return {
            "ini_path": str(self.path),
            "section": "SETUP",
            "updated": updated,
            "note": "Restart Do-more Designer for INI changes to take effect.",
        }

    def is_auto_save_export_enabled(self) -> bool:
        """Return True unless AutoSaveExport is explicitly disabled in DmDesigner2_11.ini (enabled by default in 2.11.x)."""
        if not self.path.is_file():
            return True
        for sec, key in (
            ("AutoSaveExport", "Enable"),
            ("AutoSaveExport", "Enabled"),
            ("AutoSaveExport", "AutoSaveExport"),
            ("SETUP", "AutoSaveExport"),
        ):
            val = self.get(sec, key)
            if val is not None:
                norm = val.strip().lower()
                if norm in {"0", "false", "no"}:
                    return False
                if norm in {"1", "true", "yes"}:
                    return True
        return True

    def enable_auto_save_export(self, enabled: bool = True) -> dict[str, Any]:
        """Configure AutoSaveExport in DmDesigner2_11.ini for zero-dialog Ctrl+S _EXPORT_DMD.txt generation."""
        flag = "1" if enabled else "0"
        self.set("AutoSaveExport", "Enable", flag)
        self.set("SETUP", "AutoSaveExport", flag)
        return {
            "ini_path": str(self.path),
            "enabled": enabled,
            "note": "Restart Do-more Designer for INI changes to take effect (or enable View -> Options -> Global -> Auto-generate Project Export on Save).",
        }

    def set_tip_of_the_day(self, enabled: bool = False) -> dict[str, Any]:
        """Enable or disable Do-more Designer's startup 'Tip of the Day' modal dialog."""
        flag = "1" if enabled else "0"
        self.set("SETUP", "ShowTipOfDay", flag)
        self.set("TipOfTheDay", "Startup", flag)
        self.set("Tip", "Startup", flag)
        return {
            "ini_path": str(self.path),
            "tip_of_the_day_enabled": enabled,
            "note": "Restart Do-more Designer for INI changes to take effect.",
        }
