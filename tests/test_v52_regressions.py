"""V5.2 regression gate: defects found by the V5.1 zero-touch live verification pass."""

from __future__ import annotations

import socket
import struct
import threading
import time
import uuid

import pytest

from domore_designer_mcp import __version__
from domore_designer_mcp.config import ServerConfig
from domore_designer_mcp.plc_protocols import (
    SparkplugDecodeError,
    decode_sparkplug_payload,
    encode_sparkplug_payload,
    plc_mqtt_sparkplug_harness,
    resolve_sparkplug_topic,
)
from domore_designer_mcp.safety import SafetyManager


def _mqtt_filter_is_valid(flt: str) -> bool:
    levels = flt.split("/")
    for i, lvl in enumerate(levels):
        if "#" in lvl and (lvl != "#" or i != len(levels) - 1):
            return False
        if "+" in lvl and lvl != "+":
            return False
    return True


# --- Patch 1: Sparkplug B subscription filters -------------------------------------------------

@pytest.mark.parametrize(
    ("action", "group", "node", "topic", "expected"),
    [
        ("listen", "BRXGroup", "BRX1", None, "spBv1.0/BRXGroup/+/BRX1/#"),
        ("subscribe", "BRXGroup", "BRX1", None, "spBv1.0/BRXGroup/+/BRX1/#"),
        ("send_ncmd", "BRXGroup", "BRX1", None, "spBv1.0/BRXGroup/NCMD/BRX1"),
        ("listen", "BRXGroup", None, None, "spBv1.0/BRXGroup/#"),
        ("listen", None, None, None, "spBv1.0/#"),
        ("listen", "G", "N", "custom/topic/#", "custom/topic/#"),
    ],
)
def test_resolve_sparkplug_topic_never_puts_hash_mid_filter(action, group, node, topic, expected) -> None:
    flt = resolve_sparkplug_topic(action, group, node, topic)
    assert flt == expected
    assert _mqtt_filter_is_valid(flt)


def test_mqtt_harness_rejects_unknown_action_and_incomplete_ncmd() -> None:
    bad = plc_mqtt_sparkplug_harness("frobnicate", "127.0.0.1")
    assert bad["ok"] is False and "Unsupported MQTT action" in bad["error"]
    no_target = plc_mqtt_sparkplug_harness("send_ncmd", "127.0.0.1", group_id="G")
    assert no_target["ok"] is False and "node_id" in no_target["error"]


# --- Patch 6: Sparkplug B protobuf codec -------------------------------------------------------

def test_sparkplug_encode_decode_roundtrip() -> None:
    metrics = {
        "Node Control/Rebirth": True,
        "R0": 3.25,
        "D0": -42,
        "BigCount": 2**40,
        "SL0": "hello BRX",
        "Unset": None,
    }
    raw = encode_sparkplug_payload(metrics, seq=257, timestamp_ms=1_766_000_000_000)
    dec = decode_sparkplug_payload(raw)
    assert dec["timestamp"] == 1_766_000_000_000
    assert dec["seq"] == 1  # Sparkplug seq wraps at 256
    by_name = {m["name"]: m for m in dec["metrics"]}
    assert by_name["Node Control/Rebirth"]["value"] is True
    assert by_name["Node Control/Rebirth"]["datatype_name"] == "Boolean"
    assert by_name["R0"]["value"] == pytest.approx(3.25)
    assert by_name["D0"]["value"] == -42
    assert by_name["D0"]["datatype_name"] == "Int32"
    assert by_name["BigCount"]["value"] == 2**40
    assert by_name["SL0"]["value"] == "hello BRX"
    assert by_name["Unset"]["is_null"] is True and by_name["Unset"]["value"] is None


def test_sparkplug_decoder_handles_tahu_float_and_rejects_json() -> None:
    # Hand-built Tahu Payload: timestamp=1, metric{name="T", datatype=Float(9), float_value=1.5}, seq=7
    metric = b"\x0a\x01T" + b"\x20\x09" + b"\x65" + struct.pack("<f", 1.5)
    raw = b"\x08\x01" + b"\x12" + bytes([len(metric)]) + metric + b"\x18\x07"
    dec = decode_sparkplug_payload(raw)
    assert dec["seq"] == 7
    assert dec["metrics"][0]["value"] == pytest.approx(1.5)
    with pytest.raises(SparkplugDecodeError):
        decode_sparkplug_payload(b'{"metrics":[{"name":"R0","value":1.0}]}')


