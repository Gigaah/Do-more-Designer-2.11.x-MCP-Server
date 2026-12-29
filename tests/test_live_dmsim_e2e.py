"""Phase 6 Gate: Live Windows 11 4K 250%-HiDPI End-to-End Acceptance Suite against DmDesigner.exe & DmSim.exe."""

from __future__ import annotations

import socket
import time
from pathlib import Path

from domore_designer_mcp.dmd_controller import DoMoreController
from domore_designer_mcp.dmd_export_ast import patch_project_export
from domore_designer_mcp.dmd_validator import validate_mnemonics
from domore_designer_mcp.plc_protocols import (
    SocketHarnessRegistry,
    plc_modbus_client,
    plc_probe_and_diagnostics,
)

BASE_EXPORT = Path(r"C:\Users\Public\Documents\Do-more\Designer2_11\Projects\test_EXPORT_DMD.txt")


def test_live_dmsim_and_loopback_e2e(tmp_path: Path) -> None:
    """Verify Plane 1 synthesis, DmSim launch, Plane 4 Modbus/DmLogger/loopback, and zero modal leaks."""
    assert BASE_EXPORT.is_file(), f"Missing base export: {BASE_EXPORT}"

    # 1. Plane 1: Synthesize $Main + custom $PRGRM + $TSK + UDT + ELEMENT_DOC IIoT flags & validate
    out_txt = tmp_path / "e2e_sim_project.txt"
    patched = patch_project_export(
        str(BASE_EXPORT),
        str(out_txt),
        add_or_replace_blocks={
            "$Main": {
                "block_type": "PROGRAM",
                "rungs": [
                    {"comment": "E2E Modbus & PID test rung", "instructions": ["STR\tMC1", "OUT\tC0"]},
                ],
            },
            "AuxProg": {
                "block_type": "PROGRAM",
                "rungs": [{"comment": "Custom Program block", "instructions": ["STR\tC0", "NOT", "OUT\tC1"]}],
            },
            "ScanTask": {
                "block_type": "TASK",
                "rungs": [{"comment": "Custom Task block", "instructions": ["STR\tC1", "OUT\tC2"]}],
            },
        },
        add_udts=[{"name": "E2E_UDT", "fields": [{"name": "Setpoint", "data_type": "REAL", "count": 1}]}],
        upsert_element_docs=[
            {
                "element": "C0",
                "nickname": "E2E_Coil",
                "flags": "FLAGS = REST_READONLY SPARK_READONLY OPCUA_READWRITE",
                "description": "Live E2E IIoT test bit",
            }
        ],
    )
    assert patched["ok"] is True
    assert patched["preserved_sys_config"] is True
    val = validate_mnemonics(str(out_txt), is_file_path=True)
    assert val["ok"] is True, f"Validation failed: {val['errors']}"

    # 2. Plane 4: Verify DmLogger UDP & loopback echo harnesses
    reg = SocketHarnessRegistry()
    dl = reg.control("dmlogger", "start", port=0, bind_ip="127.0.0.1")
    assert dl["ok"] is True and dl["running"] is True
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.sendto(b"BRX E2E Test Message", ("127.0.0.1", dl["port"]))
    time.sleep(0.15)
    msgs = reg.control("dmlogger", "read_messages")
    assert any("BRX E2E Test Message" in m["text"] for m in msgs["messages"])
    reg.control("dmlogger", "stop")

    # 3. Plane 4: Launch DmSim.exe in TERM mode, probe & test Modbus TCP write/read round-trip on MHR1 & MC1
    ctrl = DoMoreController()
    sim_started_by_test = not bool(ctrl.backend.find_windows(process_name="DmSim.exe"))
    sim = ctrl.control_simulator("launch", keyswitch="TERM")
    assert sim["ok"] is True
    try:
        time.sleep(1.0)
        probe = plc_probe_and_diagnostics("127.0.0.1", timeout_s=1.5)
        assert probe["reachable_ports"]["modbus_tcp"] is True

        wr_mhr = plc_modbus_client("write", host="127.0.0.1", area="MHR", address=1, values=[1234], safety=ctrl.safety)
        assert wr_mhr["ok"] is True
        rd_mhr = plc_modbus_client("read", host="127.0.0.1", area="MHR", address=1, count=1)
        assert rd_mhr["ok"] is True and rd_mhr["values"] == [1234]

        wr_mc = plc_modbus_client("write", host="127.0.0.1", area="MC", address=1, values=[True], safety=ctrl.safety)
        assert wr_mc["ok"] is True
        rd_mc = plc_modbus_client("read", host="127.0.0.1", area="MC", address=1, count=1)
        assert rd_mc["ok"] is True and rd_mc["values"] == [True]

        # 4. Verify DmDesigner.exe (if running) has zero modal leaks
        win = ctrl.find_designer_window()
        if win is not None:
            assert ctrl.backend.is_window_enabled(win.handle) is True
    finally:
        if sim_started_by_test:
            ctrl.control_simulator("stop")
