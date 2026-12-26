"""Direct headless network communication for BRX PLCs (BX-DM1E) and Do-more Simulator (DmSim).

Implements:
- BRX HTTP REST API Client (/data/json?...) — official DMD0482 read-only JSON interface
- Pure-Python Modbus TCP Client (FC1, FC2, FC3, FC4, FC5, FC6, FC15, FC16) mapped to MC/MI/MHR/MIR
- Embedded Do-more Logger (DMLOGGER) UDP Listener on port 29298 (0x7272)
- Optional OPC UA Client for Do-more Technology 2.11 BX-P-OPCUA POM module
- BRX Network & Service Reachability Probe
"""

from __future__ import annotations

import ipaddress
import re
import socket
import struct
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode

import httpx

MODBUS_EXCEPTIONS: dict[int, str] = {
    1: "Illegal Function (function code not supported by server)",
    2: "Illegal Data Address (check BRX MC/MI/MHR/MIR block size; note MC0/MI0/MHR0/MIR0 are inaccessible over 1-based Modbus)",
    3: "Illegal Data Value",
    4: "Server Device Failure",
    5: "Acknowledge",
    6: "Server Device Busy",
    10: "Gateway Path Unavailable",
    11: "Gateway Target Device Failed to Respond",
}

PLC_TYPE_NAMES: dict[int, str] = {
    1: "DM-SIM (Do-more Simulator)",
    2: "H2-DM1 (DL205)",
    3: "H2-DM1E (DL205 Ethernet)",
    4: "T1H-DM1 (Terminator I/O)",
    5: "T1H-DM1E (Terminator I/O Ethernet)",
    6: "BRX-DM1 (BRX Serial/USB)",
    7: "BRX-DM1E (BRX Ethernet)",
}

PLC_MODE_NAMES: dict[int, str] = {
    2: "STOP (PROGRAM)",
    3: "RUN",
}

MODBUS_ELEM_RE = re.compile(r"^(MC|MI|MHR|MIR)(\d+)$", re.IGNORECASE)


def decode_packed_ipv4(val: int | None) -> str | None:
    """Decode Do-more 32-bit packed IP ($IPAddress / DST18) to dotted IPv4 string."""
    if val is None or not isinstance(val, int):
        return None
    unsigned = val & 0xFFFFFFFF
    try:
        return str(ipaddress.IPv4Address(unsigned))
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 1. BRX Built-in HTTP REST API Client (Topic DMD0482)
# ---------------------------------------------------------------------------


