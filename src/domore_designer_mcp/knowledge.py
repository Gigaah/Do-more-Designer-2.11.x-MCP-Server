"""Authentic BRX PLC hardware catalog, Do-more Designer 2.11.1 instruction set, and memory map."""

from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# BRX PLC CPU Models, POMs, and Expansion I/O Modules
# ---------------------------------------------------------------------------

BRX_CPU_MODELS: dict[str, dict[str, Any]] = {
    "DM-SIM": {
        "family": "Do-more Simulator",
        "ethernet": True,
        "discrete_in": 16,
        "discrete_out": 16,
        "analog_in": 4,
        "analog_out": 2,
        "notes": "Built-in virtual Do-more PLC (MySim). Simulates any offline BRX/H2/T1H project. Auto-reverts from RUN to PROGRAM after 1 hour.",
    },
    "BX-DM1E-M": {
        "family": "Do-more BRX Series",
        "power": "120-240 VAC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 0,
        "discrete_out": 0,
        "analog_in": 0,
        "analog_out": 0,
        "notes": "No on-board I/O; Ethernet, serial, microSD, POM slot.",
    },
    "BX-DM1E-M-D": {
        "family": "Do-more BRX Series",
        "power": "12-24 VDC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 0,
        "discrete_out": 0,
        "analog_in": 0,
        "analog_out": 0,
        "notes": "24VDC powered M-series CPU; no on-board I/O.",
    },
    "BX-DM1E-10ED13-D": {
        "family": "Do-more BRX Series",
        "power": "12-24 VDC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 6,
        "discrete_out": 4,
        "output_type": "Sinking DC (250kHz HSIO capable)",
        "analog_in": 1,
        "analog_out": 0,
    },
    "BX-DM1E-10ED23-D": {
        "family": "Do-more BRX Series",
        "power": "12-24 VDC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 6,
        "discrete_out": 4,
        "output_type": "Sourcing DC (250kHz HSIO capable)",
        "analog_in": 1,
        "analog_out": 0,
    },
    "BX-DM1E-10ER3-D": {
        "family": "Do-more BRX Series",
        "power": "12-24 VDC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 6,
        "discrete_out": 4,
        "output_type": "Relay",
        "analog_in": 1,
        "analog_out": 0,
    },
    "BX-DM1E-10AR3-D": {
        "family": "Do-more BRX Series",
        "power": "12-24 VDC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 6,
        "discrete_out": 4,
        "output_type": "Relay (AC inputs)",
        "analog_in": 1,
        "analog_out": 0,
    },
    "BX-DM1E-18ED13-D": {
        "family": "Do-more BRX Series",
        "power": "12-24 VDC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 10,
        "discrete_out": 8,
        "output_type": "Sinking DC (250kHz HSIO capable)",
        "analog_in": 1,
        "analog_out": 1,
    },
    "BX-DM1E-18ED23-D": {
        "family": "Do-more BRX Series",
        "power": "12-24 VDC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 10,
        "discrete_out": 8,
        "output_type": "Sourcing DC (250kHz HSIO capable)",
        "analog_in": 1,
        "analog_out": 1,
    },
    "BX-DM1E-18ER3-D": {
        "family": "Do-more BRX Series",
        "power": "12-24 VDC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 10,
        "discrete_out": 8,
        "output_type": "Relay",
        "analog_in": 1,
        "analog_out": 1,
    },
    "BX-DM1E-36ED13-D": {
        "family": "Do-more BRX Series",
        "power": "12-24 VDC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 20,
        "discrete_out": 16,
        "output_type": "Sinking DC (250kHz HSIO capable)",
        "analog_in": 4,
        "analog_out": 2,
    },
    "BX-DM1E-36ED23-D": {
        "family": "Do-more BRX Series",
        "power": "12-24 VDC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 20,
        "discrete_out": 16,
        "output_type": "Sourcing DC (250kHz HSIO capable)",
        "analog_in": 4,
        "analog_out": 2,
    },
    "BX-DM1E-36ER3-D": {
        "family": "Do-more BRX Series",
        "power": "12-24 VDC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 20,
        "discrete_out": 16,
        "output_type": "Relay",
        "analog_in": 4,
        "analog_out": 2,
    },
    "BX-DM1E-10ED13": {
        "family": "Do-more BRX Series",
        "power": "120-240 VAC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 6,
        "discrete_out": 4,
        "output_type": "Sinking DC (250kHz HSIO capable)",
        "analog_in": 1,
        "analog_out": 0,
    },
    "BX-DM1E-10ED23": {
        "family": "Do-more BRX Series",
        "power": "120-240 VAC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 6,
        "discrete_out": 4,
        "output_type": "Sourcing DC (250kHz HSIO capable)",
        "analog_in": 1,
        "analog_out": 0,
    },
    "BX-DM1E-10ER3": {
        "family": "Do-more BRX Series",
        "power": "120-240 VAC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 6,
        "discrete_out": 4,
        "output_type": "Relay",
        "analog_in": 1,
        "analog_out": 0,
    },
    "BX-DM1E-10AR3": {
        "family": "Do-more BRX Series",
        "power": "120-240 VAC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 6,
        "discrete_out": 4,
        "output_type": "Relay (AC inputs)",
        "analog_in": 1,
        "analog_out": 0,
    },
    "BX-DM1E-18ED13": {
        "family": "Do-more BRX Series",
        "power": "120-240 VAC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 10,
        "discrete_out": 8,
        "output_type": "Sinking DC (250kHz HSIO capable)",
        "analog_in": 1,
        "analog_out": 1,
    },
    "BX-DM1E-18ED23": {
        "family": "Do-more BRX Series",
        "power": "120-240 VAC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 10,
        "discrete_out": 8,
        "output_type": "Sourcing DC (250kHz HSIO capable)",
        "analog_in": 1,
        "analog_out": 1,
    },
    "BX-DM1E-18ER3": {
        "family": "Do-more BRX Series",
        "power": "120-240 VAC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 10,
        "discrete_out": 8,
        "output_type": "Relay",
        "analog_in": 1,
        "analog_out": 1,
    },
    "BX-DM1E-18AR3": {
        "family": "Do-more BRX Series",
        "power": "120-240 VAC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 8,
        "discrete_in": 10,
        "discrete_out": 8,
        "output_type": "Relay (AC inputs)",
        "analog_in": 1,
        "analog_out": 1,
    },
    "BX-DM1E-36ED13": {
        "family": "Do-more BRX Series",
        "power": "120-240 VAC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 16,
        "discrete_in": 20,
        "discrete_out": 16,
        "output_type": "Sinking DC (250kHz HSIO capable)",
        "analog_in": 4,
        "analog_out": 2,
        "notes": "X0..X19 discrete inputs + X20..X23 onboard analog status bits -> expansion Slot 1 starts at X24!",
    },
    "BX-DM1E-36ED23": {
        "family": "Do-more BRX Series",
        "power": "120-240 VAC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 16,
        "discrete_in": 20,
        "discrete_out": 16,
        "output_type": "Sourcing DC (250kHz HSIO capable)",
        "analog_in": 4,
        "analog_out": 2,
        "notes": "X0..X19 discrete inputs + X20..X23 onboard analog status bits -> expansion Slot 1 starts at X24!",
    },
    "BX-DM1E-36ER3": {
        "family": "Do-more BRX Series",
        "power": "120-240 VAC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 16,
        "discrete_in": 20,
        "discrete_out": 16,
        "output_type": "Relay",
        "analog_in": 4,
        "analog_out": 2,
        "notes": "X0..X19 discrete inputs + X20..X23 onboard analog status bits -> expansion Slot 1 starts at X24!",
    },
    "BX-DM1E-36AR3": {
        "family": "Do-more BRX Series",
        "power": "120-240 VAC",
        "ethernet": True,
        "serial": "RS-232/485",
        "microsd": True,
        "pom_slot": True,
        "max_expansion_modules": 16,
        "discrete_in": 20,
        "discrete_out": 16,
        "output_type": "Relay (AC inputs)",
        "analog_in": 4,
        "analog_out": 2,
        "notes": "X0..X19 discrete inputs + X20..X23 onboard analog status bits -> expansion Slot 1 starts at X24!",
    },
    "BX-DM1-10ED1": {
        "family": "Do-more BRX Series",
        "power": "120-240 VAC",
        "ethernet": False,
        "serial": "RS-232/485",
        "pom_slot": True,
        "discrete_in": 6,
        "discrete_out": 4,
    },
    "BX-DM1-18ED2": {
        "family": "Do-more BRX Series",
        "power": "120-240 VAC",
        "ethernet": False,
        "serial": "RS-232/485",
        "pom_slot": True,
        "discrete_in": 10,
        "discrete_out": 8,
    },
    "BX-DM1-36ED2": {
        "family": "Do-more BRX Series",
        "power": "120-240 VAC",
        "ethernet": False,
        "serial": "RS-232/485",
        "pom_slot": True,
        "discrete_in": 20,
        "discrete_out": 16,
    },
    "BX-DM1-10ED1-D": {
        "family": "Do-more BRX Series",
        "ethernet": False,
        "serial": "RS-232/485",
        "pom_slot": True,
        "discrete_in": 6,
        "discrete_out": 4,
    },
    "BX-DM1-18ED2-D": {
        "family": "Do-more BRX Series",
        "ethernet": False,
        "serial": "RS-232/485",
        "pom_slot": True,
        "discrete_in": 10,
        "discrete_out": 8,
    },
    "BX-DM1-36ED2-D": {
        "family": "Do-more BRX Series",
        "ethernet": False,
        "serial": "RS-232/485",
        "pom_slot": True,
        "discrete_in": 20,
        "discrete_out": 16,
    },
}

BRX_POM_MODULES: dict[str, str] = {
    "BX-P-USB-B": "USB Type-B programming POM (appears as virtual COM/USB programming link)",
    "BX-P-SER2-TERM": "RS-232 serial POM with 5-pin terminal block (Do-more, Modbus RTU, K-Seq, ASCII)",
    "BX-P-SER2-RJ12": "RS-232 serial POM with RJ12 jack",
    "BX-P-SER4-TERM": "RS-485 isolated serial POM with terminal block",
    "BX-P-ECOMEX": "Secondary 10/100 Ethernet POM (BX-DM1E only; shares TCP/IP stack, single gateway)",
    "BX-P-OPCUA": "OPC UA Server POM (Requires Do-more Technology 2.11+! Configure in CPU Config -> Setup POM -> BX-P-OPCUA; enable tags in Element Documentation Editor)",
}

