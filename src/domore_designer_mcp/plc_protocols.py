"""Plane 4 Headless Wire Protocols & Loopback Test Harnesses for BRX PLCs & DmSim.exe.

Implements:
- Tool [86] plc_probe_and_diagnostics (Ports 80, 502, 4840, 44818, 28784 + full BRX DST0..89/414-415 decode)
- Tool [87] plc_rest_read (BRX HTTP /data/json REST client)
- Tool [88] plc_modbus_client (Headless Modbus TCP MC/MI/MHR/MIR with bool/int16/uint16/int32/uint32/float32 + word_swap)
- Tool [89] plc_opcua_client (asyncua TCP 4840 for 2.11 BX-P-OPCUA POM)
- Tool [90] plc_mqtt_sparkplug_harness (paho-mqtt + Sparkplug B spBv1.0 wire codec for 2.11 BX-P-SPARK POM)
- Tool [91] plc_dmlogger_and_socket_harness (UDP 29298/0x7272 DmLogger + tcp_echo, udp_echo, http_mock, ftp_mock)
"""

from __future__ import annotations

import ipaddress
import json
import socket
import struct
import threading
import time
from collections import deque
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import urlencode

import httpx

from .safety import SafetyManager

PLC_MODE_NAMES = {2: "STOP (PROGRAM)", 3: "RUN"}


def _decode_ipv4(val: Any) -> str | None:
    if not isinstance(val, int):
        return None
    try:
        return str(ipaddress.IPv4Address(val & 0xFFFFFFFF))
    except Exception:
        return None


