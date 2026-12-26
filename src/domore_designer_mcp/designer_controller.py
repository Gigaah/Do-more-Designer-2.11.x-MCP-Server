"""High-level Do-more Designer 2.11.x & DmSim.exe automation controller.

Translates MCP tool requests into deterministic Do-more Designer 2.11.x workflows:
- Launch / Attach to DmDesigner.exe (maximizing MDI frame & dismissing startup modals)
- 3-Layer Command Dispatch:
  1) Direct keyboard shortcuts (^n, ^o, ^s, {F8}, ^e, +{F9}, ^{F9}, ^+r, ^+{F2})
  2) Codejock toolbar UIA button clicks ("Configure", "Check", "Output")
  3) Codejock XTPToolBar / XTPPopupBar menu navigation (File->Import/Export, Tools->Insert)
- Zero-dialog fast Export Project via Ctrl+S + AutoSaveExport (<stem>_EXPORT_DMD.txt)
- Atomic Import Project pipeline (pre-flight validation -> Import -> Output Window check -> F8/Check -> Win11 Save As)
- High-level BRX Hardware Configuration tools (add rack module, configure serial port, get I/O mappings)
- Safety-guarded Download Project to PLC (Shift+F9), Upload (Ctrl+F9), Set PLC Mode (Ctrl+Shift+R)
- Online Change Value (Ctrl+Shift+F2) & Screenshot / Live UIA Inspection
"""

from __future__ import annotations

import hashlib
import re
import shutil
import time
from pathlib import Path
from typing import Any

from .config import DesignerInstallation, ServerConfig, discover_designer_installation
from .dmd_text import (
    DoMoreProjectExport,
    parse_project_export,
    validate_mnemonics,
)
from .ini_manager import DmDesignerIni
from .knowledge import (
    BRX_EXPANSION_MODULES,
    BRX_IO_MAPPING_RULES,
    DESIGNER_SHORTCUTS,
    calculate_brx_io_map,
)
from .safety import SafetyManager
from .win_uia import (
    TRANSIENT_POPUP_CLASSES,
    ControlSpec,
    UIABackend,
    UIAutomationError,
    UIProfile,
    WindowInfo,
    WindowsUIABackend,
)

# Modal dialog class + transient popup classes that must never be selected as the main Designer MDI frame
NON_MAIN_WINDOW_CLASSES: set[str] = {"#32770", *TRANSIENT_POPUP_CLASSES}

# Maps knowledge.py module categories to Do-more Designer Manual I/O context menu submenus
RACK_MENU_CATEGORY_ALIASES: dict[str, list[str]] = {
    "Discrete Input": ["Discrete Input", "Discrete"],
    "Discrete Output": ["Discrete Output", "Discrete"],
    "Combo Discrete": ["Discrete Combo", "Combination", "Discrete"],
    "Analog Input": ["Analog Input", "Analog"],
    "Analog Output": ["Analog Output", "Analog"],
    "Combo Analog": ["Analog Combo", "Analog"],
    "Temperature": ["Temperature", "Analog Input", "Analog"],
    "Communications": ["Communications", "Specialty", "Communication"],
    "Specialty": ["Specialty", "High-Speed", "Communications"],
    "Remote I/O Controller": ["Remote I/O", "Controllers"],
}


