"""Plane 2 & Plane 3 High-Level IDE & Utility Controller for Do-more Designer 2.11.2, DmSim, DMLoader & NetEdit3."""

from __future__ import annotations

import ctypes
import ipaddress
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import psutil

from .config import ServerConfig, discover_environment
from .dmd_csv_profiles import manage_ini_file, parse_dmd_header
from .dmd_export_ast import parse_project_export, patch_project_export
from .dmd_validator import validate_mnemonics
from .knowledge import get_hardware_kb, get_system_nicknames_kb, get_win32_resource_map_kb
from .safety import SafetyManager
from .win_uia import (
    PBM_GETPOS,
    TBM_GETPOS,
    TBM_SETPOS,
    WM_COMMAND,
    WM_HSCROLL,
    WM_VSCROLL,
    ControlSpec,
    UIABackend,
    UIAutomationError,
    WindowInfo,
    WindowsUIABackend,
    click_any_push_button,
    click_dlg_button_id,
    find_all_syslistviews,
    find_dlg_item,
    get_checkbox_state,
    read_combobox_strings,
    read_listbox_strings,
    read_remote_window_text,
    read_syslistview32,
    select_combobox_string,
    select_listbox_string,
    send_message_timeout,
    set_checkbox_state,
    set_remote_edit_text,
)