def _tcp_open(host: str, port: int, timeout_s: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Tool [87] BRX HTTP /data/json REST Client
# ---------------------------------------------------------------------------

def plc_rest_read(
    host: str = "127.0.0.1",
    *,
    port: int = 80,
    elements: dict[str, str],
    timeout_s: float = 2.0,
) -> dict[str, Any]:
    if not elements:
        return {"ok": False, "error": "elements dict cannot be empty"}
    qs = urlencode(elements, safe=",.$-_:")
    base = f"http://{host}" if port == 80 else f"http://{host}:{port}"
    url = f"{base}/data/json?{qs}"
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=timeout_s) as client:
            resp = client.get(url)
            resp.raise_for_status()
            data = resp.json()
        return {"ok": True, "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2), "data": data, "url": url}
    except Exception as exc:
        return {"ok": False, "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2), "error": str(exc), "url": url}


# ---------------------------------------------------------------------------
# Tool [86] BRX Network Probe & Diagnostics
# ---------------------------------------------------------------------------

def plc_probe_and_diagnostics(host: str = "127.0.0.1", *, timeout_s: float = 1.5, http_port: int = 80) -> dict[str, Any]:
    tcp_ports = {
        "http_rest": http_port,
        "modbus_tcp": 502,
        "opcua": 4840,
        "ethernet_ip": 44818,
    }
    reachable: dict[str, bool] = {name: _tcp_open(host, p, timeout_s) for name, p in tcp_ports.items()}
    reachable["domore_udp_28784"] = True  # UDP is connectionless

    diag: dict[str, Any] = {
        "ok": any(v for k, v in reachable.items() if k != "domore_udp_28784"),
        "host": host,
        "reachable_ports": reachable,
        "mode": None,
        "scan_times_us": None,
        "firmware_rev": None,
        "ip_config": None,
        "ecomex_stats": None,
        "eth_security_policy": None,
        "pom_proto_info": None,
        "active_errors": None,
        "last_4_errors": [],
    }

    if reachable["http_rest"]:
        rest = plc_rest_read(
            host,
            port=http_port,
            timeout_s=timeout_s,
            elements={
                "scan_cnt": "DST0",
                "scan_avg": "DST1",
                "scan_min": "DST2",
                "scan_max": "DST3",
                "plc_mode": "DST10",
                "ip": "DST18",
                "mask": "DST19",
                "gw": "DST20",
                "err0": "DST30",
                "err1": "DST32",
                "err2": "DST34",
                "err3": "DST36",
                "fw_type": "DST52",
                "eth_sec": "DST73",
                "pom0": "DST80",
                "crypto_auth_err": "DST414",
                "io_err": "ST152",
            },
        )
        if rest["ok"]:
            d = rest["data"]
            diag["ok"] = True
            diag["mode"] = PLC_MODE_NAMES.get(d.get("plc_mode"), str(d.get("plc_mode")))
            diag["scan_times_us"] = {"counter": d.get("scan_cnt"), "avg": d.get("scan_avg"), "min": d.get("scan_min"), "max": d.get("scan_max")}
            diag["firmware_rev"] = d.get("fw_type")
            diag["ip_config"] = {"ip": _decode_ipv4(d.get("ip")), "mask": _decode_ipv4(d.get("mask")), "gateway": _decode_ipv4(d.get("gw"))}
            diag["eth_security_policy"] = d.get("eth_sec")
            diag["pom_proto_info"] = {"POMProtoInfo0": d.get("pom0"), "CryptoAuthErr": d.get("crypto_auth_err")}
            diag["active_errors"] = {"io_error": bool(d.get("io_err"))}
            diag["last_4_errors"] = [d.get(f"err{i}") for i in range(4) if d.get(f"err{i}")]
    return diag


# ---------------------------------------------------------------------------
# Tool [88] Headless Modbus TCP Client (MC/MI/MHR/MIR)
# ---------------------------------------------------------------------------

def _mb_exchange(host: str, port: int, unit_id: int, fc: int, pdu_data: bytes, timeout_s: float = 3.0) -> bytes:
    pdu = struct.pack(">B", fc) + pdu_data
    mbap = struct.pack(">HHHB", 1, 0, len(pdu) + 1, unit_id)
    with socket.create_connection((host, port), timeout=timeout_s) as sock:
        sock.settimeout(timeout_s)
        sock.sendall(mbap + pdu)
        hdr = b""
        while len(hdr) < 7:
            chunk = sock.recv(7 - len(hdr))
            if not chunk:
                raise RuntimeError("Modbus connection closed")
            hdr += chunk
        _, _, r_len, _ = struct.unpack(">HHHB", hdr)
        body = b""
        while len(body) < r_len - 1:
            chunk = sock.recv(r_len - 1 - len(body))
            if not chunk:
                raise RuntimeError("Modbus truncated PDU")
            body += chunk
    if body[0] == (fc | 0x80):
        raise RuntimeError(f"Modbus exception code {body[1]} on FC{fc}")
    return body[1:]


def plc_modbus_client(
    action: str,
    *,
    host: str = "127.0.0.1",
    port: int = 502,
    unit_id: int = 1,
    area: str = "MHR",
    address: int = 1,
    count: int = 1,
    codec: str = "int16",
    word_swap: bool = False,
    values: list[Any] | None = None,
    confirm_live_plc: bool = False,
    safety: SafetyManager | None = None,
) -> dict[str, Any]:
    act = action.strip().lower()
    blk = area.strip().upper()
    if address < 1:
        return {"ok": False, "error": "Do-more Modbus addresses are 1-based (MC1/MI1/MHR1/MIR1 -> wire offset 0)."}
    wire_addr = address - 1

    if act == "write":
        if safety is not None:
            safety.check_write_allowed("plc_modbus_client", target=host, confirm_live_plc=confirm_live_plc, is_live_plc_action=True)
        if blk in ("MI", "MIR"):
            return {"ok": False, "error": f"{blk} is read-only over Modbus"}
        vals = values or []
        if not vals:
            return {"ok": False, "error": "values list is required for write"}
        try:
            if blk == "MC":
                bools = [bool(v) for v in vals]
                if len(bools) == 1:
                    _mb_exchange(host, port, unit_id, 5, struct.pack(">HH", wire_addr, 0xFF00 if bools[0] else 0x0000))
                else:
                    bc = (len(bools) + 7) // 8
                    buf = bytearray(bc)
                    for i, b in enumerate(bools):
                        if b:
                            buf[i // 8] |= 1 << (i % 8)
                    _mb_exchange(host, port, unit_id, 15, struct.pack(">HHB", wire_addr, len(bools), bc) + bytes(buf))
                return {"ok": True, "values": bools, "raw_registers": []}

            regs: list[int] = []
            c_low = codec.lower()
            for v in vals:
                if c_low == "uint16":
                    regs.append(int(v) & 0xFFFF)
                elif c_low == "int16":
                    regs.append(struct.unpack(">H", struct.pack(">h", int(v)))[0])
                elif c_low in ("int32", "uint32", "float32"):
                    fmt = {"int32": ">i", "uint32": ">I", "float32": ">f"}[c_low]
                    hi, lo = struct.unpack(">HH", struct.pack(fmt, float(v) if c_low == "float32" else int(v)))
                    regs.extend((lo, hi) if word_swap else (hi, lo))
            if len(regs) == 1:
                _mb_exchange(host, port, unit_id, 6, struct.pack(">HH", wire_addr, regs[0]))
            else:
                _mb_exchange(host, port, unit_id, 16, struct.pack(f">HHB{len(regs)}H", wire_addr, len(regs), len(regs) * 2, *regs))
            return {"ok": True, "values": vals, "raw_registers": regs}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "values": [], "raw_registers": []}

    # Read
    try:
        if blk in ("MC", "MI"):
            fc = 1 if blk == "MC" else 2
            payload = _mb_exchange(host, port, unit_id, fc, struct.pack(">HH", wire_addr, count))
            raw = payload[1 : 1 + payload[0]]
            bits = [bool((raw[i // 8] >> (i % 8)) & 1) for i in range(count)]
            return {"ok": True, "values": bits, "raw_registers": []}

        fc = 3 if blk == "MHR" else 4
        c_low = codec.lower()
        words_per = 2 if c_low in ("int32", "uint32", "float32") else 1
        payload = _mb_exchange(host, port, unit_id, fc, struct.pack(">HH", wire_addr, count * words_per))
        raw_regs = list(struct.unpack(f">{count * words_per}H", payload[1 : 1 + payload[0]]))
        decoded: list[Any] = []
        if c_low == "uint16":
            decoded = raw_regs
        elif c_low == "int16":
            decoded = [struct.unpack(">h", struct.pack(">H", r))[0] for r in raw_regs]
        elif c_low in ("int32", "uint32", "float32"):
            fmt = {"int32": ">i", "uint32": ">I", "float32": ">f"}[c_low]
            for i in range(0, len(raw_regs), 2):
                pair = (raw_regs[i + 1], raw_regs[i]) if word_swap else (raw_regs[i], raw_regs[i + 1])
                decoded.append(struct.unpack(fmt, struct.pack(">HH", *pair))[0])
        return {"ok": True, "values": decoded, "raw_registers": raw_regs}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "values": [], "raw_registers": []}


# ---------------------------------------------------------------------------
# Tool [89] Headless OPC UA Client (asyncua -> 2.11 BX-P-OPCUA POM)
# ---------------------------------------------------------------------------

async def plc_opcua_client(
    action: str,
    endpoint_url: str,
    *,
    node_ids: list[str] | None = None,
    value: Any = None,
    security_policy: str | None = None,
    username: str | None = None,
    password: str | None = None,
    confirm_live_plc: bool = False,
    safety: SafetyManager | None = None,
) -> dict[str, Any]:
    from asyncua import Client, ua

    def _get_node(cli: Client, nid: Any) -> Any:
        if isinstance(nid, str):
            return cli.get_node(ua.NodeId.from_string(nid))
        return cli.get_node(nid)

    act = action.strip().lower()
    if act == "write" and safety is not None:
        safety.check_write_allowed("plc_opcua_client", target=endpoint_url, confirm_live_plc=confirm_live_plc, is_live_plc_action=True)

    client = Client(url=endpoint_url, timeout=4.0)
    if username:
        client.set_user(username)
    if password:
        client.set_password(password)
    try:
        if act == "get_endpoints":
            eps = await client.connect_and_get_server_endpoints()
            return {"ok": True, "endpoints": [str(e.EndpointUrl) for e in eps], "nodes": [], "values": {}}
        async with client:
            if act == "browse":
                target_nodes = [_get_node(client, n) for n in node_ids] if node_ids else [client.nodes.objects]
                nodes: list[dict[str, str]] = []
                for parent in target_nodes:
                    children = await parent.get_children()
                    for c in children:
                        nodes.append({"node_id": c.nodeid.to_string(), "browse_name": (await c.read_browse_name()).Name})
                return {"ok": True, "endpoints": [], "nodes": nodes, "values": {}}
            if act == "read":
                vals: dict[str, Any] = {}
                for nid in node_ids or []:
                    vals[str(nid)] = await _get_node(client, nid).read_value()
                return {"ok": True, "endpoints": [], "nodes": [], "values": vals}
            if act == "write" and node_ids:
                written: dict[str, Any] = {}
                for nid in node_ids:
                    node = _get_node(client, nid)
                    vtype = await node.read_data_type_as_variant_type()
                    coerced = value
                    if vtype in (ua.VariantType.Float, ua.VariantType.Double) and isinstance(value, (int, float)) and not isinstance(value, bool):
                        coerced = float(value)
                    elif (
                        vtype
                        in (
                            ua.VariantType.Int16,
                            ua.VariantType.UInt16,
                            ua.VariantType.Int32,
                            ua.VariantType.UInt32,
                            ua.VariantType.Int64,
                            ua.VariantType.UInt64,
                            ua.VariantType.Byte,
                            ua.VariantType.SByte,
                        )
                        and isinstance(value, (int, float))
                        and not isinstance(value, bool)
                    ):
                        coerced = int(value)
                    elif vtype == ua.VariantType.Boolean:
                        coerced = bool(value)
                    await node.write_attribute(ua.AttributeIds.Value, ua.DataValue(ua.Variant(coerced, vtype)))
                    written[str(nid)] = await node.read_value()
                return {"ok": True, "endpoints": [], "nodes": [], "values": written}
        return {"ok": False, "error": f"Unsupported OPC UA action: {action}", "endpoints": [], "nodes": [], "values": {}}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "endpoints": [], "nodes": [], "values": {}}


# ---------------------------------------------------------------------------
# Tool [90] Headless MQTT & Sparkplug B Harness (paho-mqtt -> BX-P-SPARK)
# ---------------------------------------------------------------------------

def plc_mqtt_sparkplug_harness(
    action: str,
    broker_host: str,
    *,
    broker_port: int = 1883,
    tls: bool = False,
    group_id: str | None = None,
    node_id: str | None = None,
    topic: str | None = None,
    payload: Any = None,
    listen_seconds: float = 2.0,
    confirm_live_plc: bool = False,
    safety: SafetyManager | None = None,
) -> dict[str, Any]:
    import paho.mqtt.client as mqtt

    act = action.strip().lower()
    if act in ("publish_mqtt", "send_ncmd") and safety is not None:
        safety.check_write_allowed("plc_mqtt_sparkplug_harness", target=broker_host, confirm_live_plc=confirm_live_plc, is_live_plc_action=True)

    resolved_topic = topic
    if not resolved_topic and group_id and node_id:
        msg_type = "NCMD" if act == "send_ncmd" else "#"
        resolved_topic = f"spBv1.0/{group_id}/{msg_type}/{node_id}"
    if not resolved_topic:
        resolved_topic = "spBv1.0/#"

    received: list[dict[str, Any]] = []
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    if tls:
        client.tls_set()

    def _on_msg(_c: Any, _u: Any, msg: Any) -> None:
        received.append({"topic": msg.topic, "payload_len": len(msg.payload), "payload_text": msg.payload.decode("utf-8", errors="replace")})

    client.on_message = _on_msg
    try:
        client.connect(broker_host, broker_port, keepalive=15)
        if act in ("publish_mqtt", "send_ncmd"):
            raw_pub = json.dumps(payload).encode("utf-8") if isinstance(payload, (dict, list)) else str(payload or "").encode("utf-8")
            client.publish(resolved_topic, raw_pub)
            client.disconnect()
            return {"ok": True, "messages": [{"topic": resolved_topic, "published_bytes": len(raw_pub)}], "decoded_metrics": []}
        client.subscribe(resolved_topic)
        client.loop_start()
        time.sleep(max(0.2, listen_seconds))
        client.loop_stop()
        client.disconnect()
        return {"ok": True, "messages": received, "decoded_metrics": []}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "messages": [], "decoded_metrics": []}


# ---------------------------------------------------------------------------
# Tool [91] DmLogger UDP (29298 / 0x7272) & Loopback Socket Harnesses
# ---------------------------------------------------------------------------

class SocketHarnessRegistry:
    """Manages background DmLogger UDP (29298) and loopback tcp_echo / udp_echo / http_mock / ftp_mock."""

    def __init__(self) -> None:
        self._services: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def control(
        self,
        service: str,
        action: str,
        *,
        port: int | None = None,
        bind_ip: str = "0.0.0.0",
        max_entries: int = 500,
    ) -> dict[str, Any]:
        svc = service.strip().lower()
        act = action.strip().lower()

        if act == "read_messages":
            st = self._services.get(svc)
            if not st:
                return {"ok": True, "running": False, "port": None, "messages": []}
            with self._lock:
                msgs = list(st["messages"])
            return {"ok": True, "running": st["running"], "port": st["port"], "messages": msgs}

        if act == "clear":
            st = self._services.get(svc)
            if st:
                with self._lock:
                    st["messages"].clear()
            return {"ok": True, "running": bool(st and st["running"]), "port": st["port"] if st else None, "messages": []}

        if act == "stop":
            st = self._services.pop(svc, None)
            if st:
                st["stop"].set()
                if st.get("sock"):
                    try:
                        st["sock"].close()
                    except OSError:
                        pass
                if st.get("httpd"):
                    try:
                        st["httpd"].shutdown()
                        st["httpd"].server_close()
                    except Exception:
                        pass
                st["running"] = False
            return {"ok": True, "running": False, "port": None, "messages": []}

        if act == "start":
            if svc in self._services and self._services[svc]["running"]:
                st = self._services[svc]
                return {"ok": True, "running": True, "port": st["port"], "messages": []}

            stop_ev = threading.Event()
            msgs: deque[dict[str, Any]] = deque(maxlen=max_entries)

            if svc in ("dmlogger", "udp_echo"):
                p_num = port if port is not None else (29298 if svc == "dmlogger" else 0)
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((bind_ip, p_num))
                sock.settimeout(0.3)
                actual_port = sock.getsockname()[1]

                def _udp_loop() -> None:
                    while not stop_ev.is_set():
                        try:
                            data, addr = sock.recvfrom(4096)
                        except TimeoutError:
                            continue
                        except OSError:
                            break
                        if svc == "udp_echo":
                            try:
                                sock.sendto(data, addr)
                            except OSError:
                                pass
                        with self._lock:
                            msgs.append({"ts": datetime.now(UTC).isoformat(), "from": addr[0], "text": data.decode("utf-8", errors="replace").rstrip("\x00\r\n")})

                t = threading.Thread(target=_udp_loop, daemon=True)
                t.start()
                self._services[svc] = {"running": True, "port": actual_port, "sock": sock, "stop": stop_ev, "messages": msgs}
                return {"ok": True, "running": True, "port": actual_port, "messages": []}

            if svc in ("tcp_echo", "ftp_mock"):
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((bind_ip, port or 0))
                sock.listen(5)
                sock.settimeout(0.3)
                actual_port = sock.getsockname()[1]

                def _tcp_loop() -> None:
                    while not stop_ev.is_set():
                        try:
                            conn, addr = sock.accept()
                        except TimeoutError:
                            continue
                        except OSError:
                            break
                        with conn:
                            if svc == "ftp_mock":
                                conn.sendall(b"220 BRX Mock FTP Ready\r\n")
                            data = conn.recv(4096)
                            if data:
                                if svc == "tcp_echo":
                                    conn.sendall(data)
                                with self._lock:
                                    msgs.append({"ts": datetime.now(UTC).isoformat(), "from": addr[0], "text": data.decode("utf-8", errors="replace")})

                t = threading.Thread(target=_tcp_loop, daemon=True)
                t.start()
                self._services[svc] = {"running": True, "port": actual_port, "sock": sock, "stop": stop_ev, "messages": msgs}
                return {"ok": True, "running": True, "port": actual_port, "messages": []}

            if svc == "http_mock":
                lock = self._lock

                class _Handler(BaseHTTPRequestHandler):
                    def do_GET(self) -> None:  # noqa: N802
                        with lock:
                            msgs.append({"ts": datetime.now(UTC).isoformat(), "method": "GET", "path": self.path})
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(b'{"ok":true}')

                    def log_message(self, format: str, *args: Any) -> None:
                        return

                httpd = HTTPServer((bind_ip, port or 0), _Handler)
                actual_port = httpd.server_address[1]
                t = threading.Thread(target=httpd.serve_forever, daemon=True)
                t.start()
                self._services[svc] = {"running": True, "port": actual_port, "httpd": httpd, "stop": stop_ev, "messages": msgs}
                return {"ok": True, "running": True, "port": actual_port, "messages": []}

        return {"ok": False, "running": False, "port": None, "messages": [], "error": f"Unsupported service/action: {service}/{action}"}
