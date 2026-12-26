"""Windows 11 UI Automation (UIA) + Win32 + WOW64 engine for Do-more Designer 2.11.x.

Handles:
- HiDPI Per-Monitor v2 awareness so UIA rects and mouse coordinates match 1:1 on Windows 11 (including 250% 4K)
- Codejock CommandBars XTPToolBar ("Menu Bar") + floating XTPPopupBar menu & toolbar navigation
- HiDPI Win32 #32768 right-click popup menu navigation (MN_GETHMENU + physical rect interpolation)
- WOW64-safe cross-process 32-bit/64-bit SysListView32 scraping (Output Window & I/O Mappings)
- Visible/enabled-aware control resolution avoiding 23-hidden-tab ElementAmbiguousError on MFC sheets
- Direct Win32 ComboBox selection (CB_FINDSTRINGEXACT / CB_SELECTSTRING + WM_COMMAND CBN_SELCHANGE)
- UIPI elevation mismatch detection between MCP server and DmDesigner.exe
- Window & dialog screenshot capture (PNG bytes + optional file output)
- Abstract UIABackend base class for deterministic cross-platform testing
"""

from __future__ import annotations

import abc
import ctypes
import io
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class UIAutomationError(RuntimeError):
    """Raised when a Windows UI Automation / Win32 interaction fails."""


class ElevationMismatchError(UIAutomationError):
    """Raised when DmDesigner.exe runs elevated (Admin) while the MCP server is unelevated."""


# Transient popup / tooltip Win32 classes that must never be mistaken for main frames or modal dialogs
TRANSIENT_POPUP_CLASSES: set[str] = {
    "XTPPopupBar",
    "#32768",
    "tooltips_class32",
    "SysShadow",
    "IME",
    "MSCTFIME UI",
    "Internet Explorer_Hidden",
}

TOP_MENU_ALT_SHORTCUTS: dict[str, str] = {
    "file": "%f",
    "edit": "%e",
    "search": "%s",
    "view": "%v",
    "tools": "%t",
    "plc": "%p",
    "debug": "%d",
    "window": "%w",
    "help": "%h",
}


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _LVITEMW32(ctypes.Structure):
    """Explicit 32-bit WOW64 LVITEMW layout (pszText is 4-byte pointer at byte offset 20)."""

    _fields_ = [
        ("mask", ctypes.c_uint32),
        ("iItem", ctypes.c_int32),
        ("iSubItem", ctypes.c_int32),
        ("state", ctypes.c_uint32),
        ("stateMask", ctypes.c_uint32),
        ("pszText", ctypes.c_uint32),
        ("cchTextMax", ctypes.c_int32),
        ("iImage", ctypes.c_int32),
        ("lParam", ctypes.c_uint32),
        ("iIndent", ctypes.c_int32),
        ("iGroupId", ctypes.c_int32),
        ("cColumns", ctypes.c_uint32),
        ("puColumns", ctypes.c_uint32),
        ("piColFmt", ctypes.c_uint32),
        ("iGroup", ctypes.c_int32),
    ]


class _LVITEMW64(ctypes.Structure):
    """Explicit 64-bit native LVITEMW layout (pszText is 8-byte pointer at byte offset 24)."""

    _fields_ = [
        ("mask", ctypes.c_uint32),
        ("iItem", ctypes.c_int32),
        ("iSubItem", ctypes.c_int32),
        ("state", ctypes.c_uint32),
        ("stateMask", ctypes.c_uint32),
        ("pszText", ctypes.c_uint64),
        ("cchTextMax", ctypes.c_int32),
        ("iImage", ctypes.c_int32),
        ("lParam", ctypes.c_uint64),
        ("iIndent", ctypes.c_int32),
        ("iGroupId", ctypes.c_int32),
        ("cColumns", ctypes.c_uint32),
        ("puColumns", ctypes.c_uint64),
        ("piColFmt", ctypes.c_uint64),
        ("iGroup", ctypes.c_int32),
    ]


@dataclass
class WindowInfo:
    """Metadata describing a discovered Windows process/window."""

    pid: int
    handle: int
    title: str
    class_name: str = ""
    process_name: str = ""
    is_visible: bool = True
    is_enabled: bool = True
    elevated: bool | None = None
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
            "elevated": self.elevated,
            "owner_handle": self.owner_handle,
            "rect": dict(self.rect),
        }


@dataclass
class ControlSpec:
    """Flexible multi-strategy selector for locating a UIA/Win32 control."""

    name: str | None = None
    name_regex: str | None = None
    automation_id: str | None = None
    control_type: str | None = None
    class_name: str | None = None
    found_index: int = 0


def _norm_menu_label(label: str) -> str:
    """Normalize a menu/button label by stripping hotkeys, '&' mnemonics, and trailing '...'."""
    base = label.split("\t", 1)[0]
    base = base.replace("&", "")
    base = re.sub(r"(\.\.\.|…)+$", "", base).strip()
    return " ".join(base.split()).lower()


def _escape_pywinauto_keys(text: str) -> str:
    """Escape literal characters that pywinauto send_keys/type_keys treats as modifiers."""
    special = {"+", "^", "%", "~", "(", ")", "{", "}"}
    out: list[str] = []
    for ch in text:
        if ch in special:
            out.append(f"{{{ch}}}")
        elif ch == " ":
            out.append("{SPACE}")
        else:
            out.append(ch)
    return "".join(out)


def init_windows_dpi_awareness() -> None:
    """Enable Per-Monitor V2 DPI awareness on Windows 11 so UIA rects align with screen pixels."""
    if sys.platform != "win32":
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 == -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # type: ignore[attr-defined]
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # type: ignore[attr-defined]
        except Exception:
            pass


def is_pid_elevated(pid: int) -> bool | None:
    """Check whether another Windows process PID is running elevated (Admin)."""
    if sys.platform != "win32":
        return None
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    TOKEN_QUERY = 0x0008
    TokenElevation = 20
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    advapi32 = ctypes.windll.advapi32  # type: ignore[attr-defined]
    h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h_proc:
        err = kernel32.GetLastError()
        if err == 5:  # ERROR_ACCESS_DENIED
            return True
        return None
    try:
        h_tok = ctypes.c_void_p()
        if not advapi32.OpenProcessToken(h_proc, TOKEN_QUERY, ctypes.byref(h_tok)):
            return None
        try:
            elevation = ctypes.c_uint32(0)
            ret_len = ctypes.c_uint32(0)
            ok = advapi32.GetTokenInformation(
                h_tok,
                TokenElevation,
                ctypes.byref(elevation),
                ctypes.sizeof(elevation),
                ctypes.byref(ret_len),
            )
            return bool(elevation.value) if ok else None
        finally:
            kernel32.CloseHandle(h_tok)
    finally:
        kernel32.CloseHandle(h_proc)


_PRIVATE_USER32: Any = None
_PRIVATE_KERNEL32: Any = None


def _get_private_win32_dlls() -> tuple[Any, Any]:
    """Return isolated WinDLL('user32') and WinDLL('kernel32') instances without mutating pywinauto's global ctypes.windll."""
    global _PRIVATE_USER32, _PRIVATE_KERNEL32
    if _PRIVATE_USER32 is None:
        u32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        u32.SendMessageTimeoutW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_size_t,
            ctypes.c_size_t,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        u32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
        _PRIVATE_USER32 = u32

    if _PRIVATE_KERNEL32 is None:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.IsWow64Process.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        k32.IsWow64Process.restype = ctypes.c_int
        k32.VirtualAllocEx.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_uint32,
            ctypes.c_uint32,
        ]
        k32.VirtualAllocEx.restype = ctypes.c_void_p
        k32.VirtualFreeEx.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_uint32,
        ]
        k32.VirtualFreeEx.restype = ctypes.c_int
        k32.WriteProcessMemory.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        k32.WriteProcessMemory.restype = ctypes.c_int
        k32.ReadProcessMemory.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        k32.ReadProcessMemory.restype = ctypes.c_int
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_int
        _PRIVATE_KERNEL32 = k32

    return _PRIVATE_USER32, _PRIVATE_KERNEL32


def _send_message_timeout_w(
    hwnd: int,
    msg: int,
    wparam: int = 0,
    lparam: int = 0,
    *,
    timeout_ms: int = 1500,
) -> tuple[bool, int]:
    """Send a Win32 message with SMTO_BLOCK | SMTO_ABORTIFHUNG so a modal/hung target never deadlocks MCP."""
    if sys.platform != "win32" or not hwnd:
        return False, 0
    SMTO_BLOCK = 0x0001
    SMTO_ABORTIFHUNG = 0x0002
    u32, _ = _get_private_win32_dlls()
    ptr_mask = (1 << (ctypes.sizeof(ctypes.c_size_t) * 8)) - 1
    res_out = ctypes.c_size_t(0)
    ok = int(
        u32.SendMessageTimeoutW(
            ctypes.c_void_p(hwnd),
            msg,
            ctypes.c_size_t(wparam & ptr_mask),
            ctypes.c_size_t(lparam & ptr_mask),
            SMTO_BLOCK | SMTO_ABORTIFHUNG,
            timeout_ms,
            ctypes.byref(res_out),
        )
    )
    if not ok:
        return False, 0
    # Interpret result as signed LONG_PTR (LRESULT) so -1 (CB_ERR) preserves its sign on x86 & x64
    signed_val = ctypes.c_ssize_t(res_out.value).value
    return True, int(signed_val)


