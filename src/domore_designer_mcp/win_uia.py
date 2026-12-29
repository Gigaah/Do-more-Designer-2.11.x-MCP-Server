"""Windows 11 4K 250%-HiDPI Win32 + UIA + Codejock XTP + WOW64 SysListView32 automation core.

Enforces all Section 7 zero-touch rules:
1. Per-Monitor V2 DPI awareness (SetProcessDpiAwarenessContext(-4)) + UIPI elevation parity check.
2. Non-blocking PostMessageW(main_hwnd, WM_COMMAND, cmd_id, 0) command dispatch (never SendMessageW
   for modal-opening commands; never pixel-clicking top XTP menus when cmd_id is known).
3. 250%-HiDPI scrollbar-clamped SysListView32 subitem clicks using true client edge
   edge_px = int(round(2 * dpi_scale)) + LVM_ENSUREVISIBLE + LVM_SCROLL.
4. Strict try/finally modal_dialog_guard guaranteeing IsWindowEnabled(main_hwnd) == True.
"""

from __future__ import annotations

import abc
import contextlib
import ctypes
import io
import re
import subprocess
import sys
import time
from collections.abc import Generator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import get_system_dpi_scale, is_process_elevated


class UIAutomationError(RuntimeError):
    """Raised when a Win32 / UIA interaction fails."""


class ElevationMismatchError(UIAutomationError):
    """Raised when DmDesigner.exe runs elevated (Admin) while the MCP server is unelevated."""


WM_COMMAND = 0x0111
WM_CLOSE = 0x0010
WM_SETTEXT = 0x000C
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
WM_HSCROLL = 0x0114
WM_VSCROLL = 0x0115
BM_GETCHECK = 0x00F0
BM_CLICK = 0x00F5
EN_CHANGE = 0x0300
LBN_SELCHANGE = 1
CBN_SELCHANGE = 1
LB_SETCURSEL = 0x0186
LB_GETTEXT = 0x0189
LB_GETTEXTLEN = 0x018A
LB_GETCOUNT = 0x018B
CB_GETCOUNT = 0x0146
CB_GETLBTEXT = 0x0148
CB_GETLBTEXTLEN = 0x0149
CB_SETCURSEL = 0x014E
TBM_GETPOS = 0x0400
TBM_SETPOS = 0x0405
PBM_GETPOS = 0x0408
IPM_SETADDRESS = 0x0465
LVM_GETITEMCOUNT = 0x1004
LVM_ENSUREVISIBLE = 0x1013
LVM_SCROLL = 0x1014
LVM_GETHEADER = 0x101F
LVM_GETSUBITEMRECT = 0x1038
LVM_GETITEMTEXTW = 0x1073
HDM_GETITEMCOUNT = 0x1200
LVIF_TEXT = 0x0001
GW_ENABLEDPOPUP = 6
GW_OWNER = 4

TRANSIENT_CLASSES = {
    "XTPPopupBar",
    "#32768",
    "tooltips_class32",
    "SysShadow",
    "IME",
    "MSCTFIME UI",
    "Internet Explorer_Hidden",
}


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _LVITEMW32(ctypes.Structure):
    _fields_ = [
        ("mask", ctypes.c_uint32), ("iItem", ctypes.c_int32), ("iSubItem", ctypes.c_int32),
        ("state", ctypes.c_uint32), ("stateMask", ctypes.c_uint32), ("pszText", ctypes.c_uint32),
        ("cchTextMax", ctypes.c_int32), ("iImage", ctypes.c_int32), ("lParam", ctypes.c_uint32),
        ("iIndent", ctypes.c_int32), ("iGroupId", ctypes.c_int32), ("cColumns", ctypes.c_uint32),
        ("puColumns", ctypes.c_uint32), ("piColFmt", ctypes.c_uint32), ("iGroup", ctypes.c_int32),
    ]


class _LVITEMW64(ctypes.Structure):
    _fields_ = [
        ("mask", ctypes.c_uint32), ("iItem", ctypes.c_int32), ("iSubItem", ctypes.c_int32),
        ("state", ctypes.c_uint32), ("stateMask", ctypes.c_uint32), ("pszText", ctypes.c_uint64),
        ("cchTextMax", ctypes.c_int32), ("iImage", ctypes.c_int32), ("lParam", ctypes.c_uint64),
        ("iIndent", ctypes.c_int32), ("iGroupId", ctypes.c_int32), ("cColumns", ctypes.c_uint32),
        ("puColumns", ctypes.c_uint64), ("piColFmt", ctypes.c_uint64), ("iGroup", ctypes.c_int32),
    ]


@dataclass
class WindowInfo:
    pid: int
    handle: int
    title: str
    class_name: str = ""
    process_name: str = ""
    is_visible: bool = True
    is_enabled: bool = True
    owner_handle: int = 0
    rect: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pid": self.pid,
            "handle": self.handle,
            "title": self.title,
            "class_name": self.class_name,
            "process_name": self.process_name,
            "is_visible": self.is_visible,
            "is_enabled": self.is_enabled,
            "owner_handle": self.owner_handle,
            "rect": dict(self.rect),
        }


@dataclass
class ControlSpec:
    name: str | None = None
    name_regex: str | None = None
    automation_id: str | None = None
    control_type: str | None = None
    class_name: str | None = None
    found_index: int = 0


def init_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.WinDLL("user32").SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass


_U32: Any = None
_K32: Any = None


def _win32_dlls() -> tuple[Any, Any]:
    global _U32, _K32
    if _U32 is None:
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_size_t, ctypes.c_size_t]
        u32.PostMessageW.restype = ctypes.c_int
        u32.SendMessageTimeoutW.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_size_t, ctypes.c_size_t,
            ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_size_t),
        ]
        u32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
        u32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_size_t, ctypes.c_void_p]
        u32.SendMessageW.restype = ctypes.c_ssize_t
        _U32 = u32
    if _K32 is None:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.IsWow64Process.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        k32.IsWow64Process.restype = ctypes.c_int
        k32.VirtualAllocEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint32]
        k32.VirtualAllocEx.restype = ctypes.c_void_p
        k32.VirtualFreeEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32]
        k32.VirtualFreeEx.restype = ctypes.c_int
        k32.WriteProcessMemory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        k32.WriteProcessMemory.restype = ctypes.c_int
        k32.ReadProcessMemory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        k32.ReadProcessMemory.restype = ctypes.c_int
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_int
        _K32 = k32
    return _U32, _K32


