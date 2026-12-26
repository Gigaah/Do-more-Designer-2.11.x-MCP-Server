"""End-to-end tests for BRX REST API, pure-Python Modbus TCP, DMLogger UDP, and network probe."""

from __future__ import annotations

import ipaddress
import json
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from domore_designer_mcp.plc_comm import (
    BrxRestClient,
    DmLoggerListener,
    ModbusError,
    ModbusTcpClient,
    decode_packed_ipv4,
    parse_domore_modbus_address,
    probe_brx_network,
)


class _MockBrxRestServer:
    """Local HTTP server mimicking a BRX PLC's /data/json REST API."""

    def __init__(self, store: dict[str, Any]) -> None:
        self.store = store
        self.requests_seen: list[str] = []

        parent = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parent.requests_seen.append(self.path)
                parsed = urlparse(self.path)
                if parsed.path != "/data/json":
                    self.send_response(404)
                    self.end_headers()
                    return
                params = parse_qs(parsed.query)
                payload: dict[str, Any] = {}
                for k, vals in params.items():
                    elem = vals[0]
                    payload[k] = parent.store.get(elem, 0)
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> _MockBrxRestServer:
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class _MockModbusTcpServer:
    """Minimal Modbus TCP server supporting FC1/2/3/4/5/6/15/16 for testing."""

    def __init__(self) -> None:
        self.coils: dict[int, bool] = {0: True, 1: False, 2: True, 3: True}
        self.discrete_inputs: dict[int, bool] = {0: False, 1: True, 2: True}
        self.holding_regs: dict[int, int] = {0: 1234, 1: 65531, 2: 0, 3: 0, 4: 0, 5: 0}
        self.input_regs: dict[int, int] = {0: 4200, 1: 8192}
        self._stop = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(5)
        self._sock.settimeout(0.2)
        self.port = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(1.0)
                try:
                    mbap = conn.recv(7)
                    if len(mbap) < 7:
                        continue
                    tx_id, proto, length, unit = struct.unpack(">HHHB", mbap)
                    pdu = conn.recv(length - 1)
                    resp_pdu = self._handle_pdu(pdu)
                    resp_mbap = struct.pack(">HHHB", tx_id, proto, len(resp_pdu) + 1, unit)
                    conn.sendall(resp_mbap + resp_pdu)
                except OSError:
                    continue

    def _handle_pdu(self, pdu: bytes) -> bytes:
        fc = pdu[0]
        if fc in (1, 2):
            addr, count = struct.unpack(">HH", pdu[1:5])
            if addr >= 1000:
                return struct.pack(">BB", fc | 0x80, 2)  # Illegal Data Address
            src = self.coils if fc == 1 else self.discrete_inputs
            nbytes = (count + 7) // 8
            buf = bytearray(nbytes)
            for i in range(count):
                if src.get(addr + i, False):
                    buf[i // 8] |= 1 << (i % 8)
            return struct.pack(">BB", fc, nbytes) + bytes(buf)
        if fc in (3, 4):
            addr, count = struct.unpack(">HH", pdu[1:5])
            if addr >= 1000:
                return struct.pack(">BB", fc | 0x80, 2)
            src = self.holding_regs if fc == 3 else self.input_regs
            vals = [src.get(addr + i, 0) & 0xFFFF for i in range(count)]
            return struct.pack(">BB", fc, count * 2) + struct.pack(f">{count}H", *vals)
        if fc == 5:
            addr, raw = struct.unpack(">HH", pdu[1:5])
            self.coils[addr] = raw == 0xFF00
            return pdu[:5]
        if fc == 6:
            addr, val = struct.unpack(">HH", pdu[1:5])
            self.holding_regs[addr] = val
            return pdu[:5]
        if fc == 15:
            addr, count, _nbytes = struct.unpack(">HHB", pdu[1:6])
            packed = pdu[6:]
            for i in range(count):
                self.coils[addr + i] = bool((packed[i // 8] >> (i % 8)) & 1)
            return struct.pack(">BHH", fc, addr, count)
        if fc == 16:
            addr, count, _nbytes = struct.unpack(">HHB", pdu[1:6])
            vals = struct.unpack(f">{count}H", pdu[6 : 6 + count * 2])
            for i, v in enumerate(vals):
                self.holding_regs[addr + i] = v
            return struct.pack(">BHH", fc, addr, count)
        return struct.pack(">BB", fc | 0x80, 1)

    def __enter__(self) -> _MockModbusTcpServer:
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2.0)


def test_brx_rest_read_and_diagnostics() -> None:
    packed_ip = int(ipaddress.IPv4Address("192.168.1.100"))
    packed_mask = int(ipaddress.IPv4Address("255.255.255.0"))
    packed_gw = int(ipaddress.IPv4Address("192.168.1.1"))
    assert decode_packed_ipv4(packed_ip) == "192.168.1.100"

    store = {
        "DST0": 98765,
        "DST1": 450,
        "DST2": 320,
        "DST3": 980,
        "DST4": 445,
        "DST10": 3,  # RUN
        "DST11": 1,  # TERM
        "DST18": packed_ip,
        "DST19": packed_mask,
        "DST20": packed_gw,
        "DST21": 1700000000,
        "DST22": 1699971200,
        "DST23": 200,
        "DST28": 0,
        "DST30": 42,
        "DST31": 120,
        "DST52": 7,  # BRX-DM1E
        "DST53": 18,
        "ST152": 0,
        "ST153": 1,
        "ST128": 0,
        "ST129": 0,
        "ST130": 0,
        "SDT0,S": "2026-12-25 04:30:00",
        "X0,4": [1, 0, 1, 0],
    }

    with _MockBrxRestServer(store) as srv:
        client = BrxRestClient("127.0.0.1", port=srv.port)
        raw = client.read({"inputs": "X0,4"})
        assert raw["status_code"] == 200
        assert raw["values"]["inputs"] == [1, 0, 1, 0]

        diag = client.get_diagnostics()
        assert diag["plc_type"] == "BRX-DM1E (BRX Ethernet)"
        assert diag["plc_mode"] == "RUN"
        assert diag["network"]["ip_address"] == "192.168.1.100"
        assert diag["network"]["subnet_mask"] == "255.255.255.0"
        assert diag["network"]["gateway"] == "192.168.1.1"
        assert diag["health_flags"]["battery_low"] is True
        assert diag["health_flags"]["io_error"] is False
        assert diag["recent_errors"] == [{"slot": 0, "error_code": 42, "address": 120}]


def test_modbus_address_validation() -> None:
    assert parse_domore_modbus_address("MHR1") == ("MHR", 1, 0)
    assert parse_domore_modbus_address("mc10") == ("MC", 10, 9)
    with pytest.raises(ValueError, match="index 0"):
        parse_domore_modbus_address("MHR0")
    assert parse_domore_modbus_address("MHR0", allow_zero_based=True) == ("MHR", 0, 0)


def test_modbus_tcp_read_write_all_types_and_exceptions() -> None:
    with _MockModbusTcpServer() as srv:
        client = ModbusTcpClient("127.0.0.1", port=srv.port)

        # FC1 coils (MC1..MC4 -> wire 0..3)
        c_res = client.read_domore("MC1", count=4)
        assert c_res["values"] == [True, False, True, True]

        # FC2 discrete inputs (MI1..MI3)
        mi_res = client.read_domore("MI1", count=3)
        assert mi_res["values"] == [False, True, True]

        # FC3 signed/unsigned 16-bit holding registers (MHR1=1234, MHR2=65531 == -5)
        hr_signed = client.read_domore("MHR1", count=2, data_type="int16")
        assert hr_signed["values"] == [1234, -5]
        hr_unsigned = client.read_domore("MHR1", count=2, data_type="uint16")
        assert hr_unsigned["values"] == [1234, 65531]

        # FC4 input registers (MIR1..MIR2)
        ir_res = client.read_domore("MIR1", count=2, data_type="uint16")
        assert ir_res["values"] == [4200, 8192]

        # FC5 single coil write + FC15 multi-coil write
        client.write_domore("MC2", [True])
        assert client.read_domore("MC2", count=1)["values"] == [True]
        client.write_domore("MC1", [False, True, False, True])
        assert client.read_domore("MC1", count=4)["values"] == [False, True, False, True]

        # FC6 single register + FC16 float32 (little & big word order) + int32
        client.write_domore("MHR1", [-42], data_type="int16")
        assert client.read_domore("MHR1", count=1, data_type="int16")["values"] == [-42]

        client.write_domore("MHR3", [123.75], data_type="float32", word_order="little")
        f_little = client.read_domore("MHR3", count=1, data_type="float32", word_order="little")
        assert f_little["values"][0] == pytest.approx(123.75, rel=1e-5)

        client.write_domore("MHR5", [-987654], data_type="int32", word_order="big")
        i_big = client.read_domore("MHR5", count=1, data_type="int32", word_order="big")
        assert i_big["values"] == [-987654]

        # Read-only blocks MI / MIR reject writes
        with pytest.raises(ModbusError, match="read-only"):
            client.write_domore("MI1", [True])
        with pytest.raises(ModbusError, match="read-only"):
            client.write_domore("MIR1", [10])

        # Modbus exception 0x02 Illegal Data Address properly decoded
        with pytest.raises(ModbusError, match="Illegal Data Address"):
            client.read_domore("MHR2000", count=1)


def test_dmlogger_udp_listener_live_capture() -> None:
    listener = DmLoggerListener()
    info = listener.start(host="127.0.0.1", port=0)
    assert info["status"] == "started"
    bound_port = info["port"]
    assert bound_port > 0
    try:
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sender.sendto(b"BRX Cycle Start #1\r\n", ("127.0.0.1", bound_port))
            sender.sendto(b"BRX Pressure=42.5 PSI\x00", ("127.0.0.1", bound_port))
        finally:
            sender.close()

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            res = listener.read_messages(limit=10)
            if res["total_buffered"] >= 2:
                break
            time.sleep(0.05)

        msgs = listener.read_messages(limit=10, source_ip="127.0.0.1")
        assert msgs["running"] is True
        assert [m["text"] for m in msgs["messages"]] == [
            "BRX Cycle Start #1",
            "BRX Pressure=42.5 PSI",
        ]

        # Clear works
        listener.read_messages(clear=True)
        assert listener.read_messages()["total_buffered"] == 0
    finally:
        stopped = listener.stop()
        assert stopped["status"] == "stopped"
        assert listener.is_running is False


def test_probe_brx_network_with_mock_services() -> None:
    with (
        _MockBrxRestServer({"DST10": 3, "DST52": 7}) as rest_srv,
        _MockModbusTcpServer() as mb_srv,
    ):
        probe = probe_brx_network(
            "127.0.0.1",
            rest_port=rest_srv.port,
            modbus_port=mb_srv.port,
            opcua_port=1,  # closed port
            timeout=0.5,
        )
        assert probe["services"]["http_rest"]["open"] is True
        assert probe["services"]["http_rest"]["rest_api_verified"] is True
        assert probe["services"]["http_rest"]["sample"] == {"plc_mode": 3, "plc_type": 7}
        assert probe["services"]["modbus_tcp"]["open"] is True
        assert probe["services"]["opc_ua_2_11"]["open"] is False
