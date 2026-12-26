"""Tests for DesignerController & win_uia structs using a deterministic FakeUIABackend."""

from __future__ import annotations

import ctypes
import io
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from domore_designer_mcp.config import ServerConfig
from domore_designer_mcp.designer_controller import DesignerController
from domore_designer_mcp.safety import SafetyManager, SafetyViolationError
from domore_designer_mcp.win_uia import (
    _LVITEMW32,
    _LVITEMW64,
    ControlSpec,
    UIABackend,
    WindowInfo,
    _norm_menu_label,
)


def _make_fake_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color=(32, 64, 128)).save(buf, format="PNG")
    return buf.getvalue()


class FakeUIABackend(UIABackend):
    """Stateful fake Windows 11 UIA/Codejock backend simulating Do-more Designer 2.11.x."""

    def __init__(self) -> None:
        self.running = False
        self.maximized = False
        self.main_window = WindowInfo(
            pid=4242,
            handle=1000,
            title="Do-more Designer 2.11.2 - [BRX_Line1.dmd] (Online)",
            class_name="Afx:00400000:8",
            process_name="DmDesigner.exe",
            elevated=False,
            owner_handle=0,
            rect={"left": 0, "top": 0, "right": 1400, "bottom": 900, "width": 1400, "height": 900},
        )
        self.extra_windows: list[WindowInfo] = []
        self.dialog_queue: list[WindowInfo] = []
        self.active_dialog: WindowInfo | None = None
        self.output_lines: list[str] = ["Program Check: 0 Errors, 0 Warnings"]
        self.output_counts: tuple[int | None, int | None, int | None] = (0, 0, 1)
        self.actions: list[dict[str, Any]] = []
        self.exported_payload: str = (
            "PLC BX-DM1E-18ED23-D\n"
            "#BEGIN SYS_CONFIG\n01020304\n#END\n"
            "$PRGRM $Main\nSTR X0\nOUT Y0\nEND\n$PGMEND $Main\n"
        )
        self.autosave_target_txt: Path | None = None
        self._last_file_path: str | None = None
        self._last_menu: str | None = None

    def is_available(self) -> bool:
        return True

    def find_windows(
        self,
        *,
        process_name: str | None = None,
        title_regex: str | None = None,
    ) -> list[WindowInfo]:
        if not self.running:
            return []
        if process_name and process_name.lower() != self.main_window.process_name.lower():
            return []
        return [*self.extra_windows, self.main_window]

    def launch_process(
        self, exe_path: str, args: list[str] | None = None, cwd: str | None = None
    ) -> int:
        self.actions.append({"op": "launch_process", "exe": exe_path, "args": args})
        self.running = True
        if args and args[0].lower().endswith(".dmd"):
            dmd_name = Path(args[0]).name
            self.main_window.title = f"Do-more Designer 2.11.2 - [{dmd_name}] (Offline)"
        return self.main_window.pid

    def focus_window(self, handle: int) -> None:
        self.actions.append({"op": "focus_window", "handle": handle})

    def maximize_window(self, handle: int) -> None:
        self.maximized = True
        self.actions.append({"op": "maximize_window", "handle": handle})

    def click_toolbar_button(self, handle: int, button_name: str) -> dict[str, Any]:
        self.actions.append({"op": "click_toolbar_button", "handle": handle, "button": button_name})
        if button_name == "Configure":
            self.active_dialog = WindowInfo(
                pid=4242,
                handle=2007,
                title="System Configuration",
                class_name="#32770",
                owner_handle=1000,
                process_name="DmDesigner.exe",
            )
        return {"action": "click_toolbar_button", "button": button_name}

    def select_win32_popup_menu(self, pid: int, item_path: list[str]) -> dict[str, Any]:
        self.actions.append({"op": "select_win32_popup_menu", "pid": pid, "path": item_path})
        return {"selected": item_path, "coords": [[500, 400]]}

    def read_output_pane(self, handle: int, *, auto_show: bool = True) -> dict[str, Any]:
        e, w, m = self.output_counts
        return {
            "pane_found": True,
            "error_count": e,
            "warning_count": w,
            "message_count": m,
            "rows": [[ln] for ln in self.output_lines],
            "lines": list(self.output_lines),
        }

    def invoke_menu(self, handle: int, menu_path: str) -> None:
        self.actions.append({"op": "invoke_menu", "handle": handle, "menu_path": menu_path})
        self._last_menu = menu_path
        if "Export->Project" in menu_path:
            self.dialog_queue = [
                WindowInfo(pid=4242, handle=2001, title="Export Project", class_name="#32770", process_name="DmDesigner.exe"),
                WindowInfo(
                    pid=4242,
                    handle=2002,
                    title="Open Windows Explorer Folder?",
                    class_name="#32770",
                    process_name="DmDesigner.exe",
                ),
            ]
        elif "Import->Project" in menu_path:
            self.dialog_queue = [
                WindowInfo(pid=4242, handle=2003, title="Import Project", class_name="#32770", process_name="DmDesigner.exe"),
                WindowInfo(pid=4242, handle=2013, title="Import Successful", class_name="#32770", process_name="DmDesigner.exe"),
            ]
        elif "Insert Instructions" in menu_path:
            self.dialog_queue = [
                WindowInfo(pid=4242, handle=2004, title="Open", class_name="#32770", process_name="DmDesigner.exe"),
                WindowInfo(
                    pid=4242,
                    handle=2005,
                    title="Insert Instructions from File",
                    class_name="#32770",
                    process_name="DmDesigner.exe",
                ),
            ]
        elif "New Project->Offline" in menu_path:
            self.dialog_queue = [
                WindowInfo(
                    pid=4242, handle=2006, title="New Offline Project", class_name="#32770", process_name="DmDesigner.exe"
                ),
            ]
        elif "System Configuration" in menu_path:
            self.dialog_queue = [
                WindowInfo(
                    pid=4242, handle=2007, title="System Configuration", class_name="#32770", process_name="DmDesigner.exe"
                ),
            ]
        elif "Write Project to PLC" in menu_path:
            self.dialog_queue = [
                WindowInfo(
                    pid=4242, handle=2008, title="Project Download", class_name="#32770", process_name="DmDesigner.exe"
                ),
                WindowInfo(
                    pid=4242,
                    handle=2009,
                    title="Save Project to Disk (Edge Bits Updated)?",
                    class_name="#32770",
                    process_name="DmDesigner.exe",
                ),
            ]
        elif "PLC Modes" in menu_path:
            self.dialog_queue = [
                WindowInfo(pid=4242, handle=2010, title="Set PLC Mode", class_name="#32770", process_name="DmDesigner.exe"),
            ]
        elif "Change Value" in menu_path:
            self.dialog_queue = [
                WindowInfo(pid=4242, handle=2011, title="Change Value", class_name="#32770", process_name="DmDesigner.exe"),
            ]
        self.active_dialog = self.dialog_queue.pop(0) if self.dialog_queue else None

    def send_keys(self, handle: int, keys: str, pause: float = 0.05) -> None:
        self.actions.append({"op": "send_keys", "handle": handle, "keys": keys})
        if keys == "{ESC}":
            self.active_dialog = self.dialog_queue.pop(0) if self.dialog_queue else None
        elif keys == "^n":
            self.active_dialog = WindowInfo(
                pid=4242, handle=2006, title="New Offline Project", class_name="#32770", process_name="DmDesigner.exe"
            )
        elif keys == "+{F9}":
            self.dialog_queue = [
                WindowInfo(
                    pid=4242,
                    handle=2009,
                    title="Save Project to Disk (Edge Bits Updated)?",
                    class_name="#32770",
                    process_name="DmDesigner.exe",
                ),
            ]
            self.active_dialog = WindowInfo(
                pid=4242, handle=2008, title="Project Download", class_name="#32770", process_name="DmDesigner.exe"
            )
        elif keys == "^+r":
            self.active_dialog = WindowInfo(
                pid=4242, handle=2010, title="Set PLC Mode", class_name="#32770", process_name="DmDesigner.exe"
            )
        elif keys == "^+{F2}":
            self.active_dialog = WindowInfo(
                pid=4242, handle=2011, title="Change Value", class_name="#32770", process_name="DmDesigner.exe"
            )
        elif keys == "^s":
            if self.autosave_target_txt is not None:
                self.autosave_target_txt.write_text(self.exported_payload, encoding="utf-8")
            elif "untitled" in self.main_window.title.lower():
                self.dialog_queue = [
                    WindowInfo(pid=4242, handle=2015, title="Confirm Save As", class_name="#32770", process_name="DmDesigner.exe"),
                ]
                self.active_dialog = WindowInfo(
                    pid=4242, handle=2014, title="Save As", class_name="#32770", process_name="DmDesigner.exe"
                )

    def get_active_dialog(self, pid: int, main_handle: int) -> WindowInfo | None:
        return self.active_dialog

    def inspect_tree(
        self,
        handle: int,
        *,
        max_depth: int = 4,
        filter_text: str | None = None,
        max_nodes: int = 250,
    ) -> list[dict[str, Any]]:
        nodes = [
            {"depth": 1, "control_type": "Tree", "name": "System Tree", "automation_id": "101"},
            {"depth": 2, "control_type": "TreeItem", "name": "CPU Configuration", "automation_id": ""},
            {"depth": 1, "control_type": "ComboBox", "name": "Baud Rate", "automation_id": "301"},
            {"depth": 1, "control_type": "Button", "name": "OK", "automation_id": "1"},
        ]
        if filter_text:
            nodes = [n for n in nodes if filter_text.lower() in n["name"].lower()]
        return nodes

    def perform_control_action(
        self,
        handle: int,
        spec: ControlSpec,
        action: str,
        value: Any = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        self.actions.append(
            {"op": "control_action", "handle": handle, "spec": spec.__dict__, "action": action, "value": value}
        )
        if action == "set_text" and spec.automation_id in ("1001", "1148", "1152"):
            self._last_file_path = str(value)
        if action == "click" and spec.control_type == "Button":
            if handle == 2001 and self._last_file_path:
                Path(self._last_file_path).write_text(self.exported_payload, encoding="utf-8")
            if handle == 2003:
                # Simulate Designer opening imported project as UNTITLED
                self.main_window.title = "Do-more Designer 2.11.2 - [UNTITLED] (Offline)"
            if handle == 2015 and self._last_file_path:
                Path(self._last_file_path).write_bytes(b"SAVED_DMD_BINARY")
            if handle not in (2007, 2011):
                self.active_dialog = self.dialog_queue.pop(0) if self.dialog_queue else None
        return {"status": "ok", "action": action, "value": value}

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
        self.actions.append(
            {"op": "click_coords", "handle": handle, "x": x, "y": y, "button": button, "relative": relative}
        )
        return {"status": "ok", "x": x, "y": y, "relative": relative}

    def read_list_or_text_controls(self, handle: int, title_regex: str | None = None) -> list[str]:
        return list(self.output_lines)

    def capture_screenshot_png(self, handle: int) -> bytes:
        return _make_fake_png()


@pytest.fixture()
def controller_and_backend(tmp_path: Path) -> tuple[DesignerController, FakeUIABackend]:
    fake_exe = tmp_path / "DmDesigner.exe"
    fake_exe.write_bytes(b"MZ")
    proj_dir = tmp_path / "Projects"
    proj_dir.mkdir()
    cfg = ServerConfig(
        designer_exe=str(fake_exe),
        projects_dir=str(proj_dir),
        backup_root=str(tmp_path / "backups"),
        audit_log_path=str(tmp_path / "audit.jsonl"),
        ui_profile_path=str(tmp_path / "ui_profile.json"),
        require_live_plc_confirmation=True,
        auto_backup_before_write=True,
    )
    safety = SafetyManager(cfg)
    backend = FakeUIABackend()
    ctrl = DesignerController(cfg, safety, backend=backend)
    return ctrl, backend


def test_wow64_lvitem_struct_layouts_and_menu_label_norm() -> None:
    # Engineering Refinement #1: 32-bit WOW64 LVITEMW must place 4-byte pszText at offset 20 (size 60),
    # while 64-bit native LVITEMW places 8-byte aligned pszText at offset 24.
    assert ctypes.sizeof(_LVITEMW32) == 60
    assert _LVITEMW32.pszText.offset == 20
    assert _LVITEMW32.cchTextMax.offset == 24
    assert _LVITEMW64.pszText.offset == 24
    assert _LVITEMW64.cchTextMax.offset == 32

    assert _norm_menu_label("&Insert Instructions from File...\tCtrl+I") == "insert instructions from file"


def test_p0_1_and_p0_4_window_selection_startup_dismissal_and_sysconfig_reuse(
    controller_and_backend: tuple[DesignerController, FakeUIABackend]
) -> None:
    ctrl, backend = controller_and_backend

    # Simulate a giant 250% DPI #32770 System Configuration dialog larger than unmaximized main frame
    giant_modal = WindowInfo(
        pid=4242,
        handle=2007,
        title="System Configuration",
        class_name="#32770",
        process_name="DmDesigner.exe",
        owner_handle=1000,
        rect={"left": 0, "top": 0, "right": 2400, "bottom": 1600, "width": 2400, "height": 1600},
    )
    backend.extra_windows = [giant_modal]

    # Queue startup modals (Tip of the Day + Select Project)
    backend.dialog_queue = [
        WindowInfo(pid=4242, handle=3002, title="Select Project", class_name="#32770", process_name="DmDesigner.exe"),
    ]
    backend.active_dialog = WindowInfo(
        pid=4242, handle=3001, title="Tip of the Day", class_name="#32770", process_name="DmDesigner.exe"
    )

    launched = ctrl.launch_designer()
    assert launched["status"] == "launched"
    assert backend.maximized is True
    assert launched["dismissed_dialogs"] == ["Tip of the Day", "Select Project"]
    # Main window MUST be handle 1000 (Afx:*), NOT giant #32770 handle 2007!
    assert launched["window"]["handle"] == 1000

    # First open_system_config clicks toolbar "Configure"
    sc1 = ctrl.open_system_config("cpu")
    assert sc1["reused_existing_dialog"] is False
    # Second open_system_config while System Configuration is already open MUST reuse it without re-invoking
    sc2 = ctrl.open_system_config("io")
    assert sc2["reused_existing_dialog"] is True


def test_launch_new_project_and_p2_1_fast_export(
    controller_and_backend: tuple[DesignerController, FakeUIABackend], tmp_path: Path
) -> None:
    ctrl, backend = controller_and_backend
    launched = ctrl.launch_designer()
    assert launched["status"] == "launched"
    assert launched["meta"]["project_name"] == "BRX_Line1.dmd"
    assert launched["meta"]["appears_online"] is True

    with pytest.raises(ValueError, match="cannot contain periods"):
        ctrl.new_offline_project(project_name="Bad.Name")

    created = ctrl.new_offline_project(project_name="Cell1Control", cpu_type="BX-DM1E-36ED23")
    assert created["created"] is True

    # Dialog fallback export when .dmd isn't on disk
    out_txt = tmp_path / "exported.txt"
    exp = ctrl.export_project(str(out_txt))
    assert exp["exported"] is True
    assert exp["method"] == "xtp_export_dialog"
    assert exp["parsed"]["plc_model"] == "BX-DM1E-18ED23-D"

    # P2-1 Zero-dialog Ctrl+S AutoSaveExport fast path when .dmd exists on disk!
    proj_dir = Path(ctrl.config.projects_dir)
    live_dmd = proj_dir / "BRX_Line1.dmd"
    live_dmd.write_bytes(b"DMD")
    backend.autosave_target_txt = proj_dir / "BRX_Line1_EXPORT_DMD.txt"

    fast_out = tmp_path / "fast_exported.txt"
    fast_exp = ctrl.export_project(str(fast_out))
    assert fast_exp["exported"] is True
    assert fast_exp["method"] == "autosave_fast_path"
    assert fast_out.is_file()
    assert fast_exp["parsed"]["has_sys_config"] is True


def test_p2_2_atomic_import_check_save_and_insert_instructions(
    controller_and_backend: tuple[DesignerController, FakeUIABackend], tmp_path: Path
) -> None:
    ctrl, backend = controller_and_backend
    backend.running = True

    # File with custom $TASK missing #BEGIN MEM_CONFIG heap item is blocked pre-flight!
    missing_heap_txt = tmp_path / "missing_heap.txt"
    missing_heap_txt.write_text(
        "PLC BX-DM1E-36ED23\n$PRGRM $Main\nEND\n$PGMEND $Main\n$TASK T1\nEND\n$TSKEND T1\n",
        encoding="utf-8",
    )
    blocked = ctrl.import_project(str(missing_heap_txt), str(tmp_path / "out.dmd"))
    assert blocked["imported"] is False
    assert blocked["blocked_by_static_validation"] is True

    # Valid file backs up existing .dmd, imports, runs F8+Check, and saves UNTITLED via Win11 Save As ('1001') + Confirm Save As
    good_txt = tmp_path / "good.txt"
    good_txt.write_text(
        "PLC BX-DM1E-36ED23\n#BEGIN MEM_CONFIG\n\tT1\tTASK\t\t0\n#END\n"
        "$PRGRM $Main\nSTR X0\nOUT Y0\nEND\n$PGMEND $Main\n"
        "$TASK T1\nSTR ST1\nINC D0\nEND\n$TSKEND T1\n",
        encoding="utf-8",
    )
    existing_dmd = tmp_path / "target.dmd"
    existing_dmd.write_bytes(b"OLD_DMD")

    imp = ctrl.import_project(str(good_txt), str(existing_dmd), overwrite=True)
    assert imp["ok"] is True
    assert imp["imported"] is True
    assert imp["backup_path"] is not None
    assert Path(imp["backup_path"]).is_file()
    assert imp["saved_dmd_path"] == str(existing_dmd)
    assert existing_dmd.read_bytes() == b"SAVED_DMD_BINARY"

    # Insert instructions from file runs accept & check afterwards
    snippet = tmp_path / "snippet.txt"
    snippet.write_text("PLC BX-DM1E-18ED23-D\nSTR X2\nOUT Y2\n", encoding="utf-8")
    ins = ctrl.insert_instructions_from_file(str(snippet), target_code_block="$Main")
    assert ins["inserted"] is True
    assert ins["accept_and_check"] is not None
    assert ins["output_window"]["error_count"] == 0


def test_p2_3_hardware_tools_rack_serial_and_io_mappings(
    controller_and_backend: tuple[DesignerController, FakeUIABackend]
) -> None:
    ctrl, backend = controller_and_backend
    backend.running = True

    rack_res = ctrl.add_rack_module("BX-16NA", slot_index=1)
    assert rack_res["added"] is True
    assert rack_res["category"] == "Discrete Input"
    assert any(a["op"] == "select_win32_popup_menu" for a in backend.actions)

    backend.active_dialog = WindowInfo(
        pid=4242,
        handle=2050,
        title="Edit Serial Port Settings",
        class_name="#32770",
        process_name="DmDesigner.exe",
    )
    ser_res = ctrl.configure_serial_port(
        device_name="BX-SERIO",
        port_index=2,
        function_mode="General Purpose",
        baud_rate=38400,
        data_bits=8,
        parity="None",
        stop_bits=1,
        wiring_mode="RS-485 (2-Wire)",
    )
    assert ser_res["configured"] is True
    assert ser_res["applied"]["baud_rate"] == "38400"
    assert ser_res["applied"]["wiring_mode"] == "RS-485 (2-Wire)"

    io_res = ctrl.get_io_mappings(
        cpu_model="BX-DM1E-36ED23",
        expansion_modules=["BX-16NA", "BX-12TA"],
        read_live_dialog=False,
    )
    slots = io_res["calculated_map"]["slots"]
    assert slots[1]["X_allocated"] == "X24..X39"
    assert slots[2]["Y_allocated"] == "Y16..Y31"


def test_system_config_download_safety_mode_change_value_and_screenshot(
    controller_and_backend: tuple[DesignerController, FakeUIABackend], tmp_path: Path
) -> None:
    ctrl, backend = controller_and_backend
    backend.running = True

    sc = ctrl.open_system_config("brx_onboard_io")
    assert sc["tree_path"] == "I/O Configuration->BRX Local I/O Master->BRX On-board I/O"
    assert sc["navigated"] is True

    backend.active_dialog = None
    with pytest.raises(SafetyViolationError, match="SAFETY INTERLOCK"):
        ctrl.download_to_plc(target_label="192.168.1.100", confirm_live_plc=False)

    dl = ctrl.download_to_plc(
        target_label="192.168.1.100",
        switch_to_run_after=True,
        confirm_live_plc=True,
    )
    assert dl["downloaded"] is True
    assert "Save Project to Disk (Edge Bits Updated)?" in dl["prompts_handled"]

    with pytest.raises(SafetyViolationError):
        ctrl.set_plc_mode("RUN", target_label="BRX_Line1", confirm_live_plc=False)
    mode_res = ctrl.set_plc_mode("RUN", target_label="MySim")
    assert mode_res["mode_requested"] == "RUN"

    cv_read = ctrl.change_value("D0", write=False)
    assert cv_read["wrote"] is False
    cv_write = ctrl.change_value("D0", "500", write=True, target_label="MySim")
    assert cv_write["wrote"] is True
    assert cv_write["new_value"] == "500"
    backend.active_dialog = None

    shot_path = tmp_path / "designer.png"
    png_bytes, meta = ctrl.screenshot(target="main", save_path=str(shot_path))
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    assert shot_path.is_file()
    assert meta["bytes"] == len(png_bytes)

    ui_res = ctrl.ui_action(
        action="click_coords", target="main", x=100, y=200, coord_mode="screen"
    )
    assert ui_res["status"] == "ok"
    assert ui_res["relative"] is False


def test_retest_issue4_hidden_ie_window_and_exact_2_11_2_titles(
    controller_and_backend: tuple[DesignerController, FakeUIABackend], tmp_path: Path
) -> None:
    """Retest Checklist #4, #7, #8: Ignore 0x0 Internet Explorer_Hidden, parse 2.11.2 titles, and hit Ctrl+S fast export."""
    ctrl, backend = controller_and_backend
    backend.running = True

    # Issue #4A: Stale PID with invisible Afx: frame + 0x0 Internet Explorer_Hidden must return None
    backend.main_window.is_visible = False
    backend.extra_windows = [
        WindowInfo(
            pid=13524,
            handle=9999,
            title="",
            class_name="Internet Explorer_Hidden",
            process_name="DmDesigner.exe",
            is_visible=True,
            rect={"left": 0, "top": 0, "right": 0, "bottom": 0, "width": 0, "height": 0},
        )
    ]
    assert ctrl.find_designer_window() is None

    # Restore visible main frame alongside 0x0 Internet Explorer_Hidden
    backend.main_window.is_visible = True
    found = ctrl.find_designer_window()
    assert found is not None
    assert found.handle == 1000

    # Issue #4B: Exact window titles observed on Do-more Designer 2.11.2.75
    m_bare = ctrl._parse_title_metadata("Do-more Designer 2.11.2")
    assert m_bare["project_name"] is None
    assert m_bare["active_view"] is None

    m_start = ctrl._parse_title_metadata(
        "Do-more Designer 2.11.2 - SampleMachine_BRX - [Start Page]"
    )
    assert m_start["project_name"] == "SampleMachine_BRX"
    assert m_start["active_view"] == "Start Page"

    m_main = ctrl._parse_title_metadata(
        "Do-more Designer 2.11.2 - SampleMachine_BRX - [$Main]"
    )
    assert m_main["project_name"] == "SampleMachine_BRX"
    assert m_main["active_view"] == "$Main"

    # Retest Checklist #4: Ctrl+S AutoSaveExport fast path works when active view tab is [$Main]
    backend.main_window.title = "Do-more Designer 2.11.2 - SampleMachine_BRX - [$Main]"
    proj_dir = Path(ctrl.config.projects_dir)
    sample_dmd = proj_dir / "SampleMachine_BRX.dmd"
    sample_dmd.write_bytes(b"DMD_BINARY")
    backend.autosave_target_txt = proj_dir / "SampleMachine_BRX_EXPORT_DMD.txt"
    backend.exported_payload = (
        "PLC\tBX-DM1E-36ED23\n"
        "#BEGIN SYS_CONFIG\n0102\n#END\n"
        "$PRGRM $Main\n#BEGIN FMT_COMMENT\n\"Cycle\"\n#END\nSTR ST1\nOUT C0\nEND\n$PGMEND $Main\n"
    )

    out_txt = tmp_path / "sample_fast.txt"
    backend.actions.clear()
    exp = ctrl.export_project(str(out_txt), prefer_autosave_fast_path=True)
    assert exp["exported"] is True
    assert exp["method"] == "autosave_fast_path"
    assert not any(a["op"] == "invoke_menu" for a in backend.actions)
    assert exp["parsed"]["cpu_model"] == "BX-DM1E-36ED23"
    assert exp["parsed"]["comment_count"] == 1


def test_retest_issue1_and_2_accept_and_check_uia_output_and_modal_guards(
    controller_and_backend: tuple[DesignerController, FakeUIABackend], tmp_path: Path
) -> None:
    """Retest Checklist #1, #2, #3, #5: UIA-first Output extraction, SendMessageTimeoutW safety, Tip dismissal, and modal guards."""
    from domore_designer_mcp.win_uia import (
        UIAutomationError,
        WindowsUIABackend,
        _send_message_timeout_w,
    )

    ctrl, backend = controller_and_backend
    backend.running = True
    backend.main_window.title = "Do-more Designer 2.11.2 - SampleMachine_BRX - [$Main]"

    # Checklist #1 & #2: Pure UIA ListView row extraction without cross-process pointer injection
    class _FakeSubCell:
        def __init__(self, text: str) -> None:
            self._t = text
            self.element_info = type("E", (), {"name": text})()

        def window_text(self) -> str:
            return self._t

    class _FakeRowItem:
        def __init__(self, cells: list[str]) -> None:
            self._cells = [_FakeSubCell(c) for c in cells]
            self.element_info = type("E", (), {"name": cells[0]})()

        def is_visible(self) -> bool:
            return True

        def children(self) -> list[_FakeSubCell]:
            return self._cells

        def window_text(self) -> str:
            return self._cells[0].window_text()

    class _FakePane:
        def descendants(self, control_type: str | None = None) -> list[_FakeRowItem]:
            if control_type == "ListItem":
                return [
                    _FakeRowItem(["$Main", "Rung 12", "Warning: W401 Stage unused"]),
                    _FakeRowItem(["Program Check", "", "0 Errors, 4 Warnings"]),
                ]
            return []

    uia_rows = WindowsUIABackend._extract_uia_list_rows(_FakePane())
    assert uia_rows == [
        ["$Main", "Rung 12", "Warning: W401 Stage unused"],
        ["Program Check", "0 Errors, 4 Warnings"],
    ]
    assert _send_message_timeout_w(0, 0x1004) == (False, 0)

    # Checklist #3 & #5: Late 'Tip of the Day' modal open before accept_and_check is auto-dismissed,
    # and sample counts (pane_found=True, 0 Errors, 4 Warnings, 2 Messages) return passed=True
    backend.active_dialog = WindowInfo(
        pid=4242,
        handle=3099,
        title="Tip of the Day",
        class_name="#32770",
        process_name="DmDesigner.exe",
    )
    backend.output_counts = (0, 4, 2)
    backend.output_lines = [
        "$Main | Warning W1",
        "$Main | Warning W2",
        "$Main | Warning W3",
        "$Main | Warning W4",
        "Info | Program Check complete",
        "Info | 0 Errors, 4 Warnings",
    ]
    chk = ctrl.accept_and_check(save_after=False)
    assert chk["dismissed_dialogs"] == ["Tip of the Day"]
    assert chk["passed"] is True
    assert chk["output_window"]["pane_found"] is True
    assert chk["output_window"]["error_count"] == 0
    assert chk["output_window"]["warning_count"] == 4
    assert chk["output_window"]["message_count"] == 2

    # If Output Window dock pane is missing (pane_found=False), passed MUST be False (no false positive!)
    orig_read_pane = backend.read_output_pane
    backend.read_output_pane = lambda handle, auto_show=True: {  # type: ignore[method-assign]
        "pane_found": False,
        "error_count": None,
        "warning_count": None,
        "message_count": None,
        "rows": [],
        "lines": [],
    }
    chk_no_pane = ctrl.accept_and_check(save_after=False)
    assert chk_no_pane["output_window"]["pane_found"] is False
    assert chk_no_pane["passed"] is False
    backend.read_output_pane = orig_read_pane  # type: ignore[method-assign]

    # Unexpected modal dialog (e.g. 'Attention!' or 'Save Changes?') must raise a clear error pre-flight
    backend.active_dialog = WindowInfo(
        pid=4242,
        handle=9569068,
        title="Attention!",
        class_name="#32770",
        process_name="DmDesigner.exe",
    )
    with pytest.raises(UIAutomationError, match="Attention!"):
        ctrl.accept_and_check(save_after=False)
    with pytest.raises(UIAutomationError, match="Attention!"):
        ctrl.export_project(str(tmp_path / "blocked.txt"))
    backend.active_dialog = None


def test_retest_issue3_open_project_reuses_existing_pid_even_with_prefer_cli(
    controller_and_backend: tuple[DesignerController, FakeUIABackend], tmp_path: Path
) -> None:
    """Retest Checklist #6: dmd_open_project(prefer_cli=True) reuses existing PID via Ctrl+O instead of spawning duplicate PIDs."""
    ctrl, backend = controller_and_backend

    proj_a = tmp_path / "LineA.dmd"
    proj_a.write_bytes(b"DMD_A")
    proj_b = tmp_path / "SampleMachine_BRX.dmd"
    proj_b.write_bytes(b"DMD_B")

    # 1. When Designer is NOT running, open_project launches once via CLI
    first = ctrl.open_project(str(proj_a), prefer_cli=True)
    assert first["status"] == "launched"
    assert sum(1 for a in backend.actions if a["op"] == "launch_process") == 1

    # Wire Ctrl+O (^o) dialog completion on FakeUIABackend, including a late 'Tip of the Day' popup post-open!
    orig_send_keys = backend.send_keys
    orig_ctrl_action = backend.perform_control_action

    def _send_keys_with_open(handle: int, keys: str, pause: float = 0.05) -> None:
        if keys == "^o":
            backend.actions.append({"op": "send_keys", "handle": handle, "keys": keys})
            backend.active_dialog = WindowInfo(
                pid=4242,
                handle=2020,
                title="Open",
                class_name="#32770",
                process_name="DmDesigner.exe",
            )
            return
        orig_send_keys(handle, keys, pause=pause)

    def _ctrl_action_with_open(
        handle: int,
        spec: ControlSpec,
        action: str,
        value: Any = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        if handle == 2020 and action == "click" and spec.control_type == "Button":
            stem = Path(backend._last_file_path or "SampleMachine_BRX.dmd").stem
            backend.main_window.title = f"Do-more Designer 2.11.2 - {stem} - [$Main]"
            # Simulate late Tip of the Day popping up right after project finishes loading!
            backend.dialog_queue = [
                WindowInfo(
                    pid=4242,
                    handle=3055,
                    title="Tip of the Day",
                    class_name="#32770",
                    process_name="DmDesigner.exe",
                )
            ]
        return orig_ctrl_action(handle, spec, action, value, timeout=timeout)

    backend.send_keys = _send_keys_with_open  # type: ignore[method-assign]
    backend.perform_control_action = _ctrl_action_with_open  # type: ignore[method-assign]

    # 2. While Designer is ALREADY running, open_project(prefer_cli=True) MUST reuse PID 4242 via Ctrl+O!
    second = ctrl.open_project(str(proj_b), prefer_cli=True)
    assert second["opened"] is True
    assert second["reused_pid"] == 4242
    assert second["method"] == "file_dialog"
    assert "Tip of the Day" in second["dismissed_dialogs"]
    assert sum(1 for a in backend.actions if a["op"] == "launch_process") == 1

    # 3. Calling open_project again for the already-active project focuses immediately with 0 dialogs
    third = ctrl.open_project(str(proj_b), prefer_cli=True)
    assert third["opened"] is True
    assert third["already_open"] is True
    assert third["method"] == "already_active"
    assert sum(1 for a in backend.actions if a["op"] == "launch_process") == 1


def test_round3_hidpi_xtp_menu_nested_dialogs_and_fast_output_scan(
    controller_and_backend: tuple[DesignerController, FakeUIABackend],
) -> None:
    """Round 3 Items 1, 4, 5: 250% HiDPI physical XTPPopupBar selection, stacked modals, and shallow Output scan."""
    from domore_designer_mcp.win_uia import WindowsUIABackend

    ctrl, backend = controller_and_backend
    backend.running = True

    class _FakeRect:
        def __init__(self, left: int, top: int, right: int, bottom: int) -> None:
            self.left, self.top, self.right, self.bottom = left, top, right, bottom

        def width(self) -> int:
            return self.right - self.left

        def height(self) -> int:
            return self.bottom - self.top

    class _FakeCtrl:
        def __init__(
            self,
            name: str,
            ctype: str,
            rect: tuple[int, int, int, int],
            *,
            class_name: str = "",
            children_fn: Any = None,
        ) -> None:
            self.element_info = type(
                "E", (), {"name": name, "control_type": ctype, "class_name": class_name}
            )()
            self._rc = _FakeRect(*rect)
            self._children_fn = children_fn

        def is_visible(self) -> bool:
            return True

        def is_enabled(self) -> bool:
            return True

        def rectangle(self) -> _FakeRect:
            return self._rc

        def children(self) -> list[Any]:
            return self._children_fn() if self._children_fn else []

    # Item 1: Exact 250% HiDPI empirical rects from live dmd_inspect_ui dump:
    # Logical 96-DPI ghost MenuItem "Import" (4,254,235,276) vs physical XTPPopupBar (10,635,588,690)
    ghost_import = _FakeCtrl("Import", "MenuItem", (4, 254, 235, 276))
    phys_import = _FakeCtrl("Import", "MenuItem", (10, 635, 588, 690))
    ghost_proj = _FakeCtrl("Project...", "MenuItem", (238, 256, 476, 278))
    phys_proj = _FakeCtrl("&Project...\tCtrl+Shift+P", "MenuItem", (595, 640, 1190, 695))

    class _FakePopupContainer:
        def __init__(self, items: list[_FakeCtrl]) -> None:
            self._items = items

        def descendants(self) -> list[_FakeCtrl]:
            return self._items

    uia_engine = WindowsUIABackend()
    chosen_import = uia_engine._match_menu_item_in_container(
        _FakePopupContainer([ghost_import, phys_import]),
        "Import",
        container_rect=(5, 113, 593, 1276),
    )
    assert chosen_import is phys_import

    chosen_proj = uia_engine._match_menu_item_in_container(
        _FakePopupContainer([ghost_proj, phys_proj]),
        "Project",
        container_rect=(593, 635, 1195, 860),
    )
    assert chosen_proj is phys_proj

    # Item 4: Nested child modal ('Import Successful' owned by 'Importing...' progress dialog,
    # and 'Confirm Save As' owned by 'Save As') MUST win over larger parent/progress dialogs!
    progress_dlg = WindowInfo(
        pid=4242,
        handle=5001,
        title=r"Importing C:\scratch\SampleMachine_BRX_Import.txt",
        class_name="#32770",
        is_enabled=True,
        owner_handle=1000,
        rect={"width": 800, "height": 260},
    )
    success_dlg = WindowInfo(
        pid=4242,
        handle=5002,
        title="Import Successful",
        class_name="#32770",
        is_enabled=True,
        owner_handle=5001,
        rect={"width": 420, "height": 180},
    )
    best = WindowsUIABackend._select_best_active_dialog([(0, success_dlg), (1, progress_dlg)])
    assert best is not None and best.title == "Import Successful"

    # Item 5: Shallow Output dock-pane BFS must NEVER recurse into MDIClient ladder cells or ToolBars,
    # and dmd_get_state() must pass auto_show=False!
    def _forbidden_mdi_children() -> list[Any]:
        raise AssertionError("Must never walk 1,042-rung MDIClient children during Output pane check!")

    mdi_client = _FakeCtrl(
        "Workspace",
        "Pane",
        (0, 120, 3840, 1800),
        class_name="MDIClient",
        children_fn=_forbidden_mdi_children,
    )
    root_hidden = _FakeCtrl("Main", "Window", (0, 0, 3840, 2160), children_fn=lambda: [mdi_client])
    assert WindowsUIABackend._find_output_dock_pane_shallow(root_hidden) is None

    output_pane = _FakeCtrl("Output", "Pane", (0, 1800, 3840, 2100))
    dock_bar = _FakeCtrl("DockSite", "Pane", (0, 1800, 3840, 2100), children_fn=lambda: [output_pane])
    root_visible = _FakeCtrl(
        "Main", "Window", (0, 0, 3840, 2160), children_fn=lambda: [mdi_client, dock_bar]
    )
    assert WindowsUIABackend._find_output_dock_pane_shallow(root_visible) is output_pane

    auto_show_calls: list[bool] = []
    orig_read_pane = backend.read_output_pane

    def _spy_read_pane(handle: int, *, auto_show: bool = True) -> dict[str, Any]:
        auto_show_calls.append(auto_show)
        return {
            "pane_found": False,
            "error_count": None,
            "warning_count": None,
            "message_count": None,
            "rows": [],
            "lines": [],
        }

    backend.read_output_pane = _spy_read_pane  # type: ignore[method-assign]
    st = ctrl.get_state()
    assert st["running"] is True
    assert st["output_window"]["pane_found"] is False
    assert auto_show_calls == [False]
    backend.read_output_pane = orig_read_pane  # type: ignore[method-assign]


def test_round3_program_check_passed_modal_and_file_properties_save_as(
    controller_and_backend: tuple[DesignerController, FakeUIABackend], tmp_path: Path
) -> None:
    """Round 3 Items 2 & 3: 'Program Check PASSED' modal on 0-warning build + 'File Properties - <Name>.dmd' Save As."""
    ctrl, backend = controller_and_backend
    backend.running = True
    backend.main_window.title = "Do-more Designer 2.11.2 - SampleMachine_BRX - [$Main]"

    # Item 2: On 0-Error, 0-Warning builds, Output Window stays closed (pane_found=False)
    # and clicking 'Check' pops up modal '#32770' titled 'Program Check PASSED' ('OK' button).
    orig_click_tb = backend.click_toolbar_button

    def _check_spawns_passed_modal(handle: int, button_name: str) -> dict[str, Any]:
        res = orig_click_tb(handle, button_name)
        if button_name == "Check":
            backend.active_dialog = WindowInfo(
                pid=4242,
                handle=2099,
                title="Program Check PASSED",
                class_name="#32770",
                process_name="DmDesigner.exe",
            )
        return res

    backend.click_toolbar_button = _check_spawns_passed_modal  # type: ignore[method-assign]
    backend.read_output_pane = lambda handle, auto_show=True: {  # type: ignore[method-assign]
        "pane_found": False,
        "error_count": None,
        "warning_count": None,
        "message_count": None,
        "rows": [],
        "lines": [],
    }

    chk = ctrl.accept_and_check(save_after=True)
    assert chk["passed"] is True
    assert chk["no_rule_violations_modal"] is True
    assert chk["saved"] is True
    assert "Program Check PASSED" in chk["dismissed_dialogs"]
    assert chk["output_window"]["error_count"] == 0
    assert chk["output_window"]["warning_count"] == 0
    assert any(a["op"] == "send_keys" and a["keys"] == "^s" for a in backend.actions)

    # Item 3: Full import_project pipeline with 'Importing C:\...' progress bar -> 'Import Successful' ->
    # 'Program Check PASSED' -> 'Save As' -> 'Confirm Save As' (Yes) -> 'File Properties - <Name>.dmd' (OK)
    src_txt = tmp_path / "SampleMachine_BRX_Import.txt"
    src_txt.write_text(
        "PLC\tBX-DM1E-36ED23\n"
        "#BEGIN MEM_CONFIG\n\tNITP_Parser\tPROGRAM\t\t0\n#END\n"
        "$PRGRM $Main\nSTR ST1\nRUN NITP_Parser\nEND\n$PGMEND $Main\n"
        "$PRGRM NITP_Parser\nSTR ST1\nOUT C0\nEND\n$PGMEND NITP_Parser\n",
        encoding="utf-8",
    )
    target_dmd = tmp_path / "SampleMachine_BRX.dmd"
    target_dmd.write_bytes(b"OLD_DMD")

    orig_invoke_menu = backend.invoke_menu
    orig_send_keys = backend.send_keys
    orig_ctrl_action = backend.perform_control_action
    progress_polls = 0

    def _invoke_with_progress(handle: int, menu_path: str) -> None:
        orig_invoke_menu(handle, menu_path)
        if "Import->Project" in menu_path:
            backend.dialog_queue = [
                WindowInfo(
                    pid=4242,
                    handle=2012,
                    title=f"Importing {src_txt}",
                    class_name="#32770",
                    process_name="DmDesigner.exe",
                ),
                WindowInfo(
                    pid=4242,
                    handle=2013,
                    title="Import Successful",
                    class_name="#32770",
                    process_name="DmDesigner.exe",
                ),
            ]

    orig_get_dlg = backend.get_active_dialog

    def _get_dlg_advancing_progress(pid: int, main_handle: int) -> WindowInfo | None:
        nonlocal progress_polls
        cur = orig_get_dlg(pid, main_handle)
        if cur and cur.handle == 2012:
            progress_polls += 1
            if progress_polls >= 2 and backend.dialog_queue:
                backend.active_dialog = backend.dialog_queue.pop(0)
        return cur

    def _send_keys_with_file_props(handle: int, keys: str, pause: float = 0.05) -> None:
        if keys == "^s" and "untitled" in backend.main_window.title.lower():
            backend.actions.append({"op": "send_keys", "handle": handle, "keys": keys})
            backend.dialog_queue = [
                WindowInfo(
                    pid=4242,
                    handle=2015,
                    title="Confirm Save As",
                    class_name="#32770",
                    process_name="DmDesigner.exe",
                ),
                WindowInfo(
                    pid=4242,
                    handle=2016,
                    title=f"File Properties - {target_dmd.name}",
                    class_name="#32770",
                    process_name="DmDesigner.exe",
                ),
            ]
            backend.active_dialog = WindowInfo(
                pid=4242,
                handle=2014,
                title="Save As",
                class_name="#32770",
                process_name="DmDesigner.exe",
            )
            return
        orig_send_keys(handle, keys, pause=pause)

    def _ctrl_action_flushing_on_file_props(
        handle: int,
        spec: ControlSpec,
        action: str,
        value: Any = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        if action == "set_text" and spec.automation_id in ("1001", "1148", "1152"):
            backend._last_file_path = str(value)
        if action == "click" and spec.control_type == "Button":
            if handle == 2003:
                backend.main_window.title = "Do-more Designer 2.11.2 - [UNTITLED] (Offline)"
            # Note: disk flush ONLY happens once 'OK' is clicked on 'File Properties - ...' (handle 2016)!
            if handle == 2016 and backend._last_file_path:
                Path(backend._last_file_path).write_bytes(b"FLUSHED_AFTER_FILE_PROPERTIES_OK")
                backend.main_window.title = f"Do-more Designer 2.11.2 - {target_dmd.stem} - [$Main]"
            backend.active_dialog = backend.dialog_queue.pop(0) if backend.dialog_queue else None
            return {"status": "ok", "action": action, "value": value}
        return orig_ctrl_action(handle, spec, action, value, timeout=timeout)

    backend.invoke_menu = _invoke_with_progress  # type: ignore[method-assign]
    backend.get_active_dialog = _get_dlg_advancing_progress  # type: ignore[method-assign]
    backend.send_keys = _send_keys_with_file_props  # type: ignore[method-assign]
    backend.perform_control_action = _ctrl_action_flushing_on_file_props  # type: ignore[method-assign]

    imp = ctrl.import_project(str(src_txt), str(target_dmd), overwrite=True)
    assert imp["ok"] is True
    assert imp["imported"] is True
    assert imp["program_check"]["passed"] is True
    assert imp["program_check"]["no_rule_violations_modal"] is True
    assert "Import Successful" in imp["modals_handled"]
    assert "Confirm Save As" in imp["modals_handled"]
    assert f"File Properties - {target_dmd.name}" in imp["modals_handled"]
    assert target_dmd.read_bytes() == b"FLUSHED_AFTER_FILE_PROPERTIES_OK"


def test_v4_1_import_project_splitbutton_proof_and_11byte_placeholder_guard(
    controller_and_backend: tuple[DesignerController, FakeUIABackend], tmp_path: Path
) -> None:
    """V4.1 Retest Fix: Prevent false-positive dmd_import_project on stuck Import dialog or untouched 11-byte .dmd."""
    from domore_designer_mcp.win_uia import UIAutomationError, _escape_pywinauto_keys

    assert (
        _escape_pywinauto_keys(r"C:\Program Files (x86)\Test+1.txt")
        == r"C:\Program{SPACE}Files{SPACE}{(}x86{)}\Test{+}1.txt"
    )

    ctrl, backend = controller_and_backend
    backend.running = True
    backend.main_window.title = "Do-more Designer 2.11.2 - SampleMachine_BRX - [$Main]"

    src_txt = tmp_path / "SampleMachine_BRX_Import.txt"
    src_txt.write_text(
        "PLC\tBX-DM1E-36ED23\n"
        "$PRGRM $Main\nSTR ST1\nOUT C0\nEND\n$PGMEND $Main\n",
        encoding="utf-8",
    )
    placeholder_dmd = tmp_path / "SampleMachine_BRX_V4Test.dmd"
    placeholder_dmd.write_bytes(b"PLACEHOLDER")  # Exact 11-byte placeholder from live V4.0 retest!
    assert placeholder_dmd.stat().st_size == 11

    orig_ctrl_action = backend.perform_control_action
    orig_send_keys = backend.send_keys
    orig_invoke_menu = backend.invoke_menu

    # Case A: 'Import Project' dialog refuses to close -> must return ok=False, imported=False, program_check=None!
    def _stuck_import_dialog_action(
        handle: int,
        spec: ControlSpec,
        action: str,
        value: Any = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        backend.actions.append(
            {"op": "control_action", "handle": handle, "spec": spec.__dict__, "action": action, "value": value}
        )
        if handle == 2003 and action == "click":
            # Simulate Open button failing to dismiss 'Import Project'
            raise UIAutomationError("Button Open not clickable")
        return {"status": "ok", "action": action, "value": value}

    def _stuck_send_keys(handle: int, keys: str, pause: float = 0.05) -> None:
        backend.actions.append({"op": "send_keys", "handle": handle, "keys": keys})
        # Only {ESC} closes the stuck dialog; {ENTER} and %o leave it stuck
        if keys == "{ESC}":
            backend.active_dialog = None

    backend.perform_control_action = _stuck_import_dialog_action  # type: ignore[method-assign]
    backend.send_keys = _stuck_send_keys  # type: ignore[method-assign]

    res_stuck = ctrl.import_project(str(src_txt), str(placeholder_dmd), overwrite=True)
    assert res_stuck["ok"] is False
    assert res_stuck["imported"] is False
    assert res_stuck["saved_dmd_path"] is None
    assert res_stuck["program_check"] is None
    assert placeholder_dmd.read_bytes() == b"PLACEHOLDER"
    # Confirm first set_text probe on 'Import Project' (Open dialog) used automation_id='1148', NOT '1001'!
    first_set_text = next(
        a for a in backend.actions if a["op"] == "control_action" and a["action"] == "set_text"
    )
    assert first_set_text["spec"]["automation_id"] == "1148"

    # Case B: 'Import Project' closes silently without 'Importing...'/'Import Successful' and title stays old project ->
    # must NOT run accept_and_check on old project and must return ok=False, imported=False!
    def _silent_cancel_action(
        handle: int,
        spec: ControlSpec,
        action: str,
        value: Any = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        if handle == 2003 and action == "click":
            # Dialog disappears WITHOUT importing (no 'Import Successful' and window title stays SampleMachine_BRX)
            backend.dialog_queue.clear()
            backend.active_dialog = None
            return {"status": "ok", "action": action, "value": value}
        return orig_ctrl_action(handle, spec, action, value, timeout=timeout)

    backend.perform_control_action = _silent_cancel_action  # type: ignore[method-assign]
    backend.send_keys = orig_send_keys  # type: ignore[method-assign]

    res_no_proof = ctrl.import_project(str(src_txt), str(placeholder_dmd), overwrite=True)
    assert res_no_proof["ok"] is False
    assert res_no_proof["imported"] is False
    assert res_no_proof["saved_dmd_path"] is None
    assert res_no_proof["program_check"] is None

    # Case C: Import succeeds (SplitButton 'Open' + UNTITLED), but Save As leaves 11-byte placeholder untouched ->
    # must detect untouched 11-byte file and return ok=False, saved_dmd_path=None, save_error!
    def _splitbutton_open_but_noop_save(
        handle: int,
        spec: ControlSpec,
        action: str,
        value: Any = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        if action == "set_text" and spec.automation_id in ("1001", "1148", "1152"):
            backend._last_file_path = str(value)
        if handle == 2003 and action == "click":
            # Reject normal Button so _try_click_file_dialog_submit must succeed via SplitButton!
            if spec.control_type == "Button":
                raise UIAutomationError("Open is a SplitButton on Windows 11")
            if spec.control_type == "SplitButton":
                backend.main_window.title = "Do-more Designer 2.11.2 - [UNTITLED] (Offline)"
                backend.active_dialog = backend.dialog_queue.pop(0) if backend.dialog_queue else None
                return {"status": "ok", "action": action, "value": value}
        if handle in (2014, 2015) and action == "click":
            # Close Save As & Confirm Save As WITHOUT writing bytes to placeholder_dmd!
            backend.active_dialog = backend.dialog_queue.pop(0) if backend.dialog_queue else None
            return {"status": "ok", "action": action, "value": value}
        return orig_ctrl_action(handle, spec, action, value, timeout=timeout)

    backend.perform_control_action = _splitbutton_open_but_noop_save  # type: ignore[method-assign]
    res_untouched = ctrl.import_project(str(src_txt), str(placeholder_dmd), overwrite=True)
    assert res_untouched["imported"] is True
    assert res_untouched["ok"] is False
    assert res_untouched["saved_dmd_path"] is None
    assert "save_error" in res_untouched
    assert placeholder_dmd.stat().st_size == 11

    # Case D: Non-UNTITLED project after import invokes File->Save Project As menu and writes real .dmd bytes!
    def _non_untitled_import_and_real_save(
        handle: int,
        spec: ControlSpec,
        action: str,
        value: Any = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        if action == "set_text" and spec.automation_id in ("1001", "1148", "1152"):
            backend._last_file_path = str(value)
        if handle == 2003 and action == "click" and spec.control_type == "Button":
            backend.main_window.title = "Do-more Designer 2.11.2 - ImportedTemp - [$Main]"
            backend.active_dialog = backend.dialog_queue.pop(0) if backend.dialog_queue else None
            return {"status": "ok", "action": action, "value": value}
        if handle == 2015 and action == "click" and spec.control_type == "Button":
            Path(backend._last_file_path or placeholder_dmd).write_bytes(b"REAL_DMD_PROJECT_BYTES_WRITTEN" * 30)
            backend.active_dialog = None
            return {"status": "ok", "action": action, "value": value}
        return orig_ctrl_action(handle, spec, action, value, timeout=timeout)

    def _invoke_with_save_as(handle: int, menu_path: str) -> None:
        orig_invoke_menu(handle, menu_path)
        if "Save Project As" in menu_path:
            backend.dialog_queue = [
                WindowInfo(
                    pid=4242,
                    handle=2015,
                    title="Confirm Save As",
                    class_name="#32770",
                    process_name="DmDesigner.exe",
                ),
            ]
            backend.active_dialog = WindowInfo(
                pid=4242,
                handle=2014,
                title="Save As",
                class_name="#32770",
                process_name="DmDesigner.exe",
            )

    backend.perform_control_action = _non_untitled_import_and_real_save  # type: ignore[method-assign]
    backend.invoke_menu = _invoke_with_save_as  # type: ignore[method-assign]
    backend.main_window.title = "Do-more Designer 2.11.2 - SampleMachine_BRX - [$Main]"

    res_ok = ctrl.import_project(str(src_txt), str(placeholder_dmd), overwrite=True)
    assert res_ok["ok"] is True
    assert res_ok["imported"] is True
    assert res_ok["saved_dmd_path"] == str(placeholder_dmd)
    assert placeholder_dmd.stat().st_size > 512
    assert any(
        a["op"] == "invoke_menu" and "Save Project As" in a["menu_path"] for a in backend.actions
    )


def test_v4_2_ignore_combobox_dropdown_open_arrows_and_click_idok_1(
    controller_and_backend: tuple[DesignerController, FakeUIABackend],
) -> None:
    """V4.2 Fix: Never click ComboBox DropDown arrows named 'Open'; resolve IDOK automation_id='1' first."""
    from domore_designer_mcp.win_uia import WindowsUIABackend

    ctrl, backend = controller_and_backend
    backend.running = True

    class _FakeRect:
        def __init__(self, left: int, top: int, right: int, bottom: int) -> None:
            self.left, self.top, self.right, self.bottom = left, top, right, bottom

        def width(self) -> int:
            return self.right - self.left

        def height(self) -> int:
            return self.bottom - self.top

    class _FakeBtn:
        def __init__(self, name: str, auto_id: str, cls: str, rect: tuple[int, int, int, int]) -> None:
            self.element_info = type(
                "E",
                (),
                {
                    "name": name,
                    "automation_id": auto_id,
                    "control_type": "Button",
                    "class_name": cls,
                },
            )()
            self._rc = _FakeRect(*rect)

        def is_visible(self) -> bool:
            return True

        def is_enabled(self) -> bool:
            return True

        def rectangle(self) -> _FakeRect:
            return self._rc

    # Exact 4 buttons captured from live 'Import Project' UIA dump on Windows 11 4K @ 250% DPI:
    dd1 = _FakeBtn("Open", "DropDown", "", (2080, 495, 2123, 540))
    dd2 = _FakeBtn("Open", "DropDown", "", (2283, 1298, 2326, 1343))
    dd3 = _FakeBtn("Open", "DropDown", "", (2283, 1368, 2326, 1411))
    real_open = _FakeBtn("Open", "1", "Button", (2413, 1293, 2601, 1351))

    class _FakeDialog:
        def descendants(self, control_type: str | None = None) -> list[_FakeBtn]:
            return [dd1, dd2, dd3, real_open]

    uia = WindowsUIABackend()
    # 1. Generic Button(name_regex='Open') MUST skip all 3 DropDown arrows and resolve real_open!
    resolved_generic = uia._resolve_control(
        _FakeDialog(),
        ControlSpec(name_regex=r"^\s*&?Open\s*$", control_type="Button"),
        timeout=0.2,
    )
    assert resolved_generic is real_open

    # 2. Explicit IDOK ControlSpec(automation_id='1', control_type='Button', class_name='Button') resolves real_open!
    resolved_idok = uia._resolve_control(
        _FakeDialog(),
        ControlSpec(automation_id="1", control_type="Button", class_name="Button"),
        timeout=0.2,
    )
    assert resolved_idok is real_open

    # 3. _try_click_file_dialog_submit MUST attempt automation_id='1' FIRST before generic label matching!
    backend.actions.clear()
    ok = ctrl._try_click_file_dialog_submit(2003, ["Open", "OK"])
    assert ok is True
    first_click = next(a for a in backend.actions if a["op"] == "control_action" and a["action"] == "click")
    assert first_click["spec"]["automation_id"] == "1"
    assert first_click["spec"]["class_name"] == "Button"


def test_v4_3_lingering_import_successful_dismissed_before_save_as(
    controller_and_backend: tuple[DesignerController, FakeUIABackend], tmp_path: Path
) -> None:
    """V4.3 Fix: Never pass 'Import Successful' (hwnd=208079222) into _complete_file_dialog() during Save As."""
    ctrl, backend = controller_and_backend
    backend.running = True
    backend.main_window.title = "Do-more Designer 2.11.2 - [UNTITLED] (Offline)"

    target_dmd = tmp_path / "SampleMachine_BRX_V43Test.dmd"
    # Simulate 'Import Successful' (hwnd=208079222) still sitting on top when _save_project_as_if_prompted runs!
    backend.active_dialog = WindowInfo(
        pid=4242,
        handle=208079222,
        title="Import Successful",
        class_name="#32770",
        process_name="DmDesigner.exe",
    )

    orig_ctrl_action = backend.perform_control_action

    def _guard_no_edit_on_import_successful(
        handle: int,
        spec: ControlSpec,
        action: str,
        value: Any = None,
        timeout: float = 5.0,
    ) -> dict[str, Any]:
        if handle == 208079222 and action == "set_text":
            raise AssertionError("Must NEVER call set_text / _complete_file_dialog on 'Import Successful'!")
        return orig_ctrl_action(handle, spec, action, value, timeout=timeout)

    backend.perform_control_action = _guard_no_edit_on_import_successful  # type: ignore[method-assign]

    saved_path, modals = ctrl._save_project_as_if_prompted(
        backend.main_window, target_dmd, overwrite=True
    )
    assert saved_path == str(target_dmd)
    assert "Import Successful" in modals
    assert "Save As" in modals
    assert target_dmd.read_bytes() == b"SAVED_DMD_BINARY"

    # Also verify _is_same_file_dialog_open immediately returns False once active_dialog is 'Import Successful'
    backend.active_dialog = WindowInfo(
        pid=4242,
        handle=208079222,
        title="Import Successful",
        class_name="#32770",
        process_name="DmDesigner.exe",
    )
    assert ctrl._is_same_file_dialog_open(2003, "Import Project") is False