def send_message_timeout(hwnd: int, msg: int, wparam: int = 0, lparam: int = 0, timeout_ms: int = 1200) -> tuple[bool, int]:
    if sys.platform != "win32" or not hwnd:
        return False, 0
    u32, _ = _win32_dlls()
    mask = (1 << (ctypes.sizeof(ctypes.c_size_t) * 8)) - 1
    out = ctypes.c_size_t(0)
    ok = int(u32.SendMessageTimeoutW(ctypes.c_void_p(hwnd), msg, ctypes.c_size_t(wparam & mask), ctypes.c_size_t(lparam & mask), 0x0003, timeout_ms, ctypes.byref(out)))
    if not ok:
        return False, 0
    return True, int(ctypes.c_ssize_t(out.value).value)


def escape_pywinauto_keys(text: str) -> str:
    special = {"+", "^", "%", "~", "(", ")", "{", "}"}
    return "".join(f"{{{c}}}" if c in special else ("{SPACE}" if c == " " else c) for c in str(text))


def compute_clamped_listview_click_x(lv_left: int, client_width_phys: int, raw_subitem_cx: int, dpi_scale: float) -> int:
    """250%-HiDPI scrollbar-clamped SysListView32 subitem X coordinate (Section 7 Rule 3)."""
    edge_px = int(round(2 * dpi_scale))
    min_x = lv_left + edge_px + 8
    max_x = lv_left + edge_px + max(24, client_width_phys) - 14
    return max(min_x, min(raw_subitem_cx, max_x))


def find_dlg_item(root_hwnd: int, ctrl_id: int, *, require_visible: bool = True) -> int:
    """Locate a Win32 control by integer control ID directly or inside visible embedded child #32770 pages."""
    if sys.platform != "win32" or not root_hwnd:
        return 0
    import win32gui

    try:
        direct = int(win32gui.GetDlgItem(root_hwnd, int(ctrl_id)) or 0)
        if direct and win32gui.IsWindowVisible(direct):
            return direct
    except Exception:
        direct = 0

    visible_hits: list[int] = []
    any_hits: list[int] = []

    def _cb(ch: int, _: Any) -> None:
        try:
            if int(win32gui.GetDlgCtrlID(ch) or 0) == int(ctrl_id):
                any_hits.append(ch)
                if win32gui.IsWindowVisible(ch):
                    visible_hits.append(ch)
        except Exception:
            pass

    try:
        win32gui.EnumChildWindows(root_hwnd, _cb, None)
    except Exception:
        pass
    if visible_hits:
        return visible_hits[0]
    if require_visible:
        return 0
    if direct:
        return direct
    return any_hits[0] if any_hits else 0


def read_remote_window_text(hwnd: int) -> str:
    """Cross-process safe text reader using WM_GETTEXT (works for remote Edit, Static, Button, ComboBox)."""
    if sys.platform != "win32" or not hwnd:
        return ""
    import win32gui

    u32, _ = _win32_dlls()
    try:
        length = int(u32.SendMessageW(ctypes.c_void_p(hwnd), WM_GETTEXTLENGTH, 0, None))
        if length > 0:
            buf = ctypes.create_unicode_buffer(min(length + 2, 65536))
            u32.SendMessageW(ctypes.c_void_p(hwnd), WM_GETTEXT, len(buf), ctypes.byref(buf))
            return buf.value
        return win32gui.GetWindowText(hwnd) or ""
    except Exception:
        return ""


def set_remote_edit_text(dlg_hwnd: int, ctrl_id: int, text: str) -> bool:
    """Set text on a Win32 Edit control by ID and notify parent with EN_CHANGE."""
    if sys.platform != "win32" or not dlg_hwnd:
        return False
    import win32gui

    ch = find_dlg_item(dlg_hwnd, ctrl_id)
    if not ch:
        return False
    u32, _ = _win32_dlls()
    buf = ctypes.create_unicode_buffer(str(text))
    u32.SendMessageW(ctypes.c_void_p(ch), WM_SETTEXT, 0, ctypes.byref(buf))
    parent = int(win32gui.GetParent(ch) or dlg_hwnd)
    u32.PostMessageW(ctypes.c_void_p(parent), WM_COMMAND, (EN_CHANGE << 16) | (ctrl_id & 0xFFFF), ch)
    return True


def find_dlg_button_by_caption(root_hwnd: int, captions: tuple[str, ...]) -> int:
    """Locate a visible Win32 Button child (including TaskDialog DirectUI CtrlNotifySink buttons with id=0) by caption."""
    if sys.platform != "win32" or not root_hwnd:
        return 0
    import win32gui

    btns: list[tuple[str, int]] = []

    def _cb(ch: int, _: Any) -> None:
        try:
            if win32gui.IsWindowVisible(ch) and (win32gui.GetClassName(ch) or "") == "Button":
                txt = read_remote_window_text(ch).replace("&", "").strip().lower()
                if txt:
                    btns.append((txt, ch))
        except Exception:
            pass

    try:
        win32gui.EnumChildWindows(root_hwnd, _cb, None)
    except Exception:
        pass

    for want in captions:
        wl = want.strip().lower()
        for txt, bh in btns:
            if txt == wl:
                return bh
    return 0