def read_syslistview32(listview_hwnd: int, max_rows: int = 2000) -> list[list[str]]:
    """Bounded, WOW64-safe cross-process fallback reader for Win32 SysListView32 tables.

    Uses SendMessageTimeoutW (SMTO_ABORTIFHUNG) and enforces < 0x7FFF0000 remote buffer bounds
    on 32-bit WOW64 targets so LARGEADDRESSAWARE pointers never sign-extend across LPARAM.
    """
    if sys.platform != "win32" or not listview_hwnd:
        return []

    import win32process

    LVM_GETITEMCOUNT = 0x1004
    LVM_GETHEADER = 0x101F
    LVM_GETITEMTEXTW = 0x1073
    HDM_GETITEMCOUNT = 0x1200
    LVIF_TEXT = 0x0001

    PROCESS_VM_OPERATION = 0x0008
    PROCESS_VM_READ = 0x0010
    PROCESS_VM_WRITE = 0x0020
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    MEM_COMMIT = 0x1000
    MEM_RESERVE = 0x2000
    MEM_RELEASE = 0x8000
    PAGE_READWRITE = 0x04

    ok_cnt, row_count = _send_message_timeout_w(
        listview_hwnd, LVM_GETITEMCOUNT, 0, 0, timeout_ms=1200
    )
    if not ok_cnt or row_count <= 0:
        return []
    row_count = min(row_count, max_rows)

    ok_hdr, hdr_hwnd = _send_message_timeout_w(
        listview_hwnd, LVM_GETHEADER, 0, 0, timeout_ms=1000
    )
    col_count = 0
    if ok_hdr and hdr_hwnd > 0:
        ok_col, col_val = _send_message_timeout_w(
            hdr_hwnd, HDM_GETITEMCOUNT, 0, 0, timeout_ms=1000
        )
        if ok_col and col_val > 0:
            col_count = min(col_val, 16)
    if col_count <= 0:
        col_count = 3

    _, pid = win32process.GetWindowThreadProcessId(listview_hwnd)
    access = (
        PROCESS_VM_OPERATION
        | PROCESS_VM_READ
        | PROCESS_VM_WRITE
        | PROCESS_QUERY_LIMITED_INFORMATION
    )

    _, k32 = _get_private_win32_dlls()
    h_proc = k32.OpenProcess(access, 0, pid)
    if not h_proc:
        return []

    remote_mem: int | None = None
    try:
        target_is_32bit = ctypes.sizeof(ctypes.c_void_p) == 4
        if not target_is_32bit:
            is_wow64 = ctypes.c_int(0)
            if k32.IsWow64Process(ctypes.c_void_p(h_proc), ctypes.byref(is_wow64)):
                target_is_32bit = bool(is_wow64.value)

        lv_cls = _LVITEMW32 if target_is_32bit else _LVITEMW64
        lv_size = ctypes.sizeof(lv_cls)
        cch_max = 1024
        text_bytes = cch_max * 2
        alloc_size = lv_size + text_bytes + 64

        cand_mem = k32.VirtualAllocEx(
            ctypes.c_void_p(h_proc),
            None,
            alloc_size,
            MEM_COMMIT | MEM_RESERVE,
            PAGE_READWRITE,
        )
        if cand_mem:
            remote_mem = int(cand_mem)

        # On 32-bit LARGEADDRESSAWARE WOW64 targets, ensure address stays below 0x7FFF0000
        # so 32-bit LPARAM never sign-extends across 64->32 thunking!
        if target_is_32bit and (remote_mem is None or (remote_mem + alloc_size) >= 0x7FFF0000):
            if remote_mem:
                k32.VirtualFreeEx(ctypes.c_void_p(h_proc), ctypes.c_void_p(remote_mem), 0, MEM_RELEASE)
                remote_mem = None
            for hint in (0x20000000, 0x30000000, 0x40000000, 0x50000000, 0x18000000):
                hinted = k32.VirtualAllocEx(
                    ctypes.c_void_p(h_proc),
                    ctypes.c_void_p(hint),
                    alloc_size,
                    MEM_COMMIT | MEM_RESERVE,
                    PAGE_READWRITE,
                )
                if hinted and (int(hinted) + alloc_size) < 0x7FFF0000:
                    remote_mem = int(hinted)
                    break
                if hinted:
                    k32.VirtualFreeEx(ctypes.c_void_p(h_proc), ctypes.c_void_p(hinted), 0, MEM_RELEASE)

        if not remote_mem:
            return []

        remote_lv_addr = int(remote_mem)
        remote_text_addr = remote_lv_addr + lv_size

        local_text_buf = ctypes.create_unicode_buffer(cch_max)
        transferred = ctypes.c_size_t(0)
        rows: list[list[str]] = []

        for r_idx in range(row_count):
            row_cells: list[str] = []
            for c_idx in range(col_count):
                lv = lv_cls()
                lv.mask = LVIF_TEXT
                lv.iItem = r_idx
                lv.iSubItem = c_idx
                lv.pszText = remote_text_addr
                lv.cchTextMax = cch_max

                ok_w = k32.WriteProcessMemory(
                    ctypes.c_void_p(h_proc),
                    ctypes.c_void_p(remote_lv_addr),
                    ctypes.byref(lv),
                    lv_size,
                    ctypes.byref(transferred),
                )
                if not ok_w:
                    row_cells.append("")
                    continue

                ok_msg, nchars = _send_message_timeout_w(
                    listview_hwnd,
                    LVM_GETITEMTEXTW,
                    r_idx,
                    remote_lv_addr,
                    timeout_ms=1200,
                )
                if not ok_msg:
                    # Target window stopped responding or opened a modal dialog — abort immediately!
                    return rows
                if nchars <= 0:
                    row_cells.append("")
                    continue

                read_bytes = min(nchars + 1, cch_max) * 2
                ok_r = k32.ReadProcessMemory(
                    ctypes.c_void_p(h_proc),
                    ctypes.c_void_p(remote_text_addr),
                    local_text_buf,
                    read_bytes,
                    ctypes.byref(transferred),
                )
                if ok_r:
                    row_cells.append(
                        ctypes.wstring_at(local_text_buf, min(nchars, cch_max)).strip()
                    )
                else:
                    row_cells.append("")
            if any(row_cells):
                rows.append(row_cells)
        return rows
    finally:
        if remote_mem:
            k32.VirtualFreeEx(ctypes.c_void_p(h_proc), ctypes.c_void_p(remote_mem), 0, MEM_RELEASE)
        k32.CloseHandle(ctypes.c_void_p(h_proc))