class BrxRestClient:
    """Client for Ethernet-equipped BRX CPU's built-in HTTP REST API (/data/json)."""

    def __init__(
        self,
        host: str,
        *,
        port: int = 80,
        timeout: float = 5.0,
        scheme: str = "http",
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.scheme = scheme

    @property
    def base_url(self) -> str:
        default_port = 443 if self.scheme == "https" else 80
        host_part = f"{self.host}:{self.port}" if self.port != default_port else self.host
        return f"{self.scheme}://{host_part}"

    def build_query_url(self, elements: dict[str, str]) -> str:
        """Build a BRX /data/json query URL preserving commas and dots in element specs."""
        if not elements:
            raise ValueError("elements dictionary cannot be empty.")
        qs = urlencode(elements, safe=",.$-_:")
        return f"{self.base_url}/data/json?{qs}"

    def read(self, elements: dict[str, str]) -> dict[str, Any]:
        """Read one or more PLC elements, ranges (e.g. 'D0,10'), structures ('T0,L'), or fields ('T0.Acc')."""
        url = self.build_query_url(elements)
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.get(url)
            resp.raise_for_status()
            data = resp.json()
        return {
            "host": self.host,
            "url": url,
            "status_code": resp.status_code,
            "values": data,
        }

    def get_diagnostics(self) -> dict[str, Any]:
        """Fetch comprehensive BRX CPU health, scan timing, IP config, I/O status, and error stack."""
        query = {
            "scan_counter": "DST0",
            "scan_time_us": "DST1",
            "min_scan_time_us": "DST2",
            "max_scan_time_us": "DST3",
            "last_scan_us": "DST4",
            "plc_mode_raw": "DST10",
            "mode_switch_raw": "DST11",
            "ip_raw": "DST18",
            "netmask_raw": "DST19",
            "gateway_raw": "DST20",
            "utc_epoch": "DST21",
            "local_epoch": "DST22",
            "watchdog_ms": "DST23",
            "io_master_errors": "DST28",
            "last_err0": "DST30",
            "last_err0_addr": "DST31",
            "last_err1": "DST32",
            "last_err1_addr": "DST33",
            "last_err2": "DST34",
            "last_err2_addr": "DST35",
            "last_err3": "DST36",
            "last_err3_addr": "DST37",
            "plc_type_raw": "DST52",
            "plc_subtype_raw": "DST53",
            "io_error": "ST152",
            "battery_low": "ST153",
            "out_of_range": "ST128",
            "div_by_zero": "ST129",
            "overflow": "ST130",
            "now": "SDT0,S",
        }
        res = self.read(query)
        vals = res["values"]

        mode_raw = vals.get("plc_mode_raw")
        type_raw = vals.get("plc_type_raw")
        error_stack = []
        for idx in range(4):
            code = vals.get(f"last_err{idx}", 0)
            addr = vals.get(f"last_err{idx}_addr", 0)
            if code:
                error_stack.append({"slot": idx, "error_code": code, "address": addr})

        return {
            "host": self.host,
            "plc_type": PLC_TYPE_NAMES.get(type_raw, f"Unknown ({type_raw})"),
            "plc_subtype": vals.get("plc_subtype_raw"),
            "plc_mode": PLC_MODE_NAMES.get(mode_raw, f"Unknown ({mode_raw})"),
            "mode_switch_raw": vals.get("mode_switch_raw"),
            "scan": {
                "counter": vals.get("scan_counter"),
                "avg_us": vals.get("scan_time_us"),
                "min_us": vals.get("min_scan_time_us"),
                "max_us": vals.get("max_scan_time_us"),
                "last_us": vals.get("last_scan_us"),
                "watchdog_ms": vals.get("watchdog_ms"),
            },
            "network": {
                "ip_address": decode_packed_ipv4(vals.get("ip_raw")),
                "subnet_mask": decode_packed_ipv4(vals.get("netmask_raw")),
                "gateway": decode_packed_ipv4(vals.get("gateway_raw")),
            },
            "health_flags": {
                "io_error": bool(vals.get("io_error")),
                "io_master_error_mask": vals.get("io_master_errors"),
                "battery_low": bool(vals.get("battery_low")),
                "math_out_of_range": bool(vals.get("out_of_range")),
                "math_div_by_zero": bool(vals.get("div_by_zero")),
                "math_overflow": bool(vals.get("overflow")),
            },
            "recent_errors": error_stack,
            "clock": {
                "utc_epoch": vals.get("utc_epoch"),
                "local_epoch": vals.get("local_epoch"),
                "now": vals.get("now"),
            },
            "raw": vals,
        }


# ---------------------------------------------------------------------------
# 2. Pure-Python Modbus TCP Client (BRX & DmSim MC/MI/MHR/MIR Access)
# ---------------------------------------------------------------------------


class ModbusError(RuntimeError):
    """Raised on Modbus TCP transport or protocol exception."""


def parse_domore_modbus_address(address: str, *, allow_zero_based: bool = False) -> tuple[str, int, int]:
    """Parse a Do-more Modbus address like 'MHR10' or 'MC1' into (block, domore_idx, wire_addr).

    In Do-more BRX & DmSim, Modbus 1-based address 1 maps to MC1/MI1/MHR1/MIR1,
    which corresponds to protocol wire offset 0 on the wire.
    """
    m = MODBUS_ELEM_RE.match(address.strip())
    if not m:
        raise ValueError(
            f"Invalid Do-more Modbus element '{address}'. Expected MC<n>, MI<n>, MHR<n>, or MIR<n>."
        )
    block = m.group(1).upper()
    domore_idx = int(m.group(2))
    if not allow_zero_based and domore_idx < 1:
        raise ValueError(
            f"'{address}' is index 0, which Do-more's Modbus/TCP server cannot access "
            "(1-based Modbus register 1 maps to MC1/MI1/MHR1/MIR1 -> wire offset 0). "
            "Start at index 1 (e.g., MC1 or MHR1), or pass allow_zero_based=True for raw wire offset."
        )
    wire_addr = domore_idx if allow_zero_based else domore_idx - 1
    return block, domore_idx, wire_addr


class ModbusTcpClient:
    """Zero-dependency pure-Python Modbus TCP client tailored for BRX PLCs & DmSim.exe."""

    def __init__(
        self,
        host: str,
        *,
        port: int = 502,
        unit_id: int = 1,
        timeout: float = 5.0,
    ) -> None:
        self.host = host
        self.port = port
        self.unit_id = unit_id
        self.timeout = timeout
        self._tx_id = 0

    def _next_tx_id(self) -> int:
        self._tx_id = (self._tx_id % 65535) + 1
        return self._tx_id

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> bytes:
        chunks: list[bytes] = []
        remaining = n
        while remaining > 0:
            data = sock.recv(remaining)
            if not data:
                raise ModbusError("Connection closed prematurely by PLC Modbus TCP server.")
            chunks.append(data)
            remaining -= len(data)
        return b"".join(chunks)

    def _exchange(self, fc: int, pdu_data: bytes) -> bytes:
        tx_id = self._next_tx_id()
        pdu = struct.pack(">B", fc) + pdu_data
        mbap = struct.pack(">HHHB", tx_id, 0, len(pdu) + 1, self.unit_id)

        with socket.create_connection((self.host, self.port), timeout=self.timeout) as sock:
            sock.settimeout(self.timeout)
            sock.sendall(mbap + pdu)
            resp_hdr = self._recv_exact(sock, 7)
            r_tx, r_proto, r_len, _r_unit = struct.unpack(">HHHB", resp_hdr)
            if r_proto != 0:
                raise ModbusError(f"Invalid Modbus protocol ID in response: {r_proto}")
            if r_tx != tx_id:
                raise ModbusError(f"Modbus transaction ID mismatch: sent {tx_id}, got {r_tx}")
            if r_len < 2:
                raise ModbusError(f"Invalid Modbus response length: {r_len}")
            resp_pdu = self._recv_exact(sock, r_len - 1)

        resp_fc = resp_pdu[0]
        if resp_fc == (fc | 0x80):
            exc_code = resp_pdu[1] if len(resp_pdu) > 1 else 0
            meaning = MODBUS_EXCEPTIONS.get(exc_code, f"Unknown exception code {exc_code}")
            raise ModbusError(f"Modbus exception on FC{fc}: code {exc_code} - {meaning}")
        if resp_fc != fc:
            raise ModbusError(f"Unexpected Modbus function code: sent FC{fc}, got FC{resp_fc}")
        return resp_pdu[1:]

    def read_bits(self, fc: int, wire_addr: int, count: int) -> list[bool]:
        if fc not in (1, 2):
            raise ValueError("Bit reads must use FC1 (MC) or FC2 (MI).")
        if not (1 <= count <= 2000):
            raise ValueError("Bit count must be between 1 and 2000.")
        payload = self._exchange(fc, struct.pack(">HH", wire_addr, count))
        byte_count = payload[0]
        raw = payload[1 : 1 + byte_count]
        bits: list[bool] = []
        for idx in range(count):
            byte_i = idx // 8
            bit_i = idx % 8
            bits.append(bool((raw[byte_i] >> bit_i) & 1))
        return bits

    def read_registers_raw(self, fc: int, wire_addr: int, count: int) -> list[int]:
        if fc not in (3, 4):
            raise ValueError("Register reads must use FC3 (MHR) or FC4 (MIR).")
        if not (1 <= count <= 125):
            raise ValueError("Register count must be between 1 and 125.")
        payload = self._exchange(fc, struct.pack(">HH", wire_addr, count))
        byte_count = payload[0]
        raw = payload[1 : 1 + byte_count]
        return list(struct.unpack(f">{count}H", raw))

    def write_coils(self, wire_addr: int, values: list[bool]) -> None:
        if not values:
            raise ValueError("values cannot be empty.")
        if len(values) == 1:
            coil_val = 0xFF00 if values[0] else 0x0000
            self._exchange(5, struct.pack(">HH", wire_addr, coil_val))
        else:
            count = len(values)
            byte_count = (count + 7) // 8
            buf = bytearray(byte_count)
            for idx, v in enumerate(values):
                if v:
                    buf[idx // 8] |= 1 << (idx % 8)
            self._exchange(15, struct.pack(">HHB", wire_addr, count, byte_count) + bytes(buf))

    def write_registers_raw(self, wire_addr: int, regs: list[int]) -> None:
        if not regs:
            raise ValueError("regs cannot be empty.")
        u16_regs = [r & 0xFFFF for r in regs]
        if len(u16_regs) == 1:
            self._exchange(6, struct.pack(">HH", wire_addr, u16_regs[0]))
        else:
            count = len(u16_regs)
            body = struct.pack(f">HHB{count}H", wire_addr, count, count * 2, *u16_regs)
            self._exchange(16, body)

    @staticmethod
    def decode_registers(
        raw_u16: list[int], data_type: str = "int16", word_order: str = "little"
    ) -> list[int | float]:
        dt = data_type.lower().strip()
        if dt == "uint16":
            return list(raw_u16)
        if dt == "int16":
            return [struct.unpack(">h", struct.pack(">H", v))[0] for v in raw_u16]
        if dt in ("int32", "uint32", "float32"):
            if len(raw_u16) % 2 != 0:
                raise ValueError(f"{dt} requires an even number of 16-bit registers.")
            fmt = {"int32": ">i", "uint32": ">I", "float32": ">f"}[dt]
            out: list[int | float] = []
            for i in range(0, len(raw_u16), 2):
                w0, w1 = raw_u16[i], raw_u16[i + 1]
                # Do-more PUBLISH defaults to LSW first ("little" word order) unless word-swapped ("big")
                pair = (w1, w0) if word_order == "little" else (w0, w1)
                packed = struct.pack(">HH", *pair)
                out.append(struct.unpack(fmt, packed)[0])
            return out
        raise ValueError(f"Unsupported data_type '{data_type}'. Use int16, uint16, int32, uint32, float32.")

    @staticmethod
    def encode_registers(
        values: list[int | float], data_type: str = "int16", word_order: str = "little"
    ) -> list[int]:
        dt = data_type.lower().strip()
        regs: list[int] = []
        if dt == "uint16":
            return [int(v) & 0xFFFF for v in values]
        if dt == "int16":
            for v in values:
                regs.append(struct.unpack(">H", struct.pack(">h", int(v)))[0])
            return regs
        if dt in ("int32", "uint32", "float32"):
            fmt = {"int32": ">i", "uint32": ">I", "float32": ">f"}[dt]
            for v in values:
                packed = struct.pack(fmt, float(v) if dt == "float32" else int(v))
                hi, lo = struct.unpack(">HH", packed)
                regs.extend((lo, hi) if word_order == "little" else (hi, lo))
            return regs
        raise ValueError(f"Unsupported data_type '{data_type}'.")

    def read_domore(
        self,
        start_element: str,
        count: int = 1,
        *,
        data_type: str = "int16",
        word_order: str = "little",
        allow_zero_based: bool = False,
    ) -> dict[str, Any]:
        """Read Do-more Modbus elements (MC, MI, MHR, MIR) with typed decoding."""
        block, domore_idx, wire_addr = parse_domore_modbus_address(
            start_element, allow_zero_based=allow_zero_based
        )
        if block in ("MC", "MI"):
            fc = 1 if block == "MC" else 2
            bits = self.read_bits(fc, wire_addr, count)
            return {
                "host": self.host,
                "port": self.port,
                "block": block,
                "start_element": f"{block}{domore_idx}",
                "wire_address": wire_addr,
                "function_code": fc,
                "count": count,
                "values": bits,
                "mapped": {f"{block}{domore_idx + i}": bits[i] for i in range(count)},
            }

        fc = 3 if block == "MHR" else 4
        words_per_item = 2 if data_type.lower() in ("int32", "uint32", "float32") else 1
        raw_regs = self.read_registers_raw(fc, wire_addr, count * words_per_item)
        decoded = self.decode_registers(raw_regs, data_type=data_type, word_order=word_order)
        return {
            "host": self.host,
            "port": self.port,
            "block": block,
            "start_element": f"{block}{domore_idx}",
            "wire_address": wire_addr,
            "function_code": fc,
            "data_type": data_type,
            "word_order": word_order,
            "raw_u16": raw_regs,
            "values": decoded,
            "mapped": {
                f"{block}{domore_idx + i * words_per_item}": decoded[i]
                for i in range(len(decoded))
            },
        }

    def write_domore(
        self,
        start_element: str,
        values: list[bool | int | float],
        *,
        data_type: str = "int16",
        word_order: str = "little",
        allow_zero_based: bool = False,
    ) -> dict[str, Any]:
        """Write Do-more Modbus elements (MC coils or MHR holding registers)."""
        block, domore_idx, wire_addr = parse_domore_modbus_address(
            start_element, allow_zero_based=allow_zero_based
        )
        if block in ("MI", "MIR"):
            raise ModbusError(
                f"Cannot write to '{block}' — MI and MIR are read-only Modbus blocks on BRX PLCs. "
                "Write to MC (coils) or MHR (holding registers) instead."
            )
        if block == "MC":
            bools = [bool(v) for v in values]
            self.write_coils(wire_addr, bools)
            return {
                "host": self.host,
                "port": self.port,
                "block": "MC",
                "start_element": f"MC{domore_idx}",
                "wire_address": wire_addr,
                "written_count": len(bools),
                "values": bools,
            }

        regs = self.encode_registers(
            [float(v) if isinstance(v, float) else int(v) for v in values],
            data_type=data_type,
            word_order=word_order,
        )
        self.write_registers_raw(wire_addr, regs)
        return {
            "host": self.host,
            "port": self.port,
            "block": "MHR",
            "start_element": f"MHR{domore_idx}",
            "wire_address": wire_addr,
            "data_type": data_type,
            "word_order": word_order,
            "written_registers": regs,
            "values": values,
        }


# ---------------------------------------------------------------------------
# 3. Embedded Do-more Logger (DMLOGGER) UDP Listener (Port 29298 / 0x7272)
# ---------------------------------------------------------------------------


class DmLoggerListener:
    """Background UDP listener capturing messages from BRX DMLOGGER instructions."""

    def __init__(self, max_entries: int = 500) -> None:
        self._max_entries = max_entries
        self._messages: deque[dict[str, Any]] = deque(maxlen=max_entries)
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._port: int | None = None
        self._bind_host: str = "0.0.0.0"

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, *, host: str = "0.0.0.0", port: int = 29298) -> dict[str, Any]:
        if self.is_running:
            return {"status": "already_running", "host": self._bind_host, "port": self._port}

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        sock.settimeout(0.5)
        actual_port = sock.getsockname()[1]

        self._sock = sock
        self._bind_host = host
        self._port = actual_port
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop, name="dmlogger-udp-listener", daemon=True
        )
        self._thread.start()
        return {"status": "started", "host": host, "port": actual_port}

    def _loop(self) -> None:
        assert self._sock is not None
        while not self._stop_event.is_set():
            try:
                data, addr = self._sock.recvfrom(4096)
            except TimeoutError:
                continue
            except OSError:
                break
            text = data.decode("utf-8", errors="replace").rstrip("\x00\r\n")
            entry = {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "source_ip": addr[0],
                "source_port": addr[1],
                "length": len(data),
                "text": text,
            }
            with self._lock:
                self._messages.append(entry)

    def stop(self) -> dict[str, Any]:
        self._stop_event.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        return {"status": "stopped"}

    def read_messages(
        self, *, limit: int = 50, source_ip: str | None = None, clear: bool = False
    ) -> dict[str, Any]:
        with self._lock:
            items = list(self._messages)
            if clear:
                self._messages.clear()
        if source_ip:
            items = [m for m in items if m["source_ip"] == source_ip]
        return {
            "running": self.is_running,
            "port": self._port,
            "total_buffered": len(items),
            "messages": items[-limit:] if limit > 0 else items,
        }