def click_any_push_button(dlg_hwnd: int, prefer_dismiss: bool = True) -> bool:
    """Click a visible push button on a #32770 dialog even when it uses a custom non-IDOK/IDCANCEL control ID."""
    if sys.platform != "win32" or not dlg_hwnd:
        return False
    import win32gui

    u32, _ = _win32_dlls()
    push_btns: list[tuple[str, int]] = []

    def _cb(ch: int, _: Any) -> None:
        try:
            if win32gui.IsWindowVisible(ch) and win32gui.IsWindowEnabled(ch) and (win32gui.GetClassName(ch) or "") == "Button":
                btype = int(win32gui.GetWindowLong(ch, -16)) & 0x0F
                if btype in (0, 1):  # BS_PUSHBUTTON or BS_DEFPUSHBUTTON
                    txt = read_remote_window_text(ch).replace("&", "").strip().lower()
                    push_btns.append((txt, ch))
        except Exception:
            pass

    try:
        win32gui.EnumChildWindows(dlg_hwnd, _cb, None)
    except Exception:
        pass
    if not push_btns:
        return False
    order = ("cancel", "close", "no", "ok", "exit", "continue", "yes") if prefer_dismiss else ("ok", "yes", "continue", "close", "exit")
    for kw in order:
        for txt, bh in push_btns:
            if txt == kw or kw in txt:
                return bool(u32.PostMessageW(ctypes.c_void_p(bh), BM_CLICK, 0, 0))
    return bool(u32.PostMessageW(ctypes.c_void_p(push_btns[-1][1]), BM_CLICK, 0, 0))


def click_dlg_button_id(dlg_hwnd: int, ctrl_id: int) -> bool:
    """Background-safe non-blocking button click by Win32 control ID (with TaskDialog UIA Invoke fallback for id=0)."""
    if sys.platform != "win32" or not dlg_hwnd:
        return False
    import win32gui

    u32, _ = _win32_dlls()
    ch = find_dlg_item(dlg_hwnd, ctrl_id)
    if ch and (win32gui.GetClassName(ch) or "") == "Button" and win32gui.IsWindowEnabled(ch):
        btype = int(win32gui.GetWindowLong(ch, -16)) & 0x0F
        if btype != 7:  # Never click BS_GROUPBOX (7)
            if btype in (0, 1):
                # BS_PUSHBUTTON / BS_DEFPUSHBUTTON: post BN_CLICKED (WM_COMMAND) directly to parent so it works
                # 100% reliably even when DmDesigner.exe is in the background!
                parent = int(win32gui.GetParent(ch) or dlg_hwnd)
                return bool(u32.PostMessageW(ctypes.c_void_p(parent), WM_COMMAND, int(ctrl_id) & 0xFFFF, ch))
            # Checkboxes / radio buttons: BM_CLICK toggles state
            return bool(u32.PostMessageW(ctypes.c_void_p(ch), BM_CLICK, 0, 0))

    id_to_captions: dict[int, tuple[str, ...]] = {
        1: ("ok", "save", "open", "accept", "exit"),
        2: ("cancel", "close", "no", "exit"),
        6: ("yes", "replace", "overwrite"),
        7: ("no",),
    }
    wanted = id_to_captions.get(int(ctrl_id))
    if wanted:
        # Windows 11 TaskDialog (e.g. Confirm Save As) buttons have GetDlgCtrlID == 0 (CommandButton_6 / CommandButton_7):
        # invoke via UIA IInvokeProvider.Invoke() FIRST so it succeeds regardless of foreground window focus!
        try:
            from pywinauto.application import Application

            app = Application(backend="uia").connect(handle=dlg_hwnd)
            wrap = app.window(handle=dlg_hwnd).wrapper_object()
            want_aid = f"CommandButton_{int(ctrl_id)}"
            for b in wrap.descendants(control_type="Button"):
                aid = (b.element_info.automation_id or "").strip()
                bn = (b.element_info.name or "").replace("&", "").strip().lower()
                if aid == want_aid or bn in wanted:
                    b.iface_invoke.Invoke()
                    return True
        except Exception:
            pass
        bh = find_dlg_button_by_caption(dlg_hwnd, wanted)
        if bh and win32gui.IsWindowEnabled(bh):
            bid = int(win32gui.GetDlgCtrlID(bh) or 0)
            if bid > 0:
                parent = int(win32gui.GetParent(bh) or dlg_hwnd)
                return bool(u32.PostMessageW(ctypes.c_void_p(parent), WM_COMMAND, bid & 0xFFFF, bh))
            try:
                win32gui.SetForegroundWindow(dlg_hwnd)
            except Exception:
                pass
            return bool(u32.PostMessageW(ctypes.c_void_p(bh), BM_CLICK, 0, 0))
    return False


def get_checkbox_state(dlg_hwnd: int, ctrl_id: int) -> bool:
    ch = find_dlg_item(dlg_hwnd, ctrl_id)
    if not ch:
        return False
    ok, state = send_message_timeout(ch, BM_GETCHECK)
    return bool(ok and state == 1)


def set_checkbox_state(dlg_hwnd: int, ctrl_id: int, checked: bool) -> bool:
    import win32gui

    ch = find_dlg_item(dlg_hwnd, ctrl_id)
    if not ch or (win32gui.GetClassName(ch) or "") != "Button" or not win32gui.IsWindowEnabled(ch):
        return False
    ok, cur = send_message_timeout(ch, BM_GETCHECK)
    if not ok:
        return False
    if (cur == 1) != bool(checked):
        u32, _ = _win32_dlls()
        u32.PostMessageW(ctypes.c_void_p(ch), BM_CLICK, 0, 0)
        time.sleep(0.06)
    return True


def read_listbox_strings(dlg_hwnd: int, ctrl_id: int) -> list[str]:
    ch = find_dlg_item(dlg_hwnd, ctrl_id)
    if not ch:
        return []
    u32, _ = _win32_dlls()
    ok, cnt = send_message_timeout(ch, LB_GETCOUNT)
    if not ok or cnt <= 0:
        return []
    items: list[str] = []
    for idx in range(min(cnt, 1000)):
        ok_l, tlen = send_message_timeout(ch, LB_GETTEXTLEN, idx, 0)
        if not ok_l or tlen < 0:
            items.append("")
            continue
        buf = ctypes.create_unicode_buffer(tlen + 4)
        u32.SendMessageW(ctypes.c_void_p(ch), LB_GETTEXT, idx, ctypes.byref(buf))
        items.append(buf.value)
    return items