# Authentic BRX Expansion Modules & I/O Consumption (Topics DMD0226 & DMD0229)
BRX_EXPANSION_MODULES: dict[str, dict[str, Any]] = {
    # Discrete Input Modules
    "BX-08ND3": {"category": "Discrete Input", "x_bits": 8, "x_used": 8, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "8-pt 12-24 VDC Sink/Source Input"},
    "BX-12ND3": {"category": "Discrete Input", "x_bits": 16, "x_used": 12, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "12-pt 12-24 VDC Input (16-bit stride; Xn+12..Xn+15 unused)"},
    "BX-16ND3": {"category": "Discrete Input", "x_bits": 16, "x_used": 16, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "16-pt 12-24 VDC Sink/Source Input"},
    "BX-32ND3": {"category": "Discrete Input", "x_bits": 32, "x_used": 32, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "32-pt 12-24 VDC Sink/Source Input"},
    "BX-08NF3": {"category": "Discrete Input", "x_bits": 8, "x_used": 8, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "8-pt 3-5 VDC Input"},
    "BX-16NF3": {"category": "Discrete Input", "x_bits": 16, "x_used": 16, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "16-pt 3-5 VDC Input"},
    "BX-08NA": {"category": "Discrete Input", "x_bits": 8, "x_used": 8, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "8-pt 120 VAC Input"},
    "BX-012NA": {"category": "Discrete Input", "x_bits": 16, "x_used": 12, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "12-pt 120 VAC Input (16-bit stride; Xn+12..Xn+15 unused)"},
    "BX-12NA": {"category": "Discrete Input", "x_bits": 16, "x_used": 12, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "12-pt 120 VAC Input (16-bit stride; Xn+12..Xn+15 unused)"},
    "BX-16NA": {"category": "Discrete Input", "x_bits": 16, "x_used": 16, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "16-pt 120 VAC Input"},
    "BX-08NB": {"category": "Discrete Input", "x_bits": 8, "x_used": 8, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "8-pt 24 VAC Input"},
    "BX-12NB": {"category": "Discrete Input", "x_bits": 16, "x_used": 12, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "12-pt 24 VAC Input (16-bit stride)"},
    "BX-16NB": {"category": "Discrete Input", "x_bits": 16, "x_used": 16, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "16-pt 24 VAC Input"},
    "BX-08SIM": {"category": "Discrete Input", "x_bits": 8, "x_used": 8, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "8-pt Discrete Input Simulator"},
    # Discrete Output Modules
    "BX-08TD1": {"category": "Discrete Output", "x_bits": 0, "y_bits": 8, "y_used": 8, "wx_words": 0, "wy_words": 0, "desc": "8-pt 12-24 VDC Sinking Output"},
    "BX-12TD1": {"category": "Discrete Output", "x_bits": 0, "y_bits": 16, "y_used": 12, "wx_words": 0, "wy_words": 0, "desc": "12-pt 12-24 VDC Sinking Output (16-bit stride; Yn+12..Yn+15 unused)"},
    "BX-16TD1": {"category": "Discrete Output", "x_bits": 0, "y_bits": 16, "y_used": 16, "wx_words": 0, "wy_words": 0, "desc": "16-pt 12-24 VDC Sinking Output"},
    "BX-32TD1": {"category": "Discrete Output", "x_bits": 0, "y_bits": 32, "y_used": 32, "wx_words": 0, "wy_words": 0, "desc": "32-pt 12-24 VDC Sinking Output"},
    "BX-08TD2": {"category": "Discrete Output", "x_bits": 0, "y_bits": 8, "y_used": 8, "wx_words": 0, "wy_words": 0, "desc": "8-pt 12-24 VDC Sourcing Output"},
    "BX-12TD2": {"category": "Discrete Output", "x_bits": 0, "y_bits": 16, "y_used": 12, "wx_words": 0, "wy_words": 0, "desc": "12-pt 12-24 VDC Sourcing Output (16-bit stride; Yn+12..Yn+15 unused)"},
    "BX-16TD2": {"category": "Discrete Output", "x_bits": 0, "y_bits": 16, "y_used": 16, "wx_words": 0, "wy_words": 0, "desc": "16-pt 12-24 VDC Sourcing Output"},
    "BX-32TD2": {"category": "Discrete Output", "x_bits": 0, "y_bits": 32, "y_used": 32, "wx_words": 0, "wy_words": 0, "desc": "32-pt 12-24 VDC Sourcing Output"},
    "BX-08TR": {"category": "Discrete Output", "x_bits": 0, "y_bits": 8, "y_used": 8, "wx_words": 0, "wy_words": 0, "desc": "8-pt Relay Output"},
    "BX-08TRZ": {"category": "Discrete Output", "x_bits": 0, "y_bits": 8, "y_used": 8, "wx_words": 0, "wy_words": 0, "desc": "8-pt Relay Output (dry contact)"},
    "BX-12TR": {"category": "Discrete Output", "x_bits": 0, "y_bits": 16, "y_used": 12, "wx_words": 0, "wy_words": 0, "desc": "12-pt Relay Output (16-bit stride; Yn+12..Yn+15 unused)"},
    "BX-16TR": {"category": "Discrete Output", "x_bits": 0, "y_bits": 16, "y_used": 16, "wx_words": 0, "wy_words": 0, "desc": "16-pt Relay Output"},
    "BX-16TRZ": {"category": "Discrete Output", "x_bits": 0, "y_bits": 16, "y_used": 16, "wx_words": 0, "wy_words": 0, "desc": "16-pt Relay Output (dry contact)"},
    "BX-05TRS": {"category": "Discrete Output", "x_bits": 0, "y_bits": 8, "y_used": 5, "wx_words": 0, "wy_words": 0, "desc": "5-pt Isolated Relay Output (8-bit stride)"},
    "BX-05TRS-1": {"category": "Discrete Output", "x_bits": 0, "y_bits": 8, "y_used": 5, "wx_words": 0, "wy_words": 0, "desc": "5-pt Isolated High-Current Relay Output (8-bit stride)"},
    "BX-08TA": {"category": "Discrete Output", "x_bits": 0, "y_bits": 8, "y_used": 8, "wx_words": 0, "wy_words": 0, "desc": "8-pt 8-220 VAC Triac Output"},
    "BX-12TA": {"category": "Discrete Output", "x_bits": 0, "y_bits": 16, "y_used": 12, "wx_words": 0, "wy_words": 0, "desc": "12-pt 8-220 VAC Triac Output (16-bit stride; Yn+12..Yn+15 unused)"},
    # Combination Discrete Modules
    "BX-08CD3R": {"category": "Combo Discrete", "x_bits": 8, "x_used": 4, "y_bits": 8, "y_used": 4, "wx_words": 0, "wy_words": 0, "desc": "4-in DC / 4-out Relay (8/8 bit stride)"},
    "BX-12CD3D1": {"category": "Combo Discrete", "x_bits": 8, "x_used": 8, "y_bits": 8, "y_used": 4, "wx_words": 0, "wy_words": 0, "desc": "8-in DC / 4-out Sinking DC"},
    "BX-12CD3D2": {"category": "Combo Discrete", "x_bits": 8, "x_used": 8, "y_bits": 8, "y_used": 4, "wx_words": 0, "wy_words": 0, "desc": "8-in DC / 4-out Sourcing DC"},
    "BX-16CD3D1": {"category": "Combo Discrete", "x_bits": 8, "x_used": 8, "y_bits": 8, "y_used": 8, "wx_words": 0, "wy_words": 0, "desc": "8-in DC / 8-out Sinking DC"},
    "BX-16CD3D2": {"category": "Combo Discrete", "x_bits": 8, "x_used": 8, "y_bits": 8, "y_used": 8, "wx_words": 0, "wy_words": 0, "desc": "8-in DC / 8-out Sourcing DC"},
    # Analog & Temperature Modules
    "BX-04AD-1": {"category": "Analog Input", "x_bits": 24, "y_bits": 0, "wx_words": 4, "wy_words": 0, "desc": "4-ch Current Analog Input (4 WX + 24 X status bits)"},
    "BX-04ADM-1": {"category": "Analog Input", "x_bits": 24, "y_bits": 0, "wx_words": 4, "wy_words": 0, "desc": "4-ch Current Analog Input Medium Res (4 WX + 24 X status bits)"},
    "BX-04AD-2B": {"category": "Analog Input", "x_bits": 24, "y_bits": 0, "wx_words": 4, "wy_words": 0, "desc": "4-ch Voltage Analog Input (4 WX + 24 X status bits)"},
    "BX-04AD-3": {"category": "Analog Input", "x_bits": 8, "x_used": 4, "y_bits": 0, "wx_words": 4, "wy_words": 0, "desc": "4-ch Universal Voltage/Current Input (4 WX + 4 X status bits, 8-bit aligned)"},
    "BX-08AD-1": {"category": "Analog Input", "x_bits": 24, "y_bits": 0, "wx_words": 8, "wy_words": 0, "desc": "8-ch Current Analog Input (8 WX + 24 X status bits)"},
    "BX-08AD-2B": {"category": "Analog Input", "x_bits": 24, "y_bits": 0, "wx_words": 8, "wy_words": 0, "desc": "8-ch Voltage Analog Input (8 WX + 24 X status bits)"},
    "BX-08AD-3": {"category": "Analog Input", "x_bits": 8, "y_bits": 0, "wx_words": 8, "wy_words": 0, "desc": "8-ch Universal Voltage/Current Input (8 WX + 8 X status bits)"},
    "BX-16AD-1": {"category": "Analog Input", "x_bits": 24, "y_bits": 0, "wx_words": 16, "wy_words": 0, "desc": "16-ch Current Analog Input (16 WX + 24 X status bits)"},
    "BX-16AD-2B": {"category": "Analog Input", "x_bits": 24, "y_bits": 0, "wx_words": 16, "wy_words": 0, "desc": "16-ch Voltage Analog Input (16 WX + 24 X status bits)"},
    "BX-04DA-1": {"category": "Analog Output", "x_bits": 16, "y_bits": 0, "wx_words": 0, "wy_words": 4, "desc": "4-ch Current Analog Output (4 WY + 16 X status bits)"},
    "BX-04DA-2B": {"category": "Analog Output", "x_bits": 16, "y_bits": 0, "wx_words": 0, "wy_words": 4, "desc": "4-ch Voltage Analog Output (4 WY + 16 X status bits)"},
    "BX-04DA-3": {"category": "Analog Output", "x_bits": 0, "y_bits": 0, "wx_words": 0, "wy_words": 4, "desc": "4-ch Universal Analog Output (4 WY)"},
    "BX-08DA-1": {"category": "Analog Output", "x_bits": 16, "y_bits": 0, "wx_words": 0, "wy_words": 8, "desc": "8-ch Current Analog Output (8 WY + 16 X status bits)"},
    "BX-08DA-2B": {"category": "Analog Output", "x_bits": 16, "y_bits": 0, "wx_words": 0, "wy_words": 8, "desc": "8-ch Voltage Analog Output (8 WY + 16 X status bits)"},
    "BX-08DA-3": {"category": "Analog Output", "x_bits": 0, "y_bits": 0, "wx_words": 0, "wy_words": 8, "desc": "8-ch Universal Analog Output (8 WY)"},
    "BX-2AD2DA-3": {"category": "Combo Analog", "x_bits": 8, "x_used": 2, "y_bits": 0, "wx_words": 2, "wy_words": 2, "desc": "2-in / 2-out Universal Analog"},
    "BX-4AD4DA-3": {"category": "Combo Analog", "x_bits": 8, "x_used": 4, "y_bits": 0, "wx_words": 4, "wy_words": 4, "desc": "4-in / 4-out Universal Analog"},
    "BX-04THM": {"category": "Temperature", "x_bits": 24, "y_bits": 0, "wx_words": 4, "wy_words": 0, "desc": "4-ch Thermocouple Input (4 WX + 24 X status bits)"},
    "BX-08THM": {"category": "Temperature", "x_bits": 24, "y_bits": 0, "wx_words": 8, "wy_words": 0, "desc": "8-ch Thermocouple Input (8 WX + 24 X status bits)"},
    "BX-06RTD": {"category": "Temperature", "x_bits": 24, "y_bits": 0, "wx_words": 6, "wy_words": 0, "desc": "6-ch RTD Input (6 WX + 24 X status bits)"},
    "BX-08NTC": {"category": "Temperature", "x_bits": 24, "y_bits": 0, "wx_words": 8, "wy_words": 0, "desc": "8-ch Thermistor Input (8 WX + 24 X status bits)"},
    "BX-04UT": {"category": "Temperature", "x_bits": 8, "y_bits": 0, "wx_words": 4, "wy_words": 0, "desc": "4-ch Universal Temperature Input"},
    "BX-08UT": {"category": "Temperature", "x_bits": 16, "y_bits": 0, "wx_words": 8, "wy_words": 0, "desc": "8-ch Universal Temperature Input"},
    # Communications, High-Speed, & Remote Base Controllers
    "BX-SERIO": {"category": "Communications", "x_bits": 0, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "4-Port Serial Communication Module (RS-232/485; creates 4 serial port devices)"},
    "BX-SERIO-2": {"category": "Communications", "x_bits": 0, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "4-Port RS-232 Serial Module w/ Hardware Flow Control"},
    "BX-SERIO-4": {"category": "Communications", "x_bits": 0, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "4-Port RS-422 Serial Module"},
    "BX-HSIO1": {"category": "Specialty", "x_bits": 0, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "High-Speed I/O Module (Sinking)"},
    "BX-HSIO2": {"category": "Specialty", "x_bits": 0, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "High-Speed I/O Module (Sourcing)"},
    "BX-DMIO-M": {"category": "Remote I/O Controller", "x_bits": 0, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "120-240 VAC Do-more Ethernet Remote I/O Base Controller (up to 8 expansion modules)"},
    "BX-DMIO-M-D": {"category": "Remote I/O Controller", "x_bits": 0, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "12-24 VDC Do-more Ethernet Remote I/O Base Controller (up to 8 expansion modules)"},
    "BX-EBC100-M": {"category": "Remote I/O Controller", "x_bits": 0, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "120-240 VAC Ethernet Base Controller"},
    "BX-EBC100-M-D": {"category": "Remote I/O Controller", "x_bits": 0, "y_bits": 0, "wx_words": 0, "wy_words": 0, "desc": "12-24 VDC Ethernet Base Controller"},
}