# ---------------------------------------------------------------------------
# 4. Optional OPC UA Client (Do-more Technology 2.11 BX-P-OPCUA POM)
# ---------------------------------------------------------------------------


async def opcua_read_nodes(
    endpoint_url: str,
    node_ids: list[str],
    *,
    username: str | None = None,
    password: str | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Read OPC UA node values from a BRX PLC equipped with BX-P-OPCUA (Do-more 2.11+)."""
    try:
        from asyncua import Client  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Optional OPC UA support requires 'asyncua'. Install with: pip install asyncua"
        ) from exc

    client = Client(url=endpoint_url, timeout=timeout)
    if username:
        client.set_user(username)
    if password:
        client.set_password(password)

    results: dict[str, Any] = {}
    async with client:
        for nid in node_ids:
            node = client.get_node(nid)
            results[nid] = await node.read_value()
    return {"endpoint": endpoint_url, "values": results}


async def opcua_write_node(
    endpoint_url: str,
    node_id: str,
    value: Any,
    *,
    username: str | None = None,
    password: str | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Write a value to an OPC UA node on a BRX BX-P-OPCUA server (Do-more 2.11+)."""
    try:
        from asyncua import Client  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Optional OPC UA support requires 'asyncua'. Install with: pip install asyncua"
        ) from exc

    client = Client(url=endpoint_url, timeout=timeout)
    if username:
        client.set_user(username)
    if password:
        client.set_password(password)

    async with client:
        node = client.get_node(node_id)
        await node.write_value(value)
        readback = await node.read_value()
    return {"endpoint": endpoint_url, "node_id": node_id, "written": value, "readback": readback}