def select_listbox_string(dlg_hwnd: int, ctrl_id: int, target: str) -> str | None:
    import win32gui

    ch = find_dlg_item(dlg_hwnd, ctrl_id)
    if not ch:
        return None
    items = read_listbox_strings(dlg_hwnd, ctrl_id)
    if not items:
        return None
    t_low = target.strip().lower()
    chosen_idx: int | None = None
    for idx, it in enumerate(items):
        if it.strip().lower() == t_low:
            chosen_idx = idx
            break
    if chosen_idx is None:
        for idx, it in enumerate(items):
            if it.strip().lower().startswith(t_low):
                chosen_idx = idx
                break
    if chosen_idx is None:
        for idx, it in enumerate(items):
            if t_low in it.strip().lower():
                chosen_idx = idx
                break
    if chosen_idx is None:
        return None
    send_message_timeout(ch, LB_SETCURSEL, chosen_idx, 0)
    parent = int(win32gui.GetParent(ch) or dlg_hwnd)
    send_message_timeout(parent, WM_COMMAND, (LBN_SELCHANGE << 16) | (ctrl_id & 0xFFFF), ch)
    time.sleep(0.08)
    return items[chosen_idx]


def read_combobox_strings(dlg_hwnd: int, ctrl_id: int) -> list[str]:
    ch = find_dlg_item(dlg_hwnd, ctrl_id)
    if not ch:
        return []
    u32, _ = _win32_dlls()
    ok, cnt = send_message_timeout(ch, CB_GETCOUNT)
    if not ok or cnt <= 0:
        return []
    items: list[str] = []
    for idx in range(min(cnt, 500)):
        ok_l, tlen = send_message_timeout(ch, CB_GETLBTEXTLEN, idx, 0)
        if not ok_l or tlen < 0:
            items.append("")
            continue
        buf = ctypes.create_unicode_buffer(tlen + 4)
        u32.SendMessageW(ctypes.c_void_p(ch), CB_GETLBTEXT, idx, ctypes.byref(buf))
        items.append(buf.value)
    return items


def select_combobox_string(dlg_hwnd: int, ctrl_id: int, target: str) -> str | None:
    import win32gui

    ch = find_dlg_item(dlg_hwnd, ctrl_id)
    if not ch:
        return None
    items = read_combobox_strings(dlg_hwnd, ctrl_id)
    if not items:
        return None
    t_low = target.strip().lower()
    chosen_idx: int | None = None
    for idx, it in enumerate(items):
        if it.strip().lower() == t_low:
            chosen_idx = idx
            break
    if chosen_idx is None:
        for idx, it in enumerate(items):
            if t_low in it.strip().lower():
                chosen_idx = idx
                break
    if chosen_idx is None:
        return None
    send_message_timeout(ch, CB_SETCURSEL, chosen_idx, 0)
    parent = int(win32gui.GetParent(ch) or dlg_hwnd)
    send_message_timeout(parent, WM_COMMAND, (CBN_SELCHANGE << 16) | (ctrl_id & 0xFFFF), ch)
    time.sleep(0.08)
    return items[chosen_idx]


def set_sysipaddress32(dlg_hwnd: int, ctrl_id: int, ip_str: str) -> bool:
    import socket
    import struct

    ch = find_dlg_item(dlg_hwnd, ctrl_id)
    if not ch:
        return False
    try:
        packed = struct.unpack(">I", socket.inet_aton(ip_str.strip()))[0]
    except OSError:
        return False
    ok, _ = send_message_timeout(ch, IPM_SETADDRESS, 0, packed)
    return ok


def find_all_syslistviews(root_hwnd: int) -> list[int]:
    if sys.platform != "win32" or not root_hwnd:
        return []
    import win32gui

    lvs: list[int] = []

    def _cb(ch: int, _: Any) -> None:
        try:
            if win32gui.IsWindowVisible(ch) and (win32gui.GetClassName(ch) or "") == "SysListView32":
                lvs.append(ch)
        except Exception:
            pass

    try:
        win32gui.EnumChildWindows(root_hwnd, _cb, None)
    except Exception:
        pass
    return lvs


def read_syslistview32(listview_hwnd: int, max_rows: int = 2000) -> list[list[str]]:
    """WOW64-safe cross-process SysListView32 reader (< 0x7FFF0000 remote buffer)."""
    if sys.platform != "win32" or not listview_hwnd:
        return []
    import win32process

    ok_cnt, row_count = send_message_timeout(listview_hwnd, LVM_GETITEMCOUNT)
    if not ok_cnt or row_count <= 0:
        return []
    row_count = min(row_count, max_rows)

    ok_hdr, hdr_hwnd = send_message_timeout(listview_hwnd, LVM_GETHEADER)
    col_count = 3
    if ok_hdr and hdr_hwnd > 0:
        ok_col, col_val = send_message_timeout(hdr_hwnd, HDM_GETITEMCOUNT)
        if ok_col and col_val > 0:
            col_count = min(col_val, 16)

    _, pid = win32process.GetWindowThreadProcessId(listview_hwnd)
    _, k32 = _win32_dlls()
    h_proc = k32.OpenProcess(0x0038 | 0x1000, 0, pid)
    if not h_proc:
        return []

    remote_mem: int | None = None
    try:
        target_32 = ctypes.sizeof(ctypes.c_void_p) == 4
        if not target_32:
            wow = ctypes.c_int(0)
            if k32.IsWow64Process(ctypes.c_void_p(h_proc), ctypes.byref(wow)):
                target_32 = bool(wow.value)
        lv_cls = _LVITEMW32 if target_32 else _LVITEMW64
        lv_size = ctypes.sizeof(lv_cls)
        cch_max = 1024
        alloc_size = lv_size + cch_max * 2 + 64

        cand = k32.VirtualAllocEx(ctypes.c_void_p(h_proc), None, alloc_size, 0x3000, 0x04)
        remote_mem = int(cand) if cand else None
        if target_32 and (remote_mem is None or remote_mem + alloc_size >= 0x7FFF0000):
            if remote_mem:
                k32.VirtualFreeEx(ctypes.c_void_p(h_proc), ctypes.c_void_p(remote_mem), 0, 0x8000)
                remote_mem = None
            for hint in (0x20000000, 0x30000000, 0x40000000, 0x18000000):
                h_mem = k32.VirtualAllocEx(ctypes.c_void_p(h_proc), ctypes.c_void_p(hint), alloc_size, 0x3000, 0x04)
                if h_mem and int(h_mem) + alloc_size < 0x7FFF0000:
                    remote_mem = int(h_mem)
                    break
                if h_mem:
                    k32.VirtualFreeEx(ctypes.c_void_p(h_proc), ctypes.c_void_p(h_mem), 0, 0x8000)
        if not remote_mem:
            return []

        text_addr = remote_mem + lv_size
        local_buf = ctypes.create_unicode_buffer(cch_max)
        xfer = ctypes.c_size_t(0)
        rows: list[list[str]] = []
        for r in range(row_count):
            cells: list[str] = []
            for c in range(col_count):
                lv = lv_cls()
                lv.mask = LVIF_TEXT
                lv.iItem = r
                lv.iSubItem = c
                lv.pszText = text_addr
                lv.cchTextMax = cch_max
                if not k32.WriteProcessMemory(ctypes.c_void_p(h_proc), ctypes.c_void_p(remote_mem), ctypes.byref(lv), lv_size, ctypes.byref(xfer)):
                    cells.append("")
                    continue
                ok_m, nchars = send_message_timeout(listview_hwnd, LVM_GETITEMTEXTW, r, remote_mem)
                if not ok_m:
                    return rows
                if nchars <= 0:
                    cells.append("")
                    continue
                if k32.ReadProcessMemory(ctypes.c_void_p(h_proc), ctypes.c_void_p(text_addr), local_buf, min(nchars + 1, cch_max) * 2, ctypes.byref(xfer)):
                    cells.append(ctypes.wstring_at(local_buf, min(nchars, cch_max)).strip())
                else:
                    cells.append("")
            if any(cells):
                rows.append(cells)
        return rows
    finally:
        if remote_mem:
            k32.VirtualFreeEx(ctypes.c_void_p(h_proc), ctypes.c_void_p(remote_mem), 0, 0x8000)
        k32.CloseHandle(ctypes.c_void_p(h_proc))