# --- Patch 2: simulator detection for URL / host:port targets ---------------------------------

@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("opc.tcp://127.0.0.1:4840/brx/", True),
        ("opc.tcp://localhost:4840", True),
        ("opc.tcp://[::1]:4840", True),
        ("localhost:502", True),
        ("127.0.0.1", True),
        ("MySim", True),
        ("opc.tcp://192.168.1.100:4840", False),
        ("192.168.1.100:502", False),
        ("ShopFloorBRX", False),
        ("opc.tcp://localhost.evil.example:4840", False),
    ],
)
def test_is_simulator_target_parses_urls(target: str, expected: bool) -> None:
    assert SafetyManager(ServerConfig()).is_simulator_target(target) is expected


# --- Patch 3: unknown actions are rejected (no silent fallback) -------------------------------

def test_server_tools_reject_unknown_actions() -> None:
    from domore_designer_mcp import server

    cases = [
        server.dmd_search_replace_and_xref(action="serach", element_or_instruction="Y4"),
        server.dmd_monitor_and_autotune_pid(action="tune_everything"),
        server.dmd_read_protocol_and_scanner_monitors(monitor="profinet"),
    ]
    for res in cases:
        assert res["ok"] is False
        assert "Unsupported" in res["error"]


def test_controller_rejects_unknown_actions_and_accepts_sim_aliases(tmp_path) -> None:
    from domore_designer_mcp.dmd_controller import DoMoreController

    ctrl = DoMoreController(ServerConfig(), SafetyManager(ServerConfig()))
    tdo = ctrl.configure_tdo_and_camming("bogus_table", "T1")
    assert tdo["ok"] is False and "Unsupported table_type" in tdo["error"]

    sim_bad = ctrl.control_simulator("explode")
    assert sim_bad["ok"] is False and "Unknown simulator action" in sim_bad["error"]

    # Patch 4: documented "snapshot"/"restore" aliases must route to snapshot_state/restore_state
    snap = ctrl.control_simulator("snapshot")
    assert "Unknown simulator action" not in str(snap.get("error"))
    assert snap["error"] == "state_file path required"
    rest = ctrl.control_simulator("restore", state_file=str(tmp_path / "missing.STATE"))
    assert "Unknown simulator action" not in str(rest.get("error"))


# --- Patch 5: serverInfo.version ---------------------------------------------------------------

def test_server_info_reports_package_version() -> None:
    from domore_designer_mcp.server import mcp

    opts = mcp._mcp_server.create_initialization_options()
    assert opts.server_version == __version__
    assert opts.server_name == "domore-designer-brx"


# --- Live MQTT broker round-trip (skipped when no broker on 127.0.0.1:1883) --------------------

def _broker_up() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", 1883), timeout=0.5):
            return True
    except OSError:
        return False


@pytest.mark.skipif(not _broker_up(), reason="No MQTT broker on 127.0.0.1:1883")
def test_live_listen_group_node_decodes_protobuf_ncmd() -> None:
    group, node = f"G{uuid.uuid4().hex[:6]}", "BRX1"
    result: dict = {}

    def _listen() -> None:
        result.update(plc_mqtt_sparkplug_harness("listen", "127.0.0.1", group_id=group, node_id=node, listen_seconds=2.0))

    t = threading.Thread(target=_listen)
    t.start()
    time.sleep(0.7)
    pub = plc_mqtt_sparkplug_harness("send_ncmd", "127.0.0.1", group_id=group, node_id=node, payload={"C0": True, "R0": 1.5})
    t.join(timeout=10)
    assert pub["ok"] is True, pub
    assert pub["messages"][0]["encoding"] == "sparkplug_b_protobuf"
    assert result["ok"] is True, result
    assert result["subscription"] == f"spBv1.0/{group}/+/{node}/#"
    assert any(m["topic"] == f"spBv1.0/{group}/NCMD/{node}" for m in result["messages"])
    names = {m["name"]: m["value"] for d in result["decoded_metrics"] for m in d["metrics"]}
    assert names == {"C0": True, "R0": pytest.approx(1.5)}