BRX_IO_MAPPING_RULES: dict[str, str] = {
    "byte_alignment": (
        "All discrete input (X) and output (Y) allocations align to 8-bit byte boundaries."
    ),
    "cpu_36pt_analog_status_offset": (
        "BX-DM1E-36* and BX-DM1-36* CPUs have 20 onboard discrete inputs (X0..X19) PLUS 4 onboard "
        "analog input status bits reserved at X20..X23 (24 bits = 3 bytes). Therefore, the FIRST "
        "expansion module discrete input on a 36-point BRX CPU starts at X24 (NOT X20)!"
    ),
    "twelve_point_module_stride": (
        "12-point discrete modules (BX-12TA, BX-12TD1, BX-12TD2, BX-12TR, BX-12ND3, BX-012NA, BX-12NB) "
        "allocate a full 16-bit stride (2 bytes). Points +0..+11 are active and +12..+15 are unused "
        "(e.g., BX-12TA at Y48 uses Y48..Y59 and reserves Y60..Y63; the next output module starts at Y64)."
    ),
    "onboard_4_20ma_scaling": (
        "Onboard BRX 4-20 mA analog inputs map 0-20 mA across 0..32767 counts, so 4 mA = 6553 counts "
        "and 20 mA = 32767 counts (use SCALE with InMin=6553, InMax=32767)."
    ),
}

# ---------------------------------------------------------------------------
# Built-in Memory Blocks & Data Types
# ---------------------------------------------------------------------------

MEMORY_BLOCKS: dict[str, dict[str, Any]] = {
    "X": {"type": "bit", "description": "Physical Discrete Inputs (read-only from ladder unless forced/mapped)", "default_size": 1024},
    "Y": {"type": "bit", "description": "Physical Discrete Outputs", "default_size": 1024},
    "C": {"type": "bit", "description": "Internal Control Relays (general-purpose bits)", "default_size": 2048},
    "GX": {"type": "bit", "description": "Global Remote / Peer Inputs", "default_size": 1024},
    "GY": {"type": "bit", "description": "Global Remote / Peer Outputs", "default_size": 1024},
    "WX": {"type": "sword", "description": "Physical Analog/Word Inputs (16-bit signed)", "default_size": 256},
    "WY": {"type": "sword", "description": "Physical Analog/Word Outputs (16-bit signed)", "default_size": 256},
    "V": {"type": "uword", "description": "Unsigned 16-bit Word memory (0..65535), ONLY memory block allowed as array index registers", "default_size": 4096},
    "N": {"type": "sword", "description": "Signed 16-bit Integer memory (-32768..32767)", "default_size": 4096},
    "D": {"type": "sdword", "description": "Signed 32-bit Double Word memory (-2147483648..2147483647)", "default_size": 4096},
    "R": {"type": "real", "description": "32-bit IEEE-754 Floating-Point Real memory", "default_size": 4096},
    "T": {"type": "struct:TIMER", "description": "Timer structures (.Acc, .Done, .Zero, .Timing, .Reset, .EN, .TT, .DN)", "default_size": 256},
    "CT": {"type": "struct:COUNTER", "description": "Counter structures (.Acc, .Done, .Zero, .Up, .Down, .Reset)", "default_size": 256},
    "SS": {"type": "string", "description": "Short Strings (max 64 chars)", "default_size": 128},
    "SL": {"type": "string", "description": "Long Strings (max 256 chars)", "default_size": 64},
    "MC": {"type": "bit", "description": "Modbus Coils (sandboxed R/W via Modbus FC 1/5/15; Modbus addr 1 -> MC1)", "default_size": 1024},
    "MI": {"type": "bit", "description": "Modbus Discrete Inputs (sandboxed R/O via Modbus FC 2; Modbus addr 1 -> MI1)", "default_size": 1024},
    "MHR": {"type": "sword", "description": "Modbus Holding Registers (sandboxed R/W via Modbus FC 3/6/16; Modbus 40001 -> MHR1)", "default_size": 2048},
    "MIR": {"type": "sword", "description": "Modbus Input Registers (sandboxed R/O via Modbus FC 4; Modbus 30001 -> MIR1)", "default_size": 2048},
    "DLX": {"type": "bit", "description": "DirectLOGIC K-Sequence Inputs (octal)", "default_size": 512},
    "DLY": {"type": "bit", "description": "DirectLOGIC K-Sequence Outputs (octal)", "default_size": 512},
    "DLC": {"type": "bit", "description": "DirectLOGIC K-Sequence Control Relays (octal)", "default_size": 512},
    "DLV": {"type": "uword", "description": "DirectLOGIC K-Sequence V-Memory (octal)", "default_size": 2048},
    "ST": {"type": "bit", "description": "System Status Bits ($FirstScan=ST0, $On=ST1, $Off=ST2, $1Second=ST4, $IOError=ST152, etc.)"},
    "DST": {"type": "sdword", "description": "System Status Double Words ($ScanCounter=DST0, $ScanTime=DST1, $PLCMode=DST10, $IPAddress=DST18, etc.)"},
    "SDT": {"type": "struct:DATETIME", "description": "System Date/Time structures (SDT0=$Now, SDT1=$SysShutdown, SDT2=$SysStartup)"},
    "S": {"type": "bit", "description": "Stage bits scoped to current Program code-block (S0..S127)"},
    "SG": {"type": "bit", "description": "Stage alias (in SG instructions)"},
}