# ---------------------------------------------------------------------------
# 5. BRX Network & Service Probe
# ---------------------------------------------------------------------------


def probe_tcp_port(host: str, port: int, timeout: float = 1.5) -> dict[str, Any]:
    t0 = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
            return {"open": True, "port": port, "latency_ms": latency_ms}
    except OSError as exc:
        return {"open": False, "port": port, "error": str(exc)}


def probe_brx_network(
    host: str,
    *,
    rest_port: int = 80,
    modbus_port: int = 502,
    opcua_port: int = 4840,
    timeout: float = 1.5,
) -> dict[str, Any]:
    """Probe BRX PLC Ethernet services (HTTP REST API, Modbus TCP, OPC UA)."""
    rest_tcp = probe_tcp_port(host, rest_port, timeout=timeout)
    modbus_tcp = probe_tcp_port(host, modbus_port, timeout=timeout)
    opcua_tcp = probe_tcp_port(host, opcua_port, timeout=timeout)

    rest_api_verified = False
    rest_sample = None
    if rest_tcp["open"]:
        try:
            res = BrxRestClient(host, port=rest_port, timeout=timeout).read(
                {"plc_mode": "DST10", "plc_type": "DST52"}
            )
            rest_api_verified = True
            rest_sample = res["values"]
        except Exception as exc:
            rest_sample = {"error": str(exc)}

    return {
        "host": host,
        "services": {
            "http_rest": {**rest_tcp, "rest_api_verified": rest_api_verified, "sample": rest_sample},
            "modbus_tcp": modbus_tcp,
            "opc_ua_2_11": opcua_tcp,
        },
        "notes": (
            "Do-more Designer programming protocol uses UDP port 28784 (0x7070); "
            "DMLOGGER streams to PC UDP port 29298 (0x7272)."
        ),
    }
