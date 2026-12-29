"""Unit & local-server integration tests for Patch 2 (Dynamic PLC Target Safety) and Patch 7A (asyncua OPC UA Client)."""

from __future__ import annotations

import socket

import pytest
from asyncua import Server, ua

from domore_designer_mcp.dmd_controller import DoMoreController
from domore_designer_mcp.plc_protocols import plc_opcua_client
from domore_designer_mcp.safety import SafetyManager, SafetyViolationError
from domore_designer_mcp.win_uia import MockUIABackend


def test_dynamic_plc_target_safety_interlock() -> None:
    mock_ui = MockUIABackend()
    safety = SafetyManager()
    safety.require_live_confirmation = True
    safety.read_only_mode = False
    ctrl = DoMoreController(safety=safety, backend=mock_ui)

    # 1. Default offline state -> resolve_active_plc_target() == "BRX_PLC" -> blocks confirm_live_plc=False
    mock_ui.status_bar_items = ["Offline"]
    assert ctrl.resolve_active_plc_target() == "BRX_PLC"
    with pytest.raises(SafetyViolationError):
        ctrl.download_to_plc(confirm_live_plc=False)
    with pytest.raises(SafetyViolationError):
        ctrl.set_plc_mode_and_clock(mode="RUN", confirm_live_plc=False)
    with pytest.raises(SafetyViolationError):
        ctrl.clear_or_reinit_plc("clear_memory", confirm_live_plc=False)
    with pytest.raises(SafetyViolationError):
        ctrl.control_scan_execution("pause", confirm_live_plc=False)
    with pytest.raises(SafetyViolationError):
        ctrl.control_blocks_and_stages_online("suspend", block_name="AuxProg", confirm_live_plc=False)
    with pytest.raises(SafetyViolationError):
        ctrl.manage_io_and_element_forces("delete_all", confirm_live_plc=False)

    # 2. Online connected to physical BRX link -> blocks confirm_live_plc=False, allows confirm_live_plc=True
    mock_ui.status_bar_items = ["ONLINE_SESSION", "ShopFloorBRX", "RUN"]
    ctrl._active_comm_link = "ShopFloorBRX"
    assert ctrl.resolve_active_plc_target() == "ShopFloorBRX"
    with pytest.raises(SafetyViolationError):
        ctrl.download_to_plc(confirm_live_plc=False)
    ok_confirmed = ctrl.download_to_plc(confirm_live_plc=True)
    assert ok_confirmed["ok"] is True

    # 3. Online connected to MySim -> resolve_active_plc_target() == "MySim" -> allows confirm_live_plc=False!
    mock_ui.status_bar_items = ["ONLINE_SESSION", "MySim", "RUN"]
    ctrl._active_comm_link = "MySim"
    assert ctrl.resolve_active_plc_target() == "MySim"
    assert ctrl.download_to_plc(confirm_live_plc=False)["ok"] is True
    assert ctrl.set_plc_mode_and_clock(mode="RUN", confirm_live_plc=False)["ok"] is True
    assert ctrl.clear_or_reinit_plc("clear_memory", confirm_live_plc=False)["ok"] is True
    assert ctrl.control_scan_execution("pause", confirm_live_plc=False)["ok"] is True
    assert ctrl.control_blocks_and_stages_online("suspend", block_name="AuxProg", confirm_live_plc=False)["ok"] is True
    assert ctrl.manage_io_and_element_forces("delete_all", confirm_live_plc=False)["ok"] is True


@pytest.mark.asyncio
async def test_opcua_client_local_server_e2e() -> None:
    # Pick an available ephemeral localhost TCP port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    endpoint = f"opc.tcp://127.0.0.1:{port}/freeopcua/server/"
    server = Server()
    await server.init()
    server.set_endpoint(endpoint)
    idx = await server.register_namespace("http://automationdirect.com/brx/opcua")
    brx_obj = await server.nodes.objects.add_object(idx, "BRX_PLC")
    temp_var = await brx_obj.add_variable(idx, "Setpoint", 125.0, ua.VariantType.Float)
    cnt_var = await brx_obj.add_variable(idx, "BatchCount", 10, ua.VariantType.Int32)
    await temp_var.set_writable()
    await cnt_var.set_writable()

    temp_nid = temp_var.nodeid.to_string()
    cnt_nid = cnt_var.nodeid.to_string()

    async with server:
        # 1. get_endpoints
        eps = await plc_opcua_client("get_endpoints", endpoint)
        assert eps["ok"] is True
        assert len(eps["endpoints"]) >= 1

        # 2. browse
        br = await plc_opcua_client("browse", endpoint)
        assert br["ok"] is True
        assert any(n["browse_name"] == "BRX_PLC" for n in br["nodes"])

        # 3. read string NodeIds (asyncua 3.x ua.NodeId.from_string)
        rd = await plc_opcua_client("read", endpoint, node_ids=[temp_nid, cnt_nid])
        assert rd["ok"] is True, f"OPC UA read failed: {rd}"
        assert abs(rd["values"][temp_nid] - 125.0) < 1e-3
        assert rd["values"][cnt_nid] == 10

        # 4. write Float & Int32 via ua.DataValue(ua.Variant(..., vtype))
        wr_f = await plc_opcua_client("write", endpoint, node_ids=[temp_nid], value=375.5, confirm_live_plc=True)
        assert wr_f["ok"] is True, f"OPC UA float write failed: {wr_f}"
        assert abs(wr_f["values"][temp_nid] - 375.5) < 1e-3

        wr_i = await plc_opcua_client("write", endpoint, node_ids=[cnt_nid], value=99, confirm_live_plc=True)
        assert wr_i["ok"] is True, f"OPC UA int32 write failed: {wr_i}"
        assert wr_i["values"][cnt_nid] == 99

        # 5. read back after write
        rd2 = await plc_opcua_client("read", endpoint, node_ids=[temp_nid, cnt_nid])
        assert rd2["ok"] is True
        assert abs(rd2["values"][temp_nid] - 375.5) < 1e-3
        assert rd2["values"][cnt_nid] == 99