# Valid cast suffixes in Do-more (note: KBDmR.dll rejects redundant size matching base width,
# e.g. V0:SW is illegal -> use V0:S; narrowing casts require an offset, e.g. V0:UB0, D0:UW0, V0:0)
CAST_SUFFIXES: set[str] = {
    "U", "S", "R", "BCD",
    "B", "UB", "SB", "B0", "B1", "B2", "B3", "UB0", "UB1", "UB2", "UB3", "SB0", "SB1", "SB2", "SB3",
    "W", "UW", "SW", "W0", "W1", "UW0", "UW1", "SW0", "SW1",
    "D", "UD", "SD",
    *[str(i) for i in range(32)],
}

SYSTEM_ELEMENTS: dict[str, dict[str, str]] = {
    "ST0": {"nickname": "$FirstScan", "desc": "ON only during the first scan after STOP->RUN transition"},
    "ST1": {"nickname": "$On", "desc": "Always ON"},
    "ST2": {"nickname": "$Off", "desc": "Always OFF"},
    "ST3": {"nickname": "$10ms", "desc": "10ms clock toggle bit"},
    "ST4": {"nickname": "$1Second", "desc": "1 second clock bit (500ms ON / 500ms OFF)"},
    "ST5": {"nickname": "$100ms", "desc": "100ms clock bit (50ms ON / 50ms OFF)"},
    "ST6": {"nickname": "$50ms", "desc": "50ms clock bit"},
    "ST7": {"nickname": "$1Minute", "desc": "1 minute clock bit"},
    "ST16": {"nickname": "$Clock24Hr", "desc": "24-hour clock flag"},
    "ST23": {"nickname": "$TimeSynced", "desc": "ON when TimeSync client is synchronized"},
    "ST36": {"nickname": "$EnableMsgDump", "desc": "Enables SMTP/protocol diagnostic dump to DMLogger"},
    "ST128": {"nickname": "$OutOfRange", "desc": "ON if math/index/conversion out-of-range error occurred"},
    "ST129": {"nickname": "$DivByZero", "desc": "ON if division by zero occurred"},
    "ST130": {"nickname": "$Overflow", "desc": "ON if arithmetic overflow occurred"},
    "ST152": {"nickname": "$IOError", "desc": "ON if any I/O master reports a module error"},
    "ST153": {"nickname": "$BatteryLow", "desc": "ON if CPU backup battery is low or missing"},
    "ST192": {"nickname": "$PgmSwap", "desc": "ON during run-mode program buffer swap"},
    "ST194": {"nickname": "$SysConfigUpdate", "desc": "ON while system config is updating"},
    "ST768": {"nickname": "$SummerTime", "desc": "Set ON to add +1h Daylight Savings to $LocalTime (retentive)"},
    "DST0": {"nickname": "$ScanCounter", "desc": "Total scans since last STOP->RUN transition"},
    "DST1": {"nickname": "$ScanTime", "desc": "Filtered average scan time in microseconds"},
    "DST2": {"nickname": "$MinScanTime", "desc": "Shortest scan time in microseconds"},
    "DST3": {"nickname": "$MaxScanTime", "desc": "Longest scan time in microseconds"},
    "DST4": {"nickname": "$ElapsedTicks", "desc": "Last scan elapsed time in microseconds"},
    "DST10": {"nickname": "$PLCMode", "desc": "Current PLC mode: 2 = STOP (PROGRAM), 3 = RUN"},
    "DST11": {"nickname": "$ModeSwitch", "desc": "Physical mode switch position (RUN/TERM/STOP)"},
    "DST18": {"nickname": "$IPAddress", "desc": "On-board Ethernet IP address (32-bit packed)"},
    "DST19": {"nickname": "$NetMask", "desc": "On-board Ethernet Subnet Mask (32-bit packed)"},
    "DST20": {"nickname": "$Gateway", "desc": "On-board Ethernet Gateway IP (32-bit packed)"},
    "DST21": {"nickname": "$UTC", "desc": "Current UTC Unix epoch seconds"},
    "DST22": {"nickname": "$LocalTime", "desc": "Current Local Time epoch seconds"},
    "DST23": {"nickname": "$WatchdogTimeVal", "desc": "Software watchdog timeout in milliseconds"},
    "DST28": {"nickname": "$IOMasterErrors", "desc": "Bitmask of I/O masters reporting errors (bit 0=Local, bit 1=EthIO)"},
    "DST30": {"nickname": "$LastError0", "desc": "Most recent runtime error code"},
    "DST31": {"nickname": "$LastErrorAddr0", "desc": "Instruction address of most recent error"},
    "DST32": {"nickname": "$LastError1", "desc": "2nd most recent error code"},
    "DST33": {"nickname": "$LastErrorAddr1", "desc": "Address of 2nd most recent error"},
    "DST34": {"nickname": "$LastError2", "desc": "3rd most recent error code"},
    "DST35": {"nickname": "$LastErrorAddr2", "desc": "Address of 3rd most recent error"},
    "DST36": {"nickname": "$LastError3", "desc": "4th most recent error code"},
    "DST37": {"nickname": "$LastErrorAddr3", "desc": "Address of 4th most recent error"},
    "DST52": {"nickname": "$PLCType", "desc": "CPU type ID (1=DM-SIM, 6=BRX-DM1, 7=BRX-DM1E)"},
    "DST53": {"nickname": "$PLCSubType", "desc": "BRX CPU subtype identifier"},
    "DST68": {"nickname": "$TLSTimeslice", "desc": "TLS handshake timeslice per scan (microseconds)"},
    "SDT0": {"nickname": "$Now", "desc": "Current Date/Time struct (.Year, .Month, .Day, .DayOfWeek, .Hour, .Minute, .Second)"},
    "SDT1": {"nickname": "$SysShutdown", "desc": "Date/Time of last PLC shutdown"},
    "SDT2": {"nickname": "$SysStartup", "desc": "Date/Time of last PLC startup"},
}

# ---------------------------------------------------------------------------
# Complete Do-more Designer 2.11.1 Instruction Catalog
# ---------------------------------------------------------------------------

CONTACT_STARTERS: dict[str, dict[str, Any]] = {
    "STR": {"category": "Contact", "min_args": 1, "max_args": 2, "desc": "Start rung with Normally Open contact (1 arg) or >= relational (2 args)"},
    "STRN": {"category": "Contact", "min_args": 1, "max_args": 2, "desc": "Start rung with Normally Closed contact (1 arg) or < relational (2 args)"},
    "STRPD": {"category": "Contact", "min_args": 1, "max_args": 1, "desc": "Start rung with Positive Differential (rising edge) contact"},
    "STRND": {"category": "Contact", "min_args": 1, "max_args": 1, "desc": "Start rung with Negative Differential (falling edge) contact"},
    "STRE": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Start rung if A == B"},
    "STRNE": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Start rung if A != B"},
    "STRGT": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Start rung if A > B"},
    "STRGE": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Start rung if A >= B"},
    "STRLT": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Start rung if A < B"},
    "STRLE": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Start rung if A <= B"},
    "STRD": {"category": "Contact", "min_args": 1, "max_args": 1, "desc": "Start rung with Delta (value changed) contact"},
}

CONTACT_COMBINERS: dict[str, dict[str, Any]] = {
    "AND": {"category": "Contact", "min_args": 1, "max_args": 2, "desc": "Series Normally Open contact"},
    "ANDN": {"category": "Contact", "min_args": 1, "max_args": 2, "desc": "Series Normally Closed contact"},
    "ANDPD": {"category": "Contact", "min_args": 1, "max_args": 1, "desc": "Series Positive Differential contact"},
    "ANDND": {"category": "Contact", "min_args": 1, "max_args": 1, "desc": "Series Negative Differential contact"},
    "ANDE": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Series If Equal contact"},
    "ANDNE": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Series If Not Equal contact"},
    "ANDGT": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Series If Greater Than contact"},
    "ANDGE": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Series If Greater Than or Equal contact"},
    "ANDLT": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Series If Less Than contact"},
    "ANDLE": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Series If Less Than or Equal contact"},
    "ANDD": {"category": "Contact", "min_args": 1, "max_args": 1, "desc": "Series Delta contact"},
    "OR": {"category": "Contact", "min_args": 1, "max_args": 2, "desc": "Parallel Normally Open contact"},
    "ORN": {"category": "Contact", "min_args": 1, "max_args": 2, "desc": "Parallel Normally Closed contact"},
    "ORPD": {"category": "Contact", "min_args": 1, "max_args": 1, "desc": "Parallel Positive Differential contact"},
    "ORND": {"category": "Contact", "min_args": 1, "max_args": 1, "desc": "Parallel Negative Differential contact"},
    "ORE": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Parallel If Equal contact"},
    "ORNE": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Parallel If Not Equal contact"},
    "ORGT": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Parallel If Greater Than contact"},
    "ORGE": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Parallel If Greater Than or Equal contact"},
    "ORLT": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Parallel If Less Than contact"},
    "ORLE": {"category": "Contact", "min_args": 2, "max_args": 2, "desc": "Parallel If Less Than or Equal contact"},
    "ORD": {"category": "Contact", "min_args": 1, "max_args": 1, "desc": "Parallel Delta contact"},
    "ANDSTR": {"category": "Stack", "min_args": 0, "max_args": 0, "desc": "AND top two logic branches on stack"},
    "ORSTR": {"category": "Stack", "min_args": 0, "max_args": 0, "desc": "OR top two logic branches on stack"},
    "ANDPDPF": {"category": "Powerflow", "min_args": 0, "max_args": 0, "desc": "Leading Edge Powerflow Modifier (one-shot on rising powerflow)"},
    "ANDNDPF": {"category": "Powerflow", "min_args": 0, "max_args": 0, "desc": "Trailing Edge Powerflow Modifier (one-shot on falling powerflow)"},
    "NOT": {"category": "Powerflow", "min_args": 0, "max_args": 0, "desc": "Invert Powerflow (note: DirectSOFT 'INV' is NOT valid in Do-more)"},
}

REJECTED_MNEMONICS: dict[str, str] = {
    "INV": "INV is not valid in Do-more Designer 2.11.x; use NOT instead.",
}