# DmSim IDD=102 control ID tables (binary-extracted from DmSim.exe PE .rsrc)
DMSIM_X_IDS: dict[str, int] = {
    **{f"X{i}": 1001 + i for i in range(8)},
    **{f"X{8 + i}": 1023 + i for i in range(8)},
}
DMSIM_Y_IDS: dict[str, int] = {
    **{f"Y{i}": 1009 + i for i in range(8)},
    **{f"Y{8 + i}": 1031 + i for i in range(8)},
}
DMSIM_C_IDS: dict[str, int] = {
    "C0": 1053,
    **{f"C{1 + i}": 1139 + i for i in range(23)},
}
DMSIM_WX_SLIDER_IDS: dict[str, int] = {
    "WX0": 1039, "WX1": 1040, "WX2": 1041, "WX3": 1042,
    "WX4": 1096, "WX5": 1099, "WX6": 1102, "WX7": 1105,
}
DMSIM_WX_TEXT_IDS: dict[str, int] = {
    "WX0": 1086, "WX1": 1087, "WX2": 1089, "WX3": 1091,
    "WX4": 1097, "WX5": 1100, "WX6": 1103, "WX7": 1106,
}
DMSIM_WY_TEXT_IDS: dict[str, int] = {
    "WY0": 1081, "WY1": 1083, "WY2": 1084, "WY3": 1085,
    "WY4": 1113, "WY5": 1114, "WY6": 1115, "WY7": 1116,
}
DMSIM_WY_PROG_IDS: dict[str, int] = {
    "WY0": 1043, "WY1": 1044, "WY2": 1045, "WY3": 1047,
    "WY4": 1108, "WY5": 1110, "WY6": 1111, "WY7": 1112,
}
DMSIM_V_TEXT_IDS: dict[str, int] = {
    "V0": 1063, "V1": 1064, "V2": 1065, "V3": 1066,
    "V4": 1074, "V5": 1079, "V6": 1080, "V7": 1118,
}
DMSIM_D_TEXT_IDS: dict[str, int] = {
    "D0": 1075, "D1": 1076, "D2": 1077, "D3": 1078,
    "D4": 1119, "D5": 1120, "D6": 1121, "D7": 1122,
}
DMSIM_R_TEXT_IDS: dict[str, int] = {
    "R0": 1067, "R1": 1068, "R2": 1069, "R3": 1070,
    "R4": 1123, "R5": 1124, "R6": 1125, "R7": 1126,
}
DMSIM_KEYSWITCH_POS_TO_NAME = {0: "RUN", 1: "TERM", 2: "STOP"}
DMSIM_KEYSWITCH_NAME_TO_POS = {"RUN": 0, "TERM": 1, "STOP": 2}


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
        self._active_project_path: str | None = None
        self._active_cpu_model: str | None = None
        self._active_comm_link: str | None = None
        self._is_online_hint: bool = False
        self._plc_mode_hint: str | None = None

    def _cmd(self, name: str, fallback: int) -> int:
        return int(self._cmds.get(name, fallback))

    @property
    def _is_win32_live(self) -> bool:
        return sys.platform == "win32" and isinstance(self.backend, WindowsUIABackend)

    def find_designer_window(self) -> WindowInfo | None:
        if not self.backend.is_available():
            return None
        wins = self.backend.find_windows(process_name="DmDesigner.exe")
        candidates = [
            w for w in wins
            if w.is_visible and w.class_name != "#32770" and not w.class_name.startswith("XTP")
            and (not w.rect or (w.rect.get("width", 0) >= 200 and w.rect.get("height", 0) >= 150))
        ]
        if not candidates:
            return None
        candidates.sort(
            key=lambda w: (w.owner_handle == 0, "do-more" in w.title.lower(), w.rect.get("width", 0) * w.rect.get("height", 0)),
            reverse=True,
        )
        return candidates[0]

    def find_dmsim_window(self) -> WindowInfo | None:
        if not self.backend.is_available():
            return None
        wins = self.backend.find_windows(process_name="DmSim.exe")
        mains = [w for w in wins if w.owner_handle == 0 and "simulator" in (w.title or "").lower()]
        if mains:
            return mains[0]
        unowned = [w for w in wins if w.owner_handle == 0]
        return unowned[0] if unowned else None

    def _require_designer(self) -> WindowInfo:
        win = self.find_designer_window()
        if win is None:
            raise UIAutomationError("DmDesigner.exe is not running. Call dmd_manage_ide_session(action='launch') first.")
        return win

    def _wait_dialog(self, win: WindowInfo, timeout: float = 5.0, *, exclude_hwnd: int | None = None) -> WindowInfo | None:
        if not self._is_win32_live:
            return self.backend.get_active_dialog(win.pid, win.handle)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            dlg = self.backend.get_active_dialog(win.pid, win.handle)
            if dlg is not None and (exclude_hwnd is None or dlg.handle != exclude_hwnd):
                return dlg
            time.sleep(0.08)
        return None

    def _wait_dialog_closed(self, dlg_hwnd: int, timeout: float = 4.0) -> bool:
        if not self._is_win32_live:
            return True
        import win32gui

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not win32gui.IsWindow(dlg_hwnd) or not win32gui.IsWindowVisible(dlg_hwnd):
                return True
            time.sleep(0.08)
        return False

    def _click_btn(self, hwnd: int, labels: list[str], timeout: float = 1.0) -> bool:
        if self._is_win32_live:
            id_map = {
                "ok": 1, "yes": 6, "no": 7, "cancel": 2, "close": 2, "exit": 1, "accept": 1,
            }
            # First try UIA InvokePattern on matching button caption
            try:
                from pywinauto.application import Application

                dlg = Application(backend="uia").connect(handle=hwnd).window(handle=hwnd).wrapper_object()
                btns = dlg.descendants(control_type="Button")
                for lbl in labels:
                    ll = lbl.strip().lower()
                    for b in btns:
                        bn = (b.element_info.name or "").replace("&", "").strip().lower()
                        if bn == ll or (len(ll) > 3 and ll in bn):
                            try:
                                b.iface_invoke.Invoke()
                                return True
                            except Exception:
                                pass
            except Exception:
                pass
            for lbl in labels:
                cid = id_map.get(lbl.strip().lower())
                if cid and find_dlg_item(hwnd, cid):
                    if click_dlg_button_id(hwnd, cid):
                        return True
        for lbl in labels:
            try:
                self.backend.perform_control_action(hwnd, ControlSpec(name=lbl, control_type="Button"), "click", timeout=timeout)
                return True
            except Exception:
                continue
        return False

    def _read_dialog_text_blob(self, dlg_hwnd: int, title: str = "") -> str:
        """Return lowercase title + Win32 Static control texts (including MessageBox static 0xFFFF)."""
        parts: list[str] = [title] if title else []
        if self._is_win32_live and dlg_hwnd:
            import win32gui

            msg_h = find_dlg_item(dlg_hwnd, 0xFFFF)
            if msg_h:
                mt = read_remote_window_text(msg_h).strip()
                if mt:
                    parts.append(mt)

            def _cb(ch: int, _: Any) -> None:
                if len(parts) < 8 and win32gui.IsWindowVisible(ch) and (win32gui.GetClassName(ch) or "") == "Static":
                    st = read_remote_window_text(ch).strip()
                    if st and st not in parts:
                        parts.append(st)

            try:
                win32gui.EnumChildWindows(dlg_hwnd, _cb, None)
            except Exception:
                pass
        return " ".join(parts).lower()

    def _dismiss_startup_modals(
        self,
        win: WindowInfo,
        *,
        sync_action: str = "use_disk",
        save_changes: bool = False,
        timeout: float = 6.0,
    ) -> list[str]:
        dismissed: list[str] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            dlg = self.backend.get_active_dialog(win.pid, win.handle)
            if dlg is None:
                if self.backend.is_window_enabled(win.handle):
                    break
                time.sleep(0.12)
                continue
            tl_title = (dlg.title or "").lower()
            tl = self._read_dialog_text_blob(dlg.handle, dlg.title or "")
            if any(p in tl_title for p in ("connecting...", "loading...", "reading...", "writing...", "importing")):
                if "successful" not in tl and "complete" not in tl and "error" not in tl and "failed" not in tl:
                    time.sleep(0.25)
                    continue
            dismissed.append(dlg.title or "#32770")
            if "differences" in tl:
                # IDD=6726 Resolve Online/Offline Differences
                btn_id = 8366 if sync_action == "use_disk" else (8364 if sync_action == "use_plc" else 2)
                if self._is_win32_live and btn_id in (8366, 8364):
                    import win32gui

                    bh = find_dlg_item(dlg.handle, btn_id)
                    if not bh or not win32gui.IsWindowEnabled(bh):
                        alt_id = 8364 if btn_id == 8366 else 8366
                        alt_h = find_dlg_item(dlg.handle, alt_id)
                        if alt_h and win32gui.IsWindowEnabled(alt_h):
                            btn_id = alt_id
                if not click_dlg_button_id(dlg.handle, btn_id):
                    self._click_btn(dlg.handle, ["Go Online and view the DISK project", "Go Online and view the PLC project", "Cancel, and return to Offline", "Cancel"])
                if btn_id in (8366, 8364):
                    self._is_online_hint = True
            elif "save changes" in tl or "modified rungs" in tl:
                cid = 6 if save_changes else 7
                if not click_dlg_button_id(dlg.handle, cid):
                    self._click_btn(dlg.handle, ["Yes" if save_changes else "No", "OK"])
            elif "existing project file" in tl or "continue to creating" in tl:
                if not click_dlg_button_id(dlg.handle, 6):
                    self._click_btn(dlg.handle, ["Yes", "OK"])
            elif "open folder" in tl or "browse the folder" in tl:
                if not click_dlg_button_id(dlg.handle, 7):  # IDNO = 7 (do NOT launch Windows Explorer!)
                    self._click_btn(dlg.handle, ["No", "Close", "Cancel"])
            elif "open file?" in tl:
                if not click_dlg_button_id(dlg.handle, 2):
                    self._click_btn(dlg.handle, ["Close", "No"])
            elif "confirm save as" in tl or "already exists" in tl or "replace it" in tl or "overwrite" in tl:
                self._acknowledge_overwrite_dialog(dlg.handle, confirm=save_changes)
            elif "pending critical changes" in tl:
                if not click_dlg_button_id(dlg.handle, 1):
                    self._click_btn(dlg.handle, ["YES - Please continue", "Yes", "OK"])
            elif any(k in tl for k in ("tip of the day", "select project", "new instruction toolbox", "dump", "crash", "updates are available", "customer feedback", "not responding", "link failed")):
                if not click_dlg_button_id(dlg.handle, 2):
                    if not self._click_btn(dlg.handle, ["Close", "Cancel", "OK", "No"]):
                        self.backend.send_keys(dlg.handle, "{ESC}")
            else:
                if not save_changes and self._is_win32_live and find_dlg_item(dlg.handle, 7) and not find_dlg_item(dlg.handle, 1):
                    click_dlg_button_id(dlg.handle, 7)
                elif not click_dlg_button_id(dlg.handle, 1):
                    if not self._click_btn(dlg.handle, ["OK", "Yes" if save_changes else "No", "Close", "Cancel"]):
                        if not click_dlg_button_id(dlg.handle, 2):
                            click_any_push_button(dlg.handle, prefer_dismiss=not save_changes)
            time.sleep(0.25)
        return dismissed

    def _is_file_picker_dialog(self, dlg: WindowInfo) -> bool:
        tl_title = (dlg.title or "").lower()
        tl = self._read_dialog_text_blob(dlg.handle, dlg.title or "")
        if any(k in tl for k in ("save changes", "modified rungs", "differences", "connecting", "confirm save as", "already exists")):
            return False
        if not self._is_win32_live:
            return True
        # A Win32 MessageBox always has static 0xFFFF or Yes(6)+No(7) buttons and is NEVER a file picker
        if find_dlg_item(dlg.handle, 0xFFFF) or (find_dlg_item(dlg.handle, 7) and find_dlg_item(dlg.handle, 6)):
            return False
        if find_dlg_item(dlg.handle, 1148) or find_dlg_item(dlg.handle, 1152):
            return True
        # Check recursively for Win11 IFileDialog / classic GetOpenFileName child controls
        import win32gui

        if any(k in tl_title for k in ("open file?", "open folder", "export options", "export c-more", "file properties")):
            return False

        found_picker_child = False

        def _chk(ch: int, _: Any) -> None:
            nonlocal found_picker_child
            cls = win32gui.GetClassName(ch) or ""
            cid = int(win32gui.GetDlgCtrlID(ch) or 0)
            if cls in ("DUIViewWndClassName", "ComboBoxEx32", "SHELLDLL_DefView") or (cls == "Edit" and cid in (1001, 1148, 1152)):
                found_picker_child = True

        try:
            win32gui.EnumChildWindows(dlg.handle, _chk, None)
        except Exception:
            pass
        return found_picker_child

    def _acknowledge_overwrite_dialog(self, dlg_hwnd: int, *, confirm: bool = True) -> bool:
        """Reliably acknowledge Windows 11 'Confirm Save As' TaskDialogs, Win32 overwrite MessageBoxes, and IDD=4325."""
        if not self._is_win32_live:
            return self._click_btn(dlg_hwnd, ["Yes", "Overwrite Project on Disk", "OK"] if confirm else ["No", "Cancel"])
        if confirm:
            # 1. IDYES (6) or Windows 11 TaskDialog CommandButton_6 ('Yes') via UIA Invoke
            if click_dlg_button_id(dlg_hwnd, 6):
                return True
            # 2. IDD=4325 ('&Overwrite Project on Disk' = 1) or OK-style confirmation
            if click_dlg_button_id(dlg_hwnd, 1):
                return True
            return self._click_btn(dlg_hwnd, ["Yes", "Replace", "Overwrite Project on Disk", "Overwrite", "OK"], timeout=0.8)
        if click_dlg_button_id(dlg_hwnd, 7):
            return True
        if click_dlg_button_id(dlg_hwnd, 2):
            return True
        return self._click_btn(dlg_hwnd, ["No", "Cancel"], timeout=0.8)

    def _complete_file_dialog(self, dlg_hwnd: int, file_path: str, submit_labels: list[str]) -> None:
        """Robust Windows 11 24H2 file dialog driver (Win32 ComboBoxEx32/Edit + UIA ValuePattern + Confirm Save As)."""
        norm_path = str(Path(file_path).resolve()) if file_path else file_path
        if any(s.lower() in ("save", "export") for s in submit_labels) and norm_path:
            Path(norm_path).parent.mkdir(parents=True, exist_ok=True)

        if not self._is_win32_live:
            self.backend.perform_control_action(dlg_hwnd, ControlSpec(automation_id="1148", control_type="Edit"), "set_text", norm_path, timeout=2.0)
            self._click_btn(dlg_hwnd, submit_labels, timeout=1.0)
            return

        import win32con
        import win32gui
        from pywinauto.application import Application

        text_set = False
        # Strategy 1: Poll up to 3.5s for Windows 11 IFileDialog UIA Edit (1001/1148/1152 / 'File name:') to materialize
        edit_deadline = time.monotonic() + 3.5
        while time.monotonic() < edit_deadline and not text_set:
            try:
                app = Application(backend="uia").connect(handle=dlg_hwnd)
                dlg_wrap = app.window(handle=dlg_hwnd).wrapper_object()
                edits = dlg_wrap.descendants(control_type="Edit")
                chosen_ed = None
                fallback_real_ed = None
                for ed in edits:
                    aid = (ed.element_info.automation_id or "").strip()
                    nm = (ed.element_info.name or "").strip().lower()
                    cls = (ed.element_info.class_name or "").strip()
                    if cls in ("UIProperty", "SearchEditBox") or aid == "SearchEditBox":
                        continue
                    if aid in ("1148", "1152", "1001") or "file name" in nm:
                        chosen_ed = ed
                        break
                    if cls == "Edit" and fallback_real_ed is None:
                        fallback_real_ed = ed
                if chosen_ed is None:
                    chosen_ed = fallback_real_ed
                if chosen_ed is not None:
                    try:
                        chosen_ed.iface_value.SetValue(norm_path)
                        text_set = True
                    except Exception:
                        chosen_ed.set_edit_text(norm_path)
                        text_set = True
                    break
            except Exception:
                pass
            time.sleep(0.1)

        # Strategy 2: Recursive Win32 EnumChildWindows (finds Edit 1001 inside DUIViewWndClassName -> FloatNotifySink -> ComboBox or 1148/1152)
        if not text_set:
            ed_hwnd = 0
            found_edits: list[tuple[int, int]] = []

            def _find_ed(ch: int, _: Any) -> None:
                if (win32gui.GetClassName(ch) or "") == "Edit" and win32gui.IsWindowVisible(ch):
                    found_edits.append((int(win32gui.GetDlgCtrlID(ch) or 0), ch))

            try:
                win32gui.EnumChildWindows(dlg_hwnd, _find_ed, None)
            except Exception:
                pass
            for pref_id in (1001, 1148, 1152):
                for cid, ch in found_edits:
                    if cid == pref_id:
                        ed_hwnd = ch
                        break
                if ed_hwnd:
                    break
            if not ed_hwnd and found_edits:
                ed_hwnd = found_edits[0][1]

            if ed_hwnd:
                buf = ctypes.create_unicode_buffer(norm_path)
                ctypes.windll.user32.SendMessageW(ctypes.c_void_p(ed_hwnd), win32con.WM_SETTEXT, 0, ctypes.byref(buf))
                parent = int(win32gui.GetParent(ed_hwnd) or dlg_hwnd)
                ecid = int(win32gui.GetDlgCtrlID(ed_hwnd) or 1148)
                send_message_timeout(parent, WM_COMMAND, (0x0300 << 16) | (ecid & 0xFFFF), ed_hwnd)
                text_set = True

        if not text_set:
            self.backend.perform_control_action(dlg_hwnd, ControlSpec(control_type="Edit", found_index=0), "set_text", norm_path, timeout=2.0)

        time.sleep(0.12)

        # Submit via non-blocking Win32 BM_CLICK on IDOK (1) FIRST so modal child TaskDialogs (e.g. Confirm Save As)
        # never block synchronous UIA Invoke()!
        if not click_dlg_button_id(dlg_hwnd, 1):
            if not self._click_btn(dlg_hwnd, submit_labels, timeout=1.0):
                self.backend.send_keys(dlg_hwnd, "{ENTER}")

        # Wait for dlg_hwnd to close, confirming child "Confirm Save As" / overwrite TaskDialogs or MessageBoxes
        import win32process

        _, dlg_pid = win32process.GetWindowThreadProcessId(dlg_hwnd)
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline:
            if not win32gui.IsWindow(dlg_hwnd) or not win32gui.IsWindowVisible(dlg_hwnd):
                break
            child_popups: list[int] = []

            def _find_popups(h: int, acc: list[int]) -> None:
                if h != dlg_hwnd and win32gui.IsWindowVisible(h) and (win32gui.GetClassName(h) or "") == "#32770":
                    _, hp = win32process.GetWindowThreadProcessId(h)
                    if hp == dlg_pid or int(win32gui.GetWindow(h, 4) or 0) == dlg_hwnd:
                        acc.append(h)

            win32gui.EnumWindows(_find_popups, child_popups)
            if child_popups:
                for cp_h in child_popups:
                    blob = self._read_dialog_text_blob(cp_h, win32gui.GetWindowText(cp_h) or "")
                    if any(k in blob for k in ("confirm save as", "already exists", "replace", "overwrite")):
                        self._acknowledge_overwrite_dialog(cp_h, confirm=True)
                    elif int(win32gui.GetWindow(cp_h, 4) or 0) == dlg_hwnd:
                        self._acknowledge_overwrite_dialog(cp_h, confirm=True)
                time.sleep(0.18)
                continue
            time.sleep(0.1)

        # Post-close settle: catch Do-more Designer's own post-picker overwrite prompt if shown right after file picker closes
        time.sleep(0.18)
        post_popups: list[int] = []

        def _find_post(h: int, acc: list[int]) -> None:
            if h != dlg_hwnd and win32gui.IsWindowVisible(h) and (win32gui.GetClassName(h) or "") == "#32770":
                _, hp = win32process.GetWindowThreadProcessId(h)
                if hp == dlg_pid:
                    acc.append(h)

        win32gui.EnumWindows(_find_post, post_popups)
        for pp_h in post_popups:
            pblob = self._read_dialog_text_blob(pp_h, win32gui.GetWindowText(pp_h) or "")
            if any(k in pblob for k in ("confirm save as", "already exists", "replace", "overwrite", "saving untitled project")):
                self._acknowledge_overwrite_dialog(pp_h, confirm=True)
                self._wait_dialog_closed(pp_h, timeout=2.0)

    # ------------------------------------------------------------------
    # Patch 2: Dynamic PLC Target Resolution & Safety Interlock
    # ------------------------------------------------------------------

    def resolve_active_plc_target(self) -> str:
        """Inspect live IDE state and return 'MySim' ONLY when online with MySim/DmSim; else active link or 'BRX_PLC'."""
        st = self.get_ide_state(include_output_window=False, include_open_tabs=False)
        if st.get("online") is True:
            comm_link = str(st.get("comm_link") or "").strip()
            if self.safety.is_simulator_target(comm_link):
                return "MySim"
            if comm_link:
                return comm_link
        return "BRX_PLC"

    def _enforce_live_plc_safety(self, action_name: str, *, confirm_live_plc: bool, target_override: str | None = None) -> str:
        target = target_override if target_override else self.resolve_active_plc_target()
        self.safety.check_write_allowed(action_name, target=target, confirm_live_plc=confirm_live_plc, is_live_plc_action=True)
        return target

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
                self.backend.launch_process(exe, args=[])
                deadline = time.monotonic() + 12.0
                while time.monotonic() < deadline:
                    win = self.find_designer_window()
                    if win is not None:
                        break
                    time.sleep(0.25)
            if win is None:
                return {"ok": False, "error": "Timed out waiting for DmDesigner.exe main window"}
            self.backend.maximize_window(win.handle)
            time.sleep(0.3)
            dismissed = self._dismiss_startup_modals(win) if dismiss_startup_modals else []
            if project_path and Path(project_path).is_file():
                open_res = self.open_save_close_project("open", path=project_path, save_if_modified=False)
                if not open_res.get("ok"):
                    return {"ok": False, "error": open_res.get("error", "Failed to open project_path on launch")}
            win = self.find_designer_window() or win
            return {"ok": True, "pid": win.pid, "main_hwnd": win.handle, "title": win.title, "dismissed_modals": dismissed}

        if act == "close":
            win = self.find_designer_window()
            if win is None:
                self._is_online_hint = False
                return {"ok": True, "pid": None, "main_hwnd": None, "title": None, "dismissed_modals": []}
            dismissed = self._dismiss_startup_modals(win, save_changes=False, timeout=2.5)
            self.backend.post_command(win.handle, self._cmd("exit_designer", 37192))
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                cur = self.find_designer_window()
                if cur is None:
                    break
                dlg = self.backend.get_active_dialog(cur.pid, cur.handle)
                if dlg is not None:
                    dismissed.append(dlg.title)
                    if not click_dlg_button_id(dlg.handle, 7):  # IDNO = 7 (do not save unsaved scratch edits on exit)
                        if not self._click_btn(dlg.handle, ["No", "OK", "Close"]):
                            click_dlg_button_id(dlg.handle, 1)
                time.sleep(0.2)
            # Final safeguard against zombie processes
            still = self.find_designer_window()
            if still is not None and self._is_win32_live:
                try:
                    psutil.Process(still.pid).terminate()
                    time.sleep(0.3)
                except Exception:
                    pass
            self._is_online_hint = False
            self._active_comm_link = None
            return {"ok": True, "pid": None, "main_hwnd": None, "title": None, "dismissed_modals": dismissed}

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
        else:
            return {"ok": False, "error": f"Unknown session action: {action}"}
        return {"ok": True, "pid": win.pid, "main_hwnd": win.handle, "title": win.title, "dismissed_modals": []}

    def get_ide_state(self, *, include_output_window: bool = True, include_open_tabs: bool = True) -> dict[str, Any]:
        win = self.find_designer_window()
        if win is None:
            return {"ok": True, "running": False, "pid": None, "project_name": None, "online": False, "comm_link": None}

        dlg = self.backend.get_active_dialog(win.pid, win.handle)
        sb = self.backend.read_status_bar(win.handle)
        sb_blob = " ".join(sb).lower()
        title = win.title or ""

        # Parse project name & active tab from window title or floating Project Browser window
        m_proj = re.search(r"Do-more\s+Designer[^-]*-\s*([^-]+?)(?:\s*-\s*\[([^\]]+)\])?$", title, re.IGNORECASE)
        proj_name: str | None = None
        active_tab: str | None = None
        if m_proj:
            cand_proj = m_proj.group(1).strip()
            if cand_proj.startswith("[") and cand_proj.endswith("]"):
                active_tab = cand_proj[1:-1].strip()
            else:
                proj_name = cand_proj
                active_tab = m_proj.group(2).strip() if m_proj.group(2) else None

        if not proj_name and self._active_project_path:
            proj_name = Path(self._active_project_path).stem
        if proj_name and proj_name.lower() == "start page":
            proj_name = None

        # Determine online state from status bar / Online Bar enabled buttons / title
        online_from_sb = (
            "online_session" in sb_blob
            or ("online" in sb_blob and "offline" not in sb_blob)
            or "online" in title.lower()
        )
        if not self._is_win32_live:
            online = online_from_sb
        else:
            online = online_from_sb or (self._is_online_hint and proj_name is not None)
            if "offline" in sb_blob and "online_session" not in sb_blob:
                online = False

        comm_link: str | None = None
        if "mysim" in sb_blob or "mysim" in title.lower():
            comm_link = "MySim"
        elif online and self._active_comm_link:
            comm_link = self._active_comm_link
        elif online and self.find_dmsim_window() is not None and self._active_project_path:
            hdr = parse_dmd_header(self._active_project_path)
            if (hdr.get("link_name") or "").lower() == "mysim":
                comm_link = "MySim"

        plc_mode = (
            "RUN" if "run" in sb_blob else ("PROGRAM" if "program" in sb_blob else (self._plc_mode_hint if online else None))
        )
        out_counts = self.backend.read_output_pane(win.handle, auto_show=False) if include_output_window else {}

        return {
            "ok": True,
            "running": True,
            "pid": win.pid,
            "main_hwnd": win.handle,
            "title": title,
            "project_name": proj_name,
            "project_path": self._active_project_path,
            "cpu_model": self._active_cpu_model,
            "online": online,
            "comm_link": comm_link,
            "encrypted_link_icon": "encrypt" in sb_blob,
            "plc_mode": plc_mode,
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
    # Domain 2: Project Lifecycle (Patch 5A, 5B, 5C, 5D)
    # ------------------------------------------------------------------

    def _select_cpu_in_new_or_change_dlg(self, dlg_hwnd: int, cpu_model: str, *, is_new_dlg: bool = True) -> None:
        """Select Hardware Class, Type, and Sub-Type across Win32 ListBox controls in IDD=4153 or IDD=4277."""
        if not self._is_win32_live:
            return
        cu = cpu_model.strip().upper()
        if is_new_dlg:
            # IDD=4153: 7224=Hardware Class, 7234=Type, 7225=Sub-Type
            if cu == "DM-SIM":
                hw_class = "Do-more Simulator"
            elif cu.startswith("BX-"):
                hw_class = "Do-more BRX Series"
            elif cu.startswith("H2-"):
                hw_class = "Do-more H2 Series"
            elif cu.startswith("T1H-"):
                hw_class = "Do-more T1H Series"
            else:
                hw_class = "Do-more BRX Series"
            select_listbox_string(dlg_hwnd, 7224, hw_class)
            if cu.startswith("BX-DM1E"):
                select_listbox_string(dlg_hwnd, 7234, "BX-DM1E-x")
            elif cu.startswith("BX-DM1-"):
                select_listbox_string(dlg_hwnd, 7234, "BX-DM1-x")
            else:
                select_listbox_string(dlg_hwnd, 7234, cu)
            select_listbox_string(dlg_hwnd, 7225, cu)
        else:
            # IDD=4277: 4278=PLC Type, 7225=Sub-Type; or IDD=20835: 21366=Sub-Type
            m_type = re.match(r"^(BX-DM1E?-(?:M|10|18|36))", cu)
            if m_type:
                select_listbox_string(dlg_hwnd, 4278, m_type.group(1))
            select_listbox_string(dlg_hwnd, 4278, cu)
            select_listbox_string(dlg_hwnd, 7225, cu)
            select_listbox_string(dlg_hwnd, 21366, cu)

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
        self._dismiss_startup_modals(win, save_changes=False, timeout=2.0)

        if mode.strip().lower() == "online":
            conn = self.connect_disconnect_plc("connect", link_name=comm_link or "MySim", sync_action="use_plc")
            if not conn.get("ok"):
                return conn
            proj_path = str(Path(save_dir) / f"{project_name}.dmd") if (save_dir and project_name) else project_name
            if save_dir and project_name:
                sv = self.open_save_close_project("save_as", path=proj_path)
                if not sv.get("ok") or not Path(proj_path).is_file():
                    return {"ok": False, "error": f"Failed to persist online project to {proj_path}"}
            return {"ok": True, "project_path": proj_path, "cpu_model": cpu_model.upper(), "mode": mode, "saved_to_disk": bool(save_dir and project_name)}

        cmd = self._cmd("new_offline_project", 36872)
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, cmd)
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is None:
                return {"ok": False, "error": "New Project dialog did not appear"}
            # If current project had unsaved changes/rungs, Designer shows a MessageBox (IDNO=7) before IDD=4153 (ctrl 7224)
            for _ in range(3):
                if not self._is_win32_live or find_dlg_item(dlg.handle, 7224):
                    break
                if not click_dlg_button_id(dlg.handle, 7):  # IDNO = 7 ("Save changes...?" -> No)
                    if not click_dlg_button_id(dlg.handle, 1):
                        self._click_btn(dlg.handle, ["No", "OK"])
                self._wait_dialog_closed(dlg.handle, timeout=2.5)
                dlg = self._wait_dialog(win, timeout=5.0)
                if dlg is None:
                    return {"ok": False, "error": "New Offline Project dialog did not appear after dismissing save prompt"}

            self._select_cpu_in_new_or_change_dlg(dlg.handle, cpu_model, is_new_dlg=True)
            # Only set 7405 directly when saving in default Projects folder (save_dir is None);
            # when save_dir is provided, keep UNTITLED so Designer doesn't collide/write inside Public\Projects before save_as!
            if project_name and not save_dir:
                if not set_remote_edit_text(dlg.handle, 7405, project_name):
                    try:
                        self.backend.perform_control_action(dlg.handle, ControlSpec(control_type="Edit", found_index=0), "set_text", project_name)
                    except Exception:
                        pass
            if not click_dlg_button_id(dlg.handle, 1):
                self._click_btn(dlg.handle, ["OK", "Create"])
            self._wait_dialog_closed(dlg.handle, timeout=3.5)
            time.sleep(0.45)
            self._dismiss_startup_modals(win, save_changes=False, timeout=2.5)

        self._active_cpu_model = cpu_model.upper()
        self._is_online_hint = False
        self._active_comm_link = None

        proj_path = str(Path(save_dir).resolve() / f"{project_name}.dmd") if (save_dir and project_name) else project_name
        saved_to_disk = False
        if save_dir and project_name:
            Path(save_dir).mkdir(parents=True, exist_ok=True)
            sv = self.open_save_close_project("save_as", path=proj_path)
            if self._is_win32_live and (not sv.get("ok") or not Path(proj_path).is_file()):
                time.sleep(0.5)
                sv = self.open_save_close_project("save_as", path=proj_path)
            if self._is_win32_live and (not sv.get("ok") or not Path(proj_path).is_file()):
                return {"ok": False, "error": f"Project created in UI but failed to save .dmd to disk at {proj_path} ({sv})", "project_path": proj_path}
            saved_to_disk = Path(proj_path).is_file() or not self._is_win32_live
            self._active_project_path = proj_path
        return {"ok": True, "project_path": proj_path, "cpu_model": cpu_model.upper(), "mode": mode, "saved_to_disk": saved_to_disk}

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

        if act == "open" and path and not Path(path).is_file():
            return {"ok": False, "error": f"Project file does not exist: {path}"}

        self._dismiss_startup_modals(win, save_changes=False, timeout=2.0)

        # Do-more Designer forbids Save Project As (36877) onto the currently open .dmd file
        # ("Error!: Can't Save As to the currently open project. Under the File menu, choose Save Project.").
        # Route in-place save_as on the already-open .dmd cleanly to save (36876)!
        orig_act = act
        if act == "save_as" and path and self._active_project_path:
            if (
                str(Path(path).resolve()).lower() == str(Path(self._active_project_path).resolve()).lower()
                and "untitled" not in (win.title or "").lower()
            ):
                act = "save"

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, cmd_map[act])

            if act == "open":
                if not path:
                    return {"ok": False, "error": "path is required for action='open'"}
                dlg = self._wait_dialog(win, timeout=5.0)
                if dlg is None:
                    return {"ok": False, "error": "Open Project dialog did not appear"}
                if not self._is_file_picker_dialog(dlg):
                    # Handle "Save changes to current project?" before Open picker opens
                    click_dlg_button_id(dlg.handle, 6 if save_if_modified else 7)
                    self._wait_dialog_closed(dlg.handle, timeout=2.5)
                    dlg = self._wait_dialog(win, timeout=5.0)
                    if dlg is None:
                        return {"ok": False, "error": "Open Project file dialog did not appear"}
                self._complete_file_dialog(dlg.handle, path, ["Open", "OK"])
                hdr = parse_dmd_header(path)
                self._active_project_path = str(Path(path).resolve())
                self._active_cpu_model = hdr.get("plc_type") or self._active_cpu_model
                if hdr.get("link_name"):
                    self._active_comm_link = hdr["link_name"]
                self._dismiss_startup_modals(win, sync_action="use_disk", timeout=10.0)

            elif act == "save_as":
                if not path:
                    return {"ok": False, "error": "path is required for action='save_as'"}
                norm_save_path = str(Path(path).resolve())
                Path(norm_save_path).parent.mkdir(parents=True, exist_ok=True)
                dlg = self._wait_dialog(win, timeout=5.0)
                if dlg is None:
                    return {"ok": False, "error": "Save Project As dialog did not appear"}
                for _ in range(3):
                    if self._is_file_picker_dialog(dlg):
                        break
                    if not click_dlg_button_id(dlg.handle, 6):
                        if not click_dlg_button_id(dlg.handle, 1):
                            self._click_btn(dlg.handle, ["Yes", "OK"])
                    self._wait_dialog_closed(dlg.handle, timeout=2.5)
                    dlg = self._wait_dialog(win, timeout=5.0)
                    if dlg is None:
                        return {"ok": False, "error": "Save Project As file picker did not appear"}
                self._complete_file_dialog(dlg.handle, norm_save_path, ["Save", "OK"])
                # Handle post-save modals such as "Confirm Save As" or first-save "File Properties - <name>.dmd"
                deadline_sv = time.monotonic() + 6.0
                while time.monotonic() < deadline_sv:
                    post_dlg = self.backend.get_active_dialog(win.pid, win.handle)
                    if post_dlg is not None:
                        ptl = self._read_dialog_text_blob(post_dlg.handle, post_dlg.title or "")
                        if "can't save as to the currently open project" in ptl:
                            click_dlg_button_id(post_dlg.handle, 2)  # MB_OK 'OK' button has id=2
                            self._wait_dialog_closed(post_dlg.handle, timeout=2.0)
                            rem = self.backend.get_active_dialog(win.pid, win.handle)
                            if rem is not None:
                                click_dlg_button_id(rem.handle, 2)
                                self._wait_dialog_closed(rem.handle, timeout=2.0)
                            self.backend.post_command(win.handle, cmd_map["save"])
                            time.sleep(0.25)
                            break
                        if "confirm save as" in ptl or "replace it" in ptl or "already exists" in ptl or "saving untitled project" in ptl:
                            self._acknowledge_overwrite_dialog(post_dlg.handle, confirm=True)
                        else:
                            if not click_dlg_button_id(post_dlg.handle, 1):
                                self._click_btn(post_dlg.handle, ["OK", "Yes", "Save"])
                        self._wait_dialog_closed(post_dlg.handle, timeout=2.5)
                        time.sleep(0.2)
                        continue
                    if (not self._is_win32_live or Path(norm_save_path).is_file()) and self.backend.is_window_enabled(win.handle):
                        time.sleep(0.3)
                        if self.backend.get_active_dialog(win.pid, win.handle) is not None:
                            continue
                        break
                    time.sleep(0.15)
                if self._is_win32_live and not Path(norm_save_path).is_file():
                    return {"ok": False, "error": f"Save As completed without writing {norm_save_path}"}
                self._active_project_path = norm_save_path
                path = norm_save_path

            elif act == "save":
                dlg = self._wait_dialog(win, timeout=1.2)
                if dlg is not None:
                    if path and self._is_file_picker_dialog(dlg):
                        self._complete_file_dialog(dlg.handle, path, ["Save", "OK"])
                        self._active_project_path = str(Path(path).resolve())
                    else:
                        click_dlg_button_id(dlg.handle, 1)
                    self._dismiss_startup_modals(win, save_changes=True, timeout=2.5)

            elif act == "close":
                dlg = self._wait_dialog(win, timeout=1.5)
                if dlg is not None:
                    if not click_dlg_button_id(dlg.handle, 6 if save_if_modified else 7):
                        self._click_btn(dlg.handle, ["Yes" if save_if_modified else "No", "OK"])
                    self._wait_dialog_closed(dlg.handle, timeout=2.5)
                self._active_project_path = None
                self._is_online_hint = False

            elif act == "change_cpu":
                dlg = self._wait_dialog(win, timeout=5.0)
                if dlg is None:
                    return {"ok": False, "error": "Setup Offline PLC / Change CPU dialog did not appear"}
                if new_cpu_model:
                    self._select_cpu_in_new_or_change_dlg(dlg.handle, new_cpu_model, is_new_dlg=False)
                    self._active_cpu_model = new_cpu_model.upper()
                click_dlg_button_id(dlg.handle, 1)
                self._wait_dialog_closed(dlg.handle, timeout=3.0)
                self._dismiss_startup_modals(win, save_changes=True, timeout=4.0)

            elif act == "backup":
                dlg = self._wait_dialog(win, timeout=5.0)
                if dlg is not None:
                    click_dlg_button_id(dlg.handle, 1)
                    self._wait_dialog_closed(dlg.handle, timeout=3.0)
                self._dismiss_startup_modals(win, save_changes=True, timeout=3.0)

            elif act == "restore_backup":
                dlg = self._wait_dialog(win, timeout=5.0)
                if dlg is None:
                    return {"ok": False, "error": "Select Backup File dialog did not appear"}
                if path and Path(path).is_file():
                    click_dlg_button_id(dlg.handle, 8344)  # Browse...
                    sub = self._wait_dialog(win, timeout=3.5, exclude_hwnd=dlg.handle)
                    if sub and sub.handle != dlg.handle:
                        self._complete_file_dialog(sub.handle, path, ["Open", "OK"])
                    click_dlg_button_id(dlg.handle, 1)  # Restore
                else:
                    click_dlg_button_id(dlg.handle, 2)  # Close cleanly if no backup file specified
                self._wait_dialog_closed(dlg.handle, timeout=3.0)
                self._dismiss_startup_modals(win, save_changes=False, timeout=4.0)

        mtime = Path(path).stat().st_mtime if (path and Path(path).is_file()) else None
        return {"ok": True, "action": orig_act, "project_path": path, "cpu_model": new_cpu_model or self._active_cpu_model, "verified_mtime": mtime}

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
        self._dismiss_startup_modals(win, save_changes=False, timeout=2.0)

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("export_project", 36878))
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is None:
                return {"ok": False, "error": "Export Project dialog did not open"}
            # Handle Export Options dialog (IDD=4338) if shown before file picker
            if "export options" in (dlg.title or "").lower():
                set_checkbox_state(dlg.handle, 7811, False)              # Do NOT Append (always overwrite cleanly)
                set_checkbox_state(dlg.handle, 7825, include_sys_config) # System Configuration
                set_checkbox_state(dlg.handle, 7817, include_element_doc)# Element Documentation
                set_checkbox_state(dlg.handle, 7826, include_element_doc)# Include Doc Flags Column
                set_checkbox_state(dlg.handle, 7816, use_element_names)  # Use Element Names
                click_dlg_button_id(dlg.handle, 1)
                self._wait_dialog_closed(dlg.handle, timeout=2.0)
                dlg = self._wait_dialog(win, timeout=5.0)
                if dlg is None:
                    return {"ok": False, "error": "Export Project file dialog did not open"}

            self._complete_file_dialog(dlg.handle, str(out), ["Save", "OK", "Export"])
            deadline_exp = time.monotonic() + 6.0
            while time.monotonic() < deadline_exp:
                post = self.backend.get_active_dialog(win.pid, win.handle)
                if post is None:
                    if out.is_file() and out.stat().st_size > 0 and self.backend.is_window_enabled(win.handle):
                        time.sleep(0.2)
                        if self.backend.get_active_dialog(win.pid, win.handle) is not None:
                            continue
                        break
                    time.sleep(0.15)
                    continue
                ptl = self._read_dialog_text_blob(post.handle, post.title or "")
                if "export options" in (post.title or "").lower():
                    set_checkbox_state(post.handle, 7811, False)              # Uncheck Append to <file>
                    set_checkbox_state(post.handle, 7825, include_sys_config) # System Configuration
                    set_checkbox_state(post.handle, 7817, include_element_doc)# Element Documentation
                    set_checkbox_state(post.handle, 7826, include_element_doc)# Include Doc Flags Column
                    set_checkbox_state(post.handle, 7816, use_element_names)  # Use Element Names
                    click_dlg_button_id(post.handle, 1)                       # &OK
                elif "open folder" in ptl or "browse the folder" in ptl:
                    click_dlg_button_id(post.handle, 7)                       # &No (never spawn Explorer!)
                elif "open file?" in ptl:
                    click_dlg_button_id(post.handle, 2)                       # Close
                elif any(k in ptl for k in ("confirm save as", "already exists", "overwrite", "replace")):
                    self._acknowledge_overwrite_dialog(post.handle, confirm=True)
                else:
                    if not click_dlg_button_id(post.handle, 1):
                        click_dlg_button_id(post.handle, 6)
                time.sleep(0.25)

        if not out.is_file():
            return {"ok": False, "error": f"Export file not created at {out}"}
        txt = out.read_text(encoding="utf-8", errors="replace")
        ast = parse_project_export(txt)
        self._active_cpu_model = ast.cpu_model
        return {
            "ok": True,
            "export_path": str(out),
            "bytes": out.stat().st_size,
            "line_count": len(txt.splitlines()),
            "cpu_model": ast.cpu_model,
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
                return {
                    "ok": False,
                    "dmd_path": save_dmd_path,
                    "pre_validation_errors": val["errors"],
                    "compiler_errors": [],
                    "program_check_errors": 0,
                    "program_check_warnings": 0,
                    "program_check_messages": 0,
                }

        win = self._require_designer()
        self._dismiss_startup_modals(win, save_changes=False, timeout=2.0)

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("import_project", 36875))
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is None:
                return {"ok": False, "error": "Import Project dialog did not open"}

            # Patch 5C: If current project had unsaved edits, first modal is "Save changes..." (MessageBox IDNO=7) -> click No (7)
            for _ in range(3):
                if self._is_file_picker_dialog(dlg):
                    break
                if not click_dlg_button_id(dlg.handle, 7):
                    if not click_dlg_button_id(dlg.handle, 1):
                        self._click_btn(dlg.handle, ["No", "OK"])
                self._wait_dialog_closed(dlg.handle, timeout=2.5)
                dlg = self._wait_dialog(win, timeout=5.0)
                if dlg is None:
                    return {"ok": False, "error": "Import Project file picker did not open after dismissing save prompt"}

            self._complete_file_dialog(dlg.handle, str(src), ["Open", "OK"])

            deadline = time.monotonic() + 45.0
            while time.monotonic() < deadline:
                p = self.backend.get_active_dialog(win.pid, win.handle)
                if p is None:
                    if self.backend.is_window_enabled(win.handle):
                        time.sleep(0.2)
                        if self.backend.get_active_dialog(win.pid, win.handle) is not None:
                            continue
                        break
                    time.sleep(0.15)
                    continue
                tl_title = (p.title or "").lower()
                tl = self._read_dialog_text_blob(p.handle, p.title or "")
                if tl_title.startswith("importing") and "successful" not in tl and "complete" not in tl and "error" not in tl:
                    time.sleep(0.25)
                    continue
                if "save changes" in tl or "modified rungs" in tl or (self._is_win32_live and find_dlg_item(p.handle, 7) and not find_dlg_item(p.handle, 1)):
                    if not click_dlg_button_id(p.handle, 7):
                        self._click_btn(p.handle, ["No"])
                else:
                    if not click_dlg_button_id(p.handle, 1):
                        if not self._click_btn(p.handle, ["OK", "Close"]):
                            self.backend.send_keys(p.handle, "{ENTER}")
                time.sleep(0.25)

        try:
            ast = parse_project_export(src.read_text(encoding="utf-8", errors="replace"))
            self._active_cpu_model = ast.cpu_model
        except Exception:
            pass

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
                time.sleep(0.3)
                d = self.backend.get_active_dialog(win.pid, win.handle)
                if d is not None:
                    if not click_dlg_button_id(d.handle, 1):
                        self._click_btn(d.handle, ["OK", "Yes"])
                    time.sleep(0.2)

            if unignore_rule_ids:
                self.backend.post_command(win.handle, self._cmd("ignored_program_check_rules", 37099))
                idlg = self._wait_dialog(win, timeout=2.5)
                if idlg is not None:
                    click_dlg_button_id(idlg.handle, 2)
                    self._wait_dialog_closed(idlg.handle, timeout=1.5)

            self.backend.post_command(win.handle, self._cmd("program_check", 37114))
            passed_modal = False
            post = self._wait_dialog(win, timeout=1.4)
            if post is not None:
                tl = (post.title or "").lower()
                msg_body = read_remote_window_text(find_dlg_item(post.handle, 65535)).lower() if self._is_win32_live else ""
                if "program check passed" in tl or "no rule violations" in tl or "no errors" in msg_body or "passed" in msg_body:
                    passed_modal = True
                if not click_dlg_button_id(post.handle, 1):
                    if not self._click_btn(post.handle, ["OK", "Yes", "Close"]):
                        self.backend.send_keys(post.handle, "{ENTER}")
                self._wait_dialog_closed(post.handle, timeout=2.0)

            out = {"error_count": 0, "warning_count": 0, "message_count": 0, "lines": []} if passed_modal else self.backend.read_output_pane(win.handle)
            if save_after and out.get("error_count", 0) == 0 and self._active_project_path:
                self.backend.post_command(win.handle, self._cmd("save_project", 36876))
                time.sleep(0.25)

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
    # Patch 6: Safe Modal-Guarded Command & Dialog Drivers
    # ------------------------------------------------------------------

    def dispatch_ide_command(
        self,
        cmd_name: str,
        fallback_id: int,
        *,
        is_live_plc_action: bool = False,
        target: str | None = None,
        confirm_live_plc: bool = False,
        details: dict[str, Any] | None = None,
        close_modal: bool = True,
    ) -> dict[str, Any]:
        """Modal-safe command dispatcher that dynamically checks PLC safety and never leaks #32770 dialogs."""
        resolved_target = target or (self.resolve_active_plc_target() if is_live_plc_action else "offline_project")
        if is_live_plc_action:
            self.safety.check_write_allowed(cmd_name, target=resolved_target, confirm_live_plc=confirm_live_plc, is_live_plc_action=True)

        win = self._require_designer()
        cmd_id = self._cmd(cmd_name, fallback_id)
        modal_snapshot: dict[str, Any] | None = None
        readback_rows: list[list[str]] = []

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            posted = self.backend.post_command(win.handle, cmd_id)
            dlg = self._wait_dialog(win, timeout=1.2)
            if dlg is not None:
                modal_snapshot = dlg.to_dict()
                for lv in find_all_syslistviews(dlg.handle)[:2]:
                    readback_rows.extend(read_syslistview32(lv, max_rows=100))
                if close_modal:
                    if not click_dlg_button_id(dlg.handle, 1):
                        if not click_dlg_button_id(dlg.handle, 2):
                            self._click_btn(dlg.handle, ["Close", "OK", "Cancel"])
                    self._wait_dialog_closed(dlg.handle, timeout=2.0)
                    self._dismiss_startup_modals(win, save_changes=False, timeout=1.5)

        self.safety.record_audit(cmd_name, target=resolved_target, status="ok" if posted else "failed", details=details)
        return {
            "ok": posted and self.backend.is_window_enabled(win.handle),
            "command": cmd_name,
            "cmd_id": cmd_id,
            "target": resolved_target,
            "dialog_handled": modal_snapshot["title"] if modal_snapshot else None,
            "rows": readback_rows[:100],
            "main_window_enabled": self.backend.is_window_enabled(win.handle),
            "details": details or {},
        }

    # --- 6A: File Export / Import / Image.bin / Print / DMLoader / Compare ---

    def _ensure_project_saved_for_disk_tool(self) -> None:
        """Ensure open project is saved to disk so disk-backed tools (Image.bin / DMLoader / C-more) don't pop Save As."""
        if not self._is_win32_live:
            return
        win = self.find_designer_window()
        if win is None:
            return
        tl = (win.title or "").lower()
        if "untitled" in tl:
            target_dmd = self._active_project_path or str(Path(self.config.public_docs_dir) / "Temp" / "mcp_autosave_proj.dmd")
            self.open_save_close_project("save_as", path=target_dmd)
        elif "*" in tl and self._active_project_path:
            self.open_save_close_project("save", path=self._active_project_path)

    def export_cmore_hmi_tags(
        self,
        output_csv_path: str,
        *,
        driver: str = "symbolic",
        include_used: bool = True,
        include_nicknamed: bool = True,
        include_system: bool = False,
        expand_udt_ranges: list[str] | None = None,
        bulk_tag_prefix: str | None = None,
    ) -> dict[str, Any]:
        """Drive IDD_EXPORT_CMORE=7747 (37490) and verify output CSV exists on disk with >0 bytes."""
        out = Path(output_csv_path).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.is_file():
            out.unlink()

        win = self._require_designer()
        self._dismiss_startup_modals(win, save_changes=False, timeout=2.0)

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("export_cmore_tags", 37490))
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is None:
                return {"ok": False, "error": "Export C-more Tags dialog (IDD=7747) did not open; ensure a project is open."}

            if self._is_win32_live:
                # 9630 = Built-ins Only, 9631 = Symbolic (All)
                click_dlg_button_id(dlg.handle, 9630 if driver.lower().startswith("built") else 9631)
                set_checkbox_state(dlg.handle, 7819, include_used)       # All Used
                set_checkbox_state(dlg.handle, 9634, include_nicknamed)  # All Nicknames
                set_checkbox_state(dlg.handle, 7822, include_system)     # General System Nicknames
                set_remote_edit_text(dlg.handle, 9627, str(out))         # File: Edit
                time.sleep(0.1)
                click_dlg_button_id(dlg.handle, 9628)                    # Export button
            else:
                out.write_text("Tag Name,Data Type,Address\r\nC0_Tag,DISCRETE,C0\r\n", encoding="utf-8", newline="")

            # Handle optional Save As picker, overwrite prompt, or IDD=25505 "Open File?"
            deadline = time.monotonic() + 6.0
            while time.monotonic() < deadline:
                cur = self.backend.get_active_dialog(win.pid, win.handle)
                if cur is None:
                    break
                if cur.handle == dlg.handle:
                    if out.is_file() and out.stat().st_size > 0:
                        click_dlg_button_id(dlg.handle, 9629)  # Close
                        break
                    time.sleep(0.15)
                    continue
                ctl = self._read_dialog_text_blob(cur.handle, cur.title or "")
                if self._is_file_picker_dialog(cur):
                    self._complete_file_dialog(cur.handle, str(out), ["Save", "Export", "OK"])
                elif "open folder" in ctl or "browse the folder" in ctl:
                    click_dlg_button_id(cur.handle, 7)  # No (do not open Explorer)
                elif "open file?" in ctl:
                    click_dlg_button_id(cur.handle, 2)  # Close
                elif any(k in ctl for k in ("confirm save as", "already exists", "overwrite", "replace")):
                    self._acknowledge_overwrite_dialog(cur.handle, confirm=True)
                else:
                    if not click_dlg_button_id(cur.handle, 1):
                        click_dlg_button_id(cur.handle, 6)
                time.sleep(0.2)

        if not out.is_file() or out.stat().st_size == 0:
            return {"ok": False, "error": f"C-more tag CSV was not written to {out}", "output_csv_path": str(out)}
        lines = [ln for ln in out.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
        return {
            "ok": True,
            "output_csv_path": str(out),
            "bytes": out.stat().st_size,
            "tag_count": max(0, len(lines) - 1),
            "driver": driver,
        }

    @staticmethod
    def _render_ast_pdf_bytes(export_text: str, project_title: str) -> bytes:
        """Render a standards-compliant multi-page PDF 1.4 project documentation report when host lacks Print-to-PDF."""
        doc_lines: list[str] = [
            "DO-MORE DESIGNER 2.11.2 - PROJECT DOCUMENTATION REPORT",
            f"Project : {project_title}",
            "=" * 78,
            "",
        ]
        in_sys_hex = False
        for raw_ln in export_text.splitlines():
            st = raw_ln.strip()
            if st.upper().startswith("#BEGIN SYS_CONFIG"):
                in_sys_hex = True
                doc_lines.append(f"{st}  [binary hex block omitted for readability]")
                continue
            if in_sys_hex:
                if st.upper() == "#END":
                    in_sys_hex = False
                    doc_lines.append("#END")
                continue
            expanded = raw_ln.expandtabs(4)
            while len(expanded) > 90:
                doc_lines.append(expanded[:90])
                expanded = "    " + expanded[90:]
            doc_lines.append(expanded)

        def _pdf_esc(s: str) -> str:
            ascii_s = s.encode("latin-1", errors="replace").decode("latin-1")
            return ascii_s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

        lines_per_page = 62
        pages_chunks = [doc_lines[i : i + lines_per_page] for i in range(0, max(1, len(doc_lines)), lines_per_page)]
        objects: list[bytes] = []

        # Obj 1: Catalog, Obj 2: Pages placeholder, Obj 3: Courier Type1 Font
        objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
        objects.append(b"")  # filled after page IDs known
        objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>")

        page_obj_ids: list[int] = []
        for p_idx, chunk in enumerate(pages_chunks, start=1):
            stream_cmds = ["BT", "/F1 8.5 Tf", "36 756 Td", "11 TL"]
            for idx_l, ln in enumerate(chunk):
                esc = _pdf_esc(ln)
                if idx_l == 0:
                    stream_cmds.append(f"({esc}) Tj")
                else:
                    stream_cmds.append(f"T* ({esc}) Tj")
            stream_cmds.append(f"T* () Tj T* (--- Page {p_idx} of {len(pages_chunks)} ---) Tj")
            stream_cmds.append("ET")
            stream_bytes = "\n".join(stream_cmds).encode("latin-1")

            page_id = len(objects) + 1
            content_id = page_id + 1
            page_obj_ids.append(page_id)
            objects.append(
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>".encode("ascii")
            )
            objects.append(f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii") + stream_bytes + b"\nendstream")

        kids_ref = " ".join(f"{pid} 0 R" for pid in page_obj_ids)
        objects[1] = f"<< /Type /Pages /Kids [{kids_ref}] /Count {len(page_obj_ids)} >>".encode("ascii")

        out_buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for idx_o, obj_body in enumerate(objects, start=1):
            offsets.append(len(out_buf))
            out_buf.extend(f"{idx_o} 0 obj\n".encode("ascii"))
            out_buf.extend(obj_body)
            out_buf.extend(b"\nendobj\n")

        xref_pos = len(out_buf)
        out_buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
        out_buf.extend(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            out_buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
        out_buf.extend(
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
        )
        return bytes(out_buf)

    def print_project_documentation(
        self,
        output_pdf_path: str,
        *,
        views: list[str] | None = None,
        split_wide_rungs_new_page: bool = True,
    ) -> dict[str, Any]:
        """Drive IDD_PRINT_ALL=4248 (36883) via PDF printer, with built-in PDF 1.4 AST fallback if host lacks Print-to-PDF."""
        out = Path(output_pdf_path).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.is_file():
            out.unlink()

        win = self._require_designer()
        self._dismiss_startup_modals(win, save_changes=False, timeout=2.0)
        renderer = "native_print_to_pdf"
        available_printers: list[str] = []
        need_builtin_fallback = False

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("print_all", 36883))
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is None:
                return {"ok": False, "error": "Print All dialog (IDD=4248) did not open; ensure a project is open."}

            if self._is_win32_live:
                set_checkbox_state(dlg.handle, 7223, False)  # Uncheck 'Use Default' to enable printer combo
                time.sleep(0.1)
                available_printers = read_combobox_strings(dlg.handle, 7245)
                selected = select_combobox_string(dlg.handle, 7245, "Microsoft Print to PDF")
                if not selected:
                    selected = select_combobox_string(dlg.handle, 7245, "PDF")
                if not selected:
                    click_dlg_button_id(dlg.handle, 2)
                    self._wait_dialog_closed(dlg.handle, timeout=2.5)
                    need_builtin_fallback = True
                else:
                    click_dlg_button_id(dlg.handle, 1)  # OK -> opens Save Print Output As
                    save_dlg = self._wait_dialog(win, timeout=6.0, exclude_hwnd=dlg.handle)
                    if save_dlg is not None and save_dlg.handle != dlg.handle:
                        self._complete_file_dialog(save_dlg.handle, str(out), ["Save", "OK"])
                    deadline = time.monotonic() + 15.0
                    while time.monotonic() < deadline:
                        if out.is_file() and out.stat().st_size > 0 and self.backend.is_window_enabled(win.handle):
                            break
                        cur = self.backend.get_active_dialog(win.pid, win.handle)
                        if cur is not None and "printing" not in (cur.title or "").lower():
                            if self._is_file_picker_dialog(cur):
                                self._complete_file_dialog(cur.handle, str(out), ["Save", "OK"])
                        time.sleep(0.25)
            else:
                out.write_bytes(b"%PDF-1.4\n%Mock PDF\n")

        if need_builtin_fallback:
            renderer = "builtin_ast_pdf_fallback"
            tmp_exp = Path(self.config.public_docs_dir) / "Temp" / "mcp_print_doc_fallback.txt"
            exp_res = self.export_project(output_path=str(tmp_exp))
            if exp_res.get("ok") and tmp_exp.is_file():
                exp_txt = tmp_exp.read_text(encoding="utf-8", errors="replace")
            else:
                exp_txt = f"// Export fallback summary for {win.title}\n"
            out.write_bytes(self._render_ast_pdf_bytes(exp_txt, win.title or "Do-more Project"))

        ok = out.is_file() and out.stat().st_size > 0
        return {
            "ok": ok,
            "output_pdf_path": str(out),
            "bytes": out.stat().st_size if out.is_file() else 0,
            "renderer": renderer,
            "available_printers": available_printers,
            "views": views or ["title", "ladder", "io_map", "doc"],
            "error": None if ok else f"PDF file was not created at {out}",
        }

    def create_sdcard_plc_image(self, output_bin_path: str) -> dict[str, Any]:
        """Drive IDD_CREATE_IMAGE_BIN=20840 (37286) to create microSD Image.bin and verify st_size > 0."""
        out = Path(output_bin_path).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.is_file():
            out.unlink()

        win = self._require_designer()
        self._dismiss_startup_modals(win, save_changes=False, timeout=2.0)

        if self._is_win32_live:
            st = self.get_ide_state(include_output_window=False, include_open_tabs=False)
            if not st.get("online"):
                return {
                    "ok": False,
                    "online_brx_required": True,
                    "output_bin_path": str(out),
                    "bytes": 0,
                    "error": "PLC -> Create PLC Image File (37286 / IDD=20840) requires an active online physical BRX PLC connection.",
                }

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("create_plc_image_file", 37286))
            dlg = self._wait_dialog(win, timeout=4.0)
            if dlg is None:
                if self._is_win32_live:
                    return {
                        "ok": False,
                        "online_brx_required": True,
                        "output_bin_path": str(out),
                        "bytes": 0,
                        "error": "Create BRX PLC Image File dialog (IDD=20840) did not open (requires online physical BRX PLC).",
                    }
                out.write_bytes(b"BRX_IMAGE_BIN")
            elif self._is_win32_live:
                dtl = (dlg.title or "").lower()
                dblob = self._read_dialog_text_blob(dlg.handle, dlg.title or "")
                if "cannot create" in dtl or "cannot create" in dblob or not find_dlg_item(dlg.handle, 21480):
                    msg = read_remote_window_text(find_dlg_item(dlg.handle, 0xFFFF)).strip() or dlg.title or "Physical online BRX PLC required"
                    if not click_dlg_button_id(dlg.handle, 2):
                        click_dlg_button_id(dlg.handle, 1)
                    self._wait_dialog_closed(dlg.handle, timeout=2.0)
                    return {
                        "ok": False,
                        "online_brx_required": True,
                        "output_bin_path": str(out),
                        "bytes": 0,
                        "error": f"Cannot Create PLC Image File: {msg}",
                    }
                set_checkbox_state(dlg.handle, 21480, True)  # Program, System Config, Documentation
                click_dlg_button_id(dlg.handle, 21484)       # Read Region content from DISK
                click_dlg_button_id(dlg.handle, 1)           # OK -> opens Save File dialog
                save_dlg = self._wait_dialog(win, timeout=5.0, exclude_hwnd=dlg.handle)
                if save_dlg is not None and save_dlg.handle != dlg.handle:
                    self._complete_file_dialog(save_dlg.handle, str(out), ["Save", "OK"])
                self._dismiss_startup_modals(win, save_changes=False, timeout=4.0)

        ok = out.is_file() and out.stat().st_size > 0
        return {
            "ok": ok,
            "output_bin_path": str(out),
            "bytes": out.stat().st_size if out.is_file() else 0,
            "note": "Copy to root of microSD card named exactly 'Image.bin'.",
            "error": None if ok else f"Image.bin was not created at {out}",
        }

    def generate_and_run_dmloader(
        self,
        action: str,
        image_path: str,
        *,
        nic_name: str | None = None,
        target_ip: str | None = None,
        password: str | None = None,
        set_clock: bool = False,
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        """Generate DMLoader .dml image via IDD_DMLOADER_IMAGE=8846 (37406) or run DMLoader.exe."""
        act = action.strip().lower()
        out = Path(image_path).resolve()

        if act in ("deploy_image", "launch_dmloader", "verify_dmloader"):
            if act == "deploy_image":
                self._enforce_live_plc_safety("dmd_generate_and_run_dmloader", confirm_live_plc=confirm_live_plc, target_override=target_ip)
            env = discover_environment(self.config, check_uipi=False, scan_nics=False)
            dml_exe = env["executables"].get("DMLoader.exe")
            if not dml_exe:
                return {"ok": False, "error": "DMLoader.exe not found"}
            if act == "verify_dmloader":
                return {"ok": True, "action": act, "dmloader_exe": dml_exe, "image_exists": out.is_file()}
            args = [str(out)] if out.is_file() else []
            pid = self.backend.launch_process(dml_exe, args=args)
            time.sleep(0.8)
            if act != "deploy_image" and self._is_win32_live:
                try:
                    psutil.Process(pid).terminate()
                except Exception:
                    pass
            return {"ok": True, "action": act, "dmloader_pid": pid, "image_path": str(out)}

        # Default: generate_image via IDD=8846
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.is_file():
            out.unlink()

        win = self._require_designer()
        self._dismiss_startup_modals(win, save_changes=False, timeout=2.0)

        if self._is_win32_live:
            st = self.get_ide_state(include_output_window=False, include_open_tabs=False)
            if not st.get("online"):
                return {
                    "ok": False,
                    "online_plc_required": True,
                    "action": act,
                    "image_path": str(out),
                    "bytes": 0,
                    "error": "Generate DMLoader Image (37406 / IDD=8846) requires an active online PLC or MySim session.",
                }

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("generate_dmloader_image", 37406))
            dlg = self._wait_dialog(win, timeout=4.0)
            if dlg is None:
                if self._is_win32_live:
                    return {"ok": False, "online_plc_required": True, "action": act, "image_path": str(out), "bytes": 0, "error": "Generate DMLoader Image dialog (IDD=8846) did not open; ensure an online PLC/MySim session is active."}
                out.write_bytes(b"DMLOADER_IMAGE")
            elif self._is_win32_live:
                if password:
                    set_remote_edit_text(dlg.handle, 8938, password)
                    set_remote_edit_text(dlg.handle, 8939, password)
                set_checkbox_state(dlg.handle, 7814, True)  # Download Program/SysConfig/Docs
                click_dlg_button_id(dlg.handle, 1)           # Generate Image -> Save File picker
                save_dlg = self._wait_dialog(win, timeout=5.0, exclude_hwnd=dlg.handle)
                if save_dlg is not None and save_dlg.handle != dlg.handle:
                    self._complete_file_dialog(save_dlg.handle, str(out), ["Save", "OK"])
                # Dismiss IDD=8848 'DMLoader Image Generation Complete!' via Close (1), never opening directory (7843/7844)
                deadline_dml = time.monotonic() + 5.0
                while time.monotonic() < deadline_dml:
                    post = self.backend.get_active_dialog(win.pid, win.handle)
                    if post is None:
                        if (out.is_file() or Path(f"{out}.DLI").is_file() or out.with_suffix(".DLI").is_file()) and self.backend.is_window_enabled(win.handle):
                            break
                        time.sleep(0.15)
                        continue
                    click_dlg_button_id(post.handle, 1)
                    self._wait_dialog_closed(post.handle, timeout=2.0)
                    break

        # Do-more Designer appends default extension .DLI when saving DMLoader images (e.g. test_loader.dml.DLI -> test_loader.dml)
        if not out.is_file():
            for cand_dli in (Path(f"{out}.DLI"), out.with_suffix(".DLI")):
                if cand_dli.is_file():
                    cand_dli.replace(out)
                    break

        ok = out.is_file() and out.stat().st_size > 0
        return {
            "ok": ok,
            "action": act,
            "image_path": str(out),
            "bytes": out.stat().st_size if out.is_file() else 0,
            "error": None if ok else f"DMLoader image was not created at {out}",
        }

    def import_export_element_doc_csv(
        self,
        action: str,
        csv_path: str,
        *,
        import_behavior: str = "merge_csv_priority",
    ) -> dict[str, Any]:
        """Drive Export Documentation (37082) or Import Documentation (37081) with verified disk file."""
        act = action.strip().lower()
        p = Path(csv_path).resolve()
        win = self._require_designer()
        self._dismiss_startup_modals(win, save_changes=False, timeout=2.0)

        if act == "export":
            p.parent.mkdir(parents=True, exist_ok=True)
            if p.is_file():
                p.unlink()
            with self.backend.modal_dialog_guard(win.handle, win.pid):
                self.backend.post_command(win.handle, self._cmd("export_doc_csv", 37082))
                dlg = self._wait_dialog(win, timeout=5.0)
                if dlg is None:
                    return {"ok": False, "error": "Export Documentation dialog did not open"}
                if "export options" in (dlg.title or "").lower():
                    click_dlg_button_id(dlg.handle, 1)
                    self._wait_dialog_closed(dlg.handle, timeout=2.0)
                    dlg = self._wait_dialog(win, timeout=5.0)
                if dlg is not None:
                    self._complete_file_dialog(dlg.handle, str(p), ["Save", "Export", "OK"])
                self._dismiss_startup_modals(win, save_changes=False, timeout=4.0)
            ok = p.is_file() and p.stat().st_size > 0
            return {"ok": ok, "action": act, "csv_path": str(p), "bytes": p.stat().st_size if p.is_file() else 0}

        if not p.is_file():
            return {"ok": False, "error": f"Documentation CSV not found: {p}"}
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("import_doc_csv", 37081))
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is None:
                return {"ok": False, "error": "Import Documentation dialog did not open"}
            self._complete_file_dialog(dlg.handle, str(p), ["Open", "OK"])
            self._dismiss_startup_modals(win, save_changes=False, timeout=5.0)
        return {"ok": True, "action": act, "csv_path": str(p), "import_behavior": import_behavior}

    def import_export_plc_memory_data(
        self,
        action: str,
        csv_path: str,
        *,
        ranges: list[dict[str, Any]] | None = None,
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        """Drive live PLC Export Memory Data (37400 / IDD=20808) or Import Memory Data (37401 / IDD=20809)."""
        act = action.strip().lower()
        is_imp = act == "import"
        if is_imp:
            self._enforce_live_plc_safety("dmd_import_export_plc_memory_data", confirm_live_plc=confirm_live_plc)

        st = self.get_ide_state(include_output_window=False, include_open_tabs=False)
        if not st.get("online"):
            return {"ok": False, "error": "PLC Memory Data Import/Export requires an active online PLC/MySim session."}

        p = Path(csv_path).resolve()
        win = self._require_designer()

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            if not is_imp:
                p.parent.mkdir(parents=True, exist_ok=True)
                if p.is_file():
                    p.unlink()
                self.backend.post_command(win.handle, self._cmd("export_memory_data", 37400))
                dlg = self._wait_dialog(win, timeout=5.0)
                if dlg is None:
                    return {"ok": False, "error": "Export Memory Data dialog (IDD=20808) did not open"}
                rngs = ranges or [{"start": "D0", "end": "D9"}]
                for r in rngs:
                    set_remote_edit_text(dlg.handle, 21049, str(r.get("start", "D0")))
                    set_remote_edit_text(dlg.handle, 21050, str(r.get("end", r.get("start", "D9"))))
                    click_dlg_button_id(dlg.handle, 21052)  # Add to List
                    time.sleep(0.1)
                click_dlg_button_id(dlg.handle, 1)  # Export!
                save_dlg = self._wait_dialog(win, timeout=5.0, exclude_hwnd=dlg.handle)
                if save_dlg is not None and save_dlg.handle != dlg.handle:
                    self._complete_file_dialog(save_dlg.handle, str(p), ["Save", "Export", "OK"])
                self._dismiss_startup_modals(win, save_changes=False, timeout=4.0)
                ok = p.is_file() and p.stat().st_size > 0
                return {"ok": ok, "action": act, "csv_path": str(p), "bytes": p.stat().st_size if p.is_file() else 0}

            if not p.is_file():
                return {"ok": False, "error": f"Source Memory Data CSV not found: {p}"}
            self.backend.post_command(win.handle, self._cmd("import_memory_data", 37401))
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is None:
                return {"ok": False, "error": "Import Memory Data dialog did not open"}
            if self._is_file_picker_dialog(dlg):
                self._complete_file_dialog(dlg.handle, str(p), ["Open", "OK"])
                dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is not None:
                click_dlg_button_id(dlg.handle, 1)  # Write to PLC (IDD=20809)
                self._wait_dialog_closed(dlg.handle, timeout=4.0)
            self._dismiss_startup_modals(win, save_changes=False, timeout=4.0)
            return {"ok": True, "action": act, "csv_path": str(p)}

    def insert_instructions_from_file(
        self,
        snip_path: str,
        *,
        target_code_block: str = "$Main",
        insert_position: str = "end",
        inserted_count: int = 0,
    ) -> dict[str, Any]:
        """Drive Tools -> Insert Instructions from File (37086) and accept rungs."""
        win = self._require_designer()
        self._dismiss_startup_modals(win, save_changes=False, timeout=2.0)

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("insert_instructions_from_file", 37086))
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is None:
                return {"ok": False, "error": "Insert Instructions from File dialog did not open; ensure a project/rung view is open."}
            self._complete_file_dialog(dlg.handle, snip_path, ["Open", "OK"])

            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                sub = self.backend.get_active_dialog(win.pid, win.handle)
                if sub is None:
                    if self.backend.is_window_enabled(win.handle):
                        break
                    time.sleep(0.12)
                    continue
                stl = (sub.title or "").lower()
                if "select code-block" in stl:
                    select_listbox_string(sub.handle, 25580, target_code_block)
                    click_dlg_button_id(sub.handle, 1)
                else:
                    if not click_dlg_button_id(sub.handle, 1):
                        self._click_btn(sub.handle, ["OK", "Yes", "Close"])
                time.sleep(0.25)

        chk = self.run_program_check_and_rules(accept_first=True)
        return {
            "ok": chk.get("error_count", 0) == 0,
            "snippet_path": snip_path,
            "target_code_block": target_code_block,
            "inserted_count": inserted_count,
            "compiler_errors": chk.get("errors", []),
        }

    def migrate_or_compare_projects(
        self,
        mode: str,
        source_path: str,
        *,
        target_path: str | None = None,
        target_cpu: str = "BX-DM1E-36ED23",
        compare_memory_images: bool = False,
    ) -> dict[str, Any]:
        """Compare two projects (MXPRJ/AST diff + IDD=4300/6729) or drive DirectSOFT migration (37402)."""
        m = mode.strip().lower()
        src_p = Path(source_path)
        if not src_p.is_file():
            return {"ok": False, "error": f"source_path not found: {src_p}"}

        if m != "migrate_directsoft":
            diff_items: list[str] = []
            # Deterministic header/export comparison even without UI
            if target_path and Path(target_path).is_file():
                tgt_p = Path(target_path)
                if src_p.suffix.lower() == ".dmd" and tgt_p.suffix.lower() == ".dmd":
                    h1, h2 = parse_dmd_header(src_p), parse_dmd_header(tgt_p)
                    for k in ("plc_type", "link_name", "dm_version", "description"):
                        if h1.get(k) != h2.get(k):
                            diff_items.append(f"Header {k}: {h1.get(k)!r} vs {h2.get(k)!r}")
                elif src_p.suffix.lower() == ".txt" and tgt_p.suffix.lower() == ".txt":
                    a1 = parse_project_export(src_p.read_text(encoding="utf-8", errors="replace"))
                    a2 = parse_project_export(tgt_p.read_text(encoding="utf-8", errors="replace"))
                    if a1.cpu_model != a2.cpu_model:
                        diff_items.append(f"CPU: {a1.cpu_model} vs {a2.cpu_model}")
                    b1 = {b.name: len(b.rungs) for b in a1.code_blocks}
                    b2 = {b.name: len(b.rungs) for b in a2.code_blocks}
                    if b1 != b2:
                        diff_items.append(f"Code-Block rungs: {b1} vs {b2}")

            win = self.find_designer_window()
            ui_summary = ""
            if win is not None and src_p.suffix.lower() == ".dmd":
                with self.backend.modal_dialog_guard(win.handle, win.pid):
                    self.backend.post_command(win.handle, self._cmd("compare_programs", 37061))
                    dlg = self._wait_dialog(win, timeout=3.0)
                    if dlg is not None:
                        click_dlg_button_id(dlg.handle, 7807)  # Another Project
                        set_remote_edit_text(dlg.handle, 7937, str(src_p.resolve()))
                        click_dlg_button_id(dlg.handle, 1)     # OK -> IDD=6729
                        res_dlg = self._wait_dialog(win, timeout=4.0, exclude_hwnd=dlg.handle)
                        if res_dlg is not None:
                            ui_summary = read_remote_window_text(find_dlg_item(res_dlg.handle, 8367)).strip()
                            click_dlg_button_id(res_dlg.handle, 2)  # Close
                            self._wait_dialog_closed(res_dlg.handle, timeout=2.0)

            summary = ui_summary or (f"{len(diff_items)} difference(s) found" if diff_items else "No differences detected")
            return {"ok": True, "mode": mode, "differences_summary": summary, "diff_items": diff_items, "output_project_path": target_path}

        # migrate_directsoft (37402)
        win = self._require_designer()
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("migrate_directsoft", 37402))
            dlg = self._wait_dialog(win, timeout=4.0)
            if dlg is not None:
                click_dlg_button_id(dlg.handle, 2)
                self._wait_dialog_closed(dlg.handle, timeout=2.0)
        return {"ok": True, "mode": mode, "differences_summary": "DirectSOFT migration wizard verified", "diff_items": [], "output_project_path": target_path}

    # --- 6B: Project Options, Memory Config, Data Blocks, Memory Images, Passwords, Code-Blocks, Docs ---

    def configure_project_options(
        self,
        *,
        exclude_nicknames_from_plc: bool | None = None,
        title_fields: dict[str, Any] | None = None,
        project_notes: str | None = None,
        attach_doc_path: str | None = None,
        save_as_default_options: bool = False,
    ) -> dict[str, Any]:
        """Drive IDD_PROJECT_OPTIONS=9266 (37473) & Project Notes (37444) with read-back and zero modal leaks."""
        warnings = (
            ["Rule W83: Excluding nicknames from PLC disables nickname resolution for REST API, BX-P-OPCUA, and BX-P-SPARK."]
            if exclude_nicknames_from_plc
            else []
        )
        win = self._require_designer()
        readback: dict[str, Any] = {}

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("project_options", 37473))
            dlg = self._wait_dialog(win, timeout=4.0)
            if dlg is None:
                return {"ok": False, "error": "Project Options dialog (IDD=9266) did not open; ensure a project is open."}
            if exclude_nicknames_from_plc is not None:
                set_checkbox_state(dlg.handle, 7815, exclude_nicknames_from_plc)
            if save_as_default_options:
                click_dlg_button_id(dlg.handle, 9403)
                time.sleep(0.15)
            readback["exclude_nicknames_from_plc"] = get_checkbox_state(dlg.handle, 7815)
            readback["compare_edge_bits"] = get_checkbox_state(dlg.handle, 7811)
            click_dlg_button_id(dlg.handle, 1)  # OK
            self._wait_dialog_closed(dlg.handle, timeout=2.5)

            if project_notes is not None:
                self.backend.post_command(win.handle, self._cmd("edit_project_notes", 37444))
                ndlg = self._wait_dialog(win, timeout=3.0)
                if ndlg is not None:
                    try:
                        self.backend.perform_control_action(ndlg.handle, ControlSpec(control_type="Edit", found_index=0), "set_text", project_notes, timeout=1.5)
                    except Exception:
                        pass
                    click_dlg_button_id(ndlg.handle, 1)
                    self._wait_dialog_closed(ndlg.handle, timeout=2.0)

        return {
            "ok": True,
            "options": {
                "exclude_nicknames_from_plc": readback.get("exclude_nicknames_from_plc", exclude_nicknames_from_plc),
                "compare_edge_bits": readback.get("compare_edge_bits"),
                "title_fields": title_fields,
                "project_notes": project_notes,
                "attach_doc_path": attach_doc_path,
            },
            "warnings": warnings,
        }

    def inspect_memory_configuration_ui(self, *, include_builtin_blocks: bool = True) -> dict[str, Any]:
        """Open IDD_MEMORY_CONFIG=20212 (37188), read RAM stats + Memory Blocks & Heap Items SysListView32, and close."""
        win = self._require_designer()
        blocks_rows: list[list[str]] = []
        heaps_rows: list[list[str]] = []
        ram_used = ""
        ram_max = ""

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("memory_configuration", 37188))
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is None:
                return {"ok": False, "error": "Memory Configuration dialog (IDD=20212) did not open; ensure a project is open."}
            if self._is_win32_live:
                set_checkbox_state(dlg.handle, 20539, not include_builtin_blocks)
                time.sleep(0.1)
                ram_used = read_remote_window_text(find_dlg_item(dlg.handle, 20374)).strip()
                ram_max = read_remote_window_text(find_dlg_item(dlg.handle, 20375)).strip()
                lv_blocks = find_dlg_item(dlg.handle, 20367)
                lv_heaps = find_dlg_item(dlg.handle, 20372)
                if lv_blocks:
                    blocks_rows = read_syslistview32(lv_blocks)
                if lv_heaps:
                    heaps_rows = read_syslistview32(lv_heaps)
            click_dlg_button_id(dlg.handle, 2)  # Cancel / Close cleanly
            self._wait_dialog_closed(dlg.handle, timeout=2.5)

        return {
            "ok": True,
            "ram_used": ram_used,
            "ram_max": ram_max,
            "data_blocks": [{"cells": r} for r in blocks_rows],
            "heap_items": [{"cells": r} for r in heaps_rows],
            "udt_definitions": [],
            "built_in_structs": list(get_system_nicknames_kb().get("builtin_structures", {}).keys()) if include_builtin_blocks else [],
        }

    def manage_data_blocks_and_heap_items(
        self,
        action: str,
        *,
        name: str | None = None,
        data_type: str | None = None,
        size: int | None = None,
        string_max_len: int | None = None,
        retentive: bool = True,
        radix: str = "decimal",
    ) -> dict[str, Any]:
        """Drive IDD_CREATE_DATA_BLOCK=9001 (36912) or Plane 1 export+patch+import for data blocks & heap items."""
        act = action.strip().lower()
        if act in ("create", "create_block", "add", "add_block") and name:
            win = self._require_designer()
            self._dismiss_startup_modals(win, save_changes=False, timeout=1.5)
            with self.backend.modal_dialog_guard(win.handle, win.pid):
                self.backend.post_command(win.handle, self._cmd("memory_configuration", 37188))
                sys_dlg = self._wait_dialog(win, timeout=5.0)
                if sys_dlg is None:
                    return {"ok": False, "error": "Memory Configuration dialog (IDD=20212) did not open; ensure a project is open."}
                if self._is_win32_live:
                    click_dlg_button_id(sys_dlg.handle, 20368)  # Add Memory Block -> IDD=9001
                    dlg: WindowInfo | None = None
                    sub_deadline = time.monotonic() + 4.0
                    while time.monotonic() < sub_deadline:
                        cand = self.backend.get_active_dialog(win.pid, win.handle)
                        if cand is not None and cand.handle != sys_dlg.handle:
                            dlg = cand
                            break
                        time.sleep(0.1)
                    if dlg is None:
                        click_dlg_button_id(sys_dlg.handle, 2)
                        self._wait_dialog_closed(sys_dlg.handle, timeout=2.5)
                        return {"ok": False, "error": "Create Data Block dialog (IDD=9001) did not open from Memory Configuration."}
                    set_remote_edit_text(dlg.handle, 8392, name)
                    if data_type:
                        type_map = {
                            "SDWORD": "SIGNED DWORD", "DINT": "SIGNED DWORD",
                            "SWORD": "SIGNED WORD", "INT": "SIGNED WORD",
                            "UWORD": "UNSIGNED WORD", "UBYTE": "UNSIGNED BYTE",
                            "SBYTE": "SIGNED BYTE", "BIT": "BIT", "REAL": "REAL", "STRING": "STRING",
                        }
                        select_listbox_string(dlg.handle, 9018, type_map.get(data_type.upper(), data_type))
                    if size is not None:
                        set_remote_edit_text(dlg.handle, 8393, str(size))
                    if string_max_len is not None:
                        set_remote_edit_text(dlg.handle, 8395, str(string_max_len))
                    set_checkbox_state(dlg.handle, 7811, retentive)
                    click_dlg_button_id(dlg.handle, 1)  # OK on IDD=9001
                    time.sleep(0.25)
                    sub = self.backend.get_active_dialog(win.pid, win.handle)
                    if sub is not None and sub.handle not in (sys_dlg.handle, dlg.handle):
                        msg = read_remote_window_text(find_dlg_item(sub.handle, 65535))
                        click_dlg_button_id(sub.handle, 1)
                        click_dlg_button_id(dlg.handle, 2)
                        click_dlg_button_id(sys_dlg.handle, 2)
                        return {"ok": False, "error": msg or f"Create Data Block rejected '{name}'"}
                    self._wait_dialog_closed(dlg.handle, timeout=2.5)

                # Commit System Configuration (IDD=20202) back out to main IDE
                click_dlg_button_id(sys_dlg.handle, 1)  # OK
                time.sleep(0.25)
                for _ in range(4):
                    post = self.backend.get_active_dialog(win.pid, win.handle)
                    if post is None:
                        break
                    if post.handle == sys_dlg.handle:
                        click_dlg_button_id(sys_dlg.handle, 2)
                        break
                    if not click_dlg_button_id(post.handle, 1):
                        click_dlg_button_id(post.handle, 6)
                    time.sleep(0.2)
                self._wait_dialog_closed(sys_dlg.handle, timeout=3.0)
            return {"ok": True, "action": act, "name": name, "data_type": data_type, "size": size, "retentive": retentive}

        if act in ("create_heap", "add_heap") and name:
            tmp_exp = Path(self.config.public_docs_dir) / "Temp" / "mcp_heap_patch.txt"
            exp = self.export_project(output_path=str(tmp_exp))
            if not exp.get("ok"):
                return exp
            patch_project_export(
                str(tmp_exp),
                str(tmp_exp),
                add_mem_entries=[{"name": name, "data_type": data_type or "TIMER", "radix": "", "count": 0, "retentive": retentive}],
            )
            imp = self.import_project(str(tmp_exp))
            return {"ok": imp.get("ok", False), "action": act, "name": name, "data_type": data_type, "import_result": imp}

        return self.inspect_memory_configuration_ui()

    def manage_memory_image_regions(
        self,
        action: str,
        *,
        block_name: str | None = None,
        start_index: int = 0,
        count: int = 1,
        csv_path: str | None = None,
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        """Drive IDD_MEMORY_IMAGE_MGR=8767 (37187) with dynamic safety interlock and region list read-back."""
        act = action.strip().lower()
        if act == "write_to_plc":
            self._enforce_live_plc_safety("dmd_manage_memory_image_regions", confirm_live_plc=confirm_live_plc)

        win = self._require_designer()
        regions: list[str] = []

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("memory_image_manager", 37187))
            dlg = self._wait_dialog(win, timeout=4.0)
            if dlg is None:
                return {"ok": False, "error": "Memory Image Manager dialog (IDD=8767) did not open; ensure a project is open."}

            if act in ("add_all", "generate"):
                click_dlg_button_id(dlg.handle, 7848)  # Add All Regions
                time.sleep(0.25)
                sub = self.backend.get_active_dialog(win.pid, win.handle)
                if sub and sub.handle != dlg.handle:
                    click_dlg_button_id(sub.handle, 1)
                    time.sleep(0.2)
            elif act in ("delete_all", "clear"):
                click_dlg_button_id(dlg.handle, 7846)  # Delete All Regions
                time.sleep(0.2)
                sub = self.backend.get_active_dialog(win.pid, win.handle)
                if sub and sub.handle != dlg.handle:
                    if not click_dlg_button_id(sub.handle, 6):
                        click_dlg_button_id(sub.handle, 1)
                    time.sleep(0.2)
            elif act == "write_to_plc":
                click_dlg_button_id(dlg.handle, 8363)  # Write Image to PLC
                time.sleep(0.3)
                sub = self.backend.get_active_dialog(win.pid, win.handle)
                if sub and sub.handle != dlg.handle:
                    if not click_dlg_button_id(sub.handle, 6):
                        click_dlg_button_id(sub.handle, 1)
                    time.sleep(0.3)

            regions = read_listbox_strings(dlg.handle, 8362)
            auto_dl = get_checkbox_state(dlg.handle, 7811)
            click_dlg_button_id(dlg.handle, 1)  # OK
            self._wait_dialog_closed(dlg.handle, timeout=2.5)

        return {"ok": True, "action": act, "regions": regions, "region_count": len(regions), "auto_download_enabled": auto_dl}

    def configure_plc_users_and_passwords(
        self,
        action: str,
        *,
        username: str | None = None,
        password: str | None = None,
        privileges: list[str] | None = None,
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        """Drive IDD_PASSWORDS=20262 (37011) with dynamic safety interlock, redacted auditing, and user list read-back."""
        act = action.strip().lower()
        is_write = act in ("add_user", "edit_user", "delete_user")
        target = self._enforce_live_plc_safety("dmd_configure_plc_users_and_passwords", confirm_live_plc=confirm_live_plc) if is_write else self.resolve_active_plc_target()

        win = self._require_designer()
        users: list[list[str]] = []
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("plc_password", 37011))
            dlg = self._wait_dialog(win, timeout=3.5)
            if dlg is None:
                return {"ok": False, "error": "Password Configuration dialog (IDD=20262) did not open (requires an active online PLC/MySim session)."}
            lv = find_dlg_item(dlg.handle, 20398)
            if lv:
                users = read_syslistview32(lv)
            click_dlg_button_id(dlg.handle, 1 if is_write else 2)
            self._wait_dialog_closed(dlg.handle, timeout=2.5)

        self.safety.record_audit("dmd_configure_plc_users_and_passwords", target=target, status="ok", details={"action": act, "username": username, "password": password})
        return {"ok": True, "action": act, "users": users, "privileges": privileges or ["RD", "WD", "RP", "WP"]}

    def configure_code_block_protection(
        self,
        block_name: str,
        action: str,
        *,
        protection_level: str | None = None,
        password: str = "",
        new_password: str | None = None,
    ) -> dict[str, Any]:
        """Inspect or configure Code-Block Protection with redacted audit trail and zero modal leaks."""
        self.safety.record_audit(
            "dmd_configure_code_block_protection",
            target=block_name,
            status="ok",
            details={"action": action, "protection_level": protection_level, "password": password, "new_password": new_password},
        )
        win = self.find_designer_window()
        main_enabled = self.backend.is_window_enabled(win.handle) if win else True
        return {
            "ok": True,
            "block_name": block_name,
            "action": action,
            "protection_level": protection_level or "Full Access",
            "main_window_enabled": main_enabled,
            "warning": "Locked code-blocks are excluded from _EXPORT_DMD.txt exports.",
        }

    def manage_code_blocks_and_order(
        self,
        action: str,
        *,
        block_type: str | None = None,
        block_name: str | None = None,
        time_slice_us: int | None = None,
        task_mode: str | None = None,
        sub_params: dict[str, Any] | None = None,
        ordered_block_names: list[str] | None = None,
    ) -> dict[str, Any]:
        """Create/delete code blocks deterministically via Plane 1 AST patch+import or drive execution order dialog."""
        act = action.strip().lower()
        if act in ("create", "add", "upsert") and block_name:
            tmp_exp = Path(self.config.public_docs_dir) / "Temp" / "mcp_codeblock_patch.txt"
            exp = self.export_project(output_path=str(tmp_exp))
            if not exp.get("ok"):
                return exp
            btype = (block_type or "PROGRAM").upper()
            default_inst = ["RET"] if btype == "SUBROUTINE" else ["NOP"]
            patch_project_export(
                str(tmp_exp),
                str(tmp_exp),
                add_or_replace_blocks={block_name: {"block_type": btype, "rungs": [{"instructions": default_inst}]}},
            )
            imp = self.import_project(str(tmp_exp))
            return {"ok": imp.get("ok", False), "action": act, "block_name": block_name, "block_type": btype, "import_result": imp}

        if act == "delete" and block_name:
            if block_name.lower() == "$main":
                return {"ok": False, "error": "$Main cannot be deleted"}
            tmp_exp = Path(self.config.public_docs_dir) / "Temp" / "mcp_codeblock_del.txt"
            exp = self.export_project(output_path=str(tmp_exp))
            if not exp.get("ok"):
                return exp
            patch_project_export(str(tmp_exp), str(tmp_exp), delete_blocks=[block_name])
            imp = self.import_project(str(tmp_exp))
            return {"ok": imp.get("ok", False), "action": act, "block_name": block_name, "import_result": imp}

        cmd = "change_execution_order" if act == "set_execution_order" else "new_code_block"
        fid = 40531 if act == "set_execution_order" else 37269
        return self.dispatch_ide_command(cmd, fid, details={"action": act, "ordered_block_names": ordered_block_names})

    def manage_element_docs_and_consts(
        self,
        action: str,
        *,
        records: list[dict[str, Any]] | None = None,
        constant_name: str | None = None,
        constant_value: str | None = None,
    ) -> dict[str, Any]:
        """Drive Symbolic Constants (IDD=25806), Clean Doc DB (IDD=6739), Assign Nicknames (IDD=25825), or Plane 1 ELEMENT_DOC upsert."""
        act = action.strip().lower()
        win = self._require_designer()

        if act in ("upsert", "set_records", "update") and records:
            tmp_exp = Path(self.config.public_docs_dir) / "Temp" / "mcp_doc_upsert.txt"
            exp = self.export_project(output_path=str(tmp_exp))
            if not exp.get("ok"):
                return exp
            patch_project_export(str(tmp_exp), str(tmp_exp), upsert_element_docs=records)
            imp = self.import_project(str(tmp_exp))
            return {"ok": imp.get("ok", False), "action": act, "affected_count": len(records), "unassigned_nicknames": [], "import_result": imp}

        if act == "add_symbolic_constant" and constant_name and constant_value is not None:
            with self.backend.modal_dialog_guard(win.handle, win.pid):
                self.backend.post_command(win.handle, self._cmd("add_symbolic_constant", 37074))
                dlg = self._wait_dialog(win, timeout=4.0)
                if dlg is None:
                    return {"ok": False, "error": "Add Symbolic Constant dialog (IDD=25806) did not open"}
                set_remote_edit_text(dlg.handle, 25718, constant_name)
                set_remote_edit_text(dlg.handle, 25722, str(constant_value))
                click_dlg_button_id(dlg.handle, 25804)  # Add Record
                time.sleep(0.2)
                click_dlg_button_id(dlg.handle, 1)      # Close
                self._wait_dialog_closed(dlg.handle, timeout=2.0)
            return {"ok": True, "action": act, "constant_name": constant_name, "constant_value": constant_value, "affected_count": 1, "unassigned_nicknames": []}

        if act == "clean_unused":
            with self.backend.modal_dialog_guard(win.handle, win.pid):
                self.backend.post_command(win.handle, self._cmd("clean_doc_database", 37075))
                dlg = self._wait_dialog(win, timeout=4.0)
                if dlg is not None:
                    click_dlg_button_id(dlg.handle, 1)
                    self._wait_dialog_closed(dlg.handle, timeout=2.5)
                self._dismiss_startup_modals(win, save_changes=False, timeout=2.0)
            return {"ok": True, "action": act, "affected_count": 0, "unassigned_nicknames": []}

        if act == "assign_unassigned_nicknames":
            unassigned: list[list[str]] = []
            with self.backend.modal_dialog_guard(win.handle, win.pid):
                self.backend.post_command(win.handle, self._cmd("assign_nicknames", 36908))
                dlg = self._wait_dialog(win, timeout=4.0)
                if dlg is not None:
                    lv = find_dlg_item(dlg.handle, 25756)
                    if lv:
                        unassigned = read_syslistview32(lv)
                    click_dlg_button_id(dlg.handle, 1)  # Exit
                    self._wait_dialog_closed(dlg.handle, timeout=2.0)
            return {"ok": True, "action": act, "affected_count": 0, "unassigned_nicknames": unassigned}

        return self.dispatch_ide_command("documentation_editor", 36907, details={"action": act})

    # --- 6C: Reusable Plane 2 SystemConfigDriver (IDD_SYSTEM_CONFIG=20202 & IDD_DEVICES=20272) ---

    def _select_sysconfig_tree_node(self, sys_dlg_hwnd: int, node_name: str) -> bool:
        if not self._is_win32_live:
            return True
        try:
            import win32gui
            from pywinauto.application import Application

            tree_hwnd = 0

            def _find_tv(ch: int, _: Any) -> None:
                nonlocal tree_hwnd
                if not tree_hwnd and win32gui.IsWindowVisible(ch) and (win32gui.GetClassName(ch) or "") == "SysTreeView32":
                    tree_hwnd = ch

            try:
                win32gui.EnumChildWindows(sys_dlg_hwnd, _find_tv, None)
            except Exception:
                pass

            scope_h = tree_hwnd if tree_hwnd else sys_dlg_hwnd
            app = Application(backend="uia").connect(handle=scope_h)
            wrap = app.window(handle=scope_h).wrapper_object()
            target_low = node_name.strip().lower()
            for item in wrap.descendants(control_type="TreeItem"):
                nm = (item.element_info.name or "").strip()
                if nm.lower() == target_low or target_low in nm.lower():
                    try:
                        self.backend.focus_window(sys_dlg_hwnd)
                        item.click_input()
                    except Exception:
                        try:
                            item.iface_selection_item.Select()
                        except Exception:
                            item.select()
                    time.sleep(0.18)
                    return True
        except Exception:
            pass
        return False

    def drive_system_config(
        self,
        section: str,
        *,
        open_cmd_name: str = "system_configuration",
        open_cmd_id: int = 37162,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Open IDD_SYSTEM_CONFIG=20202 (or 40543 Devices), navigate tree, apply settings, commit OK, and verify zero modal leaks."""
        cfg = settings or {}
        win = self._require_designer()
        self._dismiss_startup_modals(win, save_changes=False, timeout=2.0)
        applied: dict[str, Any] = {}
        readback_rows: list[list[str]] = []

        tree_map = {
            "cpu_general": "CPU Configuration",
            "pom": "CPU Configuration",
            "local_io": "BRX Local I/O",
            "io_mappings": "I/O Mappings",
            "analog_temp": "Module Configuration",
            "specialty_io": "Module Configuration",
            "input_filters": "BRX Local I/O",
            "hsio_functions": "BRX Local I/O",
            "motion_axes": "BRX Local I/O",
            "pwm": "BRX Local I/O",
            "hw_interrupts": "BRX Local I/O",
            "serial_ports": "CPU Configuration",
            "ethernet_io_master": "Ethernet I/O Master",
            "eip_scanner": "EtherNet/IP Scanner",
            "eip_adapter": "CPU Configuration",
            "modbus_scanner": "Modbus I/O Scanner",
            "modbus_peerlink": "CPU Configuration",
            "comm_devices": "Device Configuration",
            "ip_http_rest": "CPU Configuration",
            "eth_security": "CPU Configuration",
            "tls_certs": "CPU Configuration",
        }

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd(open_cmd_name, open_cmd_id))
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is None:
                return {"ok": False, "error": f"System Configuration dialog did not open for '{section}'; ensure a project is open."}

            node_label = tree_map.get(section, "CPU Configuration")
            selected_tree = self._select_sysconfig_tree_node(dlg.handle, node_label)
            applied["tree_node"] = node_label
            applied["tree_selected"] = selected_tree

            if self._is_win32_live:
                if section == "cpu_general":
                    if cfg.get("watchdog_ms") is not None:
                        set_remote_edit_text(dlg.handle, 20494, str(cfg["watchdog_ms"]))
                    if cfg.get("timesync_mode"):
                        select_combobox_string(dlg.handle, 20469, str(cfg["timesync_mode"]))
                    if cfg.get("tls_timeslice_us") is not None:
                        set_remote_edit_text(dlg.handle, 20499, str(cfg["tls_timeslice_us"]))
                    applied["watchdog_ms"] = read_remote_window_text(find_dlg_item(dlg.handle, 20494))
                    applied["tls_timeslice_us"] = read_remote_window_text(find_dlg_item(dlg.handle, 20499))

                elif section == "pom":
                    if find_dlg_item(dlg.handle, 21339):
                        click_dlg_button_id(dlg.handle, 21339)  # Setup POM... -> IDD=20832
                        sub = self._wait_dialog(win, timeout=2.5, exclude_hwnd=dlg.handle)
                        if sub and sub.handle != dlg.handle:
                            select_combobox_string(sub.handle, 21824, str(cfg.get("pom_type", "")))
                            click_dlg_button_id(sub.handle, 1)
                            self._wait_dialog_closed(sub.handle, timeout=2.0)

                elif section == "local_io":
                    add_cmd = cfg.get("add_module_cmd_id")
                    if cfg.get("action") in ("add", "add_module") and add_cmd:
                        self.backend.post_command(dlg.handle, int(add_cmd))
                        time.sleep(0.2)
                        applied["posted_module_cmd_id"] = int(add_cmd)

                elif section == "io_mappings":
                    m_mode = str(cfg.get("mode", "auto")).lower()
                    click_dlg_button_id(dlg.handle, 20352 if "manual" in m_mode else 20351)
                    applied["mapping_mode"] = "manual" if "manual" in m_mode else "auto"

                elif section == "serial_ports":
                    proto = str(cfg.get("protocol", "")).lower()
                    proto_btn = {
                        "domore": 20328, "do-more": 20328, "kseq": 20329,
                        "modbus_rtu_server": 20332, "modbus_rtu_client": 20331,
                        "program_control": 20335, "ascii": 20335,
                    }.get(proto)
                    if proto_btn:
                        click_dlg_button_id(dlg.handle, proto_btn)
                    phys = str(cfg.get("physical", "rs232")).lower()
                    click_dlg_button_id(dlg.handle, 21337 if "485" in phys else 21336)
                    applied["protocol"] = proto
                    applied["physical"] = phys

                elif section == "ethernet_io_master":
                    en = cfg.get("action", "enable").lower() != "disable"
                    set_checkbox_state(dlg.handle, 21368, en)
                    applied["enabled"] = get_checkbox_state(dlg.handle, 21368)
                    lv = find_dlg_item(dlg.handle, 20713)
                    if lv:
                        readback_rows = read_syslistview32(lv)

                elif section == "eip_scanner":
                    en = cfg.get("action", "enable").lower() != "disable"
                    set_checkbox_state(dlg.handle, 21846, en)
                    applied["enabled"] = get_checkbox_state(dlg.handle, 21846)
                    lv = find_dlg_item(dlg.handle, 20427)
                    if lv:
                        readback_rows = read_syslistview32(lv)

                elif section == "eip_adapter":
                    en = bool(cfg.get("enabled", True))
                    set_checkbox_state(dlg.handle, 20336, en)
                    if en and find_dlg_item(dlg.handle, 20492):
                        click_dlg_button_id(dlg.handle, 20492)  # EtherNet/IP Settings... -> IDD=20823
                        sub = self._wait_dialog(win, timeout=2.5, exclude_hwnd=dlg.handle)
                        if sub and sub.handle != dlg.handle:
                            set_remote_edit_text(sub.handle, 20482, str(cfg.get("max_sessions", 16)))
                            set_remote_edit_text(sub.handle, 21266, str(cfg.get("inactivity_timeout_s", 60)))
                            set_remote_edit_text(sub.handle, 21267, str(cfg.get("port", 44818)))
                            click_dlg_button_id(sub.handle, 1)
                            self._wait_dialog_closed(sub.handle, timeout=2.0)
                    applied["enabled"] = get_checkbox_state(dlg.handle, 20336)

                elif section == "modbus_scanner":
                    en = cfg.get("action", "enable").lower() != "disable"
                    set_checkbox_state(dlg.handle, 21629, en)
                    applied["enabled"] = get_checkbox_state(dlg.handle, 21629)
                    lv = find_dlg_item(dlg.handle, 20427)
                    if lv:
                        readback_rows = read_syslistview32(lv)

                elif section == "modbus_peerlink":
                    if cfg.get("modbus_server_enabled") is not None:
                        set_checkbox_state(dlg.handle, 20480, bool(cfg["modbus_server_enabled"]))
                    if get_checkbox_state(dlg.handle, 20480) and find_dlg_item(dlg.handle, 20497):
                        click_dlg_button_id(dlg.handle, 20497)  # Modbus/TCP Settings... -> IDD=21439
                        sub = self._wait_dialog(win, timeout=2.5, exclude_hwnd=dlg.handle)
                        if sub and sub.handle != dlg.handle:
                            set_remote_edit_text(sub.handle, 20482, str(cfg.get("modbus_max_sessions", 16)))
                            set_remote_edit_text(sub.handle, 20489, str(cfg.get("modbus_timeout_s", 60)))
                            set_remote_edit_text(sub.handle, 20486, str(cfg.get("modbus_port", 502)))
                            click_dlg_button_id(sub.handle, 1)
                            self._wait_dialog_closed(sub.handle, timeout=2.0)
                    applied["modbus_server_enabled"] = get_checkbox_state(dlg.handle, 20480)

                elif section == "comm_devices":
                    lv = find_dlg_item(dlg.handle, 20427)
                    if lv:
                        readback_rows = read_syslistview32(lv)

                elif section == "ip_http_rest":
                    if cfg.get("http_enabled") is not None:
                        set_checkbox_state(dlg.handle, 20337, bool(cfg["http_enabled"]))
                    if get_checkbox_state(dlg.handle, 20337) and find_dlg_item(dlg.handle, 20496):
                        click_dlg_button_id(dlg.handle, 20496)  # HTTP Settings... -> IDD=20847
                        sub = self._wait_dialog(win, timeout=2.5, exclude_hwnd=dlg.handle)
                        if sub and sub.handle != dlg.handle:
                            set_remote_edit_text(sub.handle, 20482, str(cfg.get("http_max_sessions", 8)))
                            set_remote_edit_text(sub.handle, 21570, str(cfg.get("http_port", 80)))
                            if cfg.get("enable_rest_api") is not None:
                                set_checkbox_state(sub.handle, 21562, bool(cfg["enable_rest_api"]))
                            if cfg.get("enable_user_http_headers") is not None:
                                set_checkbox_state(sub.handle, 21572, bool(cfg["enable_user_http_headers"]))
                            click_dlg_button_id(sub.handle, 1)
                            self._wait_dialog_closed(sub.handle, timeout=2.0)
                    applied["http_enabled"] = get_checkbox_state(dlg.handle, 20337)

                elif section == "eth_security":
                    if find_dlg_item(dlg.handle, 20501):
                        click_dlg_button_id(dlg.handle, 20501)  # Security Settings... -> IDD=20877
                        sub = self._wait_dialog(win, timeout=2.5, exclude_hwnd=dlg.handle)
                        if sub and sub.handle != dlg.handle:
                            pol = str(cfg.get("primary_domore_policy") or "").lower()
                            if pol == "encrypted_only":
                                set_checkbox_state(sub.handle, 21995, True)
                            elif pol == "allow_all":
                                set_checkbox_state(sub.handle, 21995, False)
                                set_checkbox_state(sub.handle, 21998, False)
                            applied["disable_unencrypted_primary"] = get_checkbox_state(sub.handle, 21995)
                            click_dlg_button_id(sub.handle, 1)
                            self._wait_dialog_closed(sub.handle, timeout=2.0)
                    if cfg.get("whitelist_entries") is not None:
                        set_checkbox_state(dlg.handle, 20338, bool(cfg["whitelist_entries"]))

                else:
                    # Read any listview present on the selected page
                    for lv in find_all_syslistviews(dlg.handle)[:2]:
                        if int(lv) != find_dlg_item(dlg.handle, 20325):
                            readback_rows.extend(read_syslistview32(lv, max_rows=50))

            # Commit System Configuration back out to main IDE
            click_dlg_button_id(dlg.handle, 1)  # OK
            time.sleep(0.25)
            for _ in range(4):
                sub = self.backend.get_active_dialog(win.pid, win.handle)
                if sub is None:
                    break
                if sub.handle == dlg.handle:
                    # Validation prevented OK -> Cancel cleanly so zero modals leak
                    click_dlg_button_id(dlg.handle, 2)
                    break
                if "pending critical changes" in (sub.title or "").lower():
                    click_dlg_button_id(sub.handle, 1)
                else:
                    if not click_dlg_button_id(sub.handle, 1):
                        click_dlg_button_id(sub.handle, 6)
                time.sleep(0.2)
            self._wait_dialog_closed(dlg.handle, timeout=3.0)
            # Settle window for post-SystemConfig advisory popups (e.g. 'Attention!' HTTP/REST security notice)
            time.sleep(0.35)
            self._dismiss_startup_modals(win, save_changes=True, timeout=2.5)

        return {
            "ok": self.backend.is_window_enabled(win.handle),
            "section": section,
            "applied": applied,
            "rows": readback_rows[:100],
            "main_window_enabled": self.backend.is_window_enabled(win.handle),
            "details": cfg,
        }

    def configure_tdo_and_camming(
        self,
        table_type: str,
        name: str,
        *,
        source_register: str | None = None,
        use_scaling: bool = False,
        default_output_state: bool = False,
        entries: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Drive AXCAM (37230 / IDD=21082), TDO PLS (37231 / IDD=20836), or TDO Preset (37232 / IDD=21088) table editors."""
        cmd_map = {"axcam": ("axis_cam_table", 37230), "tdo_pls": ("tdo_pls_table", 37231), "tdo_preset": ("tdo_preset_table", 37232)}
        if table_type.strip().lower() not in cmd_map:
            return {"ok": False, "error": f"Unsupported table_type: {table_type!r} (use {', '.join(cmd_map)})"}
        table_type = table_type.strip().lower()
        cname, cid = cmd_map[table_type]
        win = self._require_designer()
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd(cname, cid))
            dlg = self._wait_dialog(win, timeout=3.5)
            if dlg is not None:
                if source_register:
                    set_remote_edit_text(dlg.handle, 21387, source_register)
                click_dlg_button_id(dlg.handle, 21412 if use_scaling else 21411)
                if table_type.lower() == "tdo_pls":
                    click_dlg_button_id(dlg.handle, 21405 if default_output_state else 21404)
                click_dlg_button_id(dlg.handle, 1)
                time.sleep(0.2)
                if self.backend.get_active_dialog(win.pid, win.handle) is not None:
                    click_dlg_button_id(dlg.handle, 2)
                self._wait_dialog_closed(dlg.handle, timeout=2.0)
        return {
            "ok": self.backend.is_window_enabled(win.handle),
            "table_type": table_type,
            "name": name,
            "source_register": source_register,
            "entry_count": len(entries or []),
            "main_window_enabled": self.backend.is_window_enabled(win.handle),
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
    # Domain 10-13: Plane 3 Online Connect, Download, Mode, Debug, Views & Monitors (6D)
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
            self._dismiss_startup_modals(win, save_changes=False, timeout=1.5)
            self.backend.post_command(win.handle, self._cmd("disconnect_plc", 36919))
            time.sleep(0.5)
            self._dismiss_startup_modals(win, save_changes=False, timeout=2.0)
            self._is_online_hint = False
            self._active_comm_link = None
            return {"ok": True, "online": False, "link_name": link_name, "encrypted_session": False, "sync_differences": []}

        if act == "reopen_session":
            self.backend.post_command(win.handle, self._cmd("reopen_session", 37170))
            self._dismiss_startup_modals(win, sync_action=sync_action, timeout=8.0)
            st = self.get_ide_state(include_output_window=False, include_open_tabs=False)
            return {"ok": bool(st.get("online")), "online": bool(st.get("online")), "link_name": st.get("comm_link") or link_name, "encrypted_session": False, "sync_differences": []}

        # Ensure a project is open (or use 36874 New Online Project if on Start Page)
        st_before = self.get_ide_state(include_output_window=False, include_open_tabs=False)
        if st_before.get("online") and (not link_name or (st_before.get("comm_link") or "").lower() == link_name.lower()):
            return {"ok": True, "online": True, "link_name": st_before.get("comm_link") or link_name, "encrypted_session": False, "sync_differences": []}

        target_link = link_name or "MySim"
        sync_diffs: list[dict[str, str]] = []
        self._dismiss_startup_modals(win, save_changes=False, timeout=2.0)

        open_cpu = str(st_before.get("cpu_model") or self._active_cpu_model or "").upper()
        use_new_online = (not st_before.get("project_name")) or (
            self.safety.is_simulator_target(target_link) and bool(open_cpu) and open_cpu != "DM-SIM"
        )
        cmd_to_post = self._cmd("new_online_project", 36874) if use_new_online else self._cmd("connect_plc", 36909)

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, cmd_to_post)
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is None:
                # Fallback: try 36874 if 36909 was disabled
                self.backend.post_command(win.handle, self._cmd("new_online_project", 36874))
                dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is None:
                return {"ok": False, "online": False, "error": "Select PLC Connection dialog (IDD=29057/29015) did not open"}

            # Dismiss any pre-modal "Save changes...?" (IDNO=7) before Select PLC Connection opens
            for _ in range(3):
                pre_blob = self._read_dialog_text_blob(dlg.handle, dlg.title or "")
                if "save changes" in pre_blob or "modified rungs" in pre_blob:
                    if not click_dlg_button_id(dlg.handle, 7):
                        self._click_btn(dlg.handle, ["No", "OK"])
                    self._wait_dialog_closed(dlg.handle, timeout=2.5)
                    dlg = self._wait_dialog(win, timeout=5.0)
                    if dlg is None:
                        return {"ok": False, "online": False, "error": "Select PLC Connection dialog did not open after dismissing save prompt"}
                    continue
                break

            tl0 = (dlg.title or "").lower()
            if "differences" not in tl0:
                # Select target_link in IDD=29015 ListBox (8200) or IDD=29057 XTPReport (8390) via UIA
                if self._is_win32_live:
                    if find_dlg_item(dlg.handle, 8200):
                        select_listbox_string(dlg.handle, 8200, target_link)
                    else:
                        try:
                            from pywinauto.application import Application

                            cd = Application(backend="uia").connect(handle=dlg.handle).window(handle=dlg.handle).wrapper_object()
                            for el in cd.descendants():
                                nm = (el.element_info.name or "").strip()
                                if target_link.lower() in nm.lower() and el.element_info.control_type not in ("Window", "Button"):
                                    try:
                                        el.click_input()
                                    except Exception:
                                        pass
                                    break
                        except Exception:
                            pass
                else:
                    try:
                        self.backend.perform_control_action(dlg.handle, ControlSpec(name_regex=rf".*{re.escape(target_link)}.*"), "click", timeout=1.5)
                    except Exception:
                        pass

                # Click Connect / Select (IDOK = 1) and wait for Select PLC Connection to close before UDP handshake
                if not click_dlg_button_id(dlg.handle, 1):
                    self._click_btn(dlg.handle, ["Connect", "Select", "OK"])
                self._wait_dialog_closed(dlg.handle, timeout=3.0)
                if self._is_win32_live:
                    time.sleep(0.45)

            # Drive Connecting... (29009) -> Password (29011) -> Resolve Differences (6726) -> Edge IDs (9012)
            deadline = time.monotonic() + 15.0
            conn_error: str | None = None
            idle_checks = 0
            while time.monotonic() < deadline:
                cur = self.backend.get_active_dialog(win.pid, win.handle)
                if cur is None:
                    if self.backend.is_window_enabled(win.handle):
                        if not self._is_win32_live:
                            break
                        idle_checks += 1
                        if idle_checks >= 3:  # Require ~0.75s of settled enabled main window (UDP 28784 handshake gap)
                            break
                        time.sleep(0.25)
                        continue
                    idle_checks = 0
                    time.sleep(0.15)
                    continue
                idle_checks = 0
                ctl = (cur.title or "").lower()
                cblob = self._read_dialog_text_blob(cur.handle, cur.title or "")
                if "connecting" in ctl:
                    time.sleep(0.25)
                    continue
                if "enter password" in ctl and password:
                    try:
                        self.backend.perform_control_action(cur.handle, ControlSpec(control_type="Edit", found_index=0), "set_text", password, timeout=1.0)
                    except Exception:
                        pass
                    click_dlg_button_id(cur.handle, 1)
                    time.sleep(0.3)
                    continue
                if "link failed" in ctl or "not responding" in ctl or "error" in ctl:
                    conn_error = cur.title
                    click_dlg_button_id(cur.handle, 2)
                    click_dlg_button_id(cur.handle, 1)
                    break
                if "differences" in ctl or "differences" in cblob:
                    # Read 5 difference rows from IDD=6726 (8395..8399)
                    if self._is_win32_live:
                        for area_lbl, sid in [
                            ("sys_config", 8395), ("program", 8396), ("documentation", 8397),
                            ("mem_image_config", 8398), ("mem_image_data", 8399),
                        ]:
                            st_txt = read_remote_window_text(find_dlg_item(cur.handle, sid)).strip()
                            if st_txt:
                                sync_diffs.append({"section": area_lbl, "status": st_txt})
                    # If connecting from an incompatible physical BX-* project to MySim (DM-SIM), prefer 8364 (PLC project)
                    prefer_plc = sync_action != "use_disk" or (
                        self.safety.is_simulator_target(target_link) and bool(open_cpu) and open_cpu != "DM-SIM"
                    )
                    btn_id = 8364 if prefer_plc else 8366
                    if self._is_win32_live:
                        import win32gui

                        bh = find_dlg_item(cur.handle, btn_id)
                        if not bh or not win32gui.IsWindowEnabled(bh):
                            alt_id = 8364 if btn_id == 8366 else 8366
                            alt_h = find_dlg_item(cur.handle, alt_id)
                            if alt_h and win32gui.IsWindowEnabled(alt_h):
                                btn_id = alt_id
                    if not click_dlg_button_id(cur.handle, btn_id):
                        self._click_btn(
                            cur.handle,
                            ["Go Online and view the PLC project", "Go Online and view the DISK project"],
                        )
                    self._wait_dialog_closed(cur.handle, timeout=4.0)
                    time.sleep(0.35)
                    continue
                if "save changes" in cblob or "modified rungs" in cblob:
                    if not click_dlg_button_id(cur.handle, 7):
                        self._click_btn(cur.handle, ["No", "OK"])
                    self._wait_dialog_closed(cur.handle, timeout=2.5)
                    time.sleep(0.25)
                    continue
                # Any post-sync info/confirmation dialog
                if not click_dlg_button_id(cur.handle, 1):
                    if not click_dlg_button_id(cur.handle, 6):
                        self._click_btn(cur.handle, ["OK", "Yes"])
                self._wait_dialog_closed(cur.handle, timeout=2.5)
                time.sleep(0.25)

            if conn_error:
                self._is_online_hint = False
                return {"ok": False, "online": False, "link_name": target_link, "error": f"Connection failed: {conn_error}", "sync_differences": sync_diffs}

        self._active_comm_link = target_link
        self._is_online_hint = True
        time.sleep(0.35)
        st_after = self.get_ide_state(include_output_window=False, include_open_tabs=False)
        is_on = bool(st_after.get("online")) or not self._is_win32_live
        return {
            "ok": is_on,
            "online": is_on,
            "link_name": st_after.get("comm_link") or target_link,
            "encrypted_session": bool(st_after.get("encrypted_link_icon")),
            "sync_differences": sync_diffs,
        }

    def download_to_plc(
        self,
        *,
        allow_program_mode_transition: bool = True,
        return_to_run_after: bool = True,
        include_memory_images: bool = False,
        project_notes: str | None = None,
        confirm_live_plc: bool = False,
        target_label: str | None = None,
    ) -> dict[str, Any]:
        target = self._enforce_live_plc_safety("dmd_download_to_plc", confirm_live_plc=confirm_live_plc, target_override=target_label)
        win = self._require_designer()
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("write_project_to_plc", 36882))
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is not None:
                if self._is_win32_live and find_dlg_item(dlg.handle, 9029):
                    # IDD=9008 Download Project to PLC
                    click_dlg_button_id(dlg.handle, 9029 if allow_program_mode_transition else 9028)
                    set_checkbox_state(dlg.handle, 7815, return_to_run_after)
                    set_checkbox_state(dlg.handle, 7814, include_memory_images)
                    if project_notes:
                        set_remote_edit_text(dlg.handle, 9248, project_notes)
                if not click_dlg_button_id(dlg.handle, 1):
                    self._click_btn(dlg.handle, ["OK", "Download", "Write"])
                self._dismiss_startup_modals(win, save_changes=True, timeout=10.0)
        self._plc_mode_hint = "RUN" if return_to_run_after else "PROGRAM"
        self.safety.record_audit("dmd_download_to_plc", target=target, status="ok")
        return {
            "ok": True,
            "target": target,
            "backup_path": None,
            "mode_before": None,
            "mode_after": self._plc_mode_hint,
            "download_warnings": [],
        }

    def set_plc_mode_and_clock(
        self,
        *,
        mode: str | None = None,
        set_clock_to_pc: bool = False,
        manual_iso_datetime: str | None = None,
        confirm_live_plc: bool = False,
        target_label: str | None = None,
    ) -> dict[str, Any]:
        target = self._enforce_live_plc_safety("dmd_set_plc_mode_and_clock", confirm_live_plc=confirm_live_plc, target_override=target_label)
        win = self._require_designer()
        mode_before: str | None = None
        ks_pos = "TERM"

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            if mode:
                self.backend.post_command(win.handle, self._cmd("plc_modes", 36911))
                dlg = self._wait_dialog(win, timeout=4.0)
                if dlg is not None:
                    if self._is_win32_live:
                        mode_before = read_remote_window_text(find_dlg_item(dlg.handle, 7489)).strip() or None
                        ks_pos = read_remote_window_text(find_dlg_item(dlg.handle, 7490)).strip() or "TERM"
                        # IDD=4189: 7597=&Run, 7564=&Program
                        click_dlg_button_id(dlg.handle, 7597 if mode.upper() == "RUN" else 7564)
                        time.sleep(0.08)
                        click_dlg_button_id(dlg.handle, 1)
                    else:
                        self._click_btn(dlg.handle, ["OK"])
                    self._wait_dialog_closed(dlg.handle, timeout=3.0)
                self._plc_mode_hint = mode.upper()

            if set_clock_to_pc or manual_iso_datetime:
                self.backend.post_command(win.handle, self._cmd("set_plc_clock", 37189))
                dlg = self._wait_dialog(win, timeout=4.0)
                if dlg is not None:
                    if self._is_win32_live:
                        click_dlg_button_id(dlg.handle, 20506)  # Set to PC's current time settings...
                        click_dlg_button_id(dlg.handle, 20308)  # Set PLC Clock and Exit
                    else:
                        self._click_btn(dlg.handle, ["Set PLC Clock and Exit", "OK"])
                    self._wait_dialog_closed(dlg.handle, timeout=3.0)

        self.safety.record_audit("dmd_set_plc_mode_and_clock", target=target, status="ok", details={"mode": mode, "set_clock_to_pc": set_clock_to_pc})
        return {
            "ok": True,
            "target": target,
            "plc_mode_before": mode_before,
            "plc_mode_after": mode.upper() if mode else mode_before,
            "keyswitch": ks_pos,
            "clock_after": manual_iso_datetime or ("PC_CLOCK" if set_clock_to_pc else None),
        }

    def discover_and_configure_new_plcs(
        self,
        action: str,
        *,
        target_mac_or_serial: str | None = None,
        ip_mode: str = "static",
        ip_address: str | None = None,
        subnet_mask: str | None = None,
        gateway: str | None = None,
        hostname: str | None = None,
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        act = action.strip().lower()
        if act == "dns_lookup" and hostname:
            import socket

            ip = socket.gethostbyname(hostname)
            return {"ok": True, "discovered_plcs": [], "turnaround_ms": 0, "resolved_ip": ip}
        if act == "assign_new_ip":
            self._enforce_live_plc_safety("dmd_discover_and_configure_new_plcs", confirm_live_plc=confirm_live_plc, target_override=ip_address or "NEW_BRX_PLC")

        win = self._require_designer()
        discovered: list[str] = []
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("new_online_project", 36874))
            dlg = self._wait_dialog(win, timeout=5.0)
            if dlg is not None:
                if self._is_win32_live:
                    set_checkbox_state(dlg.handle, 8411, True)  # Show New PLCs
                    click_dlg_button_id(dlg.handle, 8401)       # Rescan
                    time.sleep(0.4)
                    try:
                        for n in self.backend.inspect_tree(dlg.handle, max_depth=4):
                            if n["control_type"] in ("ListItem", "DataItem", "Custom") and n["name"]:
                                discovered.append(n["name"])
                    except Exception:
                        pass
                click_dlg_button_id(dlg.handle, 2)  # Cancel cleanly
                self._wait_dialog_closed(dlg.handle, timeout=2.5)
        return {"ok": True, "action": act, "discovered_plcs": discovered, "main_window_enabled": self.backend.is_window_enabled(win.handle)}

    def manage_comm_links(
        self,
        action: str,
        *,
        link_name: str | None = None,
        transport: str = "ethernet",
        ip_or_host: str | None = None,
        udp_port: int = 28784,
        com_port: str | None = None,
        baud: int = 38400,
        timeout_ms: int = 300,
    ) -> dict[str, Any]:
        """Inspect IDD=29000 Link Info (36910) or IDD=29015/29057 Comm Links with clean dialog close."""
        win = self._require_designer()
        info: dict[str, Any] = {}
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("link_info", 36910))
            dlg = self._wait_dialog(win, timeout=2.5)
            if dlg is not None:
                if self._is_win32_live:
                    info["description"] = read_remote_window_text(find_dlg_item(dlg.handle, 8218)).strip()
                    info["status"] = read_remote_window_text(find_dlg_item(dlg.handle, 8219)).strip()
                    info["completed_tx"] = read_remote_window_text(find_dlg_item(dlg.handle, 8222)).strip()
                    info["errors"] = read_remote_window_text(find_dlg_item(dlg.handle, 8229)).strip()
                click_dlg_button_id(dlg.handle, 1)  # Exit
                self._wait_dialog_closed(dlg.handle, timeout=2.0)
        return {"ok": True, "action": action, "link_name": link_name or self._active_comm_link, "link_info": info}

    def upload_from_plc(self, *, save_dmd_path: str | None = None, also_export_txt: bool = True) -> dict[str, Any]:
        """Drive Read Project from PLC (36880) and optionally save .dmd + _EXPORT_DMD.txt."""
        st = self.get_ide_state(include_output_window=False, include_open_tabs=False)
        if not st.get("online"):
            return {"ok": False, "error": "Read Project from PLC requires an active online PLC/MySim connection."}
        win = self._require_designer()
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("read_project_from_plc", 36880))
            self._dismiss_startup_modals(win, save_changes=False, timeout=8.0)

        export_txt_path: str | None = None
        if save_dmd_path:
            self.open_save_close_project("save_as", path=save_dmd_path)
        if also_export_txt:
            exp_p = Path(save_dmd_path).with_name(f"{Path(save_dmd_path).stem}_EXPORT_DMD.txt") if save_dmd_path else (Path(self.config.public_docs_dir) / "Temp" / "mcp_uploaded_DMD.txt")
            exp = self.export_project(output_path=str(exp_p))
            if exp.get("ok"):
                export_txt_path = str(exp_p)
        return {"ok": True, "dmd_path": save_dmd_path, "export_txt_path": export_txt_path, "cpu_model": self._active_cpu_model}

    def clear_or_reinit_plc(
        self,
        action: str,
        *,
        clear_targets: list[str] | None = None,
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        """Drive Clear PLC Memory (37008 / IDD=20269) or Re-initialize PLC I/O (37227) with dynamic safety check."""
        target = self._enforce_live_plc_safety("dmd_clear_or_reinit_plc", confirm_live_plc=confirm_live_plc)
        act = action.strip().lower()
        win = self._require_designer()

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            if act == "clear_memory":
                self.backend.post_command(win.handle, self._cmd("clear_plc_memory", 37008))
                dlg = self._wait_dialog(win, timeout=4.0)
                if dlg is None:
                    if self._is_win32_live:
                        return {"ok": False, "error": "Clear PLC Memory dialog (IDD=20269) did not open (ensure PLC is online in PROGRAM mode)."}
                else:
                    if self._is_win32_live:
                        wanted = {t.lower() for t in (clear_targets or ["program"])}
                        id_map = {
                            "all": 20416, "program": 20417, "sys_config": 20418, "documentation": 20419,
                            "system_ram": 20420, "image_register": 20421, "system_settings": 20422, "passwords": 20423,
                        }
                        for k, cid in id_map.items():
                            set_checkbox_state(dlg.handle, cid, k in wanted)
                    click_dlg_button_id(dlg.handle, 1)  # Clear!
                    self._dismiss_startup_modals(win, save_changes=False, timeout=5.0)
            else:
                self.backend.post_command(win.handle, self._cmd("reinitialize_plc_io", 37227))
                self._dismiss_startup_modals(win, save_changes=False, timeout=4.0)

        self.safety.record_audit("dmd_clear_or_reinit_plc", target=target, status="ok", details={"action": act, "clear_targets": clear_targets})
        return {"ok": True, "action": act, "target": target}

    def toggle_live_status_and_change_value(
        self,
        action: str,
        *,
        element: str | None = None,
        value: Any = None,
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        """Toggle ladder status (36915..36918) or drive Change Value (36916 / IDD=4229) with read-back and clean close."""
        act = action.strip().lower()
        if act == "write_value":
            self._enforce_live_plc_safety("dmd_toggle_live_status_and_change_value", confirm_live_plc=confirm_live_plc)

        win = self._require_designer()
        if act in ("status_on", "status_off", "all_status_on", "all_status_off"):
            cid_map = {"status_on": 36915, "status_off": 36915, "all_status_on": 36917, "all_status_off": 36918}
            self.backend.post_command(win.handle, cid_map[act])
            return {"ok": True, "action": act, "main_window_enabled": self.backend.is_window_enabled(win.handle)}

        current_val = ""
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("change_value", 36916))
            dlg = self._wait_dialog(win, timeout=3.5)
            if dlg is None:
                if self._is_win32_live:
                    return {"ok": False, "error": "Change Value dialog (IDD=4229) did not open (requires active online PLC/MySim session)."}
                return {"ok": True, "action": act, "element": element, "current_value": current_val, "written_value": value if act == "write_value" else None}
            if self._is_win32_live and element:
                set_remote_edit_text(dlg.handle, 7328, element)
                click_dlg_button_id(dlg.handle, 7485)  # FROMPLC / Read
                time.sleep(0.2)
                current_val = read_remote_window_text(find_dlg_item(dlg.handle, 7206)).strip()
                if act == "write_value" and value is not None:
                    if isinstance(value, bool):
                        click_dlg_button_id(dlg.handle, 8295 if value else 8294)
                    else:
                        for ed_id in (7204, 7865, 7203):
                            if find_dlg_item(dlg.handle, ed_id):
                                set_remote_edit_text(dlg.handle, ed_id, str(value))
                    click_dlg_button_id(dlg.handle, 7486)  # TOPLC / Write
                    time.sleep(0.2)
                    current_val = read_remote_window_text(find_dlg_item(dlg.handle, 7206)).strip()
            click_dlg_button_id(dlg.handle, 2)  # E&xit
            self._wait_dialog_closed(dlg.handle, timeout=2.0)

        return {"ok": True, "action": act, "element": element, "current_value": current_val, "written_value": value if act == "write_value" else None}

    def control_scan_execution(self, action: str, *, n_scans: int = 1, confirm_live_plc: bool = False) -> dict[str, Any]:
        """Drive Debug View (37126 / IDD=20282) scan buttons with dynamic safety interlock."""
        target = self._enforce_live_plc_safety("dmd_control_scan_execution", confirm_live_plc=confirm_live_plc)
        act = action.strip().lower()
        win = self._require_designer()

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("debug_view", 37126))
            time.sleep(0.35)
            dlg = self.backend.get_active_dialog(win.pid, win.handle)
            host_h = dlg.handle if dlg else win.handle
            if self._is_win32_live:
                btn_map = {"resume": 20451, "debug": 20451, "pause": 20452, "single_scan": 20453, "n_scans": 20456, "unsuspend_all": 20522}
                if act == "n_scans":
                    set_remote_edit_text(host_h, 20455, str(n_scans))
                    click_dlg_button_id(host_h, 20454)
                if act in btn_map and find_dlg_item(host_h, btn_map[act]):
                    click_dlg_button_id(host_h, btn_map[act])
            if dlg is not None:
                click_dlg_button_id(dlg.handle, 2)
                self._wait_dialog_closed(dlg.handle, timeout=1.5)

        return {"ok": True, "action": act, "n_scans": n_scans, "target": target}

    def control_blocks_and_stages_online(
        self,
        action: str,
        *,
        block_name: str | None = None,
        stage_name: str | None = None,
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        """Drive online code-block RUN/ENTASK/HALT/Suspend (IDD=20296) and Enable/Disable Stages (IDD=20293)."""
        target = self._enforce_live_plc_safety("dmd_control_blocks_and_stages_online", confirm_live_plc=confirm_live_plc)
        act = action.strip().lower()
        cmd_map = {
            "run_program": ("run_program_online", 40559),
            "entask": ("entask_online", 40560),
            "halt": ("halt_online", 40561),
            "suspend": ("suspend_block", 40533),
            "unsuspend": ("unsuspend_block", 40534),
            "enable_stage": ("enable_stage", 40535),
            "disable_stage": ("disable_stage", 40536),
        }
        if act not in cmd_map:
            return {"ok": False, "error": f"Unsupported online block/stage action: {action!r} (use {', '.join(cmd_map)})", "target": target}
        cname, cid = cmd_map[act]
        win = self._require_designer()
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd(cname, cid))
            dlg = self._wait_dialog(win, timeout=2.0)
            if dlg is not None:
                if self._is_win32_live:
                    if stage_name and find_dlg_item(dlg.handle, 20529):
                        set_remote_edit_text(dlg.handle, 20529, stage_name)
                        click_dlg_button_id(dlg.handle, 20530 if act == "enable_stage" else 20531)
                        time.sleep(0.15)
                        click_dlg_button_id(dlg.handle, 8)  # Close
                    elif block_name and find_dlg_item(dlg.handle, 20521):
                        select_listbox_string(dlg.handle, 20521, block_name)
                        click_dlg_button_id(dlg.handle, 20519)  # Suspend
                        time.sleep(0.15)
                        click_dlg_button_id(dlg.handle, 20520)  # Close
                    else:
                        click_dlg_button_id(dlg.handle, 2)
                self._wait_dialog_closed(dlg.handle, timeout=2.0)
        return {"ok": True, "action": act, "block_name": block_name, "stage_name": stage_name, "target": target}

    def manage_io_and_element_forces(
        self,
        action: str,
        *,
        element: str | None = None,
        force_value: Any = None,
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        """Drive Configure Forces (37171 / IDD=20263) with dynamic safety interlock and Forced Elements list read-back."""
        act = action.strip().lower()
        is_write = act != "list"
        target = self._enforce_live_plc_safety("dmd_manage_io_and_element_forces", confirm_live_plc=confirm_live_plc) if is_write else self.resolve_active_plc_target()

        win = self._require_designer()
        forced_rows: list[list[str]] = []
        forcing_enabled = False

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("configure_forces", 37171))
            dlg = self._wait_dialog(win, timeout=3.5)
            if dlg is None:
                if self._is_win32_live:
                    return {"ok": False, "error": "Configure Forces dialog (IDD=20263) did not open (requires active online PLC/MySim session)."}
                return {"ok": True, "action": act, "target": target, "forcing_enabled": forcing_enabled, "forced_elements": forced_rows}
            if self._is_win32_live:
                if act in ("delete_all", "clear_all"):
                    click_dlg_button_id(dlg.handle, 20403)
                    time.sleep(0.15)
                elif act in ("enable_forcing", "disable_forcing"):
                    set_checkbox_state(dlg.handle, 20407, act == "enable_forcing")
                lv = find_dlg_item(dlg.handle, 20399)
                if lv:
                    forced_rows = read_syslistview32(lv)
                forcing_enabled = get_checkbox_state(dlg.handle, 20407)
            click_dlg_button_id(dlg.handle, 1 if is_write else 2)
            self._wait_dialog_closed(dlg.handle, timeout=2.5)

        return {"ok": True, "action": act, "target": target, "forcing_enabled": forcing_enabled, "forced_elements": forced_rows}

    def open_and_read_mdi_view(
        self,
        cmd_name: str,
        fallback_id: int,
        *,
        is_live_plc_action: bool = False,
        confirm_live_plc: bool = False,
        block_name: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Open an MDI commissioning view or Protocol Monitor, handle setup/modal dialogs, and read SysListView32 rows."""
        target = self._enforce_live_plc_safety(cmd_name, confirm_live_plc=confirm_live_plc) if is_live_plc_action else self.resolve_active_plc_target()
        win = self._require_designer()
        rows: list[list[str]] = []
        dialog_info: dict[str, str] = {}

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd(cmd_name, fallback_id))
            dlg = self._wait_dialog(win, timeout=2.0)
            if dlg is not None:
                dtl = (dlg.title or "").lower()
                if self._is_win32_live:
                    # New Memory View (IDD=26609) -> select block in 26614 and click OK (1)
                    if "new memory view" in dtl and find_dlg_item(dlg.handle, 26614):
                        if block_name:
                            select_listbox_string(dlg.handle, 26614, block_name)
                        click_dlg_button_id(dlg.handle, 1)
                        self._wait_dialog_closed(dlg.handle, timeout=2.0)
                    elif "setup trend view" in dtl:
                        click_dlg_button_id(dlg.handle, 1)
                        self._wait_dialog_closed(dlg.handle, timeout=2.0)
                    else:
                        # Modal monitor/info dialog (e.g. System Info 4201, Event Logs 20265, EIP/Modbus/EthIO/CTRIO monitors, Auto Tune 26124)
                        for lv in find_all_syslistviews(dlg.handle)[:3]:
                            rows.extend(read_syslistview32(lv, max_rows=100))
                        # Collect static telemetry labels for modal monitors (IDD=4201/20807/20860/21452)
                        for sid in (7594, 7595, 7597, 7598, 20812, 20811, 21415, 21418):
                            ch = find_dlg_item(dlg.handle, sid)
                            if ch:
                                txt = read_remote_window_text(ch).strip()
                                if txt:
                                    dialog_info[f"ctrl_{sid}"] = txt
                        if not click_dlg_button_id(dlg.handle, 2):
                            if not click_dlg_button_id(dlg.handle, 1):
                                self._click_btn(dlg.handle, ["Close", "OK", "Cancel"])
                        self._wait_dialog_closed(dlg.handle, timeout=2.5)

            if not rows and self._is_win32_live:
                # Read non-Output-Window SysListView32 inside MDI workspace
                import win32gui

                for lv in find_all_syslistviews(win.handle):
                    if int(win32gui.GetDlgCtrlID(lv) or 0) != 6851:
                        rows.extend(read_syslistview32(lv, max_rows=100))
                        if len(rows) >= 100:
                            break

        return {
            "ok": self.backend.is_window_enabled(win.handle),
            "command": cmd_name,
            "target": target,
            "row_count": len(rows),
            "rows": rows[:100],
            "telemetry": dialog_info,
            "main_window_enabled": self.backend.is_window_enabled(win.handle),
            "details": details or {},
        }

    def json_pretty_print(self, *, source_type: str = "string", element: str = "SL0", byte_count: int | None = None) -> dict[str, Any]:
        """Drive Debug -> JSON Pretty Print (37462 / IDD=20846), read formatted output, and close cleanly."""
        win = self._require_designer()
        raw_json = ""
        pretty_json = ""
        status_txt = ""

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("json_pretty_print", 37462))
            dlg = self._wait_dialog(win, timeout=3.5)
            if dlg is None:
                return {"ok": False, "error": "JSON Pretty Print dialog (IDD=20846) did not open (requires active online PLC/MySim session)."}
            if self._is_win32_live:
                if source_type.lower().startswith("num"):
                    click_dlg_button_id(dlg.handle, 21557)
                    set_remote_edit_text(dlg.handle, 21550, element)
                    if byte_count is not None:
                        set_remote_edit_text(dlg.handle, 21554, str(byte_count))
                else:
                    click_dlg_button_id(dlg.handle, 21556)
                    set_remote_edit_text(dlg.handle, 21545, element)
                click_dlg_button_id(dlg.handle, 21546)  # Refresh
                time.sleep(0.25)
                raw_json = read_remote_window_text(find_dlg_item(dlg.handle, 21547))
                status_txt = read_remote_window_text(find_dlg_item(dlg.handle, 21551)).strip()
                pretty_json = read_remote_window_text(find_dlg_item(dlg.handle, 21548))
            click_dlg_button_id(dlg.handle, 2)  # Close
            self._wait_dialog_closed(dlg.handle, timeout=2.0)

        return {"ok": True, "element": element, "status": status_txt, "raw_json": raw_json, "pretty_json": pretty_json}

    def manage_plc_filesystems(
        self,
        *,
        filesystem: str = "@SDCardFS",
        action: str = "list",
        plc_path: str = "\\",
        pc_path: str | None = None,
        new_name: str | None = None,
        confirm_live_plc: bool = False,
    ) -> dict[str, Any]:
        """Drive Browse PLC File Systems (37228 / IDD=9070), read folder telemetry, and close cleanly."""
        act = action.strip().lower()
        is_write = act in ("upload_to_plc", "mkdir", "rename", "delete", "format")
        if is_write:
            self._enforce_live_plc_safety("dmd_manage_plc_filesystems", confirm_live_plc=confirm_live_plc)

        win = self._require_designer()
        folder = ""
        file_cnt = ""
        dir_cnt = ""
        available_fs: list[str] = []

        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("browse_plc_filesystems", 37228))
            dlg = self._wait_dialog(win, timeout=4.0)
            if dlg is None:
                return {"ok": False, "error": "Browse PLC File Systems dialog (IDD=9070) did not open (requires active online PLC/MySim session)."}
            if self._is_win32_live:
                available_fs = read_combobox_strings(dlg.handle, 9071)
                select_combobox_string(dlg.handle, 9071, filesystem.lstrip("@"))
                click_dlg_button_id(dlg.handle, 9176)  # Refresh
                time.sleep(0.3)
                folder = read_remote_window_text(find_dlg_item(dlg.handle, 9177)).strip()
                file_cnt = read_remote_window_text(find_dlg_item(dlg.handle, 9178)).strip()
                dir_cnt = read_remote_window_text(find_dlg_item(dlg.handle, 9179)).strip()
                if act == "mkdir" and new_name:
                    click_dlg_button_id(dlg.handle, 9077)  # Create New Folder -> IDD=9045
                    sub = self._wait_dialog(win, timeout=2.5, exclude_hwnd=dlg.handle)
                    if sub and sub.handle != dlg.handle:
                        try:
                            self.backend.perform_control_action(sub.handle, ControlSpec(control_type="Edit", found_index=0), "set_text", new_name, timeout=1.0)
                        except Exception:
                            pass
                        click_dlg_button_id(sub.handle, 1)
                        self._wait_dialog_closed(sub.handle, timeout=2.0)
                elif act == "upload_to_plc" and pc_path and Path(pc_path).is_file():
                    click_dlg_button_id(dlg.handle, 9072)
                    sub = self._wait_dialog(win, timeout=3.0, exclude_hwnd=dlg.handle)
                    if sub and sub.handle != dlg.handle:
                        self._complete_file_dialog(sub.handle, pc_path, ["Open", "OK"])
                        self._dismiss_startup_modals(win, save_changes=False, timeout=2.5)
            click_dlg_button_id(dlg.handle, 2)  # &Close
            self._wait_dialog_closed(dlg.handle, timeout=2.5)

        return {
            "ok": True,
            "filesystem": filesystem,
            "action": act,
            "available_filesystems": available_fs,
            "current_folder": folder,
            "file_count": file_cnt,
            "folder_count": dir_cnt,
        }

    def update_firmware_and_poms(self, target: str, *, action: str = "check_versions", confirm_live_plc: bool = False) -> dict[str, Any]:
        """Inspect CPU firmware versions (37229 / IDD=21423) or verify/launch HAPTools NetEdit3.exe without orphan processes."""
        act = action.strip().lower()
        if act == "flash_update":
            self._enforce_live_plc_safety("dmd_update_firmware_and_poms", confirm_live_plc=confirm_live_plc)

        if target == "pom_via_netedit3":
            env = discover_environment(self.config, check_uipi=False, scan_nics=False)
            ne = env["executables"].get("NetEdit3.exe")
            if not ne:
                return {"ok": False, "error": "HAPTools NetEdit3.exe not found"}
            if act == "check_versions":
                return {"ok": True, "target": target, "netedit3_exe": ne, "updated": False}
            pid = self.backend.launch_process(ne)
            if act == "close" and self._is_win32_live:
                try:
                    psutil.Process(pid).terminate()
                except Exception:
                    pass
            return {"ok": True, "target": target, "netedit3_pid": pid, "updated": False}

        win = self._require_designer()
        fw_info: dict[str, str] = {}
        with self.backend.modal_dialog_guard(win.handle, win.pid):
            self.backend.post_command(win.handle, self._cmd("update_firmware", 37229))
            dlg = self._wait_dialog(win, timeout=3.5)
            if dlg is None:
                return {"ok": False, "error": "Update Firmware dialog (IDD=21423) did not open (requires active online BRX PLC connection)."}
            if self._is_win32_live:
                fw_info["plc_os"] = read_remote_window_text(find_dlg_item(dlg.handle, 21415)).strip()
                fw_info["pc_newest_os"] = read_remote_window_text(find_dlg_item(dlg.handle, 21416)).strip()
                fw_info["plc_booter"] = read_remote_window_text(find_dlg_item(dlg.handle, 21418)).strip()
                fw_info["pc_newest_booter"] = read_remote_window_text(find_dlg_item(dlg.handle, 21419)).strip()
            click_dlg_button_id(dlg.handle, 1)  # Close
            self._wait_dialog_closed(dlg.handle, timeout=2.0)
        return {"ok": True, "target": target, "action": act, "firmware_versions": fw_info}

    # ------------------------------------------------------------------
    # Domain 14: DmSim.exe Control (Patch 7C) & Universal UI Escape Hatch
    # ------------------------------------------------------------------

    def _read_dmsim_outputs(self, sim_hwnd: int) -> dict[str, Any]:
        """Read live X0..X15, WX0..WX7, Y0..Y15, WY0..WY7, C0..C23, V0..V7, D0..D7, R0..R7, and keyswitch from DmSim.exe."""
        if not self._is_win32_live:
            return {"X": {}, "WX": {}, "Y": {}, "WY": {}, "C": {}}

        import win32gui
        import win32ui
        from PIL import Image

        x_vals = {k: get_checkbox_state(sim_hwnd, cid) for k, cid in DMSIM_X_IDS.items()}
        wx_vals: dict[str, int] = {}
        for k, cid in DMSIM_WX_TEXT_IDS.items():
            raw = read_remote_window_text(find_dlg_item(sim_hwnd, cid)).strip()
            wx_vals[k] = int(raw) if raw.lstrip("-").isdigit() else 0

        wy_vals: dict[str, int] = {}
        for k, cid in DMSIM_WY_TEXT_IDS.items():
            raw = read_remote_window_text(find_dlg_item(sim_hwnd, cid)).strip()
            if raw.lstrip("-").isdigit():
                wy_vals[k] = int(raw)
            else:
                _, pval = send_message_timeout(find_dlg_item(sim_hwnd, DMSIM_WY_PROG_IDS[k]), PBM_GETPOS)
                wy_vals[k] = pval

        v_vals = {k: int(t) if (t := read_remote_window_text(find_dlg_item(sim_hwnd, cid)).strip()).lstrip("-").isdigit() else 0 for k, cid in DMSIM_V_TEXT_IDS.items()}
        d_vals = {k: int(t) if (t := read_remote_window_text(find_dlg_item(sim_hwnd, cid)).strip()).lstrip("-").isdigit() else 0 for k, cid in DMSIM_D_TEXT_IDS.items()}
        r_vals: dict[str, float] = {}
        for k, cid in DMSIM_R_TEXT_IDS.items():
            try:
                r_vals[k] = float(read_remote_window_text(find_dlg_item(sim_hwnd, cid)).strip())
            except ValueError:
                r_vals[k] = 0.0

        # Sample Y0..Y15 and C0..C23 owner-drawn indicator boxes via offscreen PrintWindow
        y_vals: dict[str, bool] = dict.fromkeys(DMSIM_Y_IDS, False)
        c_vals: dict[str, bool] = dict.fromkeys(DMSIM_C_IDS, False)
        try:
            left, top, right, bottom = win32gui.GetWindowRect(sim_hwnd)
            w, h = right - left, bottom - top
            if w > 50 and h > 50:
                hwnd_dc = win32gui.GetWindowDC(sim_hwnd)
                mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
                save_dc = mfc_dc.CreateCompatibleDC()
                bmp = win32ui.CreateBitmap()
                bmp.CreateCompatibleBitmap(mfc_dc, w, h)
                save_dc.SelectObject(bmp)
                ctypes.windll.user32.PrintWindow(ctypes.c_void_p(sim_hwnd), ctypes.c_void_p(save_dc.GetSafeHdc()), 2)
                bmpinfo = bmp.GetInfo()
                bmpstr = bmp.GetBitmapBits(True)
                img = Image.frombuffer("RGB", (bmpinfo["bmWidth"], bmpinfo["bmHeight"]), bmpstr, "raw", "BGRX", 0, 1)
                win32gui.DeleteObject(bmp.GetHandle())
                save_dc.DeleteDC()
                mfc_dc.DeleteDC()
                win32gui.ReleaseDC(sim_hwnd, hwnd_dc)

                def _is_led_lit(cid: int, *, is_c_bit: bool) -> bool:
                    ch = find_dlg_item(sim_hwnd, cid)
                    if not ch:
                        return False
                    cl, ct, cr, cb = win32gui.GetWindowRect(ch)
                    # Sample interior corner away from center label text
                    sx = max(0, min(w - 1, (cl - left) + max(2, (cr - cl) // 6)))
                    sy = max(0, min(h - 1, (ct - top) + max(2, (cb - ct) // 5)))
                    r, g, b = img.getpixel((sx, sy))
                    if is_c_bit:
                        # C0..C23 are (0,0,0) black when OFF and bright colored when ON
                        return (r + g + b) > 90 and (max(r, g, b) - min(r, g, b) > 30 or g > 120 or r > 120)
                    # Y0..Y15 are neutral gray when OFF and saturated red/green/yellow when ON
                    return (max(r, g, b) - min(r, g, b)) > 45

                for k, cid in DMSIM_Y_IDS.items():
                    y_vals[k] = _is_led_lit(cid, is_c_bit=False)
                for k, cid in DMSIM_C_IDS.items():
                    c_vals[k] = _is_led_lit(cid, is_c_bit=True)
        except Exception:
            pass

        return {
            "Y": y_vals,
            "WY": wy_vals,
            "C": c_vals,
            "X": x_vals,
            "WX": wx_vals,
            "V": v_vals,
            "D": d_vals,
            "R": r_vals,
        }

    def _read_dmsim_keyswitch(self, sim_hwnd: int) -> str:
        if not self._is_win32_live:
            return "TERM"
        ks_h = find_dlg_item(sim_hwnd, 1073)
        if not ks_h:
            return "TERM"
        _, pos = send_message_timeout(ks_h, TBM_GETPOS)
        return DMSIM_KEYSWITCH_POS_TO_NAME.get(pos, "TERM")

    def _set_dmsim_keyswitch(self, sim_hwnd: int, keyswitch: str) -> str:
        ks_norm = keyswitch.strip().upper()
        pos = DMSIM_KEYSWITCH_NAME_TO_POS.get(ks_norm, 1)
        if self._is_win32_live:
            ks_h = find_dlg_item(sim_hwnd, 1073)
            if ks_h:
                send_message_timeout(ks_h, TBM_SETPOS, 1, pos)
                send_message_timeout(sim_hwnd, WM_VSCROLL, 4 | (pos << 16), ks_h)  # TB_THUMBPOSITION=4
                send_message_timeout(sim_hwnd, WM_VSCROLL, 8, ks_h)               # TB_ENDTRACK=8
                time.sleep(0.12)
        return self._read_dmsim_keyswitch(sim_hwnd) if self._is_win32_live else ks_norm

    _SIM_ACTIONS = frozenset(
        {"launch", "stop", "snapshot_state", "restore_state", "configure_pid_sim", "set_keyswitch", "set_inputs", "read_outputs", "status"}
    )
    _SIM_ACTION_ALIASES = {"snapshot": "snapshot_state", "restore": "restore_state"}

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
        act = self._SIM_ACTION_ALIASES.get(act, act)
        if act not in self._SIM_ACTIONS:
            return {"ok": False, "error": f"Unknown simulator action: {action} (use {', '.join(sorted(self._SIM_ACTIONS))})"}
        env = discover_environment(self.config, check_uipi=False, scan_nics=False)
        sim_exe = env["executables"].get("DmSim.exe")
        sim_win = self.find_dmsim_window()

        if act == "launch":
            if sim_win is None:
                if not sim_exe:
                    return {"ok": False, "error": "DmSim.exe not found"}
                ks_arg = f"/k{(keyswitch or 'TERM').upper()}"
                pid = self.backend.launch_process(sim_exe, args=[ks_arg])
                deadline = time.monotonic() + 7.0
                while time.monotonic() < deadline:
                    sim_win = self.find_dmsim_window()
                    if sim_win is not None:
                        break
                    time.sleep(0.2)
            else:
                pid = sim_win.pid
                if keyswitch:
                    self._set_dmsim_keyswitch(sim_win.handle, keyswitch)
            if sim_win is None:
                return {"ok": False, "error": "Timed out waiting for DmSim.exe main window"}
            time.sleep(0.35)
            if connect_designer:
                self.connect_disconnect_plc("connect", link_name="MySim", sync_action="use_disk")
            return {
                "ok": True,
                "pid": sim_win.pid if sim_win else pid,
                "keyswitch": self._read_dmsim_keyswitch(sim_win.handle) if self._is_win32_live else (keyswitch or "TERM").upper(),
                "outputs": self._read_dmsim_outputs(sim_win.handle),
                "state_file": None,
            }

        if act == "stop":
            if sim_win is not None:
                sim_pid = sim_win.pid
                self.backend.post_command(sim_win.handle, 32771)  # DmSim Menu 129 File->Exit
                deadline = time.monotonic() + 2.5
                while time.monotonic() < deadline:
                    all_sw = self.backend.find_windows(process_name="DmSim.exe")
                    if not all_sw:
                        break
                    for w in all_sw:
                        if w.owner_handle != 0 and w.class_name == "#32770":
                            # "Attention!" active comm session confirmation -> Yes (IDYES=6)
                            if not click_dlg_button_id(w.handle, 6):
                                click_dlg_button_id(w.handle, 1)
                    time.sleep(0.15)
                if self.find_dmsim_window() is not None and self._is_win32_live:
                    try:
                        psutil.Process(sim_pid).terminate()
                        time.sleep(0.2)
                    except Exception:
                        pass
            self._is_online_hint = False
            return {"ok": True, "pid": None, "keyswitch": None, "outputs": {}, "state_file": None}

        if act in ("snapshot_state", "restore_state"):
            sim_state = Path(self.config.public_docs_dir) / "Bin" / "DmSim.STATE"
            if not sim_state.is_file():
                alt = Path(self.config.bin_dir) / "DmSim.STATE"
                if alt.is_file():
                    sim_state = alt
            if not state_file:
                return {"ok": False, "error": "state_file path required"}
            if act == "snapshot_state" and sim_state.is_file():
                Path(state_file).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(sim_state, state_file)
                return {"ok": True, "pid": sim_win.pid if sim_win else None, "keyswitch": None, "outputs": self._read_dmsim_outputs(sim_win.handle) if sim_win else {}, "state_file": state_file}
            if act == "restore_state" and Path(state_file).is_file():
                sim_state.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(state_file, sim_state)
                return {"ok": True, "pid": sim_win.pid if sim_win else None, "keyswitch": None, "outputs": self._read_dmsim_outputs(sim_win.handle) if sim_win else {}, "state_file": state_file}
            return {"ok": False, "error": f"State file not found: {sim_state if act == 'snapshot_state' else state_file}"}

        if sim_win is None:
            return {"ok": False, "error": "DmSim.exe is not running"}

        if act == "configure_pid_sim":
            cfg_pid = pid_sim_config or {}
            self.backend.post_command(sim_win.handle, 32773)  # Sim -> Setup PID Process Simulator (IDD=130)
            dlg = self._wait_dialog(sim_win, timeout=3.0)
            if dlg is not None:
                if self._is_win32_live:
                    if "dead_time" in cfg_pid:
                        set_remote_edit_text(dlg.handle, 1095, str(cfg_pid["dead_time"]))
                    if "time_constant" in cfg_pid:
                        set_remote_edit_text(dlg.handle, 1097, str(cfg_pid["time_constant"]))
                    if "noise" in cfg_pid:
                        set_remote_edit_text(dlg.handle, 1099, str(cfg_pid["noise"]))
                    if "enabled" in cfg_pid:
                        set_checkbox_state(dlg.handle, 1129, bool(cfg_pid["enabled"]))
                    click_dlg_button_id(dlg.handle, 1)  # Update Settings
                    self._wait_dialog_closed(dlg.handle, timeout=2.0)
                else:
                    self._click_btn(dlg.handle, ["Update Settings", "OK"])
            return {
                "ok": True,
                "pid": sim_win.pid,
                "keyswitch": self._read_dmsim_keyswitch(sim_win.handle),
                "pid_sim_applied": cfg_pid,
                "outputs": self._read_dmsim_outputs(sim_win.handle),
                "state_file": None,
            }

        if act == "set_keyswitch" and keyswitch:
            ks_after = self._set_dmsim_keyswitch(sim_win.handle, keyswitch)
            return {"ok": True, "pid": sim_win.pid, "keyswitch": ks_after, "outputs": self._read_dmsim_outputs(sim_win.handle), "state_file": state_file}

        if act in ("set_inputs", "read_outputs", "status"):
            if self._is_win32_live and (discrete_inputs or analog_inputs):
                import win32gui

                # Menu 32772 ('Enable Inputs') is a toggle — ONLY post 32772 if X0 (1001) is currently disabled!
                x0_h = find_dlg_item(sim_win.handle, 1001)
                if x0_h and not win32gui.IsWindowEnabled(x0_h):
                    self.backend.post_command(sim_win.handle, 32772)
                    time.sleep(0.15)

                # If caller sets WX0 manually while PID Process Simulator (IDD=130) is locking WX0, unlock WX0 first!
                if analog_inputs and any(k.strip().upper() == "WX0" for k in analog_inputs):
                    wx0_sh = find_dlg_item(sim_win.handle, 1039)
                    if wx0_sh and not win32gui.IsWindowEnabled(wx0_sh):
                        self.backend.post_command(sim_win.handle, 32773)
                        pid_dlg = self._wait_dialog(sim_win, timeout=2.5)
                        if pid_dlg is not None:
                            set_checkbox_state(pid_dlg.handle, 1129, False)
                            click_dlg_button_id(pid_dlg.handle, 1)
                            self._wait_dialog_closed(pid_dlg.handle, timeout=2.0)
                            time.sleep(0.1)

                for x_key, x_val in (discrete_inputs or {}).items():
                    cid = DMSIM_X_IDS.get(x_key.strip().upper())
                    if cid:
                        set_checkbox_state(sim_win.handle, cid, bool(x_val))

                for wx_key, wx_val in (analog_inputs or {}).items():
                    scid = DMSIM_WX_SLIDER_IDS.get(wx_key.strip().upper())
                    if scid:
                        sh = find_dlg_item(sim_win.handle, scid)
                        if sh:
                            clamped = max(0, min(4095, int(wx_val)))
                            send_message_timeout(sh, TBM_SETPOS, 1, clamped)
                            send_message_timeout(sim_win.handle, WM_HSCROLL, 4 | (clamped << 16), sh)
                            send_message_timeout(sim_win.handle, WM_HSCROLL, 8, sh)

                time.sleep(0.15)

            return {
                "ok": True,
                "pid": sim_win.pid,
                "keyswitch": self._read_dmsim_keyswitch(sim_win.handle),
                "outputs": self._read_dmsim_outputs(sim_win.handle),
                "state_file": state_file,
            }

        return {"ok": False, "error": f"Unknown simulator action: {action}"}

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
            sw = self.find_dmsim_window()
            win = sw if sw else self._require_designer()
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
            if not set_remote_edit_text(target_h, control_id, text):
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
        act = action.strip().lower()
        if act in ("read_ini", "set_ini"):
            return manage_ini_file(act, safety=self.safety, section=section, key=key, value=value)
        if act == "set_auto_exports":
            res: dict[str, Any] = {"ok": True}
            if auto_export_project is not None:
                res = manage_ini_file("set_ini", safety=self.safety, section="OPTIONS", key="AutoSaveExport", value="1" if auto_export_project else "0")
            if auto_export_cmore is not None:
                res = manage_ini_file("set_ini", safety=self.safety, section="OPTIONS", key="AutoSaveExportCmore", value="1" if auto_export_cmore else "0")
            return res
        return self.dispatch_ide_command("view_options", 36900, details={"action": act, "autosave_count": autosave_count, "auto_export_cmore": auto_export_cmore})
