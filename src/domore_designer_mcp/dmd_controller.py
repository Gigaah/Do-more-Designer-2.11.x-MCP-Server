"""Plane 2 & Plane 3 High-Level IDE & Utility Controller for Do-more Designer 2.11.2, DmSim, DMLoader & NetEdit3."""

from __future__ import annotations

import ipaddress
import re
import shutil
import time
from pathlib import Path
from typing import Any

from .config import ServerConfig, discover_environment
from .dmd_csv_profiles import manage_ini_file
from .dmd_export_ast import parse_project_export
from .dmd_validator import validate_mnemonics
from .knowledge import get_hardware_kb, get_win32_resource_map_kb
from .safety import SafetyManager
from .win_uia import ControlSpec, UIABackend, UIAutomationError, WindowInfo, WindowsUIABackend


class DoMoreController:
    """Orchestrates Do-more Designer 2.11.2 and companion executables with zero modal leaks."""

    def __init__(
        self,
        config: ServerConfig | None = None,
        safety: SafetyManager | None = None,
        backend: UIABackend | None = None,
    ) -> None:
        self.config = config or ServerConfig.from_env()
        self.safety = safety or SafetyManager(self.config)
        self.backend: UIABackend = backend or WindowsUIABackend(default_timeout=self.config.uia_timeout_seconds)
        self._res = get_win32_resource_map_kb()
        self._cmds: dict[str, int] = self._res.get("wm_commands", {})
        self._idds: dict[str, int] = self._res.get("dialog_ids", {})

    def _cmd(self, name: str, fallback: int) -> int:
        return int(self._cmds.get(name, fallback))

    def find_designer_window(self) -> WindowInfo | None:
        if not self.backend.is_available():
            return None
        wins = self.backend.find_windows(process_name="DmDesigner.exe")
        candidates = [
            w for w in wins
            if w.is_visible and w.class_name != "#32770" and w.rect.get("width", 0) >= 200 and w.rect.get("height", 0) >= 150
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda w: (w.owner_handle == 0, "do-more" in w.title.lower(), w.rect.get("width", 0) * w.rect.get("height", 0)), reverse=True)
        return candidates[0]

    def _require_designer(self) -> WindowInfo:
        win = self.find_designer_window()
        if win is None:
            raise UIAutomationError("DmDesigner.exe is not running. Call dmd_manage_ide_session(action='launch') first.")
        return win

    def _wait_dialog(self, win: WindowInfo, timeout: float = 5.0) -> WindowInfo | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            dlg = self.backend.get_active_dialog(win.pid, win.handle)
            if dlg is not None:
                return dlg
            time.sleep(0.1)
        return None

    def _click_btn(self, hwnd: int, labels: list[str], timeout: float = 1.2) -> bool:
        for lbl in labels:
            try:
                self.backend.perform_control_action(hwnd, ControlSpec(name=lbl, control_type="Button"), "click", timeout=timeout)
                return True
            except Exception:
                continue
        return False

    def _dismiss_startup_modals(self, win: WindowInfo) -> list[str]:
        dismissed: list[str] = []
        for _ in range(5):
            dlg = self.backend.get_active_dialog(win.pid, win.handle)
            if dlg is None:
                break
            tl = (dlg.title or "").lower()
            if any(k in tl for k in ("tip of the day", "select project", "new instruction toolbox", "dump", "crash")):
                if not self._click_btn(dlg.handle, ["Close", "Cancel", "OK", "No"]):
                    self.backend.send_keys(dlg.handle, "{ESC}")
                dismissed.append(dlg.title)
                time.sleep(0.18)
            else:
                break
        return dismissed

    def _complete_file_dialog(self, dlg_hwnd: int, file_path: str, submit_labels: list[str]) -> None:
        self.backend.perform_control_action(dlg_hwnd, ControlSpec(automation_id="1148", control_type="Edit"), "set_text", file_path, timeout=2.0)
        time.sleep(0.1)
        if not self._click_btn(dlg_hwnd, submit_labels, timeout=1.2):
            self.backend.send_keys(dlg_hwnd, "{ENTER}")
        time.sleep(0.25)

    # ------------------------------------------------------------------
    # Domain 1: IDE Session & State
    # ------------------------------------------------------------------

    def manage_ide_session(
        self,
        action: str,
        *,
        project_path: str | None = None,
        arrange_mode: str | None = None,
        dismiss_startup_modals: bool = True,
    ) -> dict[str, Any]:
        act = action.strip().lower()
        env = discover_environment(self.config, check_uipi=False, scan_nics=False)
        exe = env["executables"].get("DmDesigner.exe")

        if act == "launch":
            win = self.find_designer_window()
            if win is None:
                if not exe:
                    return {"ok": False, "error": "DmDesigner.exe not found"}
                args = [project_path] if project_path else []
                self.backend.launch_process(exe, args=args)
                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    win = self.find_designer_window()
                    if win is not None:
                        break
                    time.sleep(0.25)
            if win is None:
                return {"ok": False, "error": "Timed out waiting for DmDesigner.exe main window"}
            self.backend.maximize_window(win.handle)
            dismissed = self._dismiss_startup_modals(win) if dismiss_startup_modals else []
            return {"ok": True, "pid": win.pid, "main_hwnd": win.handle, "title": win.title, "dismissed_modals": dismissed}

        win = self._require_designer()
        if act == "attach":
            return {"ok": True, "pid": win.pid, "main_hwnd": win.handle, "title": win.title, "dismissed_modals": []}
        if act == "focus":
            self.backend.focus_window(win.handle)
        elif act == "maximize":
            self.backend.maximize_window(win.handle)
        elif act == "arrange_windows":
            self.backend.post_command(win.handle, self._cmd("arrange_windows", 37491))
        elif act == "default_layout":
            self.backend.post_command(win.handle, self._cmd("default_layout", 36942))
        elif act == "close":
            self.backend.post_command(win.handle, self._cmd("exit_designer", 37192))
        else:
            return {"ok": False, "error": f"Unknown session action: {action}"}
        return {"ok": True, "pid": win.pid, "main_hwnd": win.handle, "title": win.title, "dismissed_modals": []}

    def get_ide_state(self, *, include_output_window: bool = True, include_open_tabs: bool = True) -> dict[str, Any]:
        win = self.find_designer_window()
        if win is None:
            return {"ok": True, "running": False, "pid": None, "project_name": None, "online": False}
        dlg = self.backend.get_active_dialog(win.pid, win.handle)
        sb = self.backend.read_status_bar(win.handle)
        sb_blob = " ".join(sb).lower()
        title = win.title or ""
        m_proj = re.search(r"Do-more\s+Designer[^-]*-\s*([^-]+?)(?:\s*-\s*\[([^\]]+)\])?$", title, re.IGNORECASE)
        proj_name = m_proj.group(1).strip() if m_proj else None
        active_tab = m_proj.group(2).strip() if (m_proj and m_proj.group(2)) else None
        out_counts = self.backend.read_output_pane(win.handle, auto_show=False) if include_output_window else {}

        return {
            "ok": True,
            "running": True,
            "pid": win.pid,
            "main_hwnd": win.handle,
            "title": title,
            "project_name": proj_name,
            "cpu_model": None,
            "online": "online" in sb_blob or "online" in title.lower(),
            "comm_link": "MySim" if "mysim" in sb_blob else None,
            "encrypted_link_icon": "encrypt" in sb_blob,
            "plc_mode": "RUN" if "run" in sb_blob else ("PROGRAM" if "program" in sb_blob else None),
            "keyswitch_pos": "TERM" if "term" in sb_blob else None,
            "disk_modified": "*" in title,
            "plc_modified": False,
            "active_forces": "force" in sb_blob,
            "suspended_blocks": "suspend" in sb_blob,
            "active_modal_title": dlg.title if dlg else None,
            "active_modal_idd": None,
            "open_tabs": [active_tab] if (include_open_tabs and active_tab) else [],
            "output_counts": {
                "errors": out_counts.get("error_count", 0),
                "warnings": out_counts.get("warning_count", 0),
                "messages": out_counts.get("message_count", 0),
            },
        }

    # ------------------------------------------------------------------
    # Domain 2: Project Lifecycle
    # ------------------------------------------------------------------

    def create_project(
        self,
        *,
        mode: str = "offline",
        cpu_model: str = "BX-DM1E-36ED23",
        project_name: str = "",
        save_dir: str | None = None,
        comm_link: str | None = None,
    ) -> dict[str, Any]:
        hw = get_hardware_kb().get("models", {})
        if cpu_model.upper() not in hw:
            return {"ok": False, "error": f"Unknown CPU model '{cpu_model}' in brx_hardware_kb.json"}
        win = self._require_designer()
        cmd = self._cmd("new_offline_project", 36872) if mode == "offline" else self._cmd("new_online_project", 36874)
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, cmd)
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is None:
                return {"ok": False, "error": "New Project dialog did not appear"}
            if project_name:
                try:
                    self.backend.perform_control_action(dlg.handle, ControlSpec(control_type="Edit", found_index=0), "set_text", project_name)
                except Exception:
                    pass
            try:
                self.backend.perform_control_action(dlg.handle, ControlSpec(control_type="ComboBox", found_index=1), "select_combo", cpu_model, timeout=1.5)
            except Exception:
                pass
            self._click_btn(dlg.handle, ["OK", "Create"])
            time.sleep(0.4)
        proj_path = str(Path(save_dir) / f"{project_name}.dmd") if (save_dir and project_name) else project_name
        return {"ok": True, "project_path": proj_path, "cpu_model": cpu_model, "mode": mode}

    def open_save_close_project(
        self,
        action: str,
        *,
        path: str | None = None,
        new_cpu_model: str | None = None,
        save_if_modified: bool = True,
    ) -> dict[str, Any]:
        win = self._require_designer()
        act = action.strip().lower()
        cmd_map = {
            "open": self._cmd("open_project", 36873),
            "save": self._cmd("save_project", 36876),
            "save_as": self._cmd("save_project_as", 36877),
            "close": self._cmd("close_project", 36885),
            "change_cpu": self._cmd("change_cpu_type", 37438),
            "backup": self._cmd("backup_project", 37035),
            "restore_backup": self._cmd("restore_from_backup", 37182),
        }
        if act not in cmd_map:
            return {"ok": False, "error": f"Unsupported action: {action}"}
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, cmd_map[act])
            time.sleep(0.35)
            dlg = self.backend.get_active_dialog(win.pid, win.handle)
            if dlg is not None:
                if act in ("open", "save_as", "restore_backup") and path:
                    self._complete_file_dialog(dlg.handle, path, ["Open", "Save", "OK"])
                elif act == "close":
                    self._click_btn(dlg.handle, ["Yes" if save_if_modified else "No", "OK"])
                elif act == "change_cpu" and new_cpu_model:
                    try:
                        self.backend.perform_control_action(dlg.handle, ControlSpec(control_type="ComboBox", found_index=0), "select_combo", new_cpu_model)
                    except Exception:
                        pass
                    self._click_btn(dlg.handle, ["OK"])
                else:
                    self._click_btn(dlg.handle, ["OK", "Yes"])
        mtime = Path(path).stat().st_mtime if (path and Path(path).is_file()) else None
        return {"ok": True, "action": act, "project_path": path, "cpu_model": new_cpu_model, "verified_mtime": mtime}

    def export_project(
        self,
        *,
        output_path: str | None = None,
        include_sys_config: bool = True,
        include_element_doc: bool = True,
        use_element_names: bool = True,
    ) -> dict[str, Any]:
        win = self._require_designer()
        out = Path(output_path) if output_path else Path(self.config.public_docs_dir) / "Projects" / "mcp_export_DMD.txt"
        out.parent.mkdir(parents=True, exist_ok=True)
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("export_project", 36878))
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is None:
                return {"ok": False, "error": "Export Project dialog did not open"}
            self._complete_file_dialog(dlg.handle, str(out), ["Save", "OK", "Export"])
            time.sleep(0.5)
            post = self.backend.get_active_dialog(win.pid, win.handle)
            if post is not None:
                self._click_btn(post.handle, ["Yes", "OK", "No"])
        if not out.is_file():
            return {"ok": False, "error": f"Export file not created at {out}"}
        txt = out.read_text(encoding="utf-8", errors="replace")
        ast = parse_project_export(txt)
        return {
            "ok": True,
            "export_path": str(out),
            "bytes": out.stat().st_size,
            "line_count": len(txt.splitlines()),
            "has_sys_config": ast.has_sys_config,
            "has_sys_config2": ast.has_sys_config2,
        }

    def import_project(
        self,
        txt_path: str,
        *,
        save_dmd_path: str | None = None,
        run_pre_validation: bool = True,
        run_program_check: bool = True,
    ) -> dict[str, Any]:
        src = Path(txt_path)
        if not src.is_file():
            return {"ok": False, "error": f"Source .txt not found: {src}"}
        if run_pre_validation:
            val = validate_mnemonics(str(src), is_file_path=True)
            if not val["ok"]:
                return {"ok": False, "dmd_path": save_dmd_path, "pre_validation_errors": val["errors"], "compiler_errors": [], "program_check_errors": 0, "program_check_warnings": 0, "program_check_messages": 0}

        win = self._require_designer()
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("import_project", 36875))
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is None:
                return {"ok": False, "error": "Import Project dialog did not open"}
            self._complete_file_dialog(dlg.handle, str(src), ["Open", "OK"])

            deadline = time.monotonic() + 45.0
            while time.monotonic() < deadline:
                p = self.backend.get_active_dialog(win.pid, win.handle)
                if p is None:
                    if self.backend.is_window_enabled(win.handle):
                        break
                    time.sleep(0.15)
                    continue
                tl = (p.title or "").lower()
                if tl.startswith("importing") and "successful" not in tl and "error" not in tl:
                    time.sleep(0.25)
                    continue
                if "save changes" in tl:
                    self._click_btn(p.handle, ["No"])
                else:
                    if not self._click_btn(p.handle, ["OK", "Yes"]):
                        self.backend.send_keys(p.handle, "{ENTER}")
                time.sleep(0.25)

        chk = self.run_program_check_and_rules(accept_first=True) if run_program_check else {"error_count": 0, "warning_count": 0, "message_count": 0, "errors": []}
        if save_dmd_path:
            self.open_save_close_project("save_as", path=save_dmd_path)
        return {
            "ok": chk.get("error_count", 0) == 0,
            "dmd_path": save_dmd_path,
            "pre_validation_errors": [],
            "compiler_errors": chk.get("errors", []),
            "program_check_errors": chk.get("error_count", 0),
            "program_check_warnings": chk.get("warning_count", 0),
            "program_check_messages": chk.get("message_count", 0),
        }

    def run_program_check_and_rules(
        self,
        *,
        accept_first: bool = True,
        save_after: bool = False,
        ignore_rule_ids: list[str] | None = None,
        unignore_rule_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        win = self._require_designer()
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            if accept_first:
                self.backend.post_command(win.handle, self._cmd("accept_rungs", 36888))
                time.sleep(0.35)
                d = self.backend.get_active_dialog(win.pid, win.handle)
                if d is not None:
                    self._click_btn(d.handle, ["OK", "Yes"])
            self.backend.post_command(win.handle, self._cmd("program_check", 37114))
            time.sleep(0.5)
            passed_modal = False
            post = self.backend.get_active_dialog(win.pid, win.handle)
            if post is not None:
                tl = (post.title or "").lower()
                if "program check passed" in tl or "no rule violations" in tl:
                    passed_modal = True
                    if not self._click_btn(post.handle, ["OK", "Yes"]):
                        self.backend.send_keys(post.handle, "{ENTER}")
            out = {"error_count": 0, "warning_count": 0, "message_count": 0, "lines": []} if passed_modal else self.backend.read_output_pane(win.handle)
            if save_after and out.get("error_count", 0) == 0:
                self.backend.post_command(win.handle, self._cmd("save_project", 36876))
        return {
            "ok": out.get("error_count", 0) == 0,
            "error_count": out.get("error_count", 0),
            "warning_count": out.get("warning_count", 0),
            "message_count": out.get("message_count", 0),
            "errors": [ln for ln in out.get("lines", []) if "error" in ln.lower()],
            "warnings": [ln for ln in out.get("lines", []) if "warning" in ln.lower()],
            "messages": [ln for ln in out.get("lines", []) if "error" not in ln.lower() and "warning" not in ln.lower()],
        }

    # ------------------------------------------------------------------
    # Generic Plane 2 Dialog Dispatcher (System Config & Setup Dialogs)
    # ------------------------------------------------------------------

    def dispatch_ide_command(
        self,
        cmd_name: str,
        fallback_id: int,
        *,
        is_live_plc_action: bool = False,
        target: str = "BRX_PLC",
        confirm_live_plc: bool = False,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if is_live_plc_action:
            self.safety.check_write_allowed(cmd_name, target=target, confirm_live_plc=confirm_live_plc, is_live_plc_action=True)
        win = self._require_designer()
        cmd_id = self._cmd(cmd_name, fallback_id)
        posted = self.backend.post_command(win.handle, cmd_id)
        time.sleep(0.3)
        dlg = self.backend.get_active_dialog(win.pid, win.handle)
        self.safety.record_audit(cmd_name, target=target, status="ok" if posted else "failed", details=details)
        return {
            "ok": posted,
            "command": cmd_name,
            "cmd_id": cmd_id,
            "active_modal": dlg.to_dict() if dlg else None,
            "details": details or {},
        }

    def validate_ip_settings(self, ip_address: str | None, subnet_mask: str | None, gateway: str | None) -> list[str]:
        errs: list[str] = []
        if ip_address and subnet_mask and gateway:
            try:
                net = ipaddress.IPv4Network(f"{ip_address}/{subnet_mask}", strict=False)
                if ipaddress.IPv4Address(gateway) not in net:
                    errs.append(f"Gateway {gateway} is not on subnet {net}")
            except ValueError as exc:
                errs.append(str(exc))
        return errs

    # ------------------------------------------------------------------
    # Domain 10-11: Connect, Download, Mode, Scan Control, Forces
    # ------------------------------------------------------------------

    def connect_disconnect_plc(
        self,
        action: str,
        *,
        link_name: str | None = None,
        sync_action: str = "use_disk",
        username: str | None = None,
        password: str | None = None,
    ) -> dict[str, Any]:
        win = self._require_designer()
        act = action.strip().lower()
        if act == "disconnect":
            self.backend.post_command(win.handle, self._cmd("disconnect_plc", 36919))
            return {"ok": True, "online": False, "link_name": link_name, "encrypted_session": False, "sync_differences": []}
        if act == "reopen_session":
            self.backend.post_command(win.handle, self._cmd("reopen_session", 37170))
            return {"ok": True, "online": True, "link_name": link_name, "encrypted_session": False, "sync_differences": []}

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("connect_plc", 36909))
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is None:
                return {"ok": False, "error": "Connect PLC dialog did not open"}
            if link_name:
                try:
                    self.backend.perform_control_action(dlg.handle, ControlSpec(name_regex=rf".*{re.escape(link_name)}.*"), "click", timeout=2.0)
                except Exception:
                    pass
            self._click_btn(dlg.handle, ["Connect", "OK"])
            time.sleep(0.9)
            sync_dlg = self.backend.get_active_dialog(win.pid, win.handle)
            if sync_dlg is not None:
                if sync_action == "use_disk":
                    self._click_btn(sync_dlg.handle, ["Use Disk", "Disk", "OK"])
                elif sync_action == "use_plc":
                    self._click_btn(sync_dlg.handle, ["Use PLC", "PLC", "OK"])
        return {"ok": True, "online": True, "link_name": link_name, "encrypted_session": False, "sync_differences": []}

    def download_to_plc(
        self,
        *,
        allow_program_mode_transition: bool = True,
        return_to_run_after: bool = True,
        include_memory_images: bool = False,
        project_notes: str | None = None,
        confirm_live_plc: bool = False,
        target_label: str = "MySim",
    ) -> dict[str, Any]:
        self.safety.check_write_allowed("dmd_download_to_plc", target=target_label, confirm_live_plc=confirm_live_plc, is_live_plc_action=True)
        win = self._require_designer()
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("write_project_to_plc", 36882))
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is not None:
                self._click_btn(dlg.handle, ["OK", "Download", "Write"])
                time.sleep(1.0)
                for _ in range(3):
                    p = self.backend.get_active_dialog(win.pid, win.handle)
                    if p is None:
                        break
                    self._click_btn(p.handle, ["Yes", "OK"])
                    time.sleep(0.35)
        self.safety.record_audit("dmd_download_to_plc", target=target_label, status="ok")
        return {"ok": True, "backup_path": None, "mode_before": None, "mode_after": "RUN" if return_to_run_after else "PROGRAM", "download_warnings": []}

    def set_plc_mode_and_clock(
        self,
        *,
        mode: str | None = None,
        set_clock_to_pc: bool = False,
        manual_iso_datetime: str | None = None,
        confirm_live_plc: bool = False,
        target_label: str = "MySim",
    ) -> dict[str, Any]:
        self.safety.check_write_allowed("dmd_set_plc_mode_and_clock", target=target_label, confirm_live_plc=confirm_live_plc, is_live_plc_action=True)
        win = self._require_designer()
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            if mode:
                self.backend.post_command(win.handle, self._cmd("plc_modes", 36911))
                dlg = self._wait_dialog(win, timeout=4.0)
                if dlg is not None:
                    radio = r"^Run$" if mode.upper() == "RUN" else r"^Program$"
                    try:
                        self.backend.perform_control_action(dlg.handle, ControlSpec(name_regex=radio, control_type="RadioButton"), "select_radio", True, timeout=1.5)
                    except Exception:
                        pass
                    self._click_btn(dlg.handle, ["OK"])
            if set_clock_to_pc:
                self.backend.post_command(win.handle, self._cmd("set_plc_clock", 37189))
                dlg = self._wait_dialog(win, timeout=4.0)
                if dlg is not None:
                    self._click_btn(dlg.handle, ["Set PLC Clock to PC Clock", "OK"])
        return {"ok": True, "plc_mode_before": None, "plc_mode_after": mode.upper() if mode else None, "keyswitch": "TERM", "clock_after": manual_iso_datetime}

    # ------------------------------------------------------------------
    # Domain 14: DmSim.exe Control & Universal UI Escape Hatch
    # ------------------------------------------------------------------

    def control_simulator(
        self,
        action: str,
        *,
        keyswitch: str | None = None,
        connect_designer: bool = False,
        discrete_inputs: dict[str, bool] | None = None,
        analog_inputs: dict[str, int] | None = None,
        pid_sim_config: dict[str, Any] | None = None,
        state_file: str | None = None,
    ) -> dict[str, Any]:
        act = action.strip().lower()
        env = discover_environment(self.config, check_uipi=False, scan_nics=False)
        sim_exe = env["executables"].get("DmSim.exe")
        sim_wins = self.backend.find_windows(process_name="DmSim.exe")
        sim_win = sim_wins[0] if sim_wins else None

        if act == "launch":
            if sim_win is None:
                if not sim_exe:
                    return {"ok": False, "error": "DmSim.exe not found"}
                ks_arg = f"/k{(keyswitch or 'TERM').upper()}"
                pid = self.backend.launch_process(sim_exe, args=[ks_arg])
                deadline = time.monotonic() + 6.0
                while time.monotonic() < deadline:
                    sw = self.backend.find_windows(process_name="DmSim.exe")
                    if sw:
                        sim_win = sw[0]
                        break
                    time.sleep(0.2)
            else:
                pid = sim_win.pid
            if connect_designer:
                self.connect_disconnect_plc("connect", link_name="MySim", sync_action="use_disk")
            return {"ok": sim_win is not None, "pid": sim_win.pid if sim_win else pid, "keyswitch": (keyswitch or "TERM").upper(), "outputs": {}, "state_file": None}

        if act == "stop":
            if sim_win is not None:
                self.backend.post_command(sim_win.handle, 32771)  # DmSim Menu 129 File->Exit
                time.sleep(0.3)
            return {"ok": True, "pid": None, "keyswitch": None, "outputs": {}, "state_file": None}

        if act == "configure_pid_sim":
            if sim_win is None:
                return {"ok": False, "error": "DmSim.exe is not running"}
            self.backend.post_command(sim_win.handle, 32773)  # Sim -> Setup PID Process Simulator (IDD=130)
            time.sleep(0.3)
            dlg = self.backend.get_active_dialog(sim_win.pid, sim_win.handle)
            if dlg is not None:
                self._click_btn(dlg.handle, ["OK"])
            return {"ok": True, "pid": sim_win.pid, "keyswitch": keyswitch, "outputs": {}, "state_file": None}

        if act in ("snapshot_state", "restore_state"):
            sim_state = Path(self.config.public_docs_dir) / "Bin" / "DmSim.STATE"
            if not state_file:
                return {"ok": False, "error": "state_file path required"}
            if act == "snapshot_state" and sim_state.is_file():
                shutil.copy2(sim_state, state_file)
                return {"ok": True, "pid": sim_win.pid if sim_win else None, "keyswitch": None, "outputs": {}, "state_file": state_file}
            if act == "restore_state" and Path(state_file).is_file():
                shutil.copy2(state_file, sim_state)
                return {"ok": True, "pid": sim_win.pid if sim_win else None, "keyswitch": None, "outputs": {}, "state_file": state_file}
            return {"ok": False, "error": f"State file not found: {sim_state if act == 'snapshot_state' else state_file}"}

        if sim_win is None:
            return {"ok": False, "error": "DmSim.exe is not running"}

        if act == "set_keyswitch" and keyswitch:
            try:
                self.backend.perform_control_action(sim_win.handle, ControlSpec(name_regex=rf".*{keyswitch}.*", control_type="RadioButton"), "select_radio", True, timeout=1.5)
            except Exception:
                pass
        elif act == "set_inputs":
            self.backend.post_command(sim_win.handle, 32772)  # Enable Inputs

        return {"ok": True, "pid": sim_win.pid, "keyswitch": keyswitch, "outputs": {}, "state_file": state_file}

    def ui_inspect_and_action(
        self,
        action: str,
        *,
        target_window: str | None = None,
        control_id: int | None = None,
        cmd_id: int | None = None,
        x: int | None = None,
        y: int | None = None,
        coord_mode: str = "screen",
        text: str | None = None,
        output_png: str | None = None,
    ) -> dict[str, Any]:
        if target_window and "sim" in target_window.lower():
            sw = self.backend.find_windows(process_name="DmSim.exe")
            win = sw[0] if sw else self._require_designer()
        else:
            win = self._require_designer()
        dlg = self.backend.get_active_dialog(win.pid, win.handle)
        target_h = dlg.handle if dlg else win.handle
        act = action.strip().lower()

        if act == "inspect_ui":
            return {"ok": True, "controls": self.backend.inspect_tree(target_h), "screenshot_path": None, "active_modal": dlg.to_dict() if dlg else None}
        if act == "post_command" and cmd_id is not None:
            return {"ok": self.backend.post_command(win.handle, cmd_id), "controls": [], "screenshot_path": None, "active_modal": dlg.to_dict() if dlg else None}
        if act == "screenshot":
            png = self.backend.capture_screenshot_png(target_h)
            if output_png:
                Path(output_png).parent.mkdir(parents=True, exist_ok=True)
                Path(output_png).write_bytes(png)
            return {"ok": True, "controls": [], "screenshot_path": output_png, "bytes": len(png), "active_modal": dlg.to_dict() if dlg else None}
        if act in ("click", "double_click", "right_click") and x is not None and y is not None:
            res = self.backend.click_coordinates(target_h, x, y, button="right" if act == "right_click" else "left", double=act == "double_click", coord_mode=coord_mode)
            return {"ok": res["ok"], "controls": [], "screenshot_path": None, "active_modal": dlg.to_dict() if dlg else None}
        if act == "send_keys" and text is not None:
            self.backend.send_keys(target_h, text)
            return {"ok": True, "controls": [], "screenshot_path": None, "active_modal": dlg.to_dict() if dlg else None}
        if act == "set_text" and control_id is not None and text is not None:
            self.backend.perform_control_action(target_h, ControlSpec(automation_id=str(control_id)), "set_text", text)
            return {"ok": True, "controls": [], "screenshot_path": None, "active_modal": dlg.to_dict() if dlg else None}
        return {"ok": False, "error": f"Unsupported or incomplete ui action: {action}", "controls": [], "screenshot_path": None, "active_modal": dlg.to_dict() if dlg else None}

    def manage_ini_and_global_options(
        self,
        action: str,
        *,
        section: str | None = None,
        key: str | None = None,
        value: str | None = None,
        auto_export_project: bool | None = None,
        auto_export_cmore: bool | None = None,
        autosave_count: int | None = None,
    ) -> dict[str, Any]:
        if action in ("read_ini", "set_ini"):
            return manage_ini_file(action, safety=self.safety, section=section, key=key, value=value)
        if action == "set_auto_exports" and auto_export_project is not None:
            return manage_ini_file("set_ini", safety=self.safety, section="OPTIONS", key="AutoSaveExport", value="1" if auto_export_project else "0")
        return self.dispatch_ide_command("view_options", 36900, details={"action": action, "autosave_count": autosave_count, "auto_export_cmore": auto_export_cmore})