OUTPUT_AND_BOX_INSTRUCTIONS: dict[str, dict[str, Any]] = {
    # Coils / Bit Outputs
    "OUT": {"category": "Coil", "syntax": "OUT <bit>", "desc": "Output Coil"},
    "OUTI": {"category": "Coil", "syntax": "OUTI <Y_bit>", "desc": "Immediate Output Coil"},
    "SET": {"category": "Coil", "syntax": "SET <bit>", "desc": "Latch (Set) Bit ON"},
    "SETI": {"category": "Coil", "syntax": "SETI <Y_bit>", "desc": "Immediate Set Bit ON"},
    "SETR": {"category": "Coil", "syntax": "SETR <start_bit> <end_bit>", "desc": "Set Range of Bits ON"},
    "RST": {"category": "Coil", "syntax": "RST <bit>", "desc": "Unlatch (Reset) Bit OFF"},
    "RSTI": {"category": "Coil", "syntax": "RSTI <Y_bit>", "desc": "Immediate Reset Bit OFF"},
    "RSTR": {"category": "Coil", "syntax": "RSTR <start_bit> <end_bit>", "desc": "Reset Range of Bits OFF"},
    "PD": {"category": "Coil", "syntax": "PD <bit>", "desc": "Leading Edge One-Shot Coil"},
    "ND": {"category": "Coil", "syntax": "ND <bit>", "desc": "Trailing Edge One-Shot Coil"},
    "PONOFF": {"category": "Coil", "syntax": "PONOFF <bit>", "desc": "Push On / Push Off toggle coil"},
    "DEBOUNCE": {"category": "Coil", "syntax": "DEBOUNCE <on_ms> <off_ms> <out_bit>", "desc": "Debounce discrete signal"},
    "FLASHER": {"category": "Coil", "syntax": "FLASHER <on_ms> <off_ms> <out_bit>", "desc": "Cycle Output ON/OFF"},
    "TIMEDOUT": {"category": "Coil", "syntax": "TIMEDOUT <time_ms> <out_bit>", "desc": "Timed Output"},
    "INI": {"category": "Coil", "syntax": "INI <src> <dst>", "desc": "Immediate Discrete Input read"},
    "SR": {"category": "Coil", "syntax": "SR <start_bit> <end_bit>", "desc": "Shift Register (3 input legs: Data, Clock, Reset)"},
    "NOP": {"category": "Coil", "syntax": "NOP", "desc": "No Operation (unconditional placeholder rung)"},
    "END": {"category": "Coil", "syntax": "END", "desc": "End Program or Task"},
    # Timers / Counters / Drum
    "TMR": {"category": "Timer/Counter", "syntax": "TMR <T_struct> <preset_ms>", "desc": "Up Timer (1ms resolution)"},
    "TMRA": {"category": "Timer/Counter", "syntax": "TMRA <T_struct> <preset_ms>", "desc": "Accumulating Up Timer (2 input legs: Enable, Reset)"},
    "TMRDOWN": {"category": "Timer/Counter", "syntax": "TMRDOWN <T_struct> <preset_ms>", "desc": "Down Timer"},
    "TMRADOWN": {"category": "Timer/Counter", "syntax": "TMRADOWN <T_struct> <preset_ms>", "desc": "Accumulating Down Timer"},
    "TMRAG": {"category": "Timer/Counter", "syntax": "TMRAG <T_struct> <preset_ms>", "desc": "Global Accumulating Up Timer"},
    "ONDTMR": {"category": "Timer/Counter", "syntax": "ONDTMR <T_struct> <preset_ms> <out_bit>", "desc": "On-Delay Timer"},
    "OFFDTMR": {"category": "Timer/Counter", "syntax": "OFFDTMR <T_struct> <preset_ms> <out_bit>", "desc": "Off-Delay Timer"},
    "RSTT": {"category": "Timer/Counter", "syntax": "RSTT <T_struct>", "desc": "Reset Timer"},
    "CNT": {"category": "Timer/Counter", "syntax": "CNT <CT_struct> <preset>", "desc": "Up Counter (2 input legs: Count, Reset)"},
    "CNTDN": {"category": "Timer/Counter", "syntax": "CNTDN <CT_struct> <preset>", "desc": "Down Counter"},
    "UDC": {"category": "Timer/Counter", "syntax": "UDC <CT_struct> <preset>", "desc": "Up/Down Counter (3 input legs: Up, Down, Reset)"},
    "UDCG": {"category": "Timer/Counter", "syntax": "UDCG <CT_struct> <preset>", "desc": "Global Up/Down Counter"},
    "RSTCT": {"category": "Timer/Counter", "syntax": "RSTCT <CT_struct>", "desc": "Reset Counter"},
    "DRUM": {"category": "Timer/Counter", "syntax": "DRUM <DR_struct> ...", "desc": "Drum Sequencer"},
    "FREQCNT": {"category": "Timer/Counter", "syntax": "FREQCNT ...", "desc": "Frequency Counter"},
    "FREQTMR": {"category": "Timer/Counter", "syntax": "FREQTMR ...", "desc": "Frequency Timer"},
    # Math
    "MATH": {"category": "Math", "syntax": 'MATH <dst> "<expression>"', "desc": "Calculate rich C-like expression (SIN, COS, ABS, SQRT, IF, MIN, MAX, SUMR, AVGR, TOINT, TOREAL, etc.)"},
    "INC": {"category": "Math", "syntax": "INC <elem>", "desc": "Increment Value by 1"},
    "DEC": {"category": "Math", "syntax": "DEC <elem>", "desc": "Decrement Value by 1"},
    "LERP": {"category": "Math", "syntax": "LERP ...", "desc": "Linear Interpolation"},
    "RANDSEED": {"category": "Math", "syntax": "RANDSEED <seed>", "desc": "Random Number Seed"},
    "TESTNUM": {"category": "Math", "syntax": "TESTNUM <real> <nan_bit> <inf_bit>", "desc": "Classify Numeric Value Types"},
    # Analog / Process / PID
    "SCALE": {"category": "Analog/Process", "syntax": "SCALE <in> <in_min> <in_max> <out_min> <out_max> <out>", "desc": "Linear Scale Value"},
    "CLAMP": {"category": "Analog/Process", "syntax": "CLAMP <in> <low> <high> <out>", "desc": "Limit Range"},
    "DEADBAND": {"category": "Analog/Process", "syntax": "DEADBAND <in> <low> <high> <out>", "desc": "Set Outside Deadband"},
    "FILTER": {"category": "Analog/Process", "syntax": "FILTER ...", "desc": "First Order Low-Pass Filter"},
    "INTEGRAT": {"category": "Analog/Process", "syntax": "INTEGRAT ...", "desc": "Integrate Over Time"},
    "SLOPE": {"category": "Analog/Process", "syntax": "SLOPE ...", "desc": "Calculate Slope"},
    "RANGECHECK": {"category": "Analog/Process", "syntax": "RANGECHECK ...", "desc": "Value In/Out of Range"},
    "ALHILO": {"category": "Analog/Process", "syntax": "ALHILO ...", "desc": "High/Low Alarm"},
    "ALDEV": {"category": "Analog/Process", "syntax": "ALDEV ...", "desc": "Deviation Alarm"},
    "ALRATE": {"category": "Analog/Process", "syntax": "ALRATE ...", "desc": "Rate of Change Alarm"},
    "PID": {"category": "Analog/Process", "syntax": "PID <pid_struct> ...", "desc": "Closed Loop PID Controller"},
    "PIDINIT": {"category": "Analog/Process", "syntax": "PIDINIT <pid_struct> <sample_ms> <P> <I> <D>", "desc": "Set PID Tuning Constants"},
    "RAMPSOAK": {"category": "Analog/Process", "syntax": "RAMPSOAK <rs_struct> ...", "desc": "Ramp / Soak Profile"},
    "TIMEPROP": {"category": "Analog/Process", "syntax": "TIMEPROP ...", "desc": "Time Proportional Control"},
    # Data Manipulation
    "MOVE": {"category": "Data", "syntax": "MOVE <src> <dst>", "desc": "Move Single Value"},
    "MOVER": {"category": "Data", "syntax": "MOVER <src_start> <count> <dst_start>", "desc": "Move Range of Values"},
    "MOVEBIT": {"category": "Data", "syntax": "MOVEBIT <src_bit> <dst_bit>", "desc": "Move Single Bit"},
    "COPY": {"category": "Data", "syntax": "COPY <src1> <dst1> ...", "desc": "Multi-pair Copy Data"},
    "MEMCOPY": {"category": "Data", "syntax": "MEMCOPY <src> <dst> <count>", "desc": "Copy Memory Range"},
    "MEMCLEAR": {"category": "Data", "syntax": "MEMCLEAR <start> <count>", "desc": "Clear Memory Range to 0"},
    "INIT": {"category": "Data", "syntax": "INIT <dst> <val> ...", "desc": "Initialize Data"},
    "SETNUMR": {"category": "Data", "syntax": "SETNUMR <start> <end> <val>", "desc": "Set Numeric Range"},
    "PUBLISH": {"category": "Data", "syntax": "PUBLISH <src> <dst> ...", "desc": "Translate from Do-more native to Modbus/external buffer (supports byte/word swap)"},
    "SUBSCRIB": {"category": "Data", "syntax": "SUBSCRIB <src> <dst> ...", "desc": "Translate from Modbus/external buffer to Do-more native"},
    "MAPIO": {"category": "Data", "syntax": "MAPIO ...", "desc": "Map Inputs and Outputs"},
    "SWAPB": {"category": "Data", "syntax": "SWAPB <src> <dst> ...", "desc": "Swap Bytes/Words"},
    "BCDTO": {"category": "Data", "syntax": "BCDTO <src> <dst>", "desc": "BCD to Integer/Real"},
    "TOBCD": {"category": "Data", "syntax": "TOBCD <src> <dst>", "desc": "Integer/Real to BCD"},
    "GRAY": {"category": "Data", "syntax": "GRAY <src> <dst>", "desc": "Gray Code to Integer"},
    "DECO": {"category": "Data", "syntax": "DECO <src> <dst>", "desc": "Decode to Set Bit"},
    "ENCO": {"category": "Data", "syntax": "ENCO <src> <dst>", "desc": "Encode Bit Position"},
    "SEG": {"category": "Data", "syntax": "SEG <src> <dst>", "desc": "Hex/BCD to 7-Segment"},
    "ROTL": {"category": "Data", "syntax": "ROTL <src> <bits> <dst>", "desc": "Rotate Left"},
    "ROTR": {"category": "Data", "syntax": "ROTR <src> <bits> <dst>", "desc": "Rotate Right"},
    "SUMBITS": {"category": "Data", "syntax": "SUMBITS <src> <dst>", "desc": "Count ON Bits"},
    "ISCLEAR": {"category": "Data", "syntax": "ISCLEAR <struct> <bit>", "desc": "Is Structure Cleared"},
    "DATAINFO": {"category": "Data", "syntax": "DATAINFO ...", "desc": "Query Data Memory Info"},
    "REFWRITE": {"category": "Data", "syntax": "REFWRITE ...", "desc": "Write Value Indirectly"},
    "FIFOLOAD": {"category": "Data", "syntax": "FIFOLOAD ...", "desc": "Load FIFO Queue"},
    "FIFOUNLOAD": {"category": "Data", "syntax": "FIFOUNLOAD ...", "desc": "Unload FIFO Queue"},
    "FIFORESET": {"category": "Data", "syntax": "FIFORESET ...", "desc": "Reset FIFO Queue"},
    "LIFOLOAD": {"category": "Data", "syntax": "LIFOLOAD ...", "desc": "Load LIFO Queue"},
    "LIFOUNLOAD": {"category": "Data", "syntax": "LIFOUNLOAD ...", "desc": "Unload LIFO Queue"},
    "LIFORESET": {"category": "Data", "syntax": "LIFORESET ...", "desc": "Reset LIFO Queue"},
    # Program Control & Stages
    "SG": {"category": "Stage", "syntax": "SG <S_bit>", "desc": "Stage header (Program code-blocks ONLY)", "program_only": True, "unconditional": True},
    "JMP": {"category": "Stage", "syntax": "JMP <S_bit>", "desc": "Jump to Stage (disables current stage, enables target)", "program_only": True},
    "JMPI": {"category": "Stage", "syntax": "JMPI <index> <S_list...>", "desc": "Indexed Jump to Stage", "program_only": True},
    "SGDIVRG": {"category": "Stage", "syntax": "SGDIVRG <S_bits...>", "desc": "Jump to Multiple Stages", "program_only": True},
    "SGCONVRG": {"category": "Stage", "syntax": "SGCONVRG <S_bits...>", "desc": "Converge Multiple Stages", "program_only": True, "unconditional": True},
    "SGSET": {"category": "Stage", "syntax": "SGSET <S_bit>", "desc": "Enable Stage without disabling current"},
    "SGSETI": {"category": "Stage", "syntax": "SGSETI ...", "desc": "Indexed Enable Stage"},
    "SGRST": {"category": "Stage", "syntax": "SGRST <S_bit>", "desc": "Disable Stage"},
    "SGRSTI": {"category": "Stage", "syntax": "SGRSTI ...", "desc": "Indexed Disable Stage"},
    "SGRSTR": {"category": "Stage", "syntax": "SGRSTR <start_S> <end_S>", "desc": "Disable Range of Stages"},
    "RUN": {"category": "Program Control", "syntax": "RUN <ProgramName>", "desc": "Start executing a Program code-block"},
    "ENTASK": {"category": "Program Control", "syntax": "ENTASK <TaskName> ...", "desc": "Enable Task code-block (continuous, once, or periodic interval)"},
    "CALL": {"category": "Program Control", "syntax": "CALL <SubroutineName> ...", "desc": "Call Subroutine with optional IN/OUT parameters"},
    "RET": {"category": "Program Control", "syntax": "RET", "desc": "Return from Subroutine"},
    "RETC": {"category": "Program Control", "syntax": "RETC", "desc": "Conditional Return from Subroutine"},
    "EXIT": {"category": "Program Control", "syntax": "EXIT", "desc": "Gracefully terminate current Program or Task"},
    "HALT": {"category": "Program Control", "syntax": "HALT <CodeBlockName>", "desc": "Forcefully halt target Program or Task"},
    "SUSPEND": {"category": "Program Control", "syntax": "SUSPEND <CodeBlockName>", "desc": "Suspend Program or Task"},
    "RESTART": {"category": "Program Control", "syntax": "RESTART <CodeBlockName>", "desc": "Restart Program or Task"},
    "YIELD": {"category": "Program Control", "syntax": "YIELD", "desc": "Yield remaining scan slice"},
    "ENDC": {"category": "Program Control", "syntax": "ENDC", "desc": "Conditional End of Code Block"},
    "GOTO": {"category": "Program Control", "syntax": "GOTO <label>", "desc": "Go To Label"},
    "LABEL": {"category": "Program Control", "syntax": "LABEL <label>", "desc": "Program Label", "unconditional": True},
    "STOP": {"category": "Program Control", "syntax": "STOP", "desc": "Switch CPU to PROGRAM mode"},
    "REBOOT": {"category": "Program Control", "syntax": "REBOOT", "desc": "Reboot PLC"},
    "WATCHDOG": {"category": "Program Control", "syntax": "WATCHDOG", "desc": "Force Watchdog Error"},
    "INTCONFIG": {"category": "Program Control", "syntax": "INTCONFIG ...", "desc": "Configure Interrupts"},
    "INTDECONFIG": {"category": "Program Control", "syntax": "INTDECONFIG ...", "desc": "Deconfigure Interrupt"},
    "INTRESUME": {"category": "Program Control", "syntax": "INTRESUME", "desc": "Resume Interrupts"},
    "INTSUSPEND": {"category": "Program Control", "syntax": "INTSUSPEND", "desc": "Suspend Interrupts"},
    # Looping
    "FOR": {"category": "Looping", "syntax": "FOR <idx> <from> <to> <step>", "desc": "For Loop start"},
    "NEXT": {"category": "Looping", "syntax": "NEXT", "desc": "For Loop end", "unconditional": True},
    "WHILE": {"category": "Looping", "syntax": "WHILE", "desc": "Loop while powerflow is true"},
    "WEND": {"category": "Looping", "syntax": "WEND", "desc": "While loop end", "unconditional": True},
    "REPEAT": {"category": "Looping", "syntax": "REPEAT", "desc": "Repeat loop start"},
    "UNTIL": {"category": "Looping", "syntax": "UNTIL", "desc": "Repeat until powerflow is true"},
    "BREAK": {"category": "Looping", "syntax": "BREAK", "desc": "Exit current loop"},
    "CONTINUE": {"category": "Looping", "syntax": "CONTINUE", "desc": "Skip to loop end"},
    # High-Speed / Axis (BRX)
    "AXCONFIG": {"category": "BRX High-Speed/Axis", "syntax": "AXCONFIG ...", "desc": "Configure BRX Motion Axis"},
    "AXHOME": {"category": "BRX High-Speed/Axis", "syntax": "AXHOME ...", "desc": "Axis Home Search"},
    "AXJOG": {"category": "BRX High-Speed/Axis", "syntax": "AXJOG ...", "desc": "Axis Jog Mode"},
    "AXPOSTRAP": {"category": "BRX High-Speed/Axis", "syntax": "AXPOSTRAP ...", "desc": "Axis Trapezoidal Position Move"},
    "AXPOSSCRV": {"category": "BRX High-Speed/Axis", "syntax": "AXPOSSCRV ...", "desc": "Axis S-Curve Position Move"},
    "AXVEL": {"category": "BRX High-Speed/Axis", "syntax": "AXVEL ...", "desc": "Axis Velocity Mode"},
    "AXCAM": {"category": "BRX High-Speed/Axis", "syntax": "AXCAM ...", "desc": "Axis Electronic Camming"},
    "AXGEAR": {"category": "BRX High-Speed/Axis", "syntax": "AXGEAR ...", "desc": "Axis Electronic Gearing"},
    "AXFOLLOW": {"category": "BRX High-Speed/Axis", "syntax": "AXFOLLOW ...", "desc": "Axis Position Following"},
    "AXSCRIPT": {"category": "BRX High-Speed/Axis", "syntax": "AXSCRIPT ...", "desc": "Axis Motion Script"},
    "AXRSTFAULT": {"category": "BRX High-Speed/Axis", "syntax": "AXRSTFAULT ...", "desc": "Reset Axis Fault"},
    "AXSETPROP": {"category": "BRX High-Speed/Axis", "syntax": "AXSETPROP ...", "desc": "Set Axis Properties"},
    "HSCNT": {"category": "BRX High-Speed/Axis", "syntax": "HSCNT ...", "desc": "High Speed Counter"},
    "HSEDGE": {"category": "BRX High-Speed/Axis", "syntax": "HSEDGE ...", "desc": "High Speed Edge Timer"},
    "HSPULSEC": {"category": "BRX High-Speed/Axis", "syntax": "HSPULSEC ...", "desc": "High Speed Pulse Catch"},
    "PWMOUT": {"category": "BRX High-Speed/Axis", "syntax": "PWMOUT ...", "desc": "Pulse Width Modulated Output"},
    "TDOPRESET": {"category": "BRX High-Speed/Axis", "syntax": "TDOPRESET ...", "desc": "Table Driven Output Preset Table"},
    "TDOPLS": {"category": "BRX High-Speed/Axis", "syntax": "TDOPLS ...", "desc": "Table Driven Output PLS"},
    "TDODECFG": {"category": "BRX High-Speed/Axis", "syntax": "TDODECFG ...", "desc": "Deconfigure Table Driven Output"},
    # Protocols / Ethernet / IIoT / 2.11 Security
    "MRX": {"category": "Protocol", "syntax": "MRX <device> ...", "desc": "Modbus Network Read (Client/Master)"},
    "MWX": {"category": "Protocol", "syntax": "MWX <device> ...", "desc": "Modbus Network Write (Client/Master)"},
    "MSREGRD": {"category": "Protocol", "syntax": "MSREGRD ...", "desc": "Modbus Scanner Register Read"},
    "MSREGWR": {"category": "Protocol", "syntax": "MSREGWR ...", "desc": "Modbus Scanner Register Write"},
    "RX": {"category": "Protocol", "syntax": "RX ...", "desc": "Do-more Network Read"},
    "WX": {"category": "Protocol", "syntax": "WX ...", "desc": "Do-more Network Write"},
    "DLRX": {"category": "Protocol", "syntax": "DLRX ...", "desc": "DirectLOGIC Network Read"},
    "DLWX": {"category": "Protocol", "syntax": "DLWX ...", "desc": "DirectLOGIC Network Write"},
    "EIPMSG": {"category": "Protocol", "syntax": "EIPMSG ...", "desc": "Send EtherNet/IP Explicit Message"},
    "PEERLINK": {"category": "Protocol", "syntax": "PEERLINK ...", "desc": "Share Global Peerlink Data"},
    "GSREGRD": {"category": "Protocol", "syntax": "GSREGRD ...", "desc": "GS EDrive Register Read"},
    "GSREGWR": {"category": "Protocol", "syntax": "GSREGWR ...", "desc": "GS EDrive Register Write"},
    "HTTPCMD": {"category": "IIoT/Protocol", "syntax": "HTTPCMD ...", "desc": "Execute HTTP/HTTPS Request (GET/POST/PUT/DELETE/HEAD)"},
    "JSONBUILD": {"category": "IIoT/Protocol", "syntax": "JSONBUILD ...", "desc": "Build JSON String"},
    "JSONPARSE": {"category": "IIoT/Protocol", "syntax": "JSONPARSE ...", "desc": "Parse JSON String"},
    "MQTTPUB": {"category": "IIoT/Protocol", "syntax": "MQTTPUB ...", "desc": "Publish MQTT/MQTTS Topic (Sparkplug B supported in 2.11)"},
    "MQTTSUB": {"category": "IIoT/Protocol", "syntax": "MQTTSUB ...", "desc": "Subscribe MQTT/MQTTS Topic"},
    "FTPGET": {"category": "IIoT/Protocol", "syntax": "FTPGET ...", "desc": "Retrieve File via FTP"},
    "FTPPUT": {"category": "IIoT/Protocol", "syntax": "FTPPUT ...", "desc": "Upload File via FTP"},
    "EMAIL": {"category": "Ethernet", "syntax": "EMAIL ...", "desc": "Send Email via SMTP/SMTPS"},
    "DMLOGGER": {"category": "Ethernet", "syntax": "DMLOGGER ...", "desc": "Broadcast Debug String to UDP port 29298 (0x7272)"},
    "PING": {"category": "Ethernet", "syntax": "PING ...", "desc": "ICMP Ping Ethernet Device"},
    "DNSLOOKUP": {"category": "Ethernet", "syntax": "DNSLOOKUP ...", "desc": "DNS Hostname Lookup"},
    "SETUPIP": {"category": "Ethernet", "syntax": "SETUPIP ...", "desc": "Setup TCP/IP Parameters at runtime"},
    "SETUPNOD": {"category": "Ethernet", "syntax": "SETUPNOD ...", "desc": "Setup Ethernet Node Parameters"},
    "OPENTCP": {"category": "Custom Protocol", "syntax": "OPENTCP ...", "desc": "Open Raw TCP Connection"},
    "TCPLISTEN": {"category": "Custom Protocol", "syntax": "TCPLISTEN ...", "desc": "Listen on Raw TCP Port"},
    "STREAMIN": {"category": "Custom Protocol", "syntax": "STREAMIN ...", "desc": "Stream In Data from Device"},
    "STREAMOUT": {"category": "Custom Protocol", "syntax": "STREAMOUT ...", "desc": "Stream Out Data to Device"},
    "PACKETIN": {"category": "Custom Protocol", "syntax": "PACKETIN ...", "desc": "Input UDP/Packet Data"},
    "PACKETOUT": {"category": "Custom Protocol", "syntax": "PACKETOUT ...", "desc": "Output UDP/Packet Data"},
    "CHECKSUM": {"category": "Custom Protocol", "syntax": "CHECKSUM ...", "desc": "Compute CRC/Checksum"},
    "ENCRYPT": {"category": "Security (DmT 2.11+)", "syntax": "ENCRYPT ...", "desc": "Encrypt Message (Added in Do-more 2.11 for BRX & Simulator)"},
    "DECRYPT": {"category": "Security (DmT 2.11+)", "syntax": "DECRYPT ...", "desc": "Decrypt Message (Added in Do-more 2.11 for BRX & Simulator)"},
    # Hardware / Device / File / Date / String
    "OPENDEV": {"category": "Hardware/Device", "syntax": "OPENDEV ...", "desc": "Open Device"},
    "CLOSE": {"category": "Hardware/Device", "syntax": "CLOSE <device>", "desc": "Close Device"},
    "DEVCLEAR": {"category": "Hardware/Device", "syntax": "DEVCLEAR <device>", "desc": "Clear Device Buffer"},
    "DEVREAD": {"category": "Hardware/Device", "syntax": "DEVREAD ...", "desc": "Read Device Register"},
    "DEVWRITE": {"category": "Hardware/Device", "syntax": "DEVWRITE ...", "desc": "Write Device Register"},
    "HWCONFIG": {"category": "Hardware/Device", "syntax": "HWCONFIG ...", "desc": "Modify BRX Local Module Config in RAM at runtime"},
    "HWINFO": {"category": "Hardware/Device", "syntax": "HWINFO ...", "desc": "Get Hardware Information"},
    "SETUPSER": {"category": "Hardware/Device", "syntax": "SETUPSER ...", "desc": "Configure Serial Port at runtime"},
    "RD": {"category": "Hardware/Device", "syntax": "RD ...", "desc": "Read from Intelligent Module"},
    "WT": {"category": "Hardware/Device", "syntax": "WT ...", "desc": "Write to Intelligent Module"},
    "BACKUP": {"category": "File System", "syntax": "BACKUP ...", "desc": "Create BRX PLC Image Backup on SD Card"},
    "FILEOPEN": {"category": "File System", "syntax": "FILEOPEN ...", "desc": "Open File on RAM/SD"},
    "FILEREAD": {"category": "File System", "syntax": "FILEREAD ...", "desc": "Read from File"},
    "FILEWRITE": {"category": "File System", "syntax": "FILEWRITE ...", "desc": "Write to File"},
    "FILELOG": {"category": "File System", "syntax": "FILELOG ...", "desc": "Log Structured Data to File"},
    "FILECOPY": {"category": "File System", "syntax": "FILECOPY ...", "desc": "Copy File"},
    "FILEDEL": {"category": "File System", "syntax": "FILEDEL ...", "desc": "Delete File"},
    "FILENEWFLDR": {"category": "File System", "syntax": "FILENEWFLDR ...", "desc": "Make New Folder"},
    "FILEQUERY": {"category": "File System", "syntax": "FILEQUERY ...", "desc": "Query File/Folder Info"},
    "FILESEEK": {"category": "File System", "syntax": "FILESEEK ...", "desc": "Seek Position in File"},
    "FILETRUNC": {"category": "File System", "syntax": "FILETRUNC ...", "desc": "Truncate File"},
    "FILESYSCMD": {"category": "File System", "syntax": "FILESYSCMD ...", "desc": "Perform File System Command"},
    "DT2EPOCH": {"category": "Date/Time", "syntax": "DT2EPOCH <dt_struct> <epoch_dst>", "desc": "Convert Date/Time struct to 1970 Epoch"},
    "EPOCH2DT": {"category": "Date/Time", "syntax": "EPOCH2DT <epoch_src> <dt_struct>", "desc": "Convert 1970 Epoch to Date/Time struct"},
    "DTCMP": {"category": "Date/Time", "syntax": "DTCMP ...", "desc": "Compare Date/Time"},
    "DTDIFF": {"category": "Date/Time", "syntax": "DTDIFF <dt1> <dt2> <diff_sec>", "desc": "Difference between Date/Times"},
    "DTOFFSET": {"category": "Date/Time", "syntax": "DTOFFSET ...", "desc": "Add Offset to Date/Time"},
    "NETTIME": {"category": "Date/Time", "syntax": "NETTIME ...", "desc": "SNTP Time Sync Client"},
    "SETTIME": {"category": "Date/Time", "syntax": "SETTIME <dt_struct>", "desc": "Set PLC Date/Time"},
    "STRPRINT": {"category": "String", "syntax": "STRPRINT <dst_str> ...", "desc": "Format/Print to String"},
    "STRCOPY": {"category": "String", "syntax": "STRCOPY <src> <dst>", "desc": "Copy String"},
    "STRCOPYR": {"category": "String", "syntax": "STRCOPYR ...", "desc": "Copy Range of Strings"},
    "STRCLEAR": {"category": "String", "syntax": "STRCLEAR <str>", "desc": "Clear String"},
    "STRCMP": {"category": "String", "syntax": "STRCMP ...", "desc": "Compare Strings"},
    "STRFIND": {"category": "String", "syntax": "STRFIND ...", "desc": "Find Substring"},
    "STRSUB": {"category": "String", "syntax": "STRSUB ...", "desc": "Extract Substring"},
    "STRINSERT": {"category": "String", "syntax": "STRINSERT ...", "desc": "Insert Substring"},
    "STRDELETE": {"category": "String", "syntax": "STRDELETE ...", "desc": "Delete Substring"},
    "STRTRIM": {"category": "String", "syntax": "STRTRIM ...", "desc": "Trim Whitespace"},
    "STRTRUNC": {"category": "String", "syntax": "STRTRUNC ...", "desc": "Set String Length"},
    "STRCASE": {"category": "String", "syntax": "STRCASE ...", "desc": "Convert String Case"},
    "STR2INT": {"category": "String", "syntax": "STR2INT ...", "desc": "Convert String to Integer"},
    "STR2REAL": {"category": "String", "syntax": "STR2REAL ...", "desc": "Convert String to Real"},
    "STRGETB": {"category": "String", "syntax": "STRGETB ...", "desc": "Get Bytes from String"},
    "STRPUTB": {"category": "String", "syntax": "STRPUTB ...", "desc": "Put Bytes into String"},
    # CTRIO / CTRIO2
    "CTAXCFG": {"category": "CTRIO", "syntax": "CTAXCFG ...", "desc": "CTRIO2 Axis Config"},
    "CTAXDYNP": {"category": "CTRIO", "syntax": "CTAXDYNP ...", "desc": "CTRIO2 Dynamic Position"},
    "CTAXDYNV": {"category": "CTRIO", "syntax": "CTAXDYNV ...", "desc": "CTRIO2 Dynamic Velocity"},
    "CTAXJOG": {"category": "CTRIO", "syntax": "CTAXJOG ...", "desc": "CTRIO2 Jog"},
    "CTAXLIMT": {"category": "CTRIO", "syntax": "CTAXLIMT ...", "desc": "CTRIO2 Trapezoid w/ Limits"},
    "CTAXTRAP": {"category": "CTRIO", "syntax": "CTAXTRAP ...", "desc": "CTRIO2 Trapezoid"},
    "CTDYNPOS": {"category": "CTRIO", "syntax": "CTDYNPOS ...", "desc": "CTRIO Dynamic Position"},
    "CTDYNVEL": {"category": "CTRIO", "syntax": "CTDYNVEL ...", "desc": "CTRIO Dynamic Velocity"},
    "CTPLSADD": {"category": "CTRIO", "syntax": "CTPLSADD ...", "desc": "CTRIO Add PLS Entry"},
    "CTPLSEDT": {"category": "CTRIO", "syntax": "CTPLSEDT ...", "desc": "CTRIO Edit PLS Entry"},
    "CTREGRD": {"category": "CTRIO", "syntax": "CTREGRD ...", "desc": "CTRIO Read Register"},
    "CTREGWR": {"category": "CTRIO", "syntax": "CTREGWR ...", "desc": "CTRIO Write Register"},
    "CTRUNPOS": {"category": "CTRIO", "syntax": "CTRUNPOS ...", "desc": "CTRIO Run Position"},
    "CTRUNVEL": {"category": "CTRIO", "syntax": "CTRUNVEL ...", "desc": "CTRIO Run Velocity"},
    "CTTBLADD": {"category": "CTRIO", "syntax": "CTTBLADD ...", "desc": "CTRIO Add Preset Table Entry"},
    "CTTBLCLR": {"category": "CTRIO", "syntax": "CTTBLCLR ...", "desc": "CTRIO Clear Table"},
    "CTTBLEDT": {"category": "CTRIO", "syntax": "CTTBLEDT ...", "desc": "CTRIO Edit Table Entry"},
    "CTTBLLD": {"category": "CTRIO", "syntax": "CTTBLLD ...", "desc": "CTRIO Load Table"},
    "CTUPDLVL": {"category": "CTRIO", "syntax": "CTUPDLVL ...", "desc": "CTRIO Update Level"},
}