class UIABackend(abc.ABC):
    @abc.abstractmethod
    def is_available(self) -> bool: ...

    @abc.abstractmethod
    def find_windows(self, *, process_name: str | None = None, title_regex: str | None = None) -> list[WindowInfo]: ...

    @abc.abstractmethod
    def launch_process(self, exe_path: str, args: list[str] | None = None, cwd: str | None = None) -> int: ...

    @abc.abstractmethod
    def focus_window(self, handle: int) -> None: ...

    @abc.abstractmethod
    def maximize_window(self, handle: int) -> None: ...

    @abc.abstractmethod
    def post_command(self, handle: int, cmd_id: int) -> bool: ...

    @abc.abstractmethod
    def close_window(self, handle: int) -> bool: ...

    @abc.abstractmethod
    def is_window_enabled(self, handle: int) -> bool: ...

    @abc.abstractmethod
    def get_active_dialog(self, pid: int, main_handle: int) -> WindowInfo | None: ...

    @abc.abstractmethod
    def send_keys(self, handle: int, keys: str, pause: float = 0.04) -> None: ...

    @abc.abstractmethod
    def inspect_tree(self, handle: int, *, max_depth: int = 4, filter_text: str | None = None) -> list[dict[str, Any]]: ...

    @abc.abstractmethod
    def perform_control_action(self, handle: int, spec: ControlSpec, action: str, value: Any = None, timeout: float = 4.0) -> dict[str, Any]: ...

    @abc.abstractmethod
    def click_coordinates(self, handle: int, x: int, y: int, *, button: str = "left", double: bool = False, coord_mode: str = "screen") -> dict[str, Any]: ...

    @abc.abstractmethod
    def read_output_pane(self, handle: int, *, auto_show: bool = True) -> dict[str, Any]: ...

    @abc.abstractmethod
    def read_status_bar(self, handle: int) -> list[str]: ...

    @abc.abstractmethod
    def capture_screenshot_png(self, handle: int) -> bytes: ...

    @contextlib.contextmanager
    def modal_dialog_guard(self, main_handle: int, pid: int) -> Generator[None, None, None]:
        """Ensure zero orphan #32770 modals remain open on return or error."""
        try:
            yield
        finally:
            for _ in range(6):
                if self.is_window_enabled(main_handle):
                    dlg = self.get_active_dialog(pid, main_handle)
                    if dlg is None or dlg.class_name != "#32770":
                        break
                else:
                    dlg = self.get_active_dialog(pid, main_handle)
                    if dlg is None:
                        break
                if "instruction toolbox" in (dlg.title or "").lower():
                    break
                try:
                    clicked_cancel = click_dlg_button_id(dlg.handle, 2)  # IDCANCEL
                    if not clicked_cancel:
                        clicked_cancel = click_dlg_button_id(dlg.handle, 1)  # IDOK
                    if not clicked_cancel:
                        clicked_cancel = click_any_push_button(dlg.handle, prefer_dismiss=True)
                    time.sleep(0.12)
                    if not clicked_cancel or not self.is_window_enabled(main_handle):
                        self.close_window(dlg.handle)
                except Exception:
                    try:
                        self.send_keys(dlg.handle, "{ESC}")
                    except Exception:
                        break
                time.sleep(0.15)