class DesignerController:
    """Orchestrates Do-more Designer 2.11.x and companion utilities via Windows UIA/Win32/WOW64."""

    DESIGNER_PROC = "DmDesigner.exe"
    DESIGNER_TITLE_RE = r".*Do-more.*Designer.*"
    SIM_PROC = "DmSim.exe"

    # Official Do-more Designer 2.11.x Menu Paths (driven via Codejock XTPToolBar / XTPPopupBar)
    DEFAULT_MENUS: dict[str, str] = {
        "new_offline": "File->New Project->Offline",
        "new_online": "File->New Project->Online",
        "open_project": "File->Open Project",
        "save_project": "File->Save Project",
        "save_project_as": "File->Save Project As",
        "export_project": "File->Export->Project",
        "import_project": "File->Import->Project",
        "export_doc": "File->Export->Element Documentation",
        "import_doc": "File->Import->Element Documentation",
        "export_memory": "File->Export->Memory Data",
        "import_memory": "File->Import->Memory Data",
        "insert_instructions": "Tools->Insert Instructions from File...",
        "program_check": "Tools->Program Check",
        "memory_image_manager": "Tools->Memory Image Manager...",
        "connect_plc": "PLC->Connect...",
        "disconnect_plc": "PLC->Disconnect",
        "system_config": "PLC->System Configuration",
        "plc_modes": "PLC->PLC Modes",
        "write_to_plc": "PLC->Write Project to PLC",
        "read_from_plc": "PLC->Read Project from PLC",
        "system_info": "PLC->System Information",
        "change_value": "Debug->Change Value",
        "new_data_view": "Debug->Data View->New",
        "opcua_monitor": "Debug->OPC UA Monitor",
        "eip_monitor": "Debug->EtherNet/IP Scanner Monitor",
        "clear_output": "Window->Clear Output Window",
        "default_layout": "Window->Default Layout",
    }

    SYSTEM_CONFIG_SECTIONS: dict[str, str] = {
        "cpu": "CPU Configuration",
        "cpu_configuration": "CPU Configuration",
        "io": "I/O Configuration",
        "io_configuration": "I/O Configuration",
        "brx_onboard_io": "I/O Configuration->BRX Local I/O Master->BRX On-board I/O",
        "module": "Module Configuration",
        "module_configuration": "Module Configuration",
        "device": "Device Configuration",
        "device_configuration": "Device Configuration",
        "io_mappings": "I/O Mappings",
        "memory": "Memory Configuration",
        "memory_configuration": "Memory Configuration",
        "ethernet_io": "I/O Configuration->Ethernet I/O Master",
        "modbus_scanner": "I/O Configuration->Modbus I/O Scanner",
        "eip_scanner": "I/O Configuration->EtherNet/IP Scanner",
    }

    def __init__(
        self,
        config: ServerConfig,
        safety: SafetyManager,
        backend: UIABackend | None = None,
    ) -> None:
        self.config = config
        self.safety = safety
        self.backend: UIABackend = backend or WindowsUIABackend(
            default_timeout=config.uia_timeout_seconds
        )
        self.profile = UIProfile(config.ui_profile_path)
        self._install_cache: DesignerInstallation | None = None

    def get_installation(self, refresh: bool = False) -> DesignerInstallation:
        if refresh or self._install_cache is None:
            self._install_cache = discover_designer_installation(self.config)
        return self._install_cache

    def _menu(self, key: str) -> str:
        return self.profile.get_menu(key, self.DEFAULT_MENUS[key])

    def find_designer_window(self) -> WindowInfo | None:
        """Return the top-level Do-more Designer MDI main frame (never a #32770 modal or 0x0 helper)."""
        if not self.backend.is_available():
            return None
        wins = self.backend.find_windows(process_name=self.DESIGNER_PROC)
        if not wins:
            wins = self.backend.find_windows(title_regex=self.DESIGNER_TITLE_RE)
        if not wins:
            return None

        # Exclude hidden windows, modal #32770 dialogs, transient popups, and 0x0 'Internet Explorer_Hidden' helpers
        candidates = [
            w
            for w in wins
            if w.is_visible
            and w.class_name not in NON_MAIN_WINDOW_CLASSES
            and w.rect.get("width", 0) >= 200
            and w.rect.get("height", 0) >= 150
        ]
        if not candidates:
            return None

        candidates.sort(
            key=lambda w: (
                w.owner_handle == 0,
                w.class_name.startswith("Afx:"),
                "do-more" in (w.title or "").lower(),
                w.rect.get("width", 0) * w.rect.get("height", 0),
            ),
            reverse=True,
        )
        return candidates[0]

    def _require_designer(self) -> WindowInfo:
        win = self.find_designer_window()
        if win is None:
            raise UIAutomationError(
                "Do-more Designer 2.11.x is not running (or no visible main window found). "
                "Call dmd_launch first."
            )
        return win

    def _wait_for_dialog(self, main_win: WindowInfo, timeout: float = 6.0) -> WindowInfo | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            dlg = self.backend.get_active_dialog(main_win.pid, main_win.handle)
            if dlg is not None and "instruction toolbox" not in (dlg.title or "").lower():
                return dlg
            time.sleep(0.12)
        return None

    def _invoke_dialog_command(
        self,
        win: WindowInfo,
        *,
        shortcut: str | None = None,
        toolbar_button: str | None = None,
        menu_key: str,
        dialog_timeout: float = 6.0,
    ) -> WindowInfo | None:
        """3-Layer Dispatch: 1) Keyboard hotkey -> 2) Toolbar button -> 3) Codejock XTP Menu."""
        if shortcut:
            try:
                self.backend.send_keys(win.handle, shortcut)
                dlg = self._wait_for_dialog(win, timeout=0.9)
                if dlg is not None:
                    return dlg
            except Exception:
                pass

        if toolbar_button:
            try:
                self.backend.click_toolbar_button(win.handle, toolbar_button)
                dlg = self._wait_for_dialog(win, timeout=0.9)
                if dlg is not None:
                    return dlg
            except Exception:
                pass

        self.backend.invoke_menu(win.handle, self._menu(menu_key))
        return self._wait_for_dialog(win, timeout=dialog_timeout)

    def _parse_title_metadata(self, title: str) -> dict[str, Any]:
        """Extract project_name, active_view, and Online/Offline/Simulator clues from DmDesigner title bar.

        Handles all Designer 2.11.x title formats without matching the hyphen inside 'Do-more':
        - 'Do-more Designer 2.11.2' -> project_name=None
        - 'Do-more Designer 2.11.2 - SampleMachine_BRX - [Start Page]' -> project_name='SampleMachine_BRX', active_view='Start Page'
        - 'Do-more Designer 2.11.2 - SampleMachine_BRX - [$Main]' -> project_name='SampleMachine_BRX', active_view='$Main'
        - 'Do-more Designer 2.11.2 - [BRX_Line1.dmd] (Online)' -> project_name='BRX_Line1.dmd'
        """
        raw = title.strip()
        low = raw.lower()
        is_online = "online" in low or "comm" in low
        is_offline = "offline" in low
        is_sim = "dm-sim" in low or "mysim" in low or "simulator" in low

        project_name: str | None = None
        active_view: str | None = None

        dmd_bracket = re.search(r"\[([^\]]+\.dmd)\]", raw, re.IGNORECASE)
        if dmd_bracket:
            project_name = dmd_bracket.group(1).strip()
        else:
            rest = re.sub(
                r"^\s*Do-more\s+Designer(?:\s+[\d\.xA-Za-z]+)?\s*",
                "",
                raw,
                flags=re.IGNORECASE,
            )
            if rest.startswith("-"):
                rest = rest[1:].strip()
                view_m = re.search(r"\s+-\s+\[([^\]]+)\]\s*$", rest)
                if view_m:
                    active_view = view_m.group(1).strip()
                    rest = rest[: view_m.start()].strip()
                rest = re.sub(
                    r"\s*\((?:Online|Offline|Comm[^)]*|Sim[^)]*)\)\s*$",
                    "",
                    rest,
                    flags=re.IGNORECASE,
                ).strip()
                if rest.startswith("[") and rest.endswith("]"):
                    rest = rest[1:-1].strip()
                if rest and rest.lower() not in {"start page"}:
                    project_name = rest

        return {
            "raw_title": title,
            "project_name": project_name,
            "active_view": active_view,
            "is_untitled": bool(project_name and "untitled" in project_name.lower()),
            "appears_online": is_online and not is_offline,
            "appears_simulator": is_sim,
        }

    def _dismiss_startup_dialogs(
        self, win: WindowInfo, *, has_project_target: bool = False
    ) -> list[str]:
        """Dismiss benign startup modals ('Tip of the Day', 'Select Project', 'New Instruction Toolbox!')."""
        dismissed: list[str] = []
        for _ in range(6):
            dlg = self.backend.get_active_dialog(win.pid, win.handle)
            if dlg is None:
                break
            t_low = (dlg.title or "").strip().lower()
            if "tip of the day" in t_low:
                if not self._try_click_button(dlg.handle, ["Close", "OK"]):
                    self.backend.send_keys(dlg.handle, "{ESC}")
                dismissed.append(dlg.title)
                time.sleep(0.2)
            elif "new instruction toolbox" in t_low:
                if not self._try_click_button(dlg.handle, ["OK", "Close", "No"]):
                    self.backend.send_keys(dlg.handle, "{ESC}")
                dismissed.append(dlg.title)
                time.sleep(0.2)
            elif "select project" in t_low and not has_project_target:
                if not self._try_click_button(dlg.handle, ["Cancel", "Close"]):
                    self.backend.send_keys(dlg.handle, "{ESC}")
                dismissed.append(dlg.title)
                time.sleep(0.2)
            else:
                break
        return dismissed

    def _wait_and_dismiss_late_startup_modals(
        self,
        win: WindowInfo,
        *,
        expected_project_stem: str | None = None,
        settle_seconds: float | None = None,
    ) -> list[str]:
        """Wait for large .dmd project load to settle and catch late 'Tip of the Day' popups (2-3s post-load)."""
        dismissed: list[str] = []
        grace = (
            settle_seconds
            if settle_seconds is not None
            else (3.2 if isinstance(self.backend, WindowsUIABackend) else 0.05)
        )

        # Phase 1: Wait until the expected project name appears in the main window title
        if expected_project_stem:
            stem_low = expected_project_stem.lower()
            proj_deadline = time.monotonic() + max(grace, 5.0 if isinstance(self.backend, WindowsUIABackend) else 0.1)
            while time.monotonic() < proj_deadline:
                dismissed.extend(
                    self._dismiss_startup_dialogs(win, has_project_target=True)
                )
                cur = self.find_designer_window()
                if cur is not None:
                    win = cur
                    if stem_low in (cur.title or "").lower():
                        break
                time.sleep(0.15)

        # Phase 2: Watch the post-load grace window for late 'Tip of the Day' modal
        quiet_since: float | None = None
        deadline = time.monotonic() + grace
        while True:
            newly = self._dismiss_startup_dialogs(
                win, has_project_target=bool(expected_project_stem)
            )
            if newly:
                dismissed.extend(newly)
                quiet_since = time.monotonic()

            cur = self.find_designer_window()
            if cur is not None:
                win = cur

            active = self.backend.get_active_dialog(win.pid, win.handle)
            has_blocking = active is not None and "instruction toolbox" not in (
                active.title or ""
            ).lower()

            # Once we've already caught & dismissed Tip of the Day and the main frame is enabled & quiet, finish early
            if (
                dismissed
                and win.is_enabled
                and not has_blocking
                and quiet_since is not None
                and (time.monotonic() - quiet_since) >= 0.4
            ):
                break

            if time.monotonic() >= deadline:
                break
            time.sleep(0.15)

        return dismissed

    def _ensure_ide_unblocked(
        self, win: WindowInfo, *, allow_system_config: bool = False
    ) -> list[str]:
        """Pre-flight modal check: auto-close 'Tip of the Day', or raise clearly if another modal blocks Designer."""
        dismissed = self._dismiss_startup_dialogs(win, has_project_target=True)
        dlg = self.backend.get_active_dialog(win.pid, win.handle)
        if dlg is None:
            return dismissed
        t_low = (dlg.title or "").strip().lower()
        if "instruction toolbox" in t_low and "new instruction toolbox" not in t_low:
            return dismissed
        if allow_system_config and "system configuration" in t_low:
            return dismissed
        raise UIAutomationError(
            f"Do-more Designer is currently blocked by modal dialog '{dlg.title or dlg.class_name}' "
            f"(handle={dlg.handle}). Dismiss or resolve that dialog first."
        )

    # -----------------------------------------------------------------------
    # Process Lifecycle & State Inspection
    # -----------------------------------------------------------------------

    def launch_designer(
        self,
        *,
        project_or_shortcut_path: str | None = None,
        wait_seconds: float = 10.0,
        dismiss_startup_dialogs: bool = True,
    ) -> dict[str, Any]:
        """Launch Do-more Designer 2.11.x (or attach if already running), maximize, and clear startup modals."""
        existing = self.find_designer_window()
        if existing and not project_or_shortcut_path:
            self.backend.maximize_window(existing.handle)
            dismissed = (
                self._dismiss_startup_dialogs(existing, has_project_target=False)
                if dismiss_startup_dialogs
                else []
            )
            refreshed = self.find_designer_window() or existing
            return {
                "status": "attached_existing",
                "dismissed_dialogs": dismissed,
                "window": refreshed.to_dict(),
                "meta": self._parse_title_metadata(refreshed.title),
            }

        install = self.get_installation()
        expected_stem: str | None = None
        if project_or_shortcut_path and project_or_shortcut_path.lower().endswith(".dmd"):
            expected_stem = Path(project_or_shortcut_path).stem

        if project_or_shortcut_path and project_or_shortcut_path.lower().endswith(".lnk"):
            pid = self.backend.launch_process(project_or_shortcut_path)
        else:
            if not install.designer_exe:
                raise FileNotFoundError(
                    "DmDesigner.exe not found. Set DMD_EXE_PATH or install Do-more Designer 2.11.x."
                )
            args = [project_or_shortcut_path] if project_or_shortcut_path else []
            pid = self.backend.launch_process(install.designer_exe, args=args)

        deadline = time.monotonic() + wait_seconds
        win: WindowInfo | None = None
        while time.monotonic() < deadline:
            win = self.find_designer_window()
            if win is not None:
                break
            time.sleep(0.3)

        dismissed_startup: list[str] = []
        if win is not None:
            try:
                self.backend.maximize_window(win.handle)
            except Exception:
                pass
            if dismiss_startup_dialogs:
                dismissed_startup = self._wait_and_dismiss_late_startup_modals(
                    win,
                    expected_project_stem=expected_stem,
                )
                refreshed = self.find_designer_window()
                if refreshed is not None:
                    win = refreshed

        self.safety.record_audit(
            "dmd_launch",
            target=project_or_shortcut_path or install.designer_exe,
            status="ok" if win else "launched_waiting",
            details={"pid": pid, "dismissed_dialogs": dismissed_startup},
        )
        return {
            "status": "launched" if win else "launched_window_pending",
            "pid": pid,
            "dismissed_dialogs": dismissed_startup,
            "window": win.to_dict() if win else None,
            "meta": self._parse_title_metadata(win.title) if win else None,
        }

    def launch_utility(self, utility: str) -> dict[str, Any]:
        """Launch DmSim.exe, NetEdit3.exe, DMLoader.exe, or DmLogger.exe."""
        install = self.get_installation()
        mapping = {
            "simulator": install.simulator_exe,
            "dmsim": install.simulator_exe,
            "netedit": install.netedit_exe,
            "netedit3": install.netedit_exe,
            "dmloader": install.dmloader_exe,
            "dmlogger": install.dmlogger_exe,
        }
        exe = mapping.get(utility.lower().strip())
        if not exe:
            raise FileNotFoundError(
                f"Utility '{utility}' executable not found in Do-more Designer 2.11.x Bin / HAPTools folder."
            )
        pid = self.backend.launch_process(exe)
        return {"status": "launched", "utility": utility, "exe": exe, "pid": pid}

    def get_state(self) -> dict[str, Any]:
        """Inspect live Do-more Designer window, active modal dialog, and Output Window (<50ms when pane closed)."""
        if not self.backend.is_available():
            return {
                "uia_available": False,
                "running": False,
                "note": "Windows UIA backend inactive on this host.",
            }
        win = self.find_designer_window()
        if not win:
            return {"uia_available": True, "running": False}
        dlg = self.backend.get_active_dialog(win.pid, win.handle)
        output_lines = self.read_output_window(auto_show=False)
        return {
            "uia_available": True,
            "running": True,
            "window": win.to_dict(),
            "meta": self._parse_title_metadata(win.title),
            "active_dialog": dlg.to_dict() if dlg else None,
            "output_window": output_lines,
        }

    # -----------------------------------------------------------------------
    # Output Window & Verification (P0-6)
    # -----------------------------------------------------------------------

    def read_output_window(
        self,
        *,
        clear_after: bool = False,
        auto_show: bool = True,
    ) -> dict[str, Any]:
        """Scrape exact Error/Warning/Message counts and rows from Output Window (pure UIA-first)."""
        win = self.find_designer_window()
        if not win:
            return {
                "running": False,
                "pane_found": False,
                "error_count": 0,
                "warning_count": 0,
                "message_count": 0,
                "info_count": 0,
                "errors": [],
                "warnings": [],
                "info": [],
                "rows": [],
                "raw_lines": [],
            }

        pane = self.backend.read_output_pane(win.handle, auto_show=auto_show)
        raw_lines = list(pane.get("lines", []))
        rows = list(pane.get("rows", []))

        errors: list[str] = []
        warnings: list[str] = []
        info: list[str] = []

        for line in raw_lines:
            low = line.lower()
            if re.search(r"\b0\s+errors?\b", low):
                if re.search(r"\b[1-9]\d*\s+warnings?\b", low):
                    warnings.append(line)
                else:
                    info.append(line)
                continue
            if re.search(r"\b(error|e\d{2,4})\b", low):
                errors.append(line)
            elif re.search(r"\b(warning|w\d{2,4})\b", low) and not re.search(
                r"\b0\s+warnings?\b", low
            ):
                warnings.append(line)
            else:
                info.append(line)

        err_cnt = (
            int(pane["error_count"])
            if pane.get("error_count") is not None
            else len(errors)
        )
        warn_cnt = (
            int(pane["warning_count"])
            if pane.get("warning_count") is not None
            else len(warnings)
        )
        msg_cnt = (
            int(pane["message_count"])
            if pane.get("message_count") is not None
            else len(info)
        )

        if clear_after:
            try:
                self.backend.invoke_menu(win.handle, self._menu("clear_output"))
            except Exception:
                pass

        return {
            "running": True,
            "pane_found": bool(pane.get("pane_found", True)),
            "error_count": err_cnt,
            "warning_count": warn_cnt,
            "message_count": msg_cnt,
            "info_count": msg_cnt,
            "errors": errors,
            "warnings": warnings,
            "info": info,
            "rows": rows,
            "raw_lines": raw_lines,
        }

    def _trigger_program_check(self, win: WindowInfo) -> None:
        """Layer 2 -> Layer 3 dispatch for Program Check ('Check' toolbar button -> XTP menu)."""
        try:
            self.backend.click_toolbar_button(win.handle, "Check")
            return
        except Exception:
            self.backend.invoke_menu(win.handle, self._menu("program_check"))

    def accept_and_check(self, *, save_after: bool = False) -> dict[str, Any]:
        """Accept Modified Rungs (F8), run Program Check, optionally Save (Ctrl+S), and return diagnostics."""
        win = self._require_designer()
        dismissed = self._ensure_ide_unblocked(win)

        self.backend.focus_window(win.handle)
        self.backend.send_keys(win.handle, DESIGNER_SHORTCUTS["accept_rungs"])
        time.sleep(0.35)

        dlg = self.backend.get_active_dialog(win.pid, win.handle)
        if dlg and "instruction toolbox" not in (dlg.title or "").lower():
            dtitle_low = (dlg.title or "").lower()
            if "attention" in dtitle_low or "critical failure" in dtitle_low:
                raise UIAutomationError(
                    f"Do-more Designer reported critical dialog '{dlg.title}' after Accept (F8)."
                )
            self._try_click_button(dlg.handle, ["OK", "Yes"])
            time.sleep(0.25)

        self._trigger_program_check(win)

        # On 0-Error, 0-Warning builds, Do-more Designer leaves the Output Window closed
        # and pops up a modal '#32770' dialog titled 'Program Check PASSED' ('OK' button).
        no_rule_violations_modal = False
        poll_budget = 1.6 if isinstance(self.backend, WindowsUIABackend) else 0.15
        poll_deadline = time.monotonic() + poll_budget
        time.sleep(0.45 if isinstance(self.backend, WindowsUIABackend) else 0.05)

        while True:
            post_dlg = self.backend.get_active_dialog(win.pid, win.handle)
            if post_dlg and "instruction toolbox" not in (post_dlg.title or "").lower():
                ptitle = post_dlg.title or ""
                ptitle_low = ptitle.lower()
                if (
                    "program check passed" in ptitle_low
                    or "no rule violations" in ptitle_low
                ):
                    if not self._try_click_button(post_dlg.handle, ["OK", "Close", "Yes"]):
                        self.backend.send_keys(post_dlg.handle, "{ENTER}")
                    dismissed.append(ptitle)
                    no_rule_violations_modal = True
                    time.sleep(0.20 if isinstance(self.backend, WindowsUIABackend) else 0.02)
                    break
                if (
                    "attention" in ptitle_low
                    or "critical failure" in ptitle_low
                    or "error" in ptitle_low
                ):
                    raise UIAutomationError(
                        f"Do-more Designer displayed modal dialog '{ptitle}' during Program Check."
                    )
            cur_w = self.find_designer_window()
            if cur_w is not None and cur_w.is_enabled and time.monotonic() >= (poll_deadline - poll_budget * 0.5):
                break
            if time.monotonic() >= poll_deadline:
                break
            time.sleep(0.18 if isinstance(self.backend, WindowsUIABackend) else 0.03)

        if no_rule_violations_modal:
            output = self.read_output_window(auto_show=False)
            output["error_count"] = 0
            output["warning_count"] = 0
            output["program_check_passed_modal"] = True
            pane_ok = bool(output.get("pane_found"))
            passed = True
        else:
            output = self.read_output_window(auto_show=True)
            pane_ok = bool(output.get("pane_found"))
            passed = pane_ok and output["error_count"] == 0

        saved = False
        if save_after and passed:
            self.backend.send_keys(win.handle, DESIGNER_SHORTCUTS["save_project"])
            time.sleep(0.30 if isinstance(self.backend, WindowsUIABackend) else 0.05)
            dismissed.extend(self._dismiss_post_save_modals(win))
            saved = True

        self.safety.record_audit(
            "dmd_accept_and_check",
            target=win.title,
            status="ok" if passed else ("output_pane_missing" if not pane_ok else "errors_found"),
            details={
                "errors": output["error_count"],
                "warnings": output["warning_count"],
                "pane_found": pane_ok,
                "no_rule_violations_modal": no_rule_violations_modal,
                "saved": saved,
                "dismissed_dialogs": dismissed,
            },
        )
        return {
            "accepted": True,
            "saved": saved,
            "passed": passed,
            "no_rule_violations_modal": no_rule_violations_modal,
            "dismissed_dialogs": dismissed,
            "output_window": output,
        }

    # -----------------------------------------------------------------------
    # Project Creation, Opening, Export, Import, Insert Instructions
    # -----------------------------------------------------------------------

    def new_offline_project(
        self,
        *,
        project_name: str,
        plc_family: str = "Do-more BRX Series",
        cpu_type: str = "BX-DM1E-18ED23-D",
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """Create a new offline BRX or Simulator .dmd project (^n / File -> New Project -> Offline)."""
        self.safety.check_write_allowed(
            "dmd_new_project", target=project_name, is_live_plc_action=False
        )
        if "." in Path(project_name).name.replace(".dmd", "").replace(".DMD", ""):
            raise ValueError(
                f"Do-more project names cannot contain periods (got '{project_name}')."
            )

        win = self._require_designer()
        self._ensure_ide_unblocked(win)
        dlg = self._invoke_dialog_command(
            win,
            shortcut=DESIGNER_SHORTCUTS["new_project"],
            menu_key="new_offline",
            dialog_timeout=6.0,
        )
        if not dlg:
            raise UIAutomationError("New Offline Project dialog did not open.")

        self.backend.perform_control_action(
            dlg.handle,
            ControlSpec(control_type="Edit", found_index=0),
            "set_text",
            project_name,
        )
        try:
            self.backend.perform_control_action(
                dlg.handle,
                ControlSpec(control_type="ComboBox", found_index=0),
                "select_combo",
                plc_family,
                timeout=2.0,
            )
        except Exception:
            pass
        try:
            self.backend.perform_control_action(
                dlg.handle,
                ControlSpec(control_type="ComboBox", found_index=1),
                "select_combo",
                cpu_type,
                timeout=2.0,
            )
        except Exception:
            pass

        self._try_click_button(dlg.handle, ["OK", "Create"])
        time.sleep(0.45)

        confirm_dlg = self.backend.get_active_dialog(win.pid, win.handle)
        if confirm_dlg and "instruction toolbox" not in (confirm_dlg.title or "").lower():
            if overwrite:
                self._try_click_button(confirm_dlg.handle, ["Yes", "OK"])
            else:
                self._try_click_button(confirm_dlg.handle, ["No", "Cancel"])
                return {
                    "created": False,
                    "reason": f"Project already exists ({confirm_dlg.title}); pass overwrite=True to replace.",
                }

        self.safety.record_audit(
            "dmd_new_project",
            target=project_name,
            details={"plc_family": plc_family, "cpu_type": cpu_type},
        )
        return {
            "created": True,
            "project_name": project_name,
            "plc_family": plc_family,
            "cpu_type": cpu_type,
        }

    def open_project(
        self,
        dmd_path: str,
        *,
        prefer_cli: bool = False,
        new_instance: bool = False,
    ) -> dict[str, Any]:
        """Open an existing .dmd project without spawning duplicate DmDesigner.exe PIDs.

        - If Designer is NOT running (or `new_instance=True`), launches cleanly via CLI `DmDesigner.exe "<dmd_path>"`.
        - If Designer IS already running, reuses the existing PID (focuses immediately if already open, else opens via Ctrl+O).
        """
        p = Path(dmd_path)
        win = self.find_designer_window()
        if not win or new_instance:
            return self.launch_designer(project_or_shortcut_path=str(p))

        dismissed = self._ensure_ide_unblocked(win)
        meta = self._parse_title_metadata(win.title)
        cur_proj = (meta.get("project_name") or "").lower()
        if cur_proj and (cur_proj == p.name.lower() or cur_proj == p.stem.lower()):
            self.backend.focus_window(win.handle)
            return {
                "opened": True,
                "already_open": True,
                "reused_pid": win.pid,
                "dismissed_dialogs": dismissed,
                "method": "already_active",
                "dmd_path": str(p),
                "state": self.get_state(),
            }

        dlg = self._invoke_dialog_command(
            win,
            shortcut=DESIGNER_SHORTCUTS["open_project"],
            menu_key="open_project",
            dialog_timeout=6.0,
        )
        if not dlg:
            raise UIAutomationError("Open Project file dialog did not appear.")
        self._complete_file_dialog(dlg.handle, str(p), submit_labels=["Open", "OK"])
        late_dismissed = self._wait_and_dismiss_late_startup_modals(
            win, expected_project_stem=p.stem
        )
        return {
            "opened": True,
            "reused_pid": win.pid,
            "dismissed_dialogs": [*dismissed, *late_dismissed],
            "method": "file_dialog",
            "dmd_path": str(p),
            "state": self.get_state(),
        }

    def _resolve_open_dmd_file(self, win: WindowInfo, hint_dir: Path | None = None) -> Path | None:
        """Locate the on-disk .dmd file corresponding to the currently open Designer project."""
        meta = self._parse_title_metadata(win.title)
        if meta.get("is_untitled"):
            return None
        proj_name = meta.get("project_name")
        if not proj_name:
            return None
        fname = proj_name if proj_name.lower().endswith(".dmd") else f"{proj_name}.dmd"

        cand_direct = Path(fname)
        if cand_direct.is_absolute() and cand_direct.is_file():
            return cand_direct

        search_dirs: list[Path] = []
        if hint_dir and hint_dir.is_dir():
            search_dirs.append(hint_dir)
        install = self.get_installation()
        if install.projects_dir:
            pdir = Path(install.projects_dir)
            if pdir.is_dir():
                search_dirs.append(pdir)

        for d in search_dirs:
            exact = d / fname
            if exact.is_file():
                return exact
            for sub in d.glob(f"*/{fname}"):
                if sub.is_file():
                    return sub
        return None

    def export_project(
        self,
        output_txt_path: str,
        *,
        include_sys_config: bool = True,
        include_mem_config: bool = True,
        include_element_doc: bool = True,
        use_element_names: bool = True,
        parse_result: bool = True,
        prefer_autosave_fast_path: bool = True,
    ) -> dict[str, Any]:
        """Export the open Do-more project to .txt (P2-1: Ctrl+S AutoSaveExport fast path -> XTP menu fallback)."""
        win = self._require_designer()
        dismissed = self._ensure_ide_unblocked(win)
        out_path = Path(output_txt_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        # P2-1 Fast Path: Ctrl+S triggers Designer 2.11.x AutoSaveExport (<stem>_EXPORT_DMD.txt)
        # with 0 menus and 0 file dialogs in < 200 ms!
        if (
            prefer_autosave_fast_path
            and include_sys_config
            and include_mem_config
            and include_element_doc
        ):
            install = self.get_installation()
            autosave_ok = True
            if install.ini_path and Path(install.ini_path).is_file():
                try:
                    autosave_ok = DmDesignerIni(install.ini_path).is_auto_save_export_enabled()
                except Exception:
                    autosave_ok = True

            open_dmd = self._resolve_open_dmd_file(win, hint_dir=out_path.parent) if autosave_ok else None
            if open_dmd is not None:
                auto_txt = open_dmd.with_name(f"{open_dmd.stem}_EXPORT_DMD.txt")
                prev_mtime = auto_txt.stat().st_mtime_ns if auto_txt.is_file() else 0
                self.backend.send_keys(win.handle, DESIGNER_SHORTCUTS["save_project"])

                deadline = time.monotonic() + 1.8
                updated = False
                while time.monotonic() < deadline:
                    if auto_txt.is_file():
                        cur_mtime = auto_txt.stat().st_mtime_ns
                        if cur_mtime > prev_mtime or cur_mtime >= open_dmd.stat().st_mtime_ns:
                            updated = True
                            break
                    time.sleep(0.08)

                if updated and auto_txt.is_file():
                    if auto_txt.resolve() != out_path.resolve():
                        shutil.copy2(auto_txt, out_path)
                    result_fast: dict[str, Any] = {
                        "exported": True,
                        "method": "autosave_fast_path",
                        "dismissed_dialogs": dismissed,
                        "source_autosave_txt": str(auto_txt),
                        "output_txt_path": str(out_path),
                    }
                    if parse_result:
                        parsed_fast = parse_project_export(
                            out_path.read_text(encoding="utf-8", errors="replace")
                        )
                        result_fast["parsed"] = parsed_fast.to_summary_dict(include_rungs=True)
                    return result_fast

        # Fallback: Codejock XTP Menu File -> Export -> Project...
        self.backend.invoke_menu(win.handle, self._menu("export_project"))
        dlg = self._wait_for_dialog(win, timeout=6.0)
        if not dlg:
            raise UIAutomationError("Export Project dialog did not open.")

        checkbox_targets = [
            (r".*System Configuration.*", include_sys_config),
            (r".*Memory Configuration.*", include_mem_config),
            (r".*Element Documentation.*", include_element_doc),
        ]
        for rx, val in checkbox_targets:
            try:
                self.backend.perform_control_action(
                    dlg.handle,
                    ControlSpec(name_regex=rx, control_type="CheckBox"),
                    "set_checkbox",
                    val,
                    timeout=1.5,
                )
            except Exception:
                pass

        if use_element_names:
            try:
                self.backend.perform_control_action(
                    dlg.handle,
                    ControlSpec(name_regex=r".*Element Names.*", control_type="RadioButton"),
                    "select_radio",
                    True,
                    timeout=1.5,
                )
            except Exception:
                pass

        self._complete_file_dialog(
            dlg.handle, str(out_path), submit_labels=["Save", "OK", "Export"], overwrite=True
        )
        time.sleep(0.5)

        for _ in range(3):
            prompt = self.backend.get_active_dialog(win.pid, win.handle)
            if not prompt or "instruction toolbox" in (prompt.title or "").lower():
                break
            title_low = prompt.title.lower()
            if "explorer" in title_low or "folder" in title_low or "open" in title_low:
                self._try_click_button(prompt.handle, ["No", "Cancel"])
            else:
                self._try_click_button(prompt.handle, ["Yes", "OK"])
            time.sleep(0.25)

        result: dict[str, Any] = {
            "exported": out_path.is_file(),
            "method": "xtp_export_dialog",
            "dismissed_dialogs": dismissed,
            "output_txt_path": str(out_path),
        }
        if parse_result and out_path.is_file():
            parsed: DoMoreProjectExport = parse_project_export(
                out_path.read_text(encoding="utf-8", errors="replace")
            )
            result["parsed"] = parsed.to_summary_dict(include_rungs=True)
        return result

    @staticmethod
    def _snapshot_file_state(path: Path | None) -> dict[str, Any]:
        """Record pre-operation (exists, mtime_ns, size, sha256) of a target file on disk."""
        if path is None or not path.is_file():
            return {"exists": False, "mtime_ns": 0, "size": 0, "sha256": None}
        st = path.stat()
        sha = (
            hashlib.sha256(path.read_bytes()).hexdigest()
            if st.st_size <= 50_000_000
            else None
        )
        return {
            "exists": True,
            "mtime_ns": st.st_mtime_ns,
            "size": st.st_size,
            "sha256": sha,
        }

    def _verify_dmd_written(self, target_dmd: Path, pre_state: dict[str, Any]) -> bool:
        """Confirm target_dmd was genuinely created or modified on disk (and >=512 bytes on live Windows)."""
        if not target_dmd.is_file():
            return False
        st = target_dmd.stat()
        if isinstance(self.backend, WindowsUIABackend) and st.st_size < 512:
            return False
        if not pre_state.get("exists"):
            return st.st_size > 0
        if st.st_mtime_ns > int(pre_state.get("mtime_ns") or 0):
            return True
        if st.st_size != int(pre_state.get("size") or 0):
            return True
        pre_sha = pre_state.get("sha256")
        if pre_sha is not None and st.st_size <= 50_000_000:
            cur_sha = hashlib.sha256(target_dmd.read_bytes()).hexdigest()
            if cur_sha != pre_sha:
                return True
        return False

    def _dismiss_import_completion_modals(
        self,
        win: WindowInfo,
        *,
        overwrite: bool = True,
    ) -> tuple[list[str], bool]:
        """Dismiss any lingering 'Import Successful' / 'Import Warnings' / 'Import Error' modal until main is enabled."""
        dismissed: list[str] = []
        had_error = False
        budget = 4.0 if isinstance(self.backend, WindowsUIABackend) else 0.12
        deadline = time.monotonic() + budget
        while time.monotonic() < deadline:
            cur_main = self.find_designer_window() or win
            dlg = self.backend.get_active_dialog(cur_main.pid, cur_main.handle)
            if dlg is None or "instruction toolbox" in (dlg.title or "").lower():
                if cur_main.is_enabled or not isinstance(self.backend, WindowsUIABackend):
                    break
                time.sleep(0.15)
                continue
            ptitle = dlg.title or ""
            plow = ptitle.lower().strip()
            if plow.startswith("importing") and "error" not in plow and "successful" not in plow:
                time.sleep(0.25 if isinstance(self.backend, WindowsUIABackend) else 0.02)
                continue
            if any(
                k in plow
                for k in ("import successful", "import warning", "import complete", "import error")
            ):
                dismissed.append(ptitle)
                if "error" in plow:
                    had_error = True
                if not self._try_click_button(dlg.handle, ["OK", "Yes"]):
                    self.backend.send_keys(dlg.handle, "{ENTER}")
                time.sleep(0.25 if isinstance(self.backend, WindowsUIABackend) else 0.02)
                continue
            break
        return dismissed, had_error

    def _save_project_as_if_prompted(
        self,
        win: WindowInfo,
        target_dmd: Path,
        *,
        overwrite: bool,
        pre_state: dict[str, Any] | None = None,
    ) -> tuple[str | None, list[str]]:
        """Save open project to target_dmd via Save As -> Confirm Save As -> File Properties, and verify on disk."""
        target_dmd.parent.mkdir(parents=True, exist_ok=True)
        baseline = pre_state if pre_state is not None else self._snapshot_file_state(target_dmd)
        save_modals: list[str] = []

        # Clear any lingering 'Import Successful' / 'Tip of the Day' modal before opening Save As
        lingering, _ = self._dismiss_import_completion_modals(win, overwrite=overwrite)
        save_modals.extend(lingering)
        win = self.find_designer_window() or win

        cur_meta = self._parse_title_metadata(win.title)
        save_dlg: WindowInfo | None = None
        if cur_meta.get("is_untitled"):
            self.backend.send_keys(win.handle, DESIGNER_SHORTCUTS["save_project"])
            save_dlg = self._wait_for_dialog(win, timeout=1.8)
            if save_dlg is None:
                try:
                    self.backend.invoke_menu(win.handle, self._menu("save_project_as"))
                    save_dlg = self._wait_for_dialog(win, timeout=4.0)
                except Exception:
                    save_dlg = None
        else:
            # Project is NOT UNTITLED -- Ctrl+S would only save the existing .dmd in-place!
            # Always invoke File -> Save Project As... so target_dmd is written.
            try:
                self.backend.invoke_menu(win.handle, self._menu("save_project_as"))
                save_dlg = self._wait_for_dialog(win, timeout=4.5)
            except Exception:
                self.backend.send_keys(win.handle, DESIGNER_SHORTCUTS["save_project"])
                save_dlg = self._wait_for_dialog(win, timeout=1.8)

        # Guard: if an 'Import Successful' or 'Program Check PASSED' modal appeared instead of Save As,
        # dismiss it and re-trigger Save As rather than passing it to _complete_file_dialog!
        if save_dlg is not None:
            st_low = (save_dlg.title or "").lower().strip()
            if any(k in st_low for k in ("import successful", "import warning", "program check passed")):
                save_modals.append(save_dlg.title or "")
                if not self._try_click_button(save_dlg.handle, ["OK", "Yes"]):
                    self.backend.send_keys(save_dlg.handle, "{ENTER}")
                time.sleep(0.25 if isinstance(self.backend, WindowsUIABackend) else 0.02)
                self.backend.send_keys(win.handle, DESIGNER_SHORTCUTS["save_project"])
                save_dlg = self._wait_for_dialog(win, timeout=2.0)

        if save_dlg is not None:
            if save_dlg.title:
                save_modals.append(save_dlg.title)
            post_modals = self._complete_file_dialog(
                save_dlg.handle,
                str(target_dmd),
                submit_labels=["Save", "OK"],
                overwrite=overwrite,
                dlg_title=save_dlg.title,
            )
            save_modals.extend(post_modals)
            time.sleep(0.35 if isinstance(self.backend, WindowsUIABackend) else 0.05)
            save_modals.extend(self._dismiss_post_save_modals(win, overwrite=overwrite))
        else:
            save_modals.extend(self._dismiss_post_save_modals(win, overwrite=overwrite))

        # Wait up to 3.0s on Windows for Do-more Designer to flush .dmd to disk after 'File Properties' OK
        verify_budget = 3.0 if isinstance(self.backend, WindowsUIABackend) else 0.05
        verify_deadline = time.monotonic() + verify_budget
        while True:
            if self._verify_dmd_written(target_dmd, baseline):
                return str(target_dmd), save_modals
            if time.monotonic() >= verify_deadline:
                break
            time.sleep(0.15 if isinstance(self.backend, WindowsUIABackend) else 0.02)

        return None, save_modals

    def import_project(
        self,
        source_txt_path: str,
        target_dmd_path: str | None = None,
        *,
        overwrite: bool = False,
        validate_first: bool = True,
        run_check: bool = True,
    ) -> dict[str, Any]:
        """P2-2: Atomic File -> Import -> Project pipeline with pre-flight check, import proof, F8/Check, and disk-verified Save As."""
        self.safety.check_write_allowed(
            "dmd_import_project",
            target=target_dmd_path or source_txt_path,
            is_live_plc_action=False,
        )
        src = Path(source_txt_path)
        if not src.is_file():
            raise FileNotFoundError(f"Import source file not found: {src}")

        validation: dict[str, Any] | None = None
        if validate_first:
            validation = validate_mnemonics(
                src.read_text(encoding="utf-8", errors="replace"),
                require_mem_config=True,
            )
            if not validation["valid"]:
                return {
                    "ok": False,
                    "imported": False,
                    "blocked_by_static_validation": True,
                    "error_count": validation["error_count"],
                    "warning_count": validation["warning_count"],
                    "errors": validation["errors"],
                    "warnings": validation["warnings"],
                    "validation": validation,
                }

        target_p = Path(target_dmd_path) if target_dmd_path else None
        pre_dmd_state = self._snapshot_file_state(target_p)
        backup_path = (
            self.safety.backup_file(target_dmd_path, reason="pre_import_project")
            if target_dmd_path
            else None
        )
        win = self._require_designer()
        self._ensure_ide_unblocked(win)
        pre_title = (win.title or "").strip()

        self.backend.invoke_menu(win.handle, self._menu("import_project"))
        dlg = self._wait_for_dialog(win, timeout=6.0)
        if not dlg:
            raise UIAutomationError("Import Project dialog did not open.")

        import_dlg_handle = dlg.handle
        import_dlg_title_low = (dlg.title or "import project").strip().lower()

        try:
            self._complete_file_dialog(
                dlg.handle,
                str(src),
                submit_labels=["Open", "OK"],
                overwrite=overwrite,
                dlg_title=dlg.title,
            )
        except UIAutomationError as exc:
            self.safety.record_audit(
                "dmd_import_project",
                target=target_dmd_path or str(src),
                status="import_dialog_failed",
                details={"source": str(src), "error": str(exc)},
            )
            return {
                "ok": False,
                "imported": False,
                "error": str(exc),
                "error_count": 1,
                "warning_count": 0,
                "message_count": 0,
                "errors": [str(exc)],
                "warnings": [],
                "source_txt_path": str(src),
                "target_dmd_path": str(target_p) if target_p else None,
                "saved_dmd_path": None,
                "backup_path": backup_path,
                "modals_handled": [],
                "static_validation": validation,
                "program_check": None,
                "output_window": self.read_output_window(auto_show=False),
            }

        time.sleep(0.45 if isinstance(self.backend, WindowsUIABackend) else 0.05)

        # Wait through large-project 'Importing C:\...' progress bar (up to 60s for 1,000+ rungs),
        # then dismiss 'Import Successful' / 'Import Error' until main.is_enabled == True!
        modal_titles: list[str] = []
        had_import_error_modal = False
        saw_import_activity = False
        saw_progress_bar = False
        dismissed_completion_modal = False
        import_wait = 60.0 if isinstance(self.backend, WindowsUIABackend) else 0.4
        min_probe_until = time.monotonic() + (
            1.6 if isinstance(self.backend, WindowsUIABackend) else 0.0
        )
        import_deadline = time.monotonic() + import_wait
        quiet_enabled_ticks = 0

        while time.monotonic() < import_deadline:
            cur_main = self.find_designer_window()
            if cur_main is not None:
                cur_t = (cur_main.title or "").strip()
                if cur_t != pre_title or self._parse_title_metadata(cur_t).get("is_untitled"):
                    saw_import_activity = True

            prompt = self.backend.get_active_dialog(win.pid, win.handle)
            if not prompt or "instruction toolbox" in (prompt.title or "").lower():
                if not saw_import_activity and time.monotonic() < min_probe_until:
                    time.sleep(0.18)
                    continue
                if cur_main is None or not isinstance(self.backend, WindowsUIABackend):
                    break
                if cur_main.is_enabled:
                    quiet_enabled_ticks += 1
                    # After 'Importing...' finishes, wait ~0.9s (or 2 quiet ticks after clicking OK)
                    # so a late 'Import Successful' modal is always caught before leaving this loop!
                    needed_ticks = 2 if dismissed_completion_modal else (5 if saw_progress_bar else 3)
                    if quiet_enabled_ticks >= needed_ticks:
                        break
                else:
                    quiet_enabled_ticks = 0
                time.sleep(0.20)
                continue

            quiet_enabled_ticks = 0
            ptitle = prompt.title or ""
            plow = ptitle.lower().strip()

            # Guard: if the 'Import Project' file dialog itself is somehow still open, abort cleanly!
            if prompt.handle == import_dlg_handle or plow == import_dlg_title_low:
                try:
                    self.backend.send_keys(prompt.handle, "{ESC}")
                except Exception:
                    pass
                err_msg = f"Import Project file dialog remained open and did not submit '{src}'."
                return {
                    "ok": False,
                    "imported": False,
                    "error": err_msg,
                    "error_count": 1,
                    "warning_count": 0,
                    "message_count": 0,
                    "errors": [err_msg],
                    "warnings": [],
                    "source_txt_path": str(src),
                    "target_dmd_path": str(target_p) if target_p else None,
                    "saved_dmd_path": None,
                    "backup_path": backup_path,
                    "modals_handled": modal_titles,
                    "static_validation": validation,
                    "program_check": None,
                    "output_window": self.read_output_window(auto_show=False),
                }

            # Active progress dialog ('Importing C:\...') -- wait without clicking Cancel!
            if plow.startswith("importing") and "error" not in plow and "successful" not in plow:
                saw_import_activity = True
                saw_progress_bar = True
                if ptitle not in modal_titles:
                    modal_titles.append(ptitle)
                time.sleep(0.25 if isinstance(self.backend, WindowsUIABackend) else 0.03)
                continue

            saw_import_activity = True
            modal_titles.append(ptitle)
            if "error" in plow:
                had_import_error_modal = True
                dismissed_completion_modal = True
                if not self._try_click_button(prompt.handle, ["OK", "Yes"]):
                    self.backend.send_keys(prompt.handle, "{ENTER}")
            elif any(k in plow for k in ("overwrite", "replace", "already exists", "confirm save", "save changes")):
                if "save changes" in plow:
                    # Do not overwrite an unrelated open project's changes during Import Project
                    if not self._try_click_button(prompt.handle, ["No"]):
                        self.backend.send_keys(prompt.handle, "%n")
                elif overwrite:
                    if not self._try_click_button(prompt.handle, ["Yes", "OK"]):
                        self.backend.send_keys(prompt.handle, "%y")
                else:
                    self._try_click_button(prompt.handle, ["No", "Cancel"])
                    return {
                        "ok": False,
                        "imported": False,
                        "reason": f"Target project prompt ({ptitle}); pass overwrite=True to replace.",
                    }
            else:
                dismissed_completion_modal = True
                # Never pass 'Close' here because 'Close' matches the titlebar [X] Cancel button on Win11 #32770!
                if not self._try_click_button(prompt.handle, ["OK", "Yes"]):
                    self.backend.send_keys(prompt.handle, "{ENTER}")
            time.sleep(0.30 if isinstance(self.backend, WindowsUIABackend) else 0.04)

        post_win = self.find_designer_window() or win
        post_title = (post_win.title or "").strip()
        if post_title != pre_title or self._parse_title_metadata(post_title).get("is_untitled"):
            saw_import_activity = True

        # Require positive proof that Do-more Designer actually imported the file before running Check or Save As!
        if not saw_import_activity and not had_import_error_modal:
            err_msg = (
                "Do-more Designer did not transition to an imported project "
                f"(no 'Importing...' / 'Import Successful' modal appeared and window title remained '{post_title}')."
            )
            self.safety.record_audit(
                "dmd_import_project",
                target=target_dmd_path or str(src),
                status="import_not_triggered",
                details={"source": str(src), "window_title": post_title},
            )
            return {
                "ok": False,
                "imported": False,
                "error": err_msg,
                "error_count": 1,
                "warning_count": 0,
                "message_count": 0,
                "errors": [err_msg],
                "warnings": [],
                "source_txt_path": str(src),
                "target_dmd_path": str(target_p) if target_p else None,
                "saved_dmd_path": None,
                "backup_path": backup_path,
                "modals_handled": modal_titles,
                "static_validation": validation,
                "program_check": None,
                "output_window": self.read_output_window(auto_show=False),
            }

        output = self.read_output_window(auto_show=had_import_error_modal)
        err_cnt = int(output.get("error_count") or 0)
        if had_import_error_modal and err_cnt == 0:
            err_cnt = max(1, len(output.get("errors", [])))
            output["error_count"] = err_cnt

        check_res: dict[str, Any] | None = None
        if run_check and err_cnt == 0:
            try:
                check_res = self.accept_and_check(save_after=False)
                output = check_res["output_window"]
                err_cnt = int(output.get("error_count") or 0)
            except Exception:
                pass

        saved_dmd_path: str | None = None
        save_error: str | None = None
        if target_p is not None and err_cnt == 0:
            cur_win = self.find_designer_window() or post_win
            saved_dmd_path, save_modals = self._save_project_as_if_prompted(
                cur_win,
                target_p,
                overwrite=overwrite,
                pre_state=pre_dmd_state,
            )
            modal_titles.extend(save_modals)
            if saved_dmd_path is None:
                cur_sz = target_p.stat().st_size if target_p.is_file() else 0
                save_error = (
                    f"Target .dmd file was not written or updated on disk by Save As "
                    f"({target_p}, current_size={cur_sz} bytes)."
                )

        imported_ok = (err_cnt == 0) and (not had_import_error_modal)
        ok = imported_ok and (target_p is None or saved_dmd_path is not None)
        errors_list = list(output.get("errors", []))
        if save_error:
            errors_list.append(save_error)

        self.safety.record_audit(
            "dmd_import_project",
            target=target_dmd_path or str(src),
            status="ok" if ok else ("save_failed" if imported_ok else "import_errors"),
            details={
                "source": str(src),
                "backup": backup_path,
                "errors": err_cnt,
                "modals": modal_titles,
                "saved_dmd_path": saved_dmd_path,
                "save_error": save_error,
            },
        )
        res_dict: dict[str, Any] = {
            "ok": ok,
            "imported": imported_ok,
            "error_count": err_cnt + (1 if save_error else 0),
            "warning_count": int(output.get("warning_count") or 0),
            "message_count": int(output.get("message_count") or 0),
            "errors": errors_list,
            "warnings": output.get("warnings", []),
            "source_txt_path": str(src),
            "target_dmd_path": str(target_p) if target_p else None,
            "saved_dmd_path": saved_dmd_path,
            "backup_path": backup_path,
            "modals_handled": modal_titles,
            "static_validation": validation,
            "program_check": check_res,
            "output_window": output,
        }
        if save_error:
            res_dict["save_error"] = save_error
        return res_dict

    def insert_instructions_from_file(
        self,
        snippet_txt_path: str,
        *,
        mode: str = "as_rungs",  # "as_rungs" or "as_code_blocks"
        target_code_block: str = "$Main",
        position: str = "end",  # "beginning", "end", or "before_rung"
        before_rung_number: int | None = None,
        doc_import_method: str = "merge_txt_priority",
        ignore_mem_config: bool = False,
        accept_and_check_after: bool = True,
        validate_first: bool = True,
    ) -> dict[str, Any]:
        """Insert ladder rungs or whole code-blocks into the currently open BRX project (preserves SYS_CONFIG)."""
        self.safety.check_write_allowed(
            "dmd_insert_instructions", target=target_code_block, is_live_plc_action=False
        )
        src = Path(snippet_txt_path)
        if not src.is_file():
            raise FileNotFoundError(f"Snippet file not found: {src}")

        validation: dict[str, Any] | None = None
        if validate_first:
            validation = validate_mnemonics(src.read_text(encoding="utf-8", errors="replace"))
            if not validation["valid"]:
                return {
                    "inserted": False,
                    "blocked_by_static_validation": True,
                    "validation": validation,
                }

        win = self._require_designer()
        self._ensure_ide_unblocked(win)
        try:
            self.backend.invoke_menu(win.handle, self._menu("insert_instructions"))
        except UIAutomationError:
            self.backend.send_keys(win.handle, DESIGNER_SHORTCUTS["toggle_edit_mode"])
            time.sleep(0.3)
            self.backend.invoke_menu(win.handle, self._menu("insert_instructions"))

        dlg = self._wait_for_dialog(win, timeout=6.0)
        if not dlg:
            raise UIAutomationError("Insert Instructions from File dialog did not open.")

        self._complete_file_dialog(dlg.handle, str(src), submit_labels=["Open", "OK"])
        time.sleep(0.4)

        opt_dlg = self._wait_for_dialog(win, timeout=4.0)
        if opt_dlg:
            if mode == "as_code_blocks":
                self._try_select_radio(opt_dlg.handle, r".*As Code Blocks.*")
            else:
                self._try_select_radio(opt_dlg.handle, r".*As Rungs.*")
                try:
                    self.backend.perform_control_action(
                        opt_dlg.handle,
                        ControlSpec(control_type="ComboBox", found_index=0),
                        "select_combo",
                        target_code_block,
                        timeout=1.5,
                    )
                except Exception:
                    pass
                if position == "beginning":
                    self._try_select_radio(opt_dlg.handle, r".*Beginning.*")
                elif position == "before_rung" and before_rung_number is not None:
                    self._try_select_radio(opt_dlg.handle, r".*Before Rung.*")
                    try:
                        self.backend.perform_control_action(
                            opt_dlg.handle,
                            ControlSpec(control_type="Edit", found_index=0),
                            "set_text",
                            str(before_rung_number),
                            timeout=1.5,
                        )
                    except Exception:
                        pass
                else:
                    self._try_select_radio(opt_dlg.handle, r".*At End.*")

            doc_map = {
                "merge_prj_priority": r".*PRJ Priority.*",
                "merge_txt_priority": r".*TXT Priority.*",
                "ignore": r".*Ignore Element.*",
            }
            if doc_import_method in doc_map:
                self._try_select_radio(opt_dlg.handle, doc_map[doc_import_method])

            try:
                self.backend.perform_control_action(
                    opt_dlg.handle,
                    ControlSpec(name_regex=r".*Ignore MEM_CONFIG.*", control_type="CheckBox"),
                    "set_checkbox",
                    ignore_mem_config,
                    timeout=1.0,
                )
            except Exception:
                pass

            self._try_click_button(opt_dlg.handle, ["OK", "Insert"])
            time.sleep(0.45)

        check_res = self.accept_and_check(save_after=False) if accept_and_check_after else None
        output = check_res["output_window"] if check_res else self.read_output_window()

        self.safety.record_audit(
            "dmd_insert_instructions",
            target=target_code_block,
            details={"source": str(src), "mode": mode, "errors": output["error_count"]},
        )
        return {
            "inserted": output["error_count"] == 0,
            "source_txt_path": str(src),
            "mode": mode,
            "target_code_block": target_code_block,
            "static_validation": validation,
            "accept_and_check": check_res,
            "output_window": output,
        }

    def import_element_doc(
        self,
        csv_path: str,
        *,
        behavior: str = "merge_csv_priority",
    ) -> dict[str, Any]:
        """Automate File -> Import -> Element Documentation (DMD0215)."""
        self.safety.check_write_allowed(
            "dmd_import_element_doc", target=csv_path, is_live_plc_action=False
        )
        src = Path(csv_path)
        if not src.is_file():
            raise FileNotFoundError(f"Element Documentation CSV not found: {src}")

        win = self._require_designer()
        self._ensure_ide_unblocked(win)
        self.backend.invoke_menu(win.handle, self._menu("import_doc"))
        dlg = self._wait_for_dialog(win, timeout=6.0)
        if not dlg:
            raise UIAutomationError("Import Element Documentation dialog did not open.")

        behavior_map = {
            "merge_project_priority": r".*Project Priority.*",
            "merge_csv_priority": r".*CSV File Priority.*",
            "delete_existing": r".*Delete Existing.*",
        }
        if behavior in behavior_map:
            self._try_select_radio(dlg.handle, behavior_map[behavior])

        self._complete_file_dialog(dlg.handle, str(src), submit_labels=["Open", "OK"])
        time.sleep(0.5)
        output = self.read_output_window()
        return {"imported": output["error_count"] == 0, "csv_path": str(src), "output_window": output}

    def export_element_doc(self, output_csv_path: str, *, cmore_format: bool = False) -> dict[str, Any]:
        """Automate File -> Export -> Element Documentation."""
        win = self._require_designer()
        self._ensure_ide_unblocked(win)
        out = Path(output_csv_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        self.backend.invoke_menu(win.handle, self._menu("export_doc"))
        dlg = self._wait_for_dialog(win, timeout=6.0)
        if not dlg:
            raise UIAutomationError("Export Element Documentation dialog did not open.")
        if cmore_format:
            self._try_select_radio(dlg.handle, r".*C-more.*")
        self._complete_file_dialog(dlg.handle, str(out), submit_labels=["Save", "OK"], overwrite=True)
        time.sleep(0.5)
        prompt = self.backend.get_active_dialog(win.pid, win.handle)
        if prompt and "instruction toolbox" not in (prompt.title or "").lower():
            self._try_click_button(prompt.handle, ["No", "OK", "Yes"])
        return {"exported": out.is_file(), "output_csv_path": str(out)}

    # -----------------------------------------------------------------------
    # Online Connection, System Config, High-Level BRX Hardware Tools (P2-3)
    # -----------------------------------------------------------------------

    def connect_plc(
        self,
        *,
        link_name: str = "MySim",
        sync_action: str = "ask",
    ) -> dict[str, Any]:
        """Open PLC -> Connect... and connect using an existing Communication Link."""
        win = self._require_designer()
        self._ensure_ide_unblocked(win)
        self.backend.invoke_menu(win.handle, self._menu("connect_plc"))
        dlg = self._wait_for_dialog(win, timeout=6.0)
        if not dlg:
            raise UIAutomationError("Connect to PLC dialog did not open.")

        try:
            self.backend.perform_control_action(
                dlg.handle,
                ControlSpec(name_regex=rf".*{re.escape(link_name)}.*"),
                "click",
                timeout=3.0,
            )
        except Exception:
            pass
        self._try_click_button(dlg.handle, ["Connect", "OK"])
        time.sleep(1.0)

        sync_dlg = self.backend.get_active_dialog(win.pid, win.handle)
        sync_info = None
        if sync_dlg and "instruction toolbox" not in (sync_dlg.title or "").lower():
            sync_info = sync_dlg.to_dict()
            if sync_action == "use_disk":
                self._try_click_button(sync_dlg.handle, ["Use Disk", "Disk", "OK"])
            elif sync_action == "use_plc":
                self._try_click_button(sync_dlg.handle, ["Use PLC", "PLC", "OK"])

        return {
            "connected_attempt": True,
            "link_name": link_name,
            "sync_dialog": sync_info,
            "state": self.get_state(),
        }

    def open_system_config(
        self, section: str = "cpu_configuration", *, include_tree: bool = True
    ) -> dict[str, Any]:
        """Open (or reuse already-open) System Configuration and navigate to the specified tree section."""
        win = self._require_designer()
        self._ensure_ide_unblocked(win, allow_system_config=True)

        # P0-1: Check if System Configuration is already open before invoking 'Configure' again!
        existing_dlg = self.backend.get_active_dialog(win.pid, win.handle)
        reused = False
        if existing_dlg and "system configuration" in (existing_dlg.title or "").lower():
            self.backend.focus_window(existing_dlg.handle)
            dlg: WindowInfo | None = existing_dlg
            reused = True
        else:
            dlg = self._invoke_dialog_command(
                win,
                toolbar_button="Configure",
                menu_key="system_config",
                dialog_timeout=6.0,
            )
        if not dlg:
            raise UIAutomationError("System Configuration dialog did not open.")

        tree_path = self.SYSTEM_CONFIG_SECTIONS.get(section.lower().strip(), section)
        navigated = False
        try:
            self.backend.perform_control_action(
                dlg.handle,
                ControlSpec(control_type="Tree", found_index=0),
                "select_tree_item",
                tree_path,
                timeout=2.5,
            )
            navigated = True
        except Exception:
            leaf = tree_path.split("->")[-1]
            try:
                self.backend.perform_control_action(
                    dlg.handle,
                    ControlSpec(name_regex=rf".*{re.escape(leaf)}.*", control_type="TreeItem"),
                    "click",
                    timeout=2.0,
                )
                navigated = True
            except Exception:
                pass

        return {
            "dialog": dlg.to_dict(),
            "reused_existing_dialog": reused,
            "requested_section": section,
            "tree_path": tree_path,
            "navigated": navigated,
            "controls": (
                self.backend.inspect_tree(dlg.handle, max_depth=4) if include_tree else []
            ),
        }

    def add_rack_module(
        self,
        part_number: str,
        *,
        category: str | None = None,
        slot_index: int | None = None,
        base_index: int = 0,
    ) -> dict[str, Any]:
        """P2-3: Add a BRX expansion module to Manual I/O Configuration (handles 250% DPI #32768 context menu & row wrap)."""
        self.safety.check_write_allowed(
            "dmd_add_rack_module", target=part_number, is_live_plc_action=False
        )
        part_key = part_number.strip().upper()
        mod_meta = next(
            (v for k, v in BRX_EXPANSION_MODULES.items() if k.upper() == part_key),
            None,
        )
        resolved_cat = category or (str(mod_meta["category"]) if mod_meta else None)
        if not resolved_cat:
            raise ValueError(
                f"Unknown BRX module '{part_number}'. Pass `category` explicitly (e.g. 'Discrete Input', "
                "'Discrete Output', 'Analog Input', 'Analog Output', 'Temperature', 'Communications')."
            )

        win = self._require_designer()
        sc = self.open_system_config("io", include_tree=True)
        dlg_handle = int(sc["dialog"]["handle"])

        # Enable Manual I/O Configuration if currently set to Automatic
        self._try_select_radio(dlg_handle, r".*Manual.*")
        self._try_click_button(dlg_handle, ["Manual", "Enable Manual"])

        cat_candidates = RACK_MENU_CATEGORY_ALIASES.get(resolved_cat, [resolved_cat])
        menu_res: dict[str, Any] | None = None

        # Strategy A: Click 'Add Module' / 'Insert' button if present on dialog, else right-click rack canvas
        clicked_add_btn = self._try_click_button(dlg_handle, ["Add Module", "Add...", "Insert Module"])
        if not clicked_add_btn:
            # Compute target slot click on visual BRX rack canvas (wraps every 4 expansion modules after CPU)
            dlg_rect = sc["dialog"].get("rect", {})
            dlg_w = int(dlg_rect.get("width", 900) or 900)
            dlg_h = int(dlg_rect.get("height", 650) or 650)
            eff_slot = slot_index if (slot_index is not None and slot_index >= 1) else 1
            # Row 0 holds CPU (col 0) + Slots 1..4 (cols 1..4); Row 1 holds Slots 5..8, etc.
            row = eff_slot // 5
            col = eff_slot % 5
            rel_x = int(dlg_w * (0.36 + 0.12 * col))
            rel_y = int(dlg_h * (0.34 + 0.16 * row))
            self.backend.click_coordinates(
                dlg_handle, rel_x, rel_y, button="right", relative=True
            )

        last_err: Exception | None = None
        for cat_label in cat_candidates:
            paths_to_try = (
                [[cat_label, part_key], ["Add Module", cat_label, part_key]]
                if clicked_add_btn
                else [["Add Module", cat_label, part_key], ["Insert Module", cat_label, part_key]]
            )
            for mpath in paths_to_try:
                try:
                    menu_res = self.backend.select_win32_popup_menu(win.pid, mpath)
                    break
                except Exception as exc:
                    last_err = exc
            if menu_res is not None:
                break

        if menu_res is None and last_err is not None:
            raise UIAutomationError(
                f"Could not select '{part_key}' under category '{resolved_cat}' in I/O Configuration: {last_err}"
            ) from last_err

        self.safety.record_audit(
            "dmd_add_rack_module",
            target=part_key,
            details={"category": resolved_cat, "slot_index": slot_index, "base_index": base_index},
        )
        return {
            "added": True,
            "part_number": part_key,
            "category": resolved_cat,
            "slot_index": slot_index,
            "base_index": base_index,
            "module_spec": mod_meta,
            "menu_selection": menu_res,
        }

    def configure_serial_port(
        self,
        *,
        device_name: str = "@IntSerial",
        port_index: int = 1,
        function_mode: str | None = None,
        wiring_mode: str | None = None,
        baud_rate: int | str | None = None,
        data_bits: int | str | None = None,
        parity: str | None = None,
        stop_bits: int | str | None = None,
        station_address: int | None = None,
        apply_and_close: bool = True,
    ) -> dict[str, Any]:
        """P2-3: Atomically configure BRX onboard (@IntSerial), POM, or BX-SERIO (ports 1..4) serial settings."""
        self.safety.check_write_allowed(
            "dmd_configure_serial_port",
            target=f"{device_name}:port{port_index}",
            is_live_plc_action=False,
        )
        win = self._require_designer()

        # Check if 'Edit Serial Port Settings' is already the active modal child dialog
        active = self.backend.get_active_dialog(win.pid, win.handle)
        if not (active and "serial port" in (active.title or "").lower()):
            is_serio = "serio" in device_name.lower()
            sc = self.open_system_config("module" if is_serio else "cpu", include_tree=False)
            sc_handle = int(sc["dialog"]["handle"])

            if is_serio:
                try:
                    self.backend.perform_control_action(
                        sc_handle,
                        ControlSpec(name_regex=r".*SERIO.*"),
                        "double_click",
                        timeout=2.0,
                    )
                    time.sleep(0.3)
                except Exception:
                    pass
                mod_dlg = self.backend.get_active_dialog(win.pid, win.handle) or sc["dialog"]
                mod_handle = mod_dlg.handle if isinstance(mod_dlg, WindowInfo) else int(mod_dlg["handle"])
                port_idx0 = max(0, int(port_index) - 1)
                try:
                    self.backend.perform_control_action(
                        mod_handle,
                        ControlSpec(name_regex=r".*(Settings|Configure|Port).*", control_type="Button", found_index=port_idx0),
                        "click",
                        timeout=2.0,
                    )
                    time.sleep(0.3)
                except Exception:
                    pass
            else:
                self._try_click_button(sc_handle, ["Serial Port...", "Settings...", "Setup Serial..."])
                time.sleep(0.3)

            active = self.backend.get_active_dialog(win.pid, win.handle)

        if not active:
            raise UIAutomationError("Serial Port Settings dialog is not open.")

        dlg_h = active.handle
        applied: dict[str, Any] = {}

        if function_mode:
            if self._try_select_radio(dlg_h, rf".*{re.escape(function_mode)}.*"):
                applied["function_mode"] = function_mode
            else:
                try:
                    self.backend.perform_control_action(
                        dlg_h,
                        ControlSpec(control_type="ComboBox", found_index=0),
                        "select_combo",
                        function_mode,
                        timeout=1.5,
                    )
                    applied["function_mode"] = function_mode
                except Exception:
                    pass

        # Drive Win32 MFC ComboBoxes atomically (CB_FINDSTRINGEXACT / CB_SELECTSTRING + CBN_SELCHANGE)
        combo_settings: list[tuple[str, str | None]] = [
            ("baud_rate", str(baud_rate) if baud_rate is not None else None),
            ("data_bits", str(data_bits) if data_bits is not None else None),
            ("parity", parity),
            ("stop_bits", str(stop_bits) if stop_bits is not None else None),
            ("wiring_mode", wiring_mode),
        ]
        visible_controls = self.backend.inspect_tree(dlg_h, max_depth=3)
        combo_count = sum(1 for c in visible_controls if c.get("control_type") == "ComboBox") or 6

        for key, val in combo_settings:
            if val is None:
                continue
            matched = False
            for c_idx in range(combo_count):
                try:
                    self.backend.perform_control_action(
                        dlg_h,
                        ControlSpec(control_type="ComboBox", found_index=c_idx),
                        "select_combo",
                        val,
                        timeout=0.8,
                    )
                    applied[key] = val
                    matched = True
                    break
                except Exception:
                    continue
            if not matched:
                applied[f"{key}_unmatched"] = val

        if station_address is not None:
            try:
                self.backend.perform_control_action(
                    dlg_h,
                    ControlSpec(control_type="Edit", found_index=0),
                    "set_text",
                    str(station_address),
                    timeout=1.2,
                )
                applied["station_address"] = station_address
            except Exception:
                pass

        if apply_and_close:
            self._try_click_button(dlg_h, ["OK", "Apply"])
            time.sleep(0.25)

        self.safety.record_audit(
            "dmd_configure_serial_port",
            target=f"{device_name}:port{port_index}",
            details=applied,
        )
        return {
            "configured": True,
            "device_name": device_name,
            "port_index": port_index,
            "applied": applied,
            "dialog_title": active.title,
        }

    def get_io_mappings(
        self,
        *,
        cpu_model: str | None = None,
        expansion_modules: list[str] | None = None,
        project_txt_path: str | None = None,
        read_live_dialog: bool = True,
    ) -> dict[str, Any]:
        """P2-3: Return exact BRX X, Y, WX, WY I/O mappings (deterministic calculation + optional live UI table)."""
        resolved_cpu = cpu_model.strip() if cpu_model else None

        # Resolve CPU model from project_txt_path (or companion <stem>_EXPORT_DMD.txt) if not explicitly given
        if not resolved_cpu and project_txt_path:
            p = Path(project_txt_path)
            if p.suffix.lower() == ".dmd":
                cand = p.with_name(f"{p.stem}_EXPORT_DMD.txt")
                if cand.is_file():
                    p = cand
            if p.is_file():
                proj = parse_project_export(p.read_text(encoding="utf-8", errors="replace"))
                resolved_cpu = proj.plc_model

        live_rows: list[str] = []
        win = self.find_designer_window() if read_live_dialog else None
        if win is not None:
            if not resolved_cpu:
                open_dmd = self._resolve_open_dmd_file(win)
                if open_dmd is not None:
                    auto_txt = open_dmd.with_name(f"{open_dmd.stem}_EXPORT_DMD.txt")
                    if auto_txt.is_file():
                        proj = parse_project_export(
                            auto_txt.read_text(encoding="utf-8", errors="replace")
                        )
                        resolved_cpu = proj.plc_model
            try:
                sc = self.open_system_config("io_mappings", include_tree=False)
                live_rows = self.backend.read_list_or_text_controls(int(sc["dialog"]["handle"]))
            except Exception:
                live_rows = []

        calculated: dict[str, Any] | None = None
        if resolved_cpu:
            calculated = calculate_brx_io_map(resolved_cpu, expansion_modules)

        return {
            "cpu_model": resolved_cpu,
            "expansion_modules": list(expansion_modules or []),
            "calculated_map": calculated,
            "live_io_mappings_rows": live_rows,
            "rules": BRX_IO_MAPPING_RULES,
        }

    # -----------------------------------------------------------------------
    # PLC Download, Upload, Mode, Change Value
    # -----------------------------------------------------------------------

    def download_to_plc(
        self,
        *,
        target_label: str = "BRX_PLC",
        dmd_path_for_backup: str | None = None,
        force_all: bool = False,
        switch_to_run_after: bool = False,
        project_notes: str | None = None,
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        """Safety-guarded Write Project to PLC (Shift+F9 / DMD0360)."""
        self.safety.check_write_allowed(
            "dmd_download_to_plc",
            target=target_label,
            confirm_live_plc=confirm_live_plc,
            is_live_plc_action=True,
        )
        backup_path = (
            self.safety.backup_file(dmd_path_for_backup, reason="pre_plc_download")
            if dmd_path_for_backup
            else None
        )

        win = self._require_designer()
        self.backend.send_keys(win.handle, DESIGNER_SHORTCUTS["save_project"])
        time.sleep(0.3)

        dlg = self._invoke_dialog_command(
            win,
            shortcut=DESIGNER_SHORTCUTS["write_to_plc"],
            menu_key="write_to_plc",
            dialog_timeout=6.0,
        )
        if not dlg:
            output = self.read_output_window()
            raise UIAutomationError(
                f"Project Download dialog did not appear. Output Window errors: {output['errors']}"
            )

        if force_all:
            try:
                self.backend.perform_control_action(
                    dlg.handle,
                    ControlSpec(name_regex=r".*Force download.*", control_type="CheckBox"),
                    "set_checkbox",
                    True,
                    timeout=1.5,
                )
            except Exception:
                pass

        try:
            self.backend.perform_control_action(
                dlg.handle,
                ControlSpec(name_regex=r".*Switch to RUN.*", control_type="CheckBox"),
                "set_checkbox",
                switch_to_run_after,
                timeout=1.5,
            )
        except Exception:
            pass

        if project_notes:
            try:
                self.backend.perform_control_action(
                    dlg.handle,
                    ControlSpec(control_type="Edit", found_index=0),
                    "set_text",
                    project_notes,
                    timeout=1.5,
                )
            except Exception:
                pass

        self._try_click_button(dlg.handle, ["OK", "Download", "Write"])
        time.sleep(1.2)

        prompts_handled: list[str] = []
        for _ in range(4):
            prompt = self.backend.get_active_dialog(win.pid, win.handle)
            if not prompt or "instruction toolbox" in (prompt.title or "").lower():
                break
            prompts_handled.append(prompt.title)
            self._try_click_button(prompt.handle, ["Yes", "OK"])
            time.sleep(0.4)

        output = self.read_output_window()
        self.safety.record_audit(
            "dmd_download_to_plc",
            target=target_label,
            status="ok" if output["error_count"] == 0 else "errors",
            details={
                "force_all": force_all,
                "switch_to_run_after": switch_to_run_after,
                "backup_path": backup_path,
                "prompts_handled": prompts_handled,
            },
        )
        return {
            "downloaded": output["error_count"] == 0,
            "target": target_label,
            "backup_path": backup_path,
            "prompts_handled": prompts_handled,
            "output_window": output,
        }

    def upload_from_plc(self) -> dict[str, Any]:
        """Read Project from PLC (Ctrl+F9)."""
        win = self._require_designer()
        dlg = self._invoke_dialog_command(
            win,
            shortcut=DESIGNER_SHORTCUTS["read_from_plc"],
            menu_key="read_from_plc",
            dialog_timeout=2.5,
        )
        if dlg:
            self._try_click_button(dlg.handle, ["Yes", "OK"])
            time.sleep(0.8)
        return {"uploaded": True, "state": self.get_state()}

    def set_plc_mode(
        self,
        mode: str,
        *,
        target_label: str = "BRX_PLC",
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        """Safety-guarded Set PLC Mode dialog automation (Ctrl+Shift+R / PLC -> PLC Modes)."""
        desired = mode.upper().strip()
        if desired not in {"RUN", "PROGRAM", "STOP"}:
            raise ValueError("mode must be 'RUN' or 'PROGRAM' (STOP).")
        if desired == "STOP":
            desired = "PROGRAM"

        self.safety.check_write_allowed(
            "dmd_set_plc_mode",
            target=target_label,
            confirm_live_plc=confirm_live_plc,
            is_live_plc_action=True,
        )

        win = self._require_designer()
        dlg = self._invoke_dialog_command(
            win,
            shortcut=DESIGNER_SHORTCUTS["set_plc_mode"],
            menu_key="plc_modes",
            dialog_timeout=6.0,
        )
        if not dlg:
            raise UIAutomationError("Set PLC Mode dialog did not open (is Designer online?).")

        controls_before = self.backend.inspect_tree(dlg.handle, max_depth=3)
        radio_re = r"^Run$" if desired == "RUN" else r"^Program$"
        self._try_select_radio(dlg.handle, radio_re)
        self._try_click_button(dlg.handle, ["OK"])
        time.sleep(0.4)

        self.safety.record_audit(
            "dmd_set_plc_mode", target=target_label, details={"requested_mode": desired}
        )
        return {
            "mode_requested": desired,
            "target": target_label,
            "dialog_controls_seen": len(controls_before),
        }

    def change_value(
        self,
        element: str,
        new_value: str | None = None,
        *,
        write: bool = False,
        target_label: str = "BRX_PLC",
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        """Read or write any PLC memory element via Debug -> Change Value (Ctrl+Shift+F2)."""
        if write:
            self.safety.check_write_allowed(
                "dmd_change_value",
                target=f"{target_label}:{element}",
                confirm_live_plc=confirm_live_plc,
                is_live_plc_action=True,
            )

        win = self._require_designer()
        dlg = self._invoke_dialog_command(
            win,
            shortcut=DESIGNER_SHORTCUTS["change_value"],
            menu_key="change_value",
            dialog_timeout=5.0,
        )
        if not dlg:
            raise UIAutomationError("Change Value dialog did not open (ensure Designer is online).")

        self.backend.perform_control_action(
            dlg.handle,
            ControlSpec(control_type="Edit", found_index=0),
            "set_text",
            element,
        )
        self._try_click_button(dlg.handle, ["Read from PLC", "Read"])
        time.sleep(0.25)

        if write and new_value is not None:
            self.backend.perform_control_action(
                dlg.handle,
                ControlSpec(control_type="Edit", found_index=1),
                "set_text",
                str(new_value),
            )
            self._try_click_button(dlg.handle, ["Write to PLC", "Write"])
            time.sleep(0.25)
            self.safety.record_audit(
                "dmd_change_value",
                target=f"{target_label}:{element}",
                details={"new_value": new_value},
            )

        snapshot = self.backend.inspect_tree(dlg.handle, max_depth=3)
        return {
            "element": element,
            "wrote": write,
            "new_value": new_value if write else None,
            "dialog_snapshot": snapshot,
        }

    # -----------------------------------------------------------------------
    # Generic UI Inspection, Actions, and Screenshots
    # -----------------------------------------------------------------------

    def inspect_ui(
        self,
        *,
        target: str = "active_dialog_or_main",
        max_depth: int = 4,
        filter_text: str | None = None,
    ) -> dict[str, Any]:
        """Return live UIA control tree (including screen center_x/center_y & window-relative rel_center_x/rel_center_y)."""
        win = self._resolve_target_window(target)
        tree = self.backend.inspect_tree(
            win.handle, max_depth=max_depth, filter_text=filter_text
        )
        return {"window": win.to_dict(), "control_count": len(tree), "controls": tree}

    def screenshot(
        self, *, target: str = "active_dialog_or_main", save_path: str | None = None
    ) -> tuple[bytes, dict[str, Any]]:
        """Capture PNG screenshot of Do-more Designer, active dialog, or Simulator."""
        win = self._resolve_target_window(target)
        png = self.backend.capture_screenshot_png(win.handle)
        saved_to: str | None = None
        if save_path:
            p = Path(save_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(png)
            saved_to = str(p)
        return png, {"window": win.to_dict(), "bytes": len(png), "saved_to": saved_to}

    def ui_action(
        self,
        *,
        action: str,
        target: str = "active_dialog_or_main",
        name: str | None = None,
        name_regex: str | None = None,
        automation_id: str | None = None,
        control_type: str | None = None,
        class_name: str | None = None,
        found_index: int = 0,
        value: Any = None,
        menu_path: str | None = None,
        keys: str | None = None,
        x: int | None = None,
        y: int | None = None,
        button: str = "left",
        double: bool = False,
        relative: bool = True,
        coord_mode: str | None = None,
    ) -> dict[str, Any]:
        """Universal precision UIA/Win32 interaction tool for any Do-more Designer 2.11.x dialog."""
        win = self._resolve_target_window(target)
        act = action.lower().strip()

        if act == "invoke_menu":
            if not menu_path:
                raise ValueError("menu_path is required for invoke_menu.")
            self.backend.invoke_menu(win.handle, menu_path)
            return {"status": "ok", "action": act, "menu_path": menu_path}

        if act == "click_toolbar_button":
            btn_label = name or str(value or "")
            if not btn_label:
                raise ValueError("name (or value) is required for click_toolbar_button.")
            return self.backend.click_toolbar_button(win.handle, btn_label)

        if act == "send_keys":
            if not keys:
                raise ValueError("keys is required for send_keys.")
            self.backend.send_keys(win.handle, keys)
            return {"status": "ok", "action": act, "keys": keys}

        if act in ("click_coords", "right_click_coords"):
            if x is None or y is None:
                raise ValueError("x and y coordinates are required.")
            eff_rel = relative
            if coord_mode:
                cm = coord_mode.strip().lower()
                if cm in ("screen", "absolute"):
                    eff_rel = False
                elif cm in ("window", "relative"):
                    eff_rel = True
            btn = "right" if act == "right_click_coords" else button
            return self.backend.click_coordinates(
                win.handle, x, y, button=btn, double=double, relative=eff_rel
            )

        if act == "close_dialog":
            self.backend.send_keys(win.handle, "{ESC}")
            return {"status": "ok", "action": act, "window": win.title}

        spec = ControlSpec(
            name=name,
            name_regex=name_regex,
            automation_id=automation_id,
            control_type=control_type,
            class_name=class_name,
            found_index=found_index,
        )
        return self.backend.perform_control_action(win.handle, spec, act, value=value)

    # -----------------------------------------------------------------------
    # Internal Helpers
    # -----------------------------------------------------------------------

    def _resolve_target_window(self, target: str) -> WindowInfo:
        t = target.lower().strip()
        if t == "simulator":
            wins = self.backend.find_windows(process_name=self.SIM_PROC)
            if not wins:
                wins = self.backend.find_windows(title_regex=r".*Do-more.*Simulator.*")
            if not wins:
                raise UIAutomationError("Do-more Simulator (DmSim.exe) window not found.")
            return wins[0]

        main = self._require_designer()
        if t == "main":
            return main
        dlg = self.backend.get_active_dialog(main.pid, main.handle)
        if t == "active_dialog":
            if not dlg:
                raise UIAutomationError("No active modal dialog found in Do-more Designer.")
            return dlg
        return dlg or main

    def _dismiss_post_save_modals(
        self,
        win: WindowInfo | None = None,
        *,
        source_dlg_handle: int = 0,
        overwrite: bool = True,
        max_wait: float | None = None,
    ) -> list[str]:
        """Handle 'Confirm Save As' (Yes/No) followed by 'File Properties - <Name>.dmd' (OK)."""
        handled: list[str] = []
        budget = (
            max_wait
            if max_wait is not None
            else (2.6 if isinstance(self.backend, WindowsUIABackend) else 0.12)
        )
        deadline = time.monotonic() + budget
        quiet_ticks = 0

        while True:
            main_win = self.find_designer_window() or win
            if main_win is None:
                break
            dlg = self.backend.get_active_dialog(main_win.pid, main_win.handle)
            if (
                dlg is None
                or (source_dlg_handle and dlg.handle == source_dlg_handle)
                or "instruction toolbox" in (dlg.title or "").lower()
            ):
                if not isinstance(self.backend, WindowsUIABackend):
                    break
                quiet_ticks += 1
                if main_win.is_enabled and quiet_ticks >= 3:
                    break
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.15)
                continue

            title = dlg.title or ""
            t_low = title.lower().strip()

            if any(
                k in t_low
                for k in ("confirm save as", "overwrite", "replace", "already exists")
            ):
                quiet_ticks = 0
                handled.append(title)
                if overwrite:
                    if not self._try_click_button(dlg.handle, ["Yes", "OK"]):
                        self.backend.send_keys(dlg.handle, "%y")
                else:
                    self._try_click_button(dlg.handle, ["No", "Cancel"])
                    break
                time.sleep(0.25 if isinstance(self.backend, WindowsUIABackend) else 0.02)
                continue

            if "file properties" in t_low:
                quiet_ticks = 0
                handled.append(title)
                if not self._try_click_button(dlg.handle, ["OK", "Save"]):
                    self.backend.send_keys(dlg.handle, "{ENTER}")
                time.sleep(0.30 if isinstance(self.backend, WindowsUIABackend) else 0.02)
                continue

            # Leave non-Save-As dialogs (e.g. 'Import Successful', 'Insert Instructions from File') for caller
            break

        return handled

    def _is_same_file_dialog_open(
        self,
        dlg_handle: int,
        dlg_title: str | None = None,
    ) -> bool:
        main_win = self.find_designer_window()
        if main_win is None:
            return False
        cur = self.backend.get_active_dialog(main_win.pid, main_win.handle)
        if cur is None:
            return False
        got = (cur.title or "").strip().lower()
        if got.startswith("importing") or any(
            k in got
            for k in (
                "import successful",
                "import error",
                "import warning",
                "confirm save as",
                "file properties",
            )
        ):
            return False
        if cur.handle == dlg_handle:
            return True
        if dlg_title:
            want = dlg_title.strip().lower()
            if want and got == want:
                return True
        return False

    def _wait_until_file_dialog_closes(
        self,
        dlg_handle: int,
        dlg_title: str | None,
        timeout: float,
    ) -> bool:
        deadline = time.monotonic() + timeout
        while True:
            if not self._is_same_file_dialog_open(dlg_handle, dlg_title):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.10 if isinstance(self.backend, WindowsUIABackend) else 0.02)

    def _try_click_file_dialog_submit(self, dlg_handle: int, submit_labels: list[str]) -> bool:
        """Click Open/Save on Win11 file dialogs strictly via IDOK (automation_id='1') first.

        Win32 ComboBox dropdown arrows also expose control_type='Button', name='Open',
        automation_id='DropDown'. Resolving automation_id='1' (class_name='Button') FIRST
        guarantees we always click the real confirm button instead of a ComboBox arrow.
        """
        for spec in (
            ControlSpec(automation_id="1", control_type="Button", class_name="Button"),
            ControlSpec(automation_id="1", control_type="Button"),
            ControlSpec(automation_id="1", control_type="SplitButton"),
        ):
            try:
                self.backend.perform_control_action(
                    dlg_handle,
                    spec,
                    "click",
                    timeout=0.75,
                )
                return True
            except Exception:
                continue

        if self._try_click_button(dlg_handle, submit_labels, timeout=0.75):
            return True
        if self._try_click_button(
            dlg_handle,
            submit_labels,
            control_types=("SplitButton",),
            timeout=0.6,
        ):
            return True
        return False

    def _complete_file_dialog(
        self,
        dlg_handle: int,
        full_path: str,
        *,
        submit_labels: list[str],
        overwrite: bool = True,
        dlg_title: str | None = None,
    ) -> list[str]:
        # Windows 11 Open dialogs ('Import Project', 'Open') use ComboBoxEx32 -> Edit auto_id='1148',
        # whereas Windows 11 Save As dialogs use AppControlHost -> Edit auto_id='1001' ('File name:').
        is_open_dialog = any("open" in lbl.lower() for lbl in submit_labels)
        if is_open_dialog:
            edit_specs = (
                ControlSpec(automation_id="1148", name_regex=r".*File name.*", control_type="Edit"),
                ControlSpec(automation_id="1148", control_type="Edit"),
                ControlSpec(automation_id="1001", name_regex=r".*File name.*", control_type="Edit"),
                ControlSpec(name_regex=r"^File name:?$", control_type="Edit"),
                ControlSpec(automation_id="1152", control_type="Edit"),
                ControlSpec(automation_id="1001", control_type="Edit"),
                ControlSpec(control_type="Edit", found_index=0),
            )
        else:
            edit_specs = (
                ControlSpec(automation_id="1001", name_regex=r".*File name.*", control_type="Edit"),
                ControlSpec(automation_id="1001", control_type="Edit"),
                ControlSpec(automation_id="1148", control_type="Edit"),
                ControlSpec(name_regex=r"^File name:?$", control_type="Edit"),
                ControlSpec(automation_id="1152", control_type="Edit"),
                ControlSpec(control_type="Edit", found_index=0),
            )

        eff_title = dlg_title
        if not eff_title:
            main_w = self.find_designer_window()
            if main_w is not None:
                cur_d = self.backend.get_active_dialog(main_w.pid, main_w.handle)
                if cur_d is not None and cur_d.handle == dlg_handle:
                    eff_title = cur_d.title

        matched_spec: ControlSpec | None = None
        for spec in edit_specs:
            try:
                self.backend.perform_control_action(
                    dlg_handle, spec, "set_text", full_path, timeout=0.8
                )
                matched_spec = spec
                break
            except Exception:
                continue
        if matched_spec is None:
            raise UIAutomationError(f"Could not locate File Name edit box in dialog {dlg_handle}.")

        clicked = self._try_click_file_dialog_submit(dlg_handle, submit_labels)
        if not clicked:
            self.backend.send_keys(dlg_handle, "{ENTER}")

        # Verify the file dialog actually closed (or advanced to Confirm Save As / File Properties / Importing)
        close_wait = 0.85 if isinstance(self.backend, WindowsUIABackend) else 0.05
        if not self._wait_until_file_dialog_closes(dlg_handle, eff_title, timeout=close_wait):
            # Fallback 1: Focus the matched 'File name:' Edit box directly and press {ENTER}
            try:
                self.backend.perform_control_action(
                    dlg_handle, matched_spec, "click", timeout=0.5
                )
            except Exception:
                pass
            self.backend.send_keys(dlg_handle, "{END}{ENTER}")

            if not self._wait_until_file_dialog_closes(dlg_handle, eff_title, timeout=close_wait):
                # Fallback 2: Alt+O (Open) or Alt+S (Save)
                alt_submit = "%o" if is_open_dialog else "%s"
                self.backend.send_keys(dlg_handle, alt_submit)

                if not self._wait_until_file_dialog_closes(dlg_handle, eff_title, timeout=close_wait):
                    try:
                        self.backend.send_keys(dlg_handle, "{ESC}")
                    except Exception:
                        pass
                    raise UIAutomationError(
                        f"File dialog '{eff_title or dlg_handle}' did not accept or submit path '{full_path}'."
                    )

        # Handle 'Confirm Save As' -> 'File Properties - <Name>.dmd' chain on Windows 11
        time.sleep(0.15 if isinstance(self.backend, WindowsUIABackend) else 0.02)
        return self._dismiss_post_save_modals(
            source_dlg_handle=dlg_handle,
            overwrite=overwrite,
        )

    def _try_click_button(
        self,
        dlg_handle: int,
        labels: list[str],
        *,
        control_types: tuple[str, ...] = ("Button",),
        timeout: float = 1.0,
    ) -> bool:
        for ctype in control_types:
            for label in labels:
                try:
                    self.backend.perform_control_action(
                        dlg_handle,
                        ControlSpec(
                            name_regex=rf"^\s*&?{re.escape(label)}\s*$",
                            control_type=ctype,
                        ),
                        "click",
                        timeout=timeout,
                    )
                    return True
                except Exception:
                    continue
        return False

    def _try_select_radio(self, dlg_handle: int, name_regex: str) -> bool:
        try:
            self.backend.perform_control_action(
                dlg_handle,
                ControlSpec(name_regex=name_regex, control_type="RadioButton"),
                "select_radio",
                True,
                timeout=1.5,
            )
            return True
        except Exception:
            return False