class UIProfile:
    """Optional user-calibrated UI selector overrides stored in ui_profile.json."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else None
        self.data: dict[str, Any] = {}
        self.load()

    def load(self) -> None:
        if self.path and self.path.is_file():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                self.data = {}

    def save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")

    def get_menu(self, key: str, default: str) -> str:
        return str(self.data.get("menus", {}).get(key, default))

    def get_control(self, key: str, default: ControlSpec) -> ControlSpec:
        raw = self.data.get("controls", {}).get(key)
        if not isinstance(raw, dict):
            return default
        return ControlSpec(
            name=raw.get("name", default.name),
            name_regex=raw.get("name_regex", default.name_regex),
            automation_id=raw.get("automation_id", default.automation_id),
            control_type=raw.get("control_type", default.control_type),
            class_name=raw.get("class_name", default.class_name),
            found_index=int(raw.get("found_index", default.found_index)),
        )


class UIABackend(abc.ABC):
    """Abstract interface for controlling Do-more Designer windows & dialogs."""

    @abc.abstractmethod
    def is_available(self) -> bool:
        """Return True if this backend can drive live Windows GUIs."""

    @abc.abstractmethod
    def find_windows(
        self,
        *,
        process_name: str | None = None,
        title_regex: str | None = None,
    ) -> list[WindowInfo]:
        """List matching top-level windows."""

    @abc.abstractmethod
    def launch_process(
        self, exe_path: str, args: list[str] | None = None, cwd: str | None = None
    ) -> int:
        """Start a Windows process and return its PID."""

    @abc.abstractmethod
    def focus_window(self, handle: int) -> None:
        """Bring a window to the foreground."""

    def maximize_window(self, handle: int) -> None:
        """Maximize a top-level window so toolbar buttons and dock panes are unclipped on HiDPI."""
        self.focus_window(handle)

    @abc.abstractmethod
    def invoke_menu(self, handle: int, menu_path: str) -> None:
        """Invoke a Win32 or Codejock XTPToolBar/XTPPopupBar menu path like 'File->Export->Project'."""

    def click_toolbar_button(self, handle: int, button_name: str) -> dict[str, Any]:
        """Click a named toolbar button on the main Do-more Designer command bar."""
        return self.perform_control_action(
            handle,
            ControlSpec(name=button_name, control_type="Button"),
            action="click",
            timeout=2.5,
        )

    def select_win32_popup_menu(self, pid: int, item_path: list[str]) -> dict[str, Any]:
        """Navigate a native Win32 #32768 right-click context menu (HiDPI safe)."""
        raise UIAutomationError("select_win32_popup_menu is not implemented on this backend.")

    def read_output_pane(self, handle: int, *, auto_show: bool = True) -> dict[str, Any]:
        """Read structured counts and rows from the Do-more Designer Output Window dock pane."""
        lines = self.read_list_or_text_controls(handle, title_regex=r"^Output(\s*\(.*\))?$")
        return {
            "pane_found": True,
            "error_count": None,
            "warning_count": None,
            "message_count": None,
            "rows": [[ln] for ln in lines],
            "lines": lines,
        }

    @abc.abstractmethod
    def send_keys(self, handle: int, keys: str, pause: float = 0.05) -> None:
        """Send pywinauto-formatted keystrokes to the focused window."""

    @abc.abstractmethod
    def get_active_dialog(self, pid: int, main_handle: int) -> WindowInfo | None:
        """Return the topmost enabled modal/popup dialog belonging to pid, if any."""

    @abc.abstractmethod
    def inspect_tree(
        self,
        handle: int,
        *,
        max_depth: int = 4,
        filter_text: str | None = None,
        max_nodes: int = 250,
    ) -> list[dict[str, Any]]:
        """Dump visible UI Automation descendants for a window or dialog."""

    @abc.abstractmethod
    def perform_control_action(
        self,
        handle: int,
        spec: ControlSpec,
        action: str,
        value: Any = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        """Locate a control by ControlSpec and perform click/set_text/select/checkbox/tree/tab/read."""

    @abc.abstractmethod
    def click_coordinates(
        self,
        handle: int,
        x: int,
        y: int,
        *,
        button: str = "left",
        double: bool = False,
        relative: bool = True,
    ) -> dict[str, Any]:
        """Click at window-relative or screen-absolute pixel coordinates."""

    @abc.abstractmethod
    def read_list_or_text_controls(self, handle: int, title_regex: str | None = None) -> list[str]:
        """Extract text lines from list views / status bars inside a specific container."""

    @abc.abstractmethod
    def capture_screenshot_png(self, handle: int) -> bytes:
        """Capture a window or dialog as PNG bytes."""


class WindowsUIABackend(UIABackend):
    """Production Windows 11 UI Automation + Win32 + WOW64 backend powered by pywinauto & win32gui."""

    def __init__(self, default_timeout: float = 15.0) -> None:
        self.default_timeout = default_timeout
        init_windows_dpi_awareness()

    def is_available(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            import pywinauto  # noqa: F401
            import win32gui  # noqa: F401

            return True
        except ImportError:
            return False

    def _require_windows(self) -> None:
        if not self.is_available():
            raise UIAutomationError(
                "Windows UI Automation requires Windows 10/11 with 'pywinauto' and 'pywin32' installed. "
                "Run INSTALL.bat or install_windows.ps1 on your Windows 11 workstation."
            )

    def _check_elevation_for_pid(self, pid: int) -> None:
        if sys.platform != "win32":
            return
        try:
            me_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
        except Exception:
            me_admin = False
        target_admin = is_pid_elevated(pid)
        if target_admin is True and not me_admin:
            raise ElevationMismatchError(
                f"Windows 11 UIPI BLOCK: Target process (PID {pid}) is running Elevated (Administrator), "
                "but this MCP server is running unelevated. Windows blocks UI automation across privilege levels. "
                "Fix: either restart Do-more Designer normally (unelevated), OR run start_http_bridge.ps1 as Administrator "
                "and point your MCP client to http://127.0.0.1:8765/mcp."
            )

    def _get_process_name(self, pid: int) -> str:
        if sys.platform != "win32":
            return ""
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h_proc:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = ctypes.c_uint32(512)
            if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name
            return ""
        finally:
            kernel32.CloseHandle(h_proc)

    def find_windows(
        self,
        *,
        process_name: str | None = None,
        title_regex: str | None = None,
    ) -> list[WindowInfo]:
        self._require_windows()
        import win32gui
        import win32process

        found: list[WindowInfo] = []
        rx = re.compile(title_regex, re.IGNORECASE) if title_regex else None
        proc_lower = process_name.lower() if process_name else None

        def _enum_cb(hwnd: int, _: Any) -> None:
            if not win32gui.IsWindowVisible(hwnd):
                return
            title = win32gui.GetWindowText(hwnd) or ""
            cls = win32gui.GetClassName(hwnd) or ""
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            pname = self._get_process_name(pid)
            if proc_lower and pname.lower() != proc_lower:
                return
            if rx and not rx.search(title):
                return
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            owner = int(win32gui.GetWindow(hwnd, 4) or 0)
            found.append(
                WindowInfo(
                    pid=pid,
                    handle=hwnd,
                    title=title,
                    class_name=cls,
                    process_name=pname,
                    is_visible=True,
                    is_enabled=bool(win32gui.IsWindowEnabled(hwnd)),
                    elevated=is_pid_elevated(pid),
                    owner_handle=owner,
                    rect={
                        "left": left,
                        "top": top,
                        "right": right,
                        "bottom": bottom,
                        "width": right - left,
                        "height": bottom - top,
                    },
                )
            )

        win32gui.EnumWindows(_enum_cb, None)
        return found

    def launch_process(
        self, exe_path: str, args: list[str] | None = None, cwd: str | None = None
    ) -> int:
        self._require_windows()
        exe = Path(exe_path)
        if not exe.exists():
            raise FileNotFoundError(f"Executable not found: {exe_path}")
        if exe.suffix.lower() == ".lnk":
            os.startfile(str(exe))  # type: ignore[attr-defined]
            time.sleep(1.5)
            wins = self.find_windows(process_name="DmDesigner.exe")
            return wins[0].pid if wins else 0

        cmd = [str(exe), *(args or [])]
        proc = subprocess.Popen(
            cmd,
            cwd=cwd or str(exe.parent),
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
        )
        return proc.pid

    def focus_window(self, handle: int) -> None:
        self._require_windows()
        import win32con
        import win32gui
        import win32process

        _, pid = win32process.GetWindowThreadProcessId(handle)
        self._check_elevation_for_pid(pid)
        if win32gui.IsIconic(handle):
            win32gui.ShowWindow(handle, win32con.SW_RESTORE)
        try:
            win32gui.SetForegroundWindow(handle)
        except Exception:
            from pywinauto.application import Application

            app = Application(backend="win32").connect(handle=handle)
            app.window(handle=handle).set_focus()
        time.sleep(0.08)

    def maximize_window(self, handle: int) -> None:
        self._require_windows()
        import win32con
        import win32gui
        import win32process

        _, pid = win32process.GetWindowThreadProcessId(handle)
        self._check_elevation_for_pid(pid)
        win32gui.ShowWindow(handle, win32con.SW_MAXIMIZE)
        self.focus_window(handle)

    def click_toolbar_button(self, handle: int, button_name: str) -> dict[str, Any]:
        """Click a visible button on Do-more Designer's Codejock XTPToolBar command bar."""
        self._require_windows()
        import win32process
        from pywinauto import mouse
        from pywinauto.application import Application

        _, pid = win32process.GetWindowThreadProcessId(handle)
        self._check_elevation_for_pid(pid)
        self.focus_window(handle)

        app = Application(backend="uia").connect(handle=handle)
        win = app.window(handle=handle)
        target_norm = _norm_menu_label(button_name)

        toolbars = [
            tb
            for tb in win.descendants(control_type="ToolBar")
            if tb.is_visible() and (tb.element_info.name or "").strip().lower() != "menu bar"
        ]
        exact_match = None
        partial_match = None
        search_roots = toolbars if toolbars else [win]

        for root in search_roots:
            for ctrl in root.descendants():
                try:
                    if not ctrl.is_visible() or not ctrl.is_enabled():
                        continue
                    ctype = ctrl.element_info.control_type or ""
                    if ctype not in ("Button", "SplitButton", "CheckBox", "MenuItem"):
                        continue
                    rc = ctrl.rectangle()
                    if rc.width() <= 4 or rc.height() <= 4:
                        continue
                    lbl = _norm_menu_label(ctrl.element_info.name or "")
                    if not lbl:
                        continue
                    if lbl == target_norm:
                        exact_match = ctrl
                        break
                    if partial_match is None and (target_norm in lbl or lbl in target_norm):
                        partial_match = ctrl
                except Exception:
                    continue
            if exact_match is not None:
                break

        chosen = exact_match or partial_match
        if chosen is None:
            raise UIAutomationError(
                f"Toolbar button '{button_name}' not found or clipped on window {handle}."
            )

        rc = chosen.rectangle()
        cx, cy = (rc.left + rc.right) // 2, (rc.top + rc.bottom) // 2
        mouse.click(coords=(cx, cy))
        time.sleep(0.15)
        return {
            "action": "click_toolbar_button",
            "button": chosen.element_info.name,
            "clicked": [cx, cy],
        }

    def _find_xtp_popups(self, pid: int) -> list[int]:
        import win32gui
        import win32process

        popups: list[int] = []

        def _cb(hwnd: int, _: Any) -> None:
            if not win32gui.IsWindowVisible(hwnd):
                return
            _, wpid = win32process.GetWindowThreadProcessId(hwnd)
            if wpid != pid:
                return
            if (win32gui.GetClassName(hwnd) or "") == "XTPPopupBar":
                left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                if (right - left) > 10 and (bottom - top) > 10:
                    popups.append(hwnd)

        win32gui.EnumWindows(_cb, None)
        return popups

    @staticmethod
    def _rank_menu_candidates(
        candidates: list[Any],
        container_rect: tuple[int, int, int, int] | None = None,
    ) -> Any | None:
        """Select the real physical HiDPI MenuItem over Codejock's 96-DPI logical ghost duplicate.

        On 250% Per-Monitor-V2 displays, Codejock XTP exposes both a 96-DPI logical subtree
        (e.g. 231x22) and the physical XTPPopupBar subtree (e.g. 578x55). Sorting by container
        bounds containment and physical pixel area (width * height) descending picks the real item.
        """
        if not candidates:
            return None

        def _score(ctrl: Any) -> tuple[int, int, int]:
            rc = ctrl.rectangle()
            w = max(0, int(rc.width()))
            h = max(0, int(rc.height()))
            cx = (int(rc.left) + int(rc.right)) // 2
            cy = (int(rc.top) + int(rc.bottom)) // 2
            in_bounds = 1
            width_fit = 0
            if container_rect is not None:
                cl, ct, cr, cb = container_rect
                in_bounds = int((cl - 8) <= cx <= (cr + 8) and (ct - 8) <= cy <= (cb + 8))
                cw = max(1, cr - cl)
                # Popup menu items normally span >60% of the XTPPopupBar width
                width_fit = int(w >= int(cw * 0.55) and w <= (cw + 16))
            return (in_bounds, width_fit, w * h)

        return max(candidates, key=_score)

    def _match_menu_item_in_container(
        self,
        root_wrapper: Any,
        target_label: str,
        *,
        container_rect: tuple[int, int, int, int] | None = None,
    ) -> Any | None:
        target_norm = _norm_menu_label(target_label)
        excluded_containers = {"Menu", "ToolBar", "Window", "Pane", "TitleBar"}
        exact_matches: list[Any] = []
        partial_matches: list[Any] = []
        for ctrl in root_wrapper.descendants():
            try:
                if not ctrl.is_visible():
                    continue
                if hasattr(ctrl, "is_enabled") and not ctrl.is_enabled():
                    continue
                ctype = (ctrl.element_info.control_type or "").strip()
                if ctype in excluded_containers:
                    continue
                rc = ctrl.rectangle()
                if rc.width() <= 6 or rc.height() <= 6:
                    continue
                raw_name = ctrl.element_info.name or ""
                lbl = _norm_menu_label(raw_name)
                if not lbl:
                    continue
                if lbl == target_norm:
                    exact_matches.append(ctrl)
                elif target_norm in lbl or lbl in target_norm:
                    partial_matches.append(ctrl)
            except Exception:
                continue

        if exact_matches:
            return self._rank_menu_candidates(exact_matches, container_rect=container_rect)
        return self._rank_menu_candidates(partial_matches, container_rect=container_rect)

    def _invoke_xtp_menu(self, handle: int, pid: int, parts: list[str]) -> None:
        """Navigate Codejock CommandBars XTPToolBar ('Menu Bar') + floating XTPPopupBar submenus (HiDPI-safe)."""
        import win32gui
        from pywinauto import mouse
        from pywinauto.application import Application
        from pywinauto.keyboard import send_keys as pwa_send_keys

        app = Application(backend="uia").connect(handle=handle)
        win = app.window(handle=handle)

        seen_popups = set(self._find_xtp_popups(pid))
        top_label = parts[0]
        top_norm = _norm_menu_label(top_label)

        menu_bar = None
        for tb in win.descendants(control_type="ToolBar"):
            try:
                if not tb.is_visible():
                    continue
                tb_name = (tb.element_info.name or "").strip().lower()
                if tb_name == "menu bar" or (tb.element_info.class_name or "") == "XTPToolBar":
                    if tb_name == "menu bar":
                        menu_bar = tb
                        break
                    if menu_bar is None:
                        menu_bar = tb
            except Exception:
                continue

        clicked_top = False
        if menu_bar is not None:
            mb_rect: tuple[int, int, int, int] | None = None
            try:
                rc_mb = menu_bar.rectangle()
                mb_rect = (int(rc_mb.left), int(rc_mb.top), int(rc_mb.right), int(rc_mb.bottom))
            except Exception:
                mb_rect = None
            top_ctrl = self._match_menu_item_in_container(
                menu_bar, top_label, container_rect=mb_rect
            )
            if top_ctrl is not None:
                rc = top_ctrl.rectangle()
                mouse.click(coords=((rc.left + rc.right) // 2, (rc.top + rc.bottom) // 2))
                clicked_top = True
                time.sleep(0.20)
                if not [h for h in self._find_xtp_popups(pid) if h not in seen_popups]:
                    alt_backup = TOP_MENU_ALT_SHORTCUTS.get(top_norm)
                    if alt_backup:
                        pwa_send_keys(alt_backup, pause=0.05)

        if not clicked_top:
            alt_key = TOP_MENU_ALT_SHORTCUTS.get(top_norm)
            if not alt_key:
                raise UIAutomationError(
                    f"Top-level Codejock menu '{top_label}' not found on Menu Bar of window {handle}."
                )
            pwa_send_keys(alt_key, pause=0.05)

        try:
            for depth_idx, part in enumerate(parts[1:], start=1):
                popup_hwnd: int | None = None
                deadline = time.time() + 1.8
                time.sleep(0.16)
                while time.time() < deadline:
                    cur_popups = self._find_xtp_popups(pid)
                    new_popups = [h for h in cur_popups if h not in seen_popups]
                    if new_popups:
                        popup_hwnd = new_popups[0]
                        break
                    if cur_popups and depth_idx == 1:
                        popup_hwnd = cur_popups[0]
                        break
                    time.sleep(0.06)

                if popup_hwnd is None:
                    raise UIAutomationError(
                        f"Codejock XTPPopupBar did not appear for '{' -> '.join(parts[:depth_idx])}' -> '{part}'."
                    )

                seen_popups.add(popup_hwnd)
                popup_rect: tuple[int, int, int, int] | None = None
                try:
                    popup_rect = win32gui.GetWindowRect(popup_hwnd)
                except Exception:
                    popup_rect = None

                popup_app = Application(backend="uia").connect(handle=popup_hwnd)
                popup_win = popup_app.window(handle=popup_hwnd).wrapper_object()
                item_ctrl = self._match_menu_item_in_container(
                    popup_win, part, container_rect=popup_rect
                )
                if item_ctrl is None:
                    raise UIAutomationError(
                        f"Menu item '{part}' not found inside Codejock XTPPopupBar ({' -> '.join(parts)})."
                    )

                rc = item_ctrl.rectangle()
                cx, cy = (rc.left + rc.right) // 2, (rc.top + rc.bottom) // 2
                is_leaf = depth_idx == (len(parts) - 1)
                if is_leaf:
                    mouse.move(coords=(cx, cy))
                    time.sleep(0.04)
                    mouse.click(coords=(cx, cy))
                else:
                    # Hover physical center first (220ms) to spawn cascading XTPPopupBar; click if needed
                    mouse.move(coords=(cx, cy))
                    time.sleep(0.22)
                    if not [h for h in self._find_xtp_popups(pid) if h not in seen_popups]:
                        mouse.click(coords=(cx, cy))
                        time.sleep(0.20)
            time.sleep(0.15)
        except Exception:
            try:
                pwa_send_keys("{ESC}{ESC}", pause=0.04)
            except Exception:
                pass
            raise

    def invoke_menu(self, handle: int, menu_path: str) -> None:
        self._require_windows()
        import win32gui
        import win32process
        from pywinauto.application import Application

        _, pid = win32process.GetWindowThreadProcessId(handle)
        self._check_elevation_for_pid(pid)
        self.focus_window(handle)

        parts = [p.strip() for p in menu_path.split("->") if p.strip()]
        if not parts:
            raise UIAutomationError("Empty menu_path passed to invoke_menu().")

        # Only attempt classic Win32 HMENU traversal if the window actually owns a Win32 menu
        hmenu = int(win32gui.GetMenu(handle) or 0)
        w32_err: Exception | None = None
        if hmenu != 0:
            try:
                app_w32 = Application(backend="win32").connect(handle=handle)
                win_w32 = app_w32.window(handle=handle)
                win_w32.menu_select(menu_path)
                return
            except Exception as exc:
                w32_err = exc

        # Primary Do-more Designer 2.11.x strategy: Codejock XTPToolBar + XTPPopupBar navigator
        try:
            self._invoke_xtp_menu(handle, pid, parts)
            return
        except Exception as xtp_err:
            raise UIAutomationError(
                f"Failed to invoke menu '{menu_path}' on window {handle}. "
                f"Codejock XTP error: {xtp_err}"
                + (f"; Win32 HMENU error: {w32_err}" if w32_err else "")
            ) from xtp_err

    def select_win32_popup_menu(self, pid: int, item_path: list[str]) -> dict[str, Any]:
        """Navigate a native Win32 #32768 context menu across 100%..250% HiDPI displays."""
        self._require_windows()
        import win32gui
        import win32process
        from pywinauto import mouse
        from pywinauto.keyboard import send_keys as pwa_send_keys

        MN_GETHMENU = 0x01E1
        MF_BYPOSITION = 0x0400
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]

        def _list_popup_hwnds() -> list[int]:
            res: list[int] = []

            def _cb(hwnd: int, _: Any) -> None:
                if not win32gui.IsWindowVisible(hwnd):
                    return
                _, wpid = win32process.GetWindowThreadProcessId(hwnd)
                if wpid == pid and (win32gui.GetClassName(hwnd) or "") == "#32768":
                    res.append(hwnd)

            win32gui.EnumWindows(_cb, None)
            return res

        seen_menus: set[int] = set()
        clicked_coords: list[list[int]] = []

        try:
            for step_idx, target_text in enumerate(item_path):
                menu_hwnd: int | None = None
                deadline = time.time() + 1.5
                time.sleep(0.15)
                while time.time() < deadline:
                    cur = _list_popup_hwnds()
                    fresh = [h for h in cur if h not in seen_menus]
                    if fresh:
                        menu_hwnd = fresh[0]
                        break
                    if cur and step_idx == 0:
                        menu_hwnd = cur[0]
                        break
                    time.sleep(0.05)

                if menu_hwnd is None:
                    raise UIAutomationError(
                        f"Win32 #32768 popup menu not found for item '{target_text}'."
                    )
                seen_menus.add(menu_hwnd)

                ok_hm, hmenu = _send_message_timeout_w(
                    menu_hwnd, MN_GETHMENU, 0, 0, timeout_ms=1000
                )
                if not ok_hm or not hmenu:
                    raise UIAutomationError("MN_GETHMENU timed out or returned NULL on #32768 popup window.")

                count = int(user32.GetMenuItemCount(ctypes.c_void_p(hmenu)))
                if count <= 0:
                    raise UIAutomationError("Win32 #32768 popup menu has 0 items.")

                target_norm = _norm_menu_label(target_text)
                item_rects: list[_RECT] = []
                matched_idx = -1
                partial_idx = -1
                buf = ctypes.create_unicode_buffer(256)

                for idx in range(count):
                    rc = _RECT()
                    user32.GetMenuItemRect(0, ctypes.c_void_p(hmenu), idx, ctypes.byref(rc))
                    item_rects.append(rc)
                    user32.GetMenuStringW(
                        ctypes.c_void_p(hmenu), idx, buf, 256, MF_BYPOSITION
                    )
                    lbl = _norm_menu_label(buf.value or "")
                    if not lbl:
                        continue
                    if lbl == target_norm and matched_idx == -1:
                        matched_idx = idx
                    elif partial_idx == -1 and (target_norm in lbl or lbl in target_norm):
                        partial_idx = idx

                chosen_idx = matched_idx if matched_idx != -1 else partial_idx
                if chosen_idx == -1:
                    raise UIAutomationError(
                        f"Context menu item '{target_text}' not found in Win32 #32768 menu."
                    )

                # Interpolate item vertical position across physical GetWindowRect(menu_hwnd)
                # so 250% 4K Per-Monitor-V2 SetCursorPos lands on the exact physical row!
                phys_l, phys_t, phys_r, phys_b = win32gui.GetWindowRect(menu_hwnd)
                log_top = item_rects[0].top
                log_bot = item_rects[-1].bottom
                log_span = max(1, log_bot - log_top)
                chosen_rc = item_rects[chosen_idx]
                frac = (((chosen_rc.top + chosen_rc.bottom) / 2.0) - log_top) / float(log_span)

                inner_top = phys_t + 3
                inner_height = max(1, (phys_b - phys_t) - 6)
                phys_cx = (phys_l + phys_r) // 2
                phys_cy = int(round(inner_top + frac * inner_height))
                clicked_coords.append([phys_cx, phys_cy])

                is_leaf = step_idx == (len(item_path) - 1)
                mouse.move(coords=(phys_cx, phys_cy))
                time.sleep(0.08)
                if is_leaf:
                    mouse.click(coords=(phys_cx, phys_cy))
                else:
                    # Hover opens Win32 cascading submenu; click if submenu doesn't open after 200ms
                    time.sleep(0.18)
                    if not [h for h in _list_popup_hwnds() if h not in seen_menus]:
                        mouse.click(coords=(phys_cx, phys_cy))
            time.sleep(0.15)
            return {"selected": item_path, "coords": clicked_coords}
        except Exception:
            try:
                pwa_send_keys("{ESC}{ESC}", pause=0.04)
            except Exception:
                pass
            raise

    def send_keys(self, handle: int, keys: str, pause: float = 0.05) -> None:
        self._require_windows()
        from pywinauto.keyboard import send_keys as pwa_send_keys

        self.focus_window(handle)
        pwa_send_keys(keys, pause=pause, with_spaces=True)

    @staticmethod
    def _select_best_active_dialog(
        dialogs_with_z: list[tuple[int, WindowInfo]],
    ) -> WindowInfo | None:
        """Choose the topmost active leaf modal dialog (e.g. 'Import Successful' over 'Importing...')."""
        if not dialogs_with_z:
            return None

        non_toolbox = [
            (z, d)
            for z, d in dialogs_with_z
            if "instruction toolbox" not in (d.title or "").lower()
        ]
        pool = non_toolbox if non_toolbox else dialogs_with_z

        # Any dialog handle that is the owner_handle of another visible dialog in pool
        # is a parent dialog currently covered by a nested child modal (e.g. 'Save As' -> 'Confirm Save As',
        # or 'Importing...' -> 'Import Successful'). Always prefer the leaf child modal!
        owned_parents = {d.owner_handle for _, d in pool if d.owner_handle}

        ranked = sorted(
            pool,
            key=lambda item: (
                item[1].is_enabled,
                item[1].handle not in owned_parents,
                item[1].class_name == "#32770",
                -item[0],  # smaller z_index == closer to front of screen Z-order
            ),
            reverse=True,
        )
        return ranked[0][1]

    def get_active_dialog(self, pid: int, main_handle: int) -> WindowInfo | None:
        self._require_windows()
        import win32gui
        import win32process

        dialogs_with_z: list[tuple[int, WindowInfo]] = []
        z_counter = 0

        def _enum_cb(hwnd: int, _: Any) -> None:
            nonlocal z_counter
            if hwnd == main_handle or not win32gui.IsWindowVisible(hwnd):
                return
            owner = int(win32gui.GetWindow(hwnd, 4) or 0)
            _, wpid = win32process.GetWindowThreadProcessId(hwnd)
            if wpid != pid and owner != main_handle:
                return
            cls = win32gui.GetClassName(hwnd) or ""
            if cls in TRANSIENT_POPUP_CLASSES:
                return
            title = win32gui.GetWindowText(hwnd) or ""
            owner_same_pid = False
            if owner:
                _, opid = win32process.GetWindowThreadProcessId(owner)
                owner_same_pid = opid == pid

            if cls == "#32770" or (title and (owner == main_handle or owner_same_pid)):
                left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                if (right - left) > 20 and (bottom - top) > 20:
                    dialogs_with_z.append(
                        (
                            z_counter,
                            WindowInfo(
                                pid=wpid,
                                handle=hwnd,
                                title=title,
                                class_name=cls,
                                process_name=self._get_process_name(wpid),
                                is_visible=True,
                                is_enabled=bool(win32gui.IsWindowEnabled(hwnd)),
                                owner_handle=owner,
                                rect={
                                    "left": left,
                                    "top": top,
                                    "right": right,
                                    "bottom": bottom,
                                    "width": right - left,
                                    "height": bottom - top,
                                },
                            ),
                        )
                    )
                    z_counter += 1

        win32gui.EnumWindows(_enum_cb, None)

        has_non_toolbox = any(
            "instruction toolbox" not in (d.title or "").lower() for _, d in dialogs_with_z
        )

        # Case A (Win11 Common Item File Dialogs like 'Save As', 'Import Project', 'Open'):
        # When main_handle is disabled by a modal hosted as a depth=1 child Window of main_handle,
        # inspect direct UIA root.children() (depth 1 ONLY, non-recursive, <15ms).
        if not has_non_toolbox and main_handle and not win32gui.IsWindowEnabled(main_handle):
            try:
                from pywinauto.application import Application

                app = Application(backend="uia").connect(handle=main_handle)
                root = app.window(handle=main_handle).wrapper_object()
                for child in root.children():
                    try:
                        if not child.is_visible():
                            continue
                        info = child.element_info
                        ctype = (info.control_type or "").strip()
                        cname = (info.class_name or "").strip()
                        title = (info.name or "").strip()
                        if "instruction toolbox" in title.lower():
                            continue
                        if ctype != "Window" and cname != "#32770":
                            continue
                        rc = child.rectangle()
                        w, h = int(rc.width()), int(rc.height())
                        if w <= 40 or h <= 40:
                            continue
                        ch_hwnd = int(
                            getattr(child, "handle", 0)
                            or getattr(info, "handle", 0)
                            or 0
                        )
                        if not ch_hwnd and title:
                            found_ch: list[int] = []

                            def _find_ch_dlg(
                                chw: int,
                                _: Any,
                                _t: str = title,
                                _out: list[int] = found_ch,
                            ) -> None:
                                if win32gui.IsWindowVisible(chw) and (
                                    win32gui.GetClassName(chw) or ""
                                ) == "#32770":
                                    if (win32gui.GetWindowText(chw) or "").strip() == _t:
                                        _out.append(chw)

                            try:
                                win32gui.EnumChildWindows(main_handle, _find_ch_dlg, None)
                            except Exception:
                                pass
                            if found_ch:
                                ch_hwnd = found_ch[0]

                        is_en = (
                            bool(win32gui.IsWindowEnabled(ch_hwnd))
                            if ch_hwnd
                            else bool(getattr(info, "enabled", True))
                        )
                        dialogs_with_z.append(
                            (
                                z_counter,
                                WindowInfo(
                                    pid=pid,
                                    handle=ch_hwnd or main_handle,
                                    title=title,
                                    class_name=cname or "#32770",
                                    process_name=self._get_process_name(pid),
                                    is_visible=True,
                                    is_enabled=is_en,
                                    owner_handle=main_handle,
                                    rect={
                                        "left": int(rc.left),
                                        "top": int(rc.top),
                                        "right": int(rc.right),
                                        "bottom": int(rc.bottom),
                                        "width": w,
                                        "height": h,
                                    },
                                ),
                            )
                        )
                        z_counter += 1
                    except Exception:
                        continue
            except Exception:
                pass

        return self._select_best_active_dialog(dialogs_with_z)

    def _uia_window_wrapper(self, handle: int) -> Any:
        """Bind directly to ANY Win32 HWND via IUIAutomation::ElementFromHandle (works on hosted depth-1 Win11 #32770 dialogs too!)."""
        try:
            from pywinauto.controls.uiawrapper import UIAWrapper
            from pywinauto.uia_element_info import UIAElementInfo

            return UIAWrapper(UIAElementInfo(handle))
        except Exception:
            from pywinauto.application import Application

            app = Application(backend="uia").connect(handle=handle)
            return app.window(handle=handle).wrapper_object()

    def inspect_tree(
        self,
        handle: int,
        *,
        max_depth: int = 4,
        filter_text: str | None = None,
        max_nodes: int = 250,
    ) -> list[dict[str, Any]]:
        self._require_windows()
        import win32gui

        root = self._uia_window_wrapper(handle)
        win_left, win_top, _, _ = win32gui.GetWindowRect(handle)
        nodes: list[dict[str, Any]] = []
        filt = filter_text.lower() if filter_text else None

        def _walk(ctrl: Any, depth: int) -> None:
            if len(nodes) >= max_nodes or depth > max_depth:
                return
            try:
                if depth > 0 and not ctrl.is_visible():
                    return
            except Exception:
                pass

            info = ctrl.element_info
            name = info.name or ""
            auto_id = info.automation_id or ""
            ctype = info.control_type or ""
            cname = info.class_name or ""

            val = None
            checked = None
            try:
                if hasattr(ctrl, "get_value"):
                    val = ctrl.get_value()
            except Exception:
                pass
            try:
                if hasattr(ctrl, "get_toggle_state"):
                    checked = bool(ctrl.get_toggle_state())
            except Exception:
                pass

            rect_dict: dict[str, int] = {}
            try:
                rc = ctrl.rectangle()
                cx = (rc.left + rc.right) // 2
                cy = (rc.top + rc.bottom) // 2
                rect_dict = {
                    "left": rc.left,
                    "top": rc.top,
                    "right": rc.right,
                    "bottom": rc.bottom,
                    "width": rc.width(),
                    "height": rc.height(),
                    "center_x": cx,
                    "center_y": cy,
                    "rel_center_x": cx - win_left,
                    "rel_center_y": cy - win_top,
                }
            except Exception:
                pass

            matches_filter = True
            if filt:
                blob = f"{name} {auto_id} {ctype} {cname} {val or ''}".lower()
                matches_filter = filt in blob

            if matches_filter:
                nodes.append(
                    {
                        "depth": depth,
                        "control_type": ctype,
                        "name": name,
                        "automation_id": auto_id,
                        "class_name": cname,
                        "enabled": bool(getattr(info, "enabled", True)),
                        "value": val,
                        "checked": checked,
                        "rect": rect_dict,
                    }
                )

            if depth < max_depth:
                try:
                    for child in ctrl.children():
                        _walk(child, depth + 1)
                except Exception:
                    pass

        _walk(root, 0)
        return nodes

    def _resolve_control(
        self,
        win_uia: Any,
        spec: ControlSpec,
        timeout: float,
        *,
        require_enabled: bool = True,
    ) -> Any:
        """Locate a visible (and optionally enabled) descendant control, avoiding hidden tab collisions."""
        rx = re.compile(spec.name_regex, re.IGNORECASE) if spec.name_regex else None
        target_name = spec.name.strip() if spec.name else None
        target_name_low = target_name.lower() if target_name else None
        deadline = time.time() + max(0.15, timeout)

        while True:
            desc_kwargs: dict[str, Any] = {}
            if spec.control_type:
                desc_kwargs["control_type"] = spec.control_type

            exact_matches: list[Any] = []
            ci_matches: list[Any] = []

            try:
                candidates = win_uia.descendants(**desc_kwargs)
            except Exception:
                candidates = []

            for ctrl in candidates:
                try:
                    if not ctrl.is_visible():
                        continue
                    if require_enabled and not ctrl.is_enabled():
                        continue
                    rc = ctrl.rectangle()
                    if rc.width() <= 0 or rc.height() <= 0:
                        continue
                    info = ctrl.element_info
                    auto_id = (info.automation_id or "").strip()
                    if spec.automation_id and auto_id != spec.automation_id:
                        continue
                    # Win32 ComboBox dropdown arrows expose control_type='Button', name='Open',
                    # automation_id='DropDown'. Never match them for generic Button clicks!
                    if (
                        not spec.automation_id
                        and spec.control_type == "Button"
                        and auto_id.lower() == "dropdown"
                    ):
                        continue
                    if spec.class_name and (info.class_name or "") != spec.class_name:
                        continue
                    cname = (info.name or "").strip()
                    if rx and not rx.search(cname):
                        continue
                    if target_name is not None:
                        if cname == target_name:
                            exact_matches.append(ctrl)
                        elif cname.lower() == target_name_low:
                            ci_matches.append(ctrl)
                    else:
                        exact_matches.append(ctrl)
                except Exception:
                    continue

            matches = exact_matches if exact_matches else ci_matches
            if len(matches) > spec.found_index:
                return matches[spec.found_index]

            if time.time() >= deadline:
                raise UIAutomationError(
                    f"Timed out after {timeout:.1f}s waiting for visible control matching {spec!r} "
                    f"(found {len(matches)} visible matches)."
                )
            time.sleep(0.08)

    def _select_win32_combobox(self, ctrl: Any, value: str) -> None:
        """Select a Win32/MFC ComboBox item atomically via SendMessageTimeoutW and notify parent via CBN_SELCHANGE."""
        CB_SELECTSTRING = 0x014D
        CB_SETCURSEL = 0x014E
        CB_FINDSTRINGEXACT = 0x0158
        WM_COMMAND = 0x0111
        CBN_SELCHANGE = 1

        combo_hwnd = int(getattr(ctrl, "handle", 0) or 0)
        if not combo_hwnd:
            try:
                combo_hwnd = int(getattr(ctrl.element_info, "handle", 0) or 0)
            except Exception:
                combo_hwnd = 0

        if not combo_hwnd:
            ctrl.select(value)
            return

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        target_w = ctypes.create_unicode_buffer(value)
        minus_one = 0xFFFFFFFFFFFFFFFF if ctypes.sizeof(ctypes.c_size_t) == 8 else 0xFFFFFFFF

        # Exact match FIRST (e.g. '1' vs '1.5', 'RS-485 (2-Wire)' vs '4-Wire'), then prefix fallback
        ok_msg, idx = _send_message_timeout_w(
            combo_hwnd,
            CB_FINDSTRINGEXACT,
            minus_one,
            ctypes.addressof(target_w),
            timeout_ms=1500,
        )
        if not ok_msg:
            raise UIAutomationError(f"ComboBox HWND={combo_hwnd} did not respond (SendMessageTimeoutW).")

        if idx >= 0:
            _send_message_timeout_w(combo_hwnd, CB_SETCURSEL, idx, 0, timeout_ms=1500)
        else:
            ok_sel, idx = _send_message_timeout_w(
                combo_hwnd,
                CB_SELECTSTRING,
                minus_one,
                ctypes.addressof(target_w),
                timeout_ms=1500,
            )
            if not ok_sel:
                raise UIAutomationError(f"ComboBox HWND={combo_hwnd} timed out on CB_SELECTSTRING.")

        if idx < 0:
            raise UIAutomationError(
                f"ComboBox option '{value}' not found in Win32 ComboBox (HWND={combo_hwnd})."
            )

        parent_hwnd = int(user32.GetParent(ctypes.c_void_p(combo_hwnd)) or 0)
        ctrl_id = int(user32.GetDlgCtrlID(ctypes.c_void_p(combo_hwnd)) or 0)
        if parent_hwnd:
            wparam = (CBN_SELCHANGE << 16) | (ctrl_id & 0xFFFF)
            _send_message_timeout_w(
                parent_hwnd, WM_COMMAND, wparam, combo_hwnd, timeout_ms=1500
            )

    @staticmethod
    def _read_edit_text_value(ctrl: Any) -> str:
        for getter in ("get_value", "window_text"):
            try:
                fn = getattr(ctrl, getter, None)
                if fn is not None:
                    val = fn()
                    if val is not None and str(val) != "":
                        return str(val)
            except Exception:
                continue
        return ""

    def perform_control_action(
        self,
        handle: int,
        spec: ControlSpec,
        action: str,
        value: Any = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        self._require_windows()
        import win32process
        from pywinauto import mouse

        _, pid = win32process.GetWindowThreadProcessId(handle)
        self._check_elevation_for_pid(pid)
        self.focus_window(handle)

        act = action.lower().strip()
        win = self._uia_window_wrapper(handle)
        ctrl = self._resolve_control(
            win,
            spec,
            timeout=timeout,
            require_enabled=(act != "read"),
        )

        rc = ctrl.rectangle()
        cx, cy = (rc.left + rc.right) // 2, (rc.top + rc.bottom) // 2

        if act in ("click", "select_radio"):
            # Click physical screen center directly to avoid UIA InvokePattern COM error -2147220991
            mouse.click(coords=(cx, cy))
        elif act == "double_click":
            mouse.double_click(coords=(cx, cy))
        elif act == "right_click":
            mouse.right_click(coords=(cx, cy))
        elif act == "set_text":
            from pywinauto.keyboard import send_keys as pwa_send_keys

            text = "" if value is None else str(value)
            want_norm = text.strip().lower()
            is_file_name_box = bool(
                spec.automation_id in ("1148", "1001", "1152")
                or "file name" in (ctrl.element_info.name or "").lower()
            )
            want_candidates = {want_norm}
            if is_file_name_box and text:
                base_name = Path(text.replace("\\", "/")).name.strip().lower()
                if base_name:
                    want_candidates.add(base_name)

            wrote_via_edit = False
            try:
                ctrl.set_edit_text(text)
                wrote_via_edit = (
                    self._read_edit_text_value(ctrl).strip().lower() in want_candidates
                )
            except Exception:
                wrote_via_edit = False

            if not wrote_via_edit:
                ctrl_hwnd = int(
                    getattr(ctrl, "handle", 0)
                    or getattr(ctrl.element_info, "handle", 0)
                    or 0
                )
                if ctrl_hwnd:
                    WM_SETTEXT = 0x000C
                    buf = ctypes.create_unicode_buffer(text)
                    _send_message_timeout_w(
                        ctrl_hwnd, WM_SETTEXT, 0, ctypes.addressof(buf), timeout_ms=1000
                    )
                    wrote_via_edit = (
                        self._read_edit_text_value(ctrl).strip().lower() in want_candidates
                    )

            if not wrote_via_edit:
                mouse.click(coords=(cx, cy))
                time.sleep(0.05)
                pwa_send_keys("^a{BACKSPACE}", pause=0.02)
                if text:
                    pwa_send_keys(_escape_pywinauto_keys(text), pause=0.004)
            elif is_file_name_box and text:
                # Commit ValuePattern/WM_SETTEXT buffer into Windows 11 IFileOpenDialog / IFileSaveDialog
                # so internal filename tracking updates and any autocomplete popup closes cleanly.
                mouse.click(coords=(cx, cy))
                time.sleep(0.04)
                pwa_send_keys("{END}{SPACE}{BACKSPACE}", pause=0.015)
        elif act == "select_combo":
            self._select_win32_combobox(ctrl, str(value))
        elif act == "set_checkbox":
            desired = bool(value)
            cur = bool(ctrl.get_toggle_state())
            if cur != desired:
                mouse.click(coords=(cx, cy))
        elif act == "select_tree_item":
            path = str(value).replace("->", "\\")
            item = ctrl.get_item(path)
            item.select()
        elif act == "select_tab":
            try:
                ctrl.select(str(value))
            except Exception:
                tab_ctrl = self._resolve_control(
                    win,
                    ControlSpec(name=str(value), control_type="TabItem"),
                    timeout=2.0,
                )
                trc = tab_ctrl.rectangle()
                mouse.click(coords=((trc.left + trc.right) // 2, (trc.top + trc.bottom) // 2))
        elif act == "read":
            text_val = None
            try:
                text_val = ctrl.window_text()
            except Exception:
                pass
            if not text_val:
                try:
                    text_val = ctrl.get_value()
                except Exception:
                    pass
            return {"action": act, "text": text_val}
        else:
            raise UIAutomationError(f"Unsupported control action: '{action}'")

        return {
            "action": act,
            "name": ctrl.element_info.name,
            "control_type": ctrl.element_info.control_type,
            "automation_id": ctrl.element_info.automation_id,
            "value": value,
            "coords": [cx, cy],
        }

    def click_coordinates(
        self,
        handle: int,
        x: int,
        y: int,
        *,
        button: str = "left",
        double: bool = False,
        relative: bool = True,
    ) -> dict[str, Any]:
        self._require_windows()
        import win32gui
        import win32process
        from pywinauto import mouse

        _, pid = win32process.GetWindowThreadProcessId(handle)
        self._check_elevation_for_pid(pid)
        self.focus_window(handle)

        if relative:
            left, top, _, _ = win32gui.GetWindowRect(handle)
            abs_x, abs_y = left + x, top + y
        else:
            abs_x, abs_y = x, y

        if double:
            mouse.double_click(button=button, coords=(abs_x, abs_y))
        else:
            mouse.click(button=button, coords=(abs_x, abs_y))
        return {
            "clicked": [abs_x, abs_y],
            "button": button,
            "double": double,
            "relative": relative,
        }

    @staticmethod
    def _find_output_dock_pane_shallow(root_wrapper: Any, *, max_depth: int = 4) -> Any | None:
        """Locate the Output Window dock pane in <15ms via shallow children() BFS (skips MDIClient & ToolBars)."""
        rx = re.compile(r"^Output(\s*\(.*\))?$", re.IGNORECASE)
        excluded_types = {"Button", "MenuItem", "SplitButton", "ToolBar", "MenuBar", "StatusBar"}
        skip_recurse_classes = {"MDIClient", "XTPToolBar", "ToolbarWindow32", "msctls_statusbar32"}

        queue: list[tuple[Any, int]] = [(root_wrapper, 0)]
        while queue:
            node, depth = queue.pop(0)
            if depth > 0:
                try:
                    if not node.is_visible():
                        continue
                    info = node.element_info
                    ctype = (info.control_type or "").strip()
                    cname_cls = (info.class_name or "").strip()
                    if ctype not in excluded_types:
                        title = (info.name or "").strip()
                        if rx.match(title):
                            rc = node.rectangle()
                            if rc.width() > 80 and rc.height() > 40:
                                return node
                    if depth >= max_depth or ctype in excluded_types or cname_cls in skip_recurse_classes:
                        continue
                except Exception:
                    continue

            if depth < max_depth:
                try:
                    for ch in node.children():
                        queue.append((ch, depth + 1))
                except Exception:
                    continue
        return None

    def _find_output_dock_pane(self, win: Any, *, main_handle: int = 0) -> Any | None:
        import win32gui
        from pywinauto.application import Application

        # 1. Instant Win32 EnumChildWindows check (<2ms) for a titled Output docking container HWND
        if main_handle:
            rx = re.compile(r"^Output(\s*\(.*\))?$", re.IGNORECASE)
            excluded_cls = {"Button", "ToolbarWindow32", "XTPToolBar", "Static"}
            matched_hwnds: list[int] = []

            def _ch_cb(ch: int, _: Any) -> None:
                if not win32gui.IsWindowVisible(ch):
                    return
                cls = win32gui.GetClassName(ch) or ""
                if cls in excluded_cls:
                    return
                txt = (win32gui.GetWindowText(ch) or "").strip()
                if rx.match(txt):
                    left_x, top_y, right_x, bot_y = win32gui.GetWindowRect(ch)
                    if (right_x - left_x) > 80 and (bot_y - top_y) > 40:
                        matched_hwnds.append(ch)

            try:
                win32gui.EnumChildWindows(main_handle, _ch_cb, None)
            except Exception:
                pass
            for ch_hwnd in matched_hwnds:
                try:
                    ch_app = Application(backend="uia").connect(handle=ch_hwnd)
                    return ch_app.window(handle=ch_hwnd).wrapper_object()
                except Exception:
                    continue

        # 2. Shallow UIA children() BFS (<15ms, never walks MDIClient ladder cells or ToolBars)
        root = win.wrapper_object() if hasattr(win, "wrapper_object") else win
        return self._find_output_dock_pane_shallow(root, max_depth=4)

    @staticmethod
    def _extract_uia_list_rows(container: Any) -> list[list[str]]:
        """Extract multi-column ListView rows via pure Windows UIA (zero cross-process pointer injection)."""
        rows: list[list[str]] = []
        for ctype in ("ListItem", "DataItem"):
            try:
                items = container.descendants(control_type=ctype)
            except Exception:
                items = []
            for item in items:
                try:
                    if not item.is_visible():
                        continue
                    cells: list[str] = []
                    try:
                        for sub in item.children():
                            cell_txt = (sub.window_text() or sub.element_info.name or "").strip()
                            if cell_txt:
                                cells.append(cell_txt)
                    except Exception:
                        cells = []
                    if cells:
                        rows.append(cells)
                    else:
                        item_txt = (item.window_text() or item.element_info.name or "").strip()
                        if item_txt:
                            rows.append([item_txt])
                except Exception:
                    continue
            if rows:
                break
        return rows

    def read_output_pane(
        self,
        handle: int,
        *,
        auto_show: bool = True,
        allow_win32_fallback: bool = False,
    ) -> dict[str, Any]:
        """Read exact Error/Warning/Message filter counts and rows from Output Window (pure UIA-first)."""
        self._require_windows()
        import win32gui
        from pywinauto.application import Application

        app = Application(backend="uia").connect(handle=handle)
        win = app.window(handle=handle)

        pane = self._find_output_dock_pane(win, main_handle=handle)
        if pane is None and auto_show and win32gui.IsWindowEnabled(handle):
            try:
                self.click_toolbar_button(handle, "Output")
                time.sleep(0.25)
                pane = self._find_output_dock_pane(win, main_handle=handle)
            except Exception:
                pane = None

        if pane is None:
            return {
                "pane_found": False,
                "error_count": None,
                "warning_count": None,
                "message_count": None,
                "rows": [],
                "lines": [],
                "error": "Do-more Designer Output Window dock pane is hidden or not found.",
            }

        error_count: int | None = None
        warning_count: int | None = None
        message_count: int | None = None
        count_rx = re.compile(r"(\d[\d,]*)\s+(error|warning|message)s?\b", re.IGNORECASE)
        lv_hwnd = 0

        try:
            checkboxes = pane.descendants(control_type="CheckBox")
        except Exception:
            checkboxes = []

        for cb in checkboxes:
            try:
                if not cb.is_visible():
                    continue
                cname = (cb.element_info.name or cb.window_text() or "").strip()
                if not cname:
                    continue
                m = count_rx.search(cname)
                if m:
                    num = int(m.group(1).replace(",", ""))
                    kind = m.group(2).lower()
                    if kind == "error":
                        error_count = num
                    elif kind == "warning":
                        warning_count = num
                    elif kind == "message":
                        message_count = num
            except Exception:
                continue

        # Short-circuit immediately when all 3 filter counts are 0 (0 rows to inspect!)
        if (
            error_count == 0
            and warning_count == 0
            and message_count == 0
        ):
            return {
                "pane_found": True,
                "error_count": 0,
                "warning_count": 0,
                "message_count": 0,
                "listview_hwnd": 0,
                "rows": [],
                "lines": [],
            }

        # Primary zero-crash path: read rows/columns strictly through UIA inside the Output pane
        rows = self._extract_uia_list_rows(pane)

        if not rows and allow_win32_fallback:
            pane_hwnd = int(
                getattr(pane, "handle", 0) or getattr(pane.element_info, "handle", 0) or 0
            )
            if pane_hwnd:
                found_lvs: list[int] = []

                def _child_cb(ch_hwnd: int, _: Any) -> None:
                    if win32gui.IsWindowVisible(ch_hwnd) and (
                        win32gui.GetClassName(ch_hwnd) or ""
                    ) == "SysListView32":
                        found_lvs.append(ch_hwnd)

                try:
                    win32gui.EnumChildWindows(pane_hwnd, _child_cb, None)
                except Exception:
                    pass
                if found_lvs:
                    lv_hwnd = found_lvs[0]
                    rows = read_syslistview32(lv_hwnd)

        lines = [" | ".join(cell for cell in row if cell) for row in rows]
        return {
            "pane_found": True,
            "error_count": error_count,
            "warning_count": warning_count,
            "message_count": message_count,
            "listview_hwnd": lv_hwnd,
            "rows": rows,
            "lines": lines,
        }

    def read_list_or_text_controls(self, handle: int, title_regex: str | None = None) -> list[str]:
        """Extract ListItem / DataItem text lines via UIA-first without ever falling back to full IDE scraping."""
        self._require_windows()
        import win32gui
        from pywinauto.application import Application

        if title_regex and "output" in title_regex.lower():
            pane_data = self.read_output_pane(handle, auto_show=False)
            return list(pane_data.get("lines", []))

        app = Application(backend="uia").connect(handle=handle)
        win = app.window(handle=handle)

        target = win
        if title_regex:
            rx = re.compile(title_regex, re.IGNORECASE)
            excluded = {"Button", "MenuItem", "SplitButton", "ToolBar"}
            matched = None
            for ctrl in win.descendants():
                try:
                    if not ctrl.is_visible():
                        continue
                    if (ctrl.element_info.control_type or "") in excluded:
                        continue
                    if rx.search(ctrl.element_info.name or ""):
                        matched = ctrl
                        break
                except Exception:
                    continue
            if matched is None:
                return []
            target = matched

        # UIA-first row extraction
        uia_rows = self._extract_uia_list_rows(target)
        if uia_rows:
            return [" | ".join(c for c in r if c) for r in uia_rows]

        # Bounded Win32 fallback only if UIA exposed 0 items on a custom owner-drawn grid
        target_hwnd = int(
            getattr(target, "handle", 0) or getattr(target.element_info, "handle", 0) or 0
        )
        if target_hwnd:
            lvs: list[int] = []
            if (win32gui.GetClassName(target_hwnd) or "") == "SysListView32":
                lvs.append(target_hwnd)
            else:
                def _cb(ch: int, _: Any) -> None:
                    if win32gui.IsWindowVisible(ch) and (
                        win32gui.GetClassName(ch) or ""
                    ) == "SysListView32":
                        lvs.append(ch)

                try:
                    win32gui.EnumChildWindows(target_hwnd, _cb, None)
                except Exception:
                    pass
            if lvs:
                rows = read_syslistview32(lvs[0])
                if rows:
                    return [" | ".join(c for c in r if c) for r in rows]

        return []

    def capture_screenshot_png(self, handle: int) -> bytes:
        self._require_windows()
        import win32gui
        from PIL import ImageGrab

        self.focus_window(handle)
        time.sleep(0.15)
        left, top, right, bottom = win32gui.GetWindowRect(handle)
        img = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