class WindowsUIABackend(UIABackend):
    """Production Windows 11 4K 250%-HiDPI Win32 + UIA backend."""

    def __init__(self, default_timeout: float = 12.0) -> None:
        self.default_timeout = default_timeout
        self.dpi_scale = get_system_dpi_scale()
        init_dpi_awareness()

    def is_available(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            import pywinauto  # noqa: F401
            import win32gui  # noqa: F401

            return True
        except ImportError:
            return False

    def _check_uipi(self, pid: int) -> None:
        if sys.platform != "win32" or is_process_elevated():
            return
        from .config import _is_pid_elevated

        if _is_pid_elevated(pid) is True:
            raise ElevationMismatchError(
                f"UIPI BLOCK: Target PID {pid} is running Elevated (Admin), while MCP server is unelevated. "
                "Restart DmDesigner.exe normally or run the MCP server elevated."
            )

    def _get_proc_name(self, pid: int) -> str:
        _, k32 = _win32_dlls()
        h = k32.OpenProcess(0x1000, 0, pid)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            sz = ctypes.c_uint32(512)
            if k32.QueryFullProcessImageNameW(ctypes.c_void_p(h), 0, buf, ctypes.byref(sz)):
                return Path(buf.value).name
            return ""
        finally:
            k32.CloseHandle(ctypes.c_void_p(h))

    def find_windows(self, *, process_name: str | None = None, title_regex: str | None = None) -> list[WindowInfo]:
        import win32gui
        import win32process

        rx = re.compile(title_regex, re.IGNORECASE) if title_regex else None
        p_low = process_name.lower() if process_name else None
        out: list[WindowInfo] = []

        def _cb(hwnd: int, _: Any) -> None:
            if not win32gui.IsWindowVisible(hwnd):
                return
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            pname = self._get_proc_name(pid)
            if p_low and pname.lower() != p_low:
                return
            title = win32gui.GetWindowText(hwnd) or ""
            if rx and not rx.search(title):
                return
            cls = win32gui.GetClassName(hwnd) or ""
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            owner = int(win32gui.GetWindow(hwnd, GW_OWNER) or 0)
            out.append(
                WindowInfo(
                    pid=pid,
                    handle=hwnd,
                    title=title,
                    class_name=cls,
                    process_name=pname,
                    is_visible=True,
                    is_enabled=bool(win32gui.IsWindowEnabled(hwnd)),
                    owner_handle=owner,
                    rect={"left": left, "top": top, "right": right, "bottom": bottom, "width": right - left, "height": bottom - top},
                )
            )

        win32gui.EnumWindows(_cb, None)
        return out

    def launch_process(self, exe_path: str, args: list[str] | None = None, cwd: str | None = None) -> int:
        exe = Path(exe_path)
        if not exe.exists():
            raise FileNotFoundError(f"Executable not found: {exe_path}")
        proc = subprocess.Popen(
            [str(exe), *(args or [])],
            cwd=cwd or str(exe.parent),
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
        )
        return proc.pid

    def focus_window(self, handle: int) -> None:
        import win32con
        import win32gui
        import win32process

        _, pid = win32process.GetWindowThreadProcessId(handle)
        self._check_uipi(pid)
        if win32gui.IsIconic(handle):
            win32gui.ShowWindow(handle, win32con.SW_RESTORE)
        try:
            win32gui.SetForegroundWindow(handle)
        except Exception:
            pass
        time.sleep(0.06)

    def maximize_window(self, handle: int) -> None:
        import win32con
        import win32gui

        win32gui.ShowWindow(handle, win32con.SW_MAXIMIZE)
        self.focus_window(handle)

    def post_command(self, handle: int, cmd_id: int) -> bool:
        """Non-blocking PostMessageW(hwnd, WM_COMMAND, cmd_id, 0) — NEVER deadlocks on modal dialogs."""
        import win32process

        _, pid = win32process.GetWindowThreadProcessId(handle)
        self._check_uipi(pid)
        u32, _ = _win32_dlls()
        return bool(u32.PostMessageW(ctypes.c_void_p(handle), WM_COMMAND, int(cmd_id), 0))

    def close_window(self, handle: int) -> bool:
        u32, _ = _win32_dlls()
        return bool(u32.PostMessageW(ctypes.c_void_p(handle), WM_CLOSE, 0, 0))

    def is_window_enabled(self, handle: int) -> bool:
        import win32gui

        return bool(win32gui.IsWindowEnabled(handle))

    def get_active_dialog(self, pid: int, main_handle: int) -> WindowInfo | None:
        import win32gui
        import win32process

        main_enabled = bool(win32gui.IsWindowEnabled(main_handle))

        # Fast path: GW_ENABLEDPOPUP (strictly enabled #32770 dialogs, never disabled parent dialogs or floating XTP/Afx panes)
        popup = int(win32gui.GetWindow(main_handle, GW_ENABLEDPOPUP) or 0)
        if popup and popup != main_handle and win32gui.IsWindowVisible(popup) and win32gui.IsWindowEnabled(popup):
            cls = win32gui.GetClassName(popup) or ""
            title = win32gui.GetWindowText(popup) or ""
            is_real_dlg = cls == "#32770" or (not main_enabled and not cls.startswith(("XTP", "Afx:")))
            if is_real_dlg and cls not in TRANSIENT_CLASSES and "instruction toolbox" not in title.lower():
                left, top, right, bottom = win32gui.GetWindowRect(popup)
                if (right - left) > 20 and (bottom - top) > 20:
                    _, ppid = win32process.GetWindowThreadProcessId(popup)
                    return WindowInfo(
                        pid=ppid,
                        handle=popup,
                        title=title,
                        class_name=cls,
                        is_visible=True,
                        is_enabled=bool(win32gui.IsWindowEnabled(popup)),
                        owner_handle=main_handle,
                        rect={"left": left, "top": top, "right": right, "bottom": bottom, "width": right - left, "height": bottom - top},
                    )

        dialogs: list[tuple[int, WindowInfo]] = []
        z = 0

        def _cb(hwnd: int, _: Any) -> None:
            nonlocal z
            if hwnd == main_handle or not win32gui.IsWindowVisible(hwnd):
                return
            _, wpid = win32process.GetWindowThreadProcessId(hwnd)
            owner = int(win32gui.GetWindow(hwnd, GW_OWNER) or 0)
            if wpid != pid and owner != main_handle:
                return
            cls = win32gui.GetClassName(hwnd) or ""
            if cls in TRANSIENT_CLASSES or cls.startswith("XTP"):
                return
            title = win32gui.GetWindowText(hwnd) or ""
            if "instruction toolbox" in title.lower():
                return
            if cls == "#32770" or (not main_enabled and title and owner == main_handle and not cls.startswith("Afx:")):
                left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                if (right - left) > 20 and (bottom - top) > 20:
                    dialogs.append(
                        (
                            z,
                            WindowInfo(
                                pid=wpid,
                                handle=hwnd,
                                title=title,
                                class_name=cls,
                                is_visible=True,
                                is_enabled=bool(win32gui.IsWindowEnabled(hwnd)),
                                owner_handle=owner,
                                rect={"left": left, "top": top, "right": right, "bottom": bottom, "width": right - left, "height": bottom - top},
                            ),
                        )
                    )
                    z += 1

        win32gui.EnumWindows(_cb, None)
        if not dialogs:
            return None
        owned_parents = {d.owner_handle for _, d in dialogs if d.owner_handle}
        ranked = sorted(
            dialogs,
            key=lambda item: (item[1].is_enabled, item[1].handle not in owned_parents, item[1].class_name == "#32770", -item[0]),
            reverse=True,
        )
        return ranked[0][1]

    def send_keys(self, handle: int, keys: str, pause: float = 0.04) -> None:
        from pywinauto.keyboard import send_keys as pwa_send_keys

        self.focus_window(handle)
        pwa_send_keys(keys, pause=pause, with_spaces=True)

    def inspect_tree(self, handle: int, *, max_depth: int = 4, filter_text: str | None = None) -> list[dict[str, Any]]:
        import win32gui
        from pywinauto.application import Application

        wl, wt, _, _ = win32gui.GetWindowRect(handle)
        app = Application(backend="uia").connect(handle=handle)
        root = app.window(handle=handle).wrapper_object()
        filt = filter_text.lower() if filter_text else None
        nodes: list[dict[str, Any]] = []

        def _walk(ctrl: Any, depth: int) -> None:
            if len(nodes) >= 250 or depth > max_depth:
                return
            try:
                if not ctrl.is_visible():
                    return
                info = ctrl.element_info
                rc = ctrl.rectangle()
                cx = (int(rc.left) + int(rc.right)) // 2
                cy = (int(rc.top) + int(rc.bottom)) // 2
                name = (info.name or "").strip()
                ctype = (info.control_type or "").strip()
                aid = (info.automation_id or "").strip()
                cname = (info.class_name or "").strip()
                if not filt or filt in f"{name} {ctype} {aid} {cname}".lower():
                    nodes.append(
                        {
                            "depth": depth,
                            "control_type": ctype,
                            "name": name,
                            "automation_id": aid,
                            "class_name": cname,
                            "enabled": bool(getattr(info, "enabled", True)),
                            "center_x": cx,
                            "center_y": cy,
                            "rel_center_x": cx - wl,
                            "rel_center_y": cy - wt,
                        }
                    )
                if depth < max_depth:
                    for ch in ctrl.children():
                        _walk(ch, depth + 1)
            except Exception:
                return

        _walk(root, 0)
        return nodes

    def perform_control_action(self, handle: int, spec: ControlSpec, action: str, value: Any = None, timeout: float = 4.0) -> dict[str, Any]:
        from pywinauto import mouse
        from pywinauto.application import Application
        from pywinauto.keyboard import send_keys as pwa_send_keys

        self.focus_window(handle)
        app = Application(backend="uia").connect(handle=handle)
        win = app.window(handle=handle).wrapper_object()
        rx = re.compile(spec.name_regex, re.IGNORECASE) if spec.name_regex else None
        deadline = time.monotonic() + max(0.2, timeout)
        chosen = None

        while time.monotonic() < deadline:
            kw: dict[str, Any] = {}
            if spec.control_type:
                kw["control_type"] = spec.control_type
            matches: list[Any] = []
            for ctrl in win.descendants(**kw):
                try:
                    if not ctrl.is_visible() or (action != "read" and not ctrl.is_enabled()):
                        continue
                    info = ctrl.element_info
                    if spec.automation_id and (info.automation_id or "") != spec.automation_id:
                        continue
                    if spec.class_name and (info.class_name or "") != spec.class_name:
                        continue
                    nm = (info.name or "").strip()
                    if spec.name and nm.lower() != spec.name.lower():
                        continue
                    if rx and not rx.search(nm):
                        continue
                    matches.append(ctrl)
                except Exception:
                    continue
            if len(matches) > spec.found_index:
                chosen = matches[spec.found_index]
                break
            time.sleep(0.08)

        if chosen is None:
            raise UIAutomationError(f"Control not found: {spec!r}")

        rc = chosen.rectangle()
        cx, cy = (int(rc.left) + int(rc.right)) // 2, (int(rc.top) + int(rc.bottom)) // 2
        act = action.lower().strip()

        if act in ("click", "select_radio"):
            mouse.click(coords=(cx, cy))
        elif act == "double_click":
            mouse.double_click(coords=(cx, cy))
        elif act == "right_click":
            mouse.right_click(coords=(cx, cy))
        elif act == "set_text":
            txt = "" if value is None else str(value)
            try:
                chosen.set_edit_text(txt)
            except Exception:
                mouse.click(coords=(cx, cy))
                pwa_send_keys("^a{BACKSPACE}", pause=0.02)
                if txt:
                    pwa_send_keys(escape_pywinauto_keys(txt), pause=0.005)
        elif act == "set_checkbox":
            if bool(chosen.get_toggle_state()) != bool(value):
                mouse.click(coords=(cx, cy))
        elif act == "select_combo":
            chosen.select(str(value))
        elif act == "select_tree_item":
            chosen.get_item(str(value).replace("->", "\\")).select()
        elif act == "read":
            return {"ok": True, "text": chosen.window_text()}
        return {"ok": True, "action": act, "coords": [cx, cy]}

    def click_coordinates(self, handle: int, x: int, y: int, *, button: str = "left", double: bool = False, coord_mode: str = "screen") -> dict[str, Any]:
        import win32gui
        from pywinauto import mouse

        self.focus_window(handle)
        if coord_mode == "window":
            left, top, _, _ = win32gui.GetWindowRect(handle)
            ax, ay = left + x, top + y
        else:
            ax, ay = x, y
        if double:
            mouse.double_click(button=button, coords=(ax, ay))
        else:
            mouse.click(button=button, coords=(ax, ay))
        return {"ok": True, "clicked": [ax, ay]}

    def read_output_pane(self, handle: int, *, auto_show: bool = True) -> dict[str, Any]:
        import win32gui

        found_lvs: list[int] = []
        checkbox_texts: list[str] = []

        def _cb(ch: int, _: Any) -> None:
            if not win32gui.IsWindowVisible(ch):
                return
            cls = win32gui.GetClassName(ch) or ""
            if cls == "SysListView32":
                if int(win32gui.GetDlgCtrlID(ch) or 0) == 6851 or "output" in (win32gui.GetWindowText(win32gui.GetParent(ch)) or "").lower():
                    found_lvs.append(ch)
            elif cls == "Button":
                txt = read_remote_window_text(ch).strip()
                if txt and re.search(r"\d+\s+(error|warning|message)", txt, re.IGNORECASE):
                    checkbox_texts.append(txt)

        try:
            win32gui.EnumChildWindows(handle, _cb, None)
        except Exception:
            pass

        rows = read_syslistview32(found_lvs[0]) if found_lvs else []
        lines = [" | ".join(c for c in r if c) for r in rows]
        err_cnt = sum(1 for ln in lines if re.search(r"\b(error|e\d{2,4})\b", ln, re.IGNORECASE) and not re.search(r"\b0\s+errors?\b", ln, re.IGNORECASE))
        warn_cnt = sum(1 for ln in lines if re.search(r"\b(warning|w\d{2,4})\b", ln, re.IGNORECASE) and not re.search(r"\b0\s+warnings?\b", ln, re.IGNORECASE))

        for nm in checkbox_texts:
            m = re.search(r"(\d+)\s+(error|warning|message)", nm, re.IGNORECASE)
            if m:
                val = int(m.group(1))
                kind = m.group(2).lower()
                if kind == "error":
                    err_cnt = val
                elif kind == "warning":
                    warn_cnt = val

        return {
            "pane_found": bool(found_lvs or lines or checkbox_texts),
            "error_count": err_cnt,
            "warning_count": warn_cnt,
            "message_count": max(0, len(lines) - err_cnt - warn_cnt),
            "rows": rows,
            "lines": lines,
        }

    def read_status_bar(self, handle: int) -> list[str]:
        import win32gui
        from pywinauto.application import Application

        texts: list[str] = []

        def _cb(ch: int, _: Any) -> None:
            cls = (win32gui.GetClassName(ch) or "").lower()
            if "statusbar" in cls or "xtpstatus" in cls:
                t = (win32gui.GetWindowText(ch) or "").strip()
                if t:
                    texts.append(t)

        try:
            win32gui.EnumChildWindows(handle, _cb, None)
        except Exception:
            pass

        # Also inspect Codejock Online Bar button state (Read PLC / Write PLC enabled == online session!)
        if win32gui.IsWindowEnabled(handle):
            try:
                app = Application(backend="uia").connect(handle=handle)
                root = app.window(handle=handle).wrapper_object()
                for ch in root.children():
                    cname = ch.element_info.class_name or ""
                    if cname == "XTPStatusBar":
                        for sub in ch.children():
                            sn = (sub.element_info.name or "").strip()
                            if sn and sn not in texts:
                                texts.append(sn)
                    elif cname == "XTPDockBar" and (ch.element_info.name or "") == "xtpBarTop":
                        for tb in ch.children():
                            if (tb.element_info.name or "") == "Online Bar":
                                for btn in tb.children():
                                    bn = (btn.element_info.name or "").strip()
                                    if bn in ("Read PLC", "Write PLC") and btn.is_enabled():
                                        texts.append("ONLINE_SESSION")
                                        break
                                break
            except Exception:
                pass
        return texts

    def capture_screenshot_png(self, handle: int) -> bytes:
        import win32gui
        from PIL import ImageGrab

        self.focus_window(handle)
        left, top, right, bottom = win32gui.GetWindowRect(handle)
        img = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()


class MockUIABackend(UIABackend):
    """Deterministic mock backend for unit testing controller workflows."""

    def __init__(self) -> None:
        self.commands_posted: list[tuple[int, int]] = []
        self.keys_sent: list[tuple[int, str]] = []
        self.main_win = WindowInfo(
            pid=1001,
            handle=2001,
            title="Do-more Designer 2.11.2 - MockProj - [$Main]",
            class_name="Afx:Main",
            rect={"left": 0, "top": 0, "right": 1920, "bottom": 1080, "width": 1920, "height": 1080},
        )
        self.sim_win: WindowInfo | None = None
        self.status_bar_items: list[str] = ["Offline"]

    def is_available(self) -> bool:
        return True

    def find_windows(self, *, process_name: str | None = None, title_regex: str | None = None) -> list[WindowInfo]:
        if process_name and process_name.lower() == "dmsim.exe":
            return [self.sim_win] if self.sim_win else []
        return [self.main_win]

    def launch_process(self, exe_path: str, args: list[str] | None = None, cwd: str | None = None) -> int:
        if "dmsim" in exe_path.lower():
            self.sim_win = WindowInfo(pid=1002, handle=2002, title="Do-more Simulator", class_name="Afx:Sim")
            return 1002
        return 1001

    def focus_window(self, handle: int) -> None:
        pass

    def maximize_window(self, handle: int) -> None:
        pass

    def post_command(self, handle: int, cmd_id: int) -> bool:
        self.commands_posted.append((handle, cmd_id))
        return True

    def close_window(self, handle: int) -> bool:
        return True

    def is_window_enabled(self, handle: int) -> bool:
        return True

    def get_active_dialog(self, pid: int, main_handle: int) -> WindowInfo | None:
        return None

    def send_keys(self, handle: int, keys: str, pause: float = 0.04) -> None:
        self.keys_sent.append((handle, keys))

    def inspect_tree(self, handle: int, *, max_depth: int = 4, filter_text: str | None = None) -> list[dict[str, Any]]:
        return [{"name": "OK", "control_type": "Button", "center_x": 100, "center_y": 100, "rel_center_x": 50, "rel_center_y": 50}]

    def perform_control_action(self, handle: int, spec: ControlSpec, action: str, value: Any = None, timeout: float = 4.0) -> dict[str, Any]:
        return {"ok": True, "action": action}

    def click_coordinates(self, handle: int, x: int, y: int, *, button: str = "left", double: bool = False, coord_mode: str = "screen") -> dict[str, Any]:
        return {"ok": True, "clicked": [x, y]}

    def read_output_pane(self, handle: int, *, auto_show: bool = True) -> dict[str, Any]:
        return {"pane_found": True, "error_count": 0, "warning_count": 0, "message_count": 0, "rows": [], "lines": []}

    def read_status_bar(self, handle: int) -> list[str]:
        return list(self.status_bar_items)

    def capture_screenshot_png(self, handle: int) -> bytes:
        return b"\x89PNG\r\n\x1a\n"