ALL_INSTRUCTIONS: dict[str, dict[str, Any]] = {
    **CONTACT_STARTERS,
    **CONTACT_COMBINERS,
    **OUTPUT_AND_BOX_INSTRUCTIONS,
}

# Official Do-more Designer 2.11.1 Keyboard Shortcuts (Topic DMD0361)
DESIGNER_SHORTCUTS: dict[str, str] = {
    "new_project": "^n",
    "open_project": "^o",
    "save_project": "^s",
    "toggle_edit_mode": "^e",
    "accept_rungs": "{F8}",
    "write_to_plc": "+{F9}",
    "read_from_plc": "^{F9}",
    "set_plc_mode": "^+r",
    "toggle_status": "^+s",
    "change_value": "^+{F2}",
    "new_data_view": "^+{F3}",
    "doc_editor": "^d",
    "ladder_view": "^l",
    "default_layout": "^+l",
    "cross_reference": "^y",
    "rung_comment": "^k",
    "find": "^f",
    "replace": "^r",
    "goto": "^g",
}

MODBUS_MAP_INFO: dict[str, Any] = {
    "notes": (
        "BRX Modbus/TCP & Modbus/RTU servers ONLY access the four sandboxed memory blocks "
        "(MC, MI, MHR, MIR). They CANNOT directly write to physical I/O (X/Y/WX/WY) or general "
        "memory (C/D/R/V). Use ladder logic (MOVE/COPY/PUBLISH/SUBSCRIB) in the PLC to bridge "
        "Modbus memory to internal tags or I/O. Modbus addresses are 1-based: coil 00001 -> MC1, "
        "discrete input 10001 -> MI1, input register 30001 -> MIR1, holding register 40001 -> MHR1 "
        "(index 0 is inaccessible over standard 1-based Modbus, so wire address 0 = MC1/MHR1)."
    ),
    "blocks": {
        "MC": {"fc_read": 1, "fc_write": [5, 15], "default_range": "MC0-MC1023", "wire_offset": "MC(addr+1)"},
        "MI": {"fc_read": 2, "fc_write": [], "default_range": "MI0-MI1023", "wire_offset": "MI(addr+1)"},
        "MIR": {"fc_read": 4, "fc_write": [], "default_range": "MIR0-MIR2047", "wire_offset": "MIR(addr+1)"},
        "MHR": {"fc_read": 3, "fc_write": [6, 16], "default_range": "MHR0-MHR2047", "wire_offset": "MHR(addr+1)"},
    },
}


def search_instructions(query: str, limit: int = 25) -> list[dict[str, Any]]:
    """Search Do-more Designer 2.11.x instructions by mnemonic, category, or description."""
    q = query.strip().lower()
    exact: list[dict[str, Any]] = []
    partial: list[dict[str, Any]] = []
    for name, meta in ALL_INSTRUCTIONS.items():
        record = {"mnemonic": name, **meta}
        if name.lower() == q:
            exact.append(record)
        elif (
            q in name.lower()
            or q in str(meta.get("category", "")).lower()
            or q in str(meta.get("desc", "")).lower()
        ):
            partial.append(record)
    return (exact + partial)[:limit]


def _round_up_byte(bits: int) -> int:
    return ((bits + 7) // 8) * 8 if bits > 0 else 0


def calculate_brx_io_map(
    cpu_model: str,
    expansion_modules: list[str] | None = None,
) -> dict[str, Any]:
    """Deterministically calculate automatic Do-more BRX X, Y, WX, WY I/O address ranges.

    Enforces official Host Engineering automatic I/O allocation rules (DMD0226 / DMD0229):
    - 8-bit byte-boundary discrete alignment
    - Onboard analog input status bit reservation (e.g. X20..X23 on 36-pt BRX -> Slot 1 starts at X24)
    - 16-bit stride on 12-point discrete modules (e.g. BX-12TA uses 12 pts, reserves 4, consumes 16)
    - Analog expansion status bits in X memory
    """
    cpu_key = cpu_model.strip().upper()
    cpu_meta = next(
        (v for k, v in BRX_CPU_MODELS.items() if k.upper() == cpu_key),
        None,
    )
    if cpu_meta is None:
        raise ValueError(
            f"Unknown BRX CPU model '{cpu_model}'. Known models: {', '.join(sorted(BRX_CPU_MODELS))}"
        )

    di = int(cpu_meta.get("discrete_in", 0))
    do = int(cpu_meta.get("discrete_out", 0))
    ai = int(cpu_meta.get("analog_in", 0))
    ao = int(cpu_meta.get("analog_out", 0))

    # Onboard discrete inputs + 1 status bit per onboard analog input, aligned to 8-bit byte boundary
    onboard_x_raw = di + ai
    x_cursor = _round_up_byte(onboard_x_raw)
    y_cursor = _round_up_byte(do)
    wx_cursor = ai
    wy_cursor = ao

    slots: list[dict[str, Any]] = [
        {
            "slot": 0,
            "part_number": cpu_key,
            "role": "CPU On-board I/O",
            "X_physical": f"X0..X{di - 1}" if di > 0 else None,
            "X_analog_status": f"X{di}..X{di + ai - 1}" if ai > 0 else None,
            "X_allocated": f"X0..X{x_cursor - 1}" if x_cursor > 0 else None,
            "Y_physical": f"Y0..Y{do - 1}" if do > 0 else None,
            "Y_allocated": f"Y0..Y{y_cursor - 1}" if y_cursor > 0 else None,
            "WX": f"WX0..WX{ai - 1}" if ai > 0 else None,
            "WY": f"WY0..WY{ao - 1}" if ao > 0 else None,
        }
    ]

    unknown_modules: list[str] = []
    for slot_idx, raw_mod in enumerate(expansion_modules or [], start=1):
        mod_key = raw_mod.strip().upper()
        mod_meta = next(
            (v for k, v in BRX_EXPANSION_MODULES.items() if k.upper() == mod_key),
            None,
        )
        if mod_meta is None:
            unknown_modules.append(raw_mod)
            slots.append(
                {
                    "slot": slot_idx,
                    "part_number": raw_mod,
                    "error": f"Unknown expansion module '{raw_mod}'",
                }
            )
            continue

        xb = _round_up_byte(int(mod_meta.get("x_bits", 0)))
        xu = int(mod_meta.get("x_used", xb))
        yb = _round_up_byte(int(mod_meta.get("y_bits", 0)))
        yu = int(mod_meta.get("y_used", yb))
        wxb = int(mod_meta.get("wx_words", 0))
        wyb = int(mod_meta.get("wy_words", 0))

        entry: dict[str, Any] = {
            "slot": slot_idx,
            "part_number": mod_key,
            "category": mod_meta.get("category"),
            "X_allocated": f"X{x_cursor}..X{x_cursor + xb - 1}" if xb > 0 else None,
            "X_active": f"X{x_cursor}..X{x_cursor + xu - 1}" if xu > 0 else None,
            "Y_allocated": f"Y{y_cursor}..Y{y_cursor + yb - 1}" if yb > 0 else None,
            "Y_active": f"Y{y_cursor}..Y{y_cursor + yu - 1}" if yu > 0 else None,
            "WX": f"WX{wx_cursor}..WX{wx_cursor + wxb - 1}" if wxb > 0 else None,
            "WY": f"WY{wy_cursor}..WY{wy_cursor + wyb - 1}" if wyb > 0 else None,
        }
        slots.append(entry)

        x_cursor += xb
        y_cursor += yb
        wx_cursor += wxb
        wy_cursor += wyb

    return {
        "cpu_model": cpu_key,
        "slot_count": len(slots) - 1,
        "next_free": {
            "X": f"X{x_cursor}",
            "Y": f"Y{y_cursor}",
            "WX": f"WX{wx_cursor}",
            "WY": f"WY{wy_cursor}",
        },
        "slots": slots,
        "unknown_modules": unknown_modules,
        "rules": BRX_IO_MAPPING_RULES,
    }

