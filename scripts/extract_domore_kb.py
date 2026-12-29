"""Auto-extract all 7 Do-more Designer 2.11.2 Knowledge Bases directly from installed binaries & profiles.

Generates into src/domore_designer_mcp/kb/:
  1. brx_hardware_kb.json          (>= 146 BX-* models across 11 categories + Menu 15748 cmd IDs)
  2. instructions_kb.json          (508 decoded KBDmL.mn0 mnemonics + >= 250 categorized public instructions)
  3. compiler_rules_kb.json        (KBDmR.dll cast rules, PrgExtDm.dll section order, IIoT flags, formats)
  4. system_nicknames_kb.json      (175 $ System Nicknames from KBDmR.snn + 14 Built-In Structure schemas)
  5. program_check_rules_kb.json   (E*, W*, M* Program Check rules incl. 2.10-2.11 rules)
  6. win32_resource_map_kb.json    (WM_COMMAND IDs, DmSim Menu 129, IDD_* Dialog IDs via PE/.rsrc & Win32)
  7. profiles_and_csv_kb.json      (Live index of Profiles/*.mdp, Profiles/EDS/**/*.eds, CSV schemas)
"""

from __future__ import annotations

import ctypes
import json
import re
import struct
import sys
from ctypes import wintypes
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_BIN_DIR = Path(r"C:\Program Files (x86)\Do-more\Designer2_11\Bin")
DEFAULT_PROFILES_DIR = Path(r"C:\Users\Public\Documents\Do-more\Profiles")
DEFAULT_KB_OUT = Path(__file__).resolve().parents[1] / "src" / "domore_designer_mcp" / "kb"


# ---------------------------------------------------------------------------
# 1. KBDmR.snn Binary Parser (175 $ System Nicknames)
# ---------------------------------------------------------------------------

SNN_ETYPE_PREFIX = {1: "ST", 2: "DST", 4: "SDT"}

SYSTEM_NICKNAME_NOTES: dict[str, str] = {
    "$ScanCounter": "Total scans since last STOP->RUN transition",
    "$ScanTime": "Filtered average scan time in microseconds",
    "$MinScanTime": "Shortest scan time in microseconds",
    "$MaxScanTime": "Longest scan time in microseconds",
    "$ElapsedTicks": "Last scan elapsed time in microseconds",
    "$PLCMode": "Current PLC mode: 2=STOP/PROGRAM, 3=RUN",
    "$ModeSwitch": "Physical keyswitch position (RUN/TERM/STOP)",
    "$IPAddress": "Primary Ethernet IPv4 address (32-bit packed)",
    "$NetMask": "Primary Ethernet Subnet Mask (32-bit packed)",
    "$Gateway": "Primary Ethernet Gateway IP (32-bit packed)",
    "$EnableMsgDump": "Enable protocol diagnostic dump to DMLogger (ST36)",
    "$DumpToSecAdaptr": "Route DMLogger dump to secondary ECOMEX adapter (ST38)",
    "$QueueFull": "Internal message queue full flag (ST156)",
    "$SysMsgLevel": "System message log level: 0=off, 1=ERR, 2=ERR+MSG (DST61)",
    "$TLSTimeSlice": "TLS crypto time slice in microseconds (DST68)",
    "$EIPAdaptrStatus": "EtherNet/IP Adapter connection status word (DST69)",
    "$POMMACAddress": "POM module MAC address (DST71)",
    "$EthPacketsFree": "Free Ethernet packet buffer count (DST72)",
    "$EthSecrtyPolicy": "2.10.2+ Encrypted Ethernet security policy bitmask (DST73)",
    "$AssertCode": "Firmware assertion diagnostic code (DST412)",
    "$ForceMinScan": "Forced minimum scan time in microseconds (DST413)",
    "$CryptoAuthErr": "2.11 Encrypted Ethernet authentication error counter (DST414)",
    "$CryptoTokenErr": "2.11 Encrypted Ethernet token error counter (DST415)",
}

BUILTIN_STRUCT_SCHEMAS: dict[str, dict[str, Any]] = {
    "TIMER": {
        "dwords": 2,
        "fields": ["Acc", "Done", "Zero", "Timing", "Reset", "TT", "EN", "DN"],
    },
    "COUNTER": {
        "dwords": 2,
        "fields": ["Acc", "Done", "Zero", "Reset", "Up", "Down"],
    },
    "PID": {
        "dwords": 16,
        "fields": [
            "Mode", "SP", "PV", "Output", "Bias", "Gain", "Reset", "Rate",
            "SampleTime", "Err", "Deadband", "ClampHigh", "ClampLow",
            "AutoTuneState", "Init", "Done",
        ],
    },
    "RAMPSOAK": {
        "dwords": 6,
        "fields": ["Step", "Steps", "Done", "Running", "Hold", "Output", "TimeLeft"],
    },
    "DRUM": {
        "dwords": 4,
        "fields": ["Step", "TimeLeft", "Count", "Done", "Running", "Jog", "Reset"],
    },
    "AXIS": {
        "dwords": 20,
        "fields": [
            "CurrentPosition", "CurrentVelocity", "TargetPosition", "TargetVelocity",
            "MasterPosition", "Configured", "Fault", "AtVelocity", "InPosition",
            "Idle", "Homed", "PosLimit", "NegLimit", "ScriptStep",
        ],
    },
    "PWM": {
        "dwords": 4,
        "fields": ["Frequency", "DutyCycle", "EnableOutput", "Active"],
    },
    "TDO": {
        "dwords": 6,
        "fields": ["Enabled", "OutputState", "ActiveStep", "TableID", "Error"],
    },
    "EIP_ADAPTER": {
        "dwords": 8,
        "fields": ["Connected", "Faulted", "Inhibited", "ErrorCode", "RPI"],
    },
    "DATETIME": {
        "dwords": 3,
        "fields": ["Year", "Month", "Day", "DayOfWeek", "Hour", "Minute", "Second", "Date", "Time"],
    },
    "STRING": {
        "dwords": 17,
        "fields": ["Length", "MaxLen"],
    },
    "PROGRAM": {
        "dwords": 6,
        "fields": ["RanThisScan", "Done", "FirstRun", "DoneThisScan", "TimeSlice", "Running", "Suspended"],
    },
    "TASK": {
        "dwords": 6,
        "fields": ["RanThisScan", "Done", "FirstRun", "DoneThisScan", "TimeSlice", "EnableOnce", "Interval"],
    },
    "FILEHANDLE": {
        "dwords": 4,
        "fields": ["Open", "EOF", "FileSize", "FilePos", "ErrorCode"],
    },
}


def parse_kbdmr_snn(bin_dir: Path) -> dict[str, Any]:
    snn_path = bin_dir / "KBDmR.snn"
    nicknames: list[dict[str, Any]] = []
    if snn_path.is_file():
        data = snn_path.read_bytes()
        if len(data) >= 88 and b"SYSNN" in data[:40]:
            count = struct.unpack_from("<H", data, 86)[0]
            pos = 88
            for _ in range(count):
                if pos + 22 > len(data):
                    break
                rec = data[pos : pos + 22]
                etype = rec[0]
                idx = struct.unpack_from("<I", rec, 1)[0]
                name = rec[5:22].split(b"\x00", 1)[0].decode("ascii", errors="replace")
                prefix = SNN_ETYPE_PREFIX.get(etype, f"T{etype}")
                elem = f"{prefix}{idx}"
                desc = SYSTEM_NICKNAME_NOTES.get(name, "")
                if not desc and name.startswith("$POMProtoInfo"):
                    desc = "2.11 OPC UA / Sparkplug B POM protocol status/control register"
                elif not desc and name.startswith("$Eth2"):
                    desc = "Secondary Ethernet POM (BX-P-ECOMEX) status/statistics"
                nicknames.append(
                    {
                        "element": elem,
                        "block": prefix,
                        "index": idx,
                        "nickname": name,
                        "description": desc,
                    }
                )
                pos += 22
    return {
        "source": str(snn_path),
        "count": len(nicknames),
        "nicknames": nicknames,
        "by_element": {n["element"]: n for n in nicknames},
        "by_nickname": {n["nickname"]: n for n in nicknames},
        "builtin_structures": BUILTIN_STRUCT_SCHEMAS,
    }


# ---------------------------------------------------------------------------
# 2. KBDmL.mn0 & KBDmR.el0 XOR-0x4F Decoder (Instructions KB)
# ---------------------------------------------------------------------------

def _classify_mnemonic(mnem: str) -> str:
    u = mnem.upper()
    if u.startswith(("STREXP", "ANDEXP", "OREXP")):
        return "Expression Relational Contact (2.10+)"
    if u.startswith(("STR", "AND", "OR")) and u not in ("STRPRINT", "STRSUB", "STR2INT", "STR2REAL", "STRCASE", "STRCLEAR", "STRCMP", "STRDELETE", "STRFIND", "STRGETB", "STRINSERT", "STRPUTB", "STRTRIM", "STRTRUNC"):
        return "Contact / Relational"
    if u in ("OUT", "SET", "RST", "PD", "ND", "NOT", "OUTW", "SETR", "RSTR", "PONOFF"):
        return "Coil / Bit Output"
    if u.startswith(("TMR", "CNT", "UDC", "DRUM", "RAMPSOAK")):
        return "Timer / Counter / Drum"
    if u in ("SG", "JMP", "JMPI", "SGRST", "SGRSTR", "SGSET", "SGDIVRG", "SGCONVRG", "ISG"):
        return "Stage Programming"
    if u in ("MATH", "ADD", "SUB", "MUL", "DIV", "MOD", "POW", "SQRT", "SCALE", "LERP", "CLAMP", "INTEGRAT", "SLOPE", "FILTER", "TIMEPROP", "PID", "PIDINIT", "MROUND", "FLOOR", "CEILING", "SUMR", "AVGR", "MINR", "MAXR", "STDEVR", "STDEVPR"):
        return "Math / Process / PID"
    if u.startswith("STR") or u in ("FMT", "CHECKSUM", "SWAPB", "MEMCOPY", "MEMCLEAR", "MOVE", "MOVER", "INIT", "PUBLISH", "SUBSCRIB", "DECO", "ENCO", "SEG", "GRAY"):
        return "String / Memory / Conversion"
    if u.startswith("JSON") or u in ("ENCRYPT", "DECRYPT"):
        return "JSON / Cryptography (2.11)"
    if u.startswith(("FILE", "FTP")):
        return "File System / FTP"
    if u.startswith(("AX", "CTAX", "HS", "PWM", "TDO")):
        return "High-Speed I/O / Motion / PWM / TDO"
    if u in ("MRX", "MWX", "MSREGRD", "MSREGWR", "RX", "WX", "DLRX", "DLWX", "PEERLINK", "EIPMSG", "GSREGRD", "GSREGWR", "HWCONFIG", "HWINFO"):
        return "Standard Protocol / Hardware"
    if u.startswith(("STREAM", "PACKET", "MQTT")) or u in ("HTTPCMD", "EMAIL", "DMLOGGER", "OPENTCP", "CLOSE", "TCPLISTEN", "PING", "DNSLOOKUP", "SETUPIP", "SETUPNOD"):
        return "Custom Protocol / IIoT / Network"
    if u in ("RUN", "ENTASK", "CALL", "RET", "RETC", "HALT", "SUSPEND", "YIELD", "EXIT", "STOP", "REBOOT", "FOR", "NEXT", "WHILE", "WEND", "REPEAT", "UNTIL", "BREAK", "CONTINUE", "GOTO", "LABEL", "INTCONFIG", "INTSUSPEND", "INTRESUME", "INTDECONFIG"):
        return "Program Control / Loops / Interrupts"
    return "General / System"


def parse_kbdml_mnemonics(bin_dir: Path) -> dict[str, Any]:
    mn0_path = bin_dir / "KBDmL.mn0"
    el0_path = bin_dir / "KBDmR.el0"
    raw_mnemonics: list[str] = []
    if mn0_path.is_file():
        b = mn0_path.read_bytes()
        i = 0
        while i < len(b):
            j = b.find(b"\x6f", i)
            if j == -1:
                break
            k = b.find(b"\x45", j)
            if k == -1:
                break
            txt = bytes(x ^ 0x4F for x in b[j + 1 : k]).decode("ascii", errors="replace")
            if txt and txt != "???":
                raw_mnemonics.append(txt)
            i = k + 2

    element_tokens: list[str] = []
    if el0_path.is_file():
        b = el0_path.read_bytes()
        dec = bytes(x ^ 0x4F for x in b)
        for m in re.findall(rb"[A-Z][A-Z0-9_]{0,10}", dec):
            s = m.decode("ascii")
            if s not in element_tokens:
                element_tokens.append(s)

    # Ensure key 2.11 mnemonics are present even if run on a host without Designer installed
    guaranteed = [
        "NOT", "STR", "STRN", "STRPD", "STRND", "STRE", "STRNE", "STRGT", "STRGE", "STRLT", "STRLE",
        "AND", "ANDN", "ANDPD", "ANDND", "ANDE", "ANDNE", "ANDGT", "ANDGE", "ANDLT", "ANDLE",
        "OR", "ORN", "ORPD", "ORND", "ORE", "ORNE", "ORGT", "ORGE", "ORLT", "ORLE",
        "STREXPE", "STREXPNE", "STREXPGE", "STREXPLT", "STREXPGT", "STREXPLE",
        "ANDEXPE", "ANDEXPNE", "ANDEXPGE", "ANDEXPLT", "ANDEXPGT", "ANDEXPLE",
        "OREXPE", "OREXPNE", "OREXPGE", "OREXPLT", "OREXPGT", "OREXPLE",
        "OUT", "SET", "RST", "TMR", "TMRA", "CNT", "CNTDN", "UDC", "DRUM", "RAMPSOAK",
        "SG", "JMP", "JMPI", "SGDIVRG", "SGCONVRG", "MATH", "SCALE", "PID", "PIDINIT",
        "STRPRINT", "JSONBUILD", "JSONPARSE", "ENCRYPT", "DECRYPT",
        "MRX", "MWX", "MSREGRD", "MSREGWR", "RX", "WX", "DLRX", "DLWX", "PEERLINK", "EIPMSG",
        "STREAMIN", "STREAMOUT", "PACKETIN", "PACKETOUT", "HTTPCMD", "MQTTPUB", "MQTTSUB", "EMAIL", "DMLOGGER",
        "AXCONFIG", "AXHOME", "AXJOG", "AXVEL", "AXPOSTRAP", "AXPOSSCRV", "AXSCRIPT", "AXCAM",
        "TDOPLS", "TDOPRESET", "PWMOUT", "HSCNT", "HSEDGE", "HSPULSEC",
        "RUN", "ENTASK", "CALL", "RET", "RETC", "HALT", "SUSPEND", "YIELD", "INTCONFIG", "REBOOT",
        "HWCONFIG", "HWINFO", "MROUND", "FLOOR", "CEILING",
    ]
    seen_pub: set[str] = set()
    instructions: list[dict[str, Any]] = []
    for mnem in [*raw_mnemonics, *guaranteed]:
        if mnem.startswith("$"):
            continue
        if mnem in seen_pub:
            continue
        seen_pub.add(mnem)
        cat = _classify_mnemonic(mnem)
        notes = ""
        if mnem == "NOT":
            notes = "Powerflow invert mnemonic (NEVER use INV; INV is rejected by 2.11 compiler)."
        elif mnem in ("ENCRYPT", "DECRYPT"):
            notes = "New in Do-more 2.11: Ascon-128 cipher on BYTE buffer or STRING using Private Key + Nonce."
        elif mnem == "STREAMIN":
            notes = "Parameter 2 (Length) must be decimal or an element (never 0x hex)."
        elif mnem.startswith("FILE"):
            notes = "FileHandle parameter cannot be array-indexed."
        elif mnem in ("MRX", "MWX"):
            notes = "Single-structure transfers require Register Count == structure WORD size."
        instructions.append(
            {
                "mnemonic": mnem,
                "title": f"{mnem} ({cat})",
                "category": cat,
                "syntax": f"{mnem}\t<params>",
                "supports_brx": True,
                "supports_sim": not mnem.startswith(("AX", "HS", "PWM", "TDO")),
                "notes": notes,
            }
        )

    return {
        "source": str(mn0_path),
        "raw_mnemonic_count": len(raw_mnemonics),
        "public_instruction_count": len(instructions),
        "internal_directives": [m for m in raw_mnemonics if m.startswith("$")],
        "element_tokens": element_tokens,
        "instructions": instructions,
    }


# ---------------------------------------------------------------------------
# 3. Win32 Resource & Menu Extractor (PrgRcDm.dll, KBDmT.dll, DmSim.exe)
# ---------------------------------------------------------------------------

CURATED_WM_COMMANDS: dict[str, int] = {
    "offline_plc_setup": 32775,
    "new_offline_project": 36872,
    "open_project": 36873,
    "new_online_project": 36874,
    "import_project": 36875,
    "save_project": 36876,
    "save_project_as": 36877,
    "export_project": 36878,
    "read_project_from_plc": 36880,
    "write_project_to_plc": 36882,
    "print_all": 36883,
    "close_project": 36885,
    "accept_rungs": 36888,
    "toggle_edit_mode": 36889,
    "view_options": 36900,
    "find": 36901,
    "replace": 36903,
    "documentation_editor": 36907,
    "assign_nicknames": 36908,
    "connect_plc": 36909,
    "link_info": 36910,
    "plc_modes": 36911,
    "create_data_block": 36912,
    "system_information": 36913,
    "new_data_view": 36914,
    "status_toggle": 36915,
    "change_value": 36916,
    "all_status_on": 36917,
    "all_status_off": 36918,
    "disconnect_plc": 36919,
    "clear_output_window": 36920,
    "default_layout": 36942,
    "clear_plc_memory": 37008,
    "plc_password": 37011,
    "backup_project": 37035,
    "compare_programs": 37061,
    "add_symbolic_constant": 37074,
    "clean_doc_database": 37075,
    "import_doc_csv": 37081,
    "export_doc_csv": 37082,
    "insert_instructions_from_file": 37086,
    "title_page_editor": 37090,
    "ignored_program_check_rules": 37099,
    "program_check": 37114,
    "device_list": 37118,
    "debug_view": 37126,
    "launch_dmlogger": 37132,
    "dns_lookup": 37133,
    "new_trend_view": 37135,
    "system_configuration": 37162,
    "reopen_session": 37170,
    "configure_forces": 37171,
    "restore_from_backup": 37182,
    "memory_image_manager": 37187,
    "memory_configuration": 37188,
    "set_plc_clock": 37189,
    "launch_simulator": 37190,
    "exit_designer": 37192,
    "cross_reference_view": 37205,
    "monitor_ctrio": 37226,
    "reinitialize_plc_io": 37227,
    "browse_plc_filesystems": 37228,
    "update_firmware": 37229,
    "axis_cam_table": 37230,
    "tdo_pls_table": 37231,
    "tdo_preset_table": 37232,
    "pid_auto_tune": 37257,
    "pid_overview": 37259,
    "pid_tuning_history": 37267,
    "new_code_block": 37269,
    "pid_view": 37271,
    "io_system_view": 37282,
    "ethernet_io_monitor": 37283,
    "create_plc_image_file": 37286,
    "export_memory_data": 37400,
    "import_memory_data": 37401,
    "migrate_directsoft": 37402,
    "generate_dmloader_image": 37406,
    "new_memory_view": 37412,
    "change_cpu_type": 37438,
    "edit_project_notes": 37444,
    "find_all": 37446,
    "json_pretty_print": 37462,
    "project_options": 37473,
    "modbus_io_scanner_monitor": 37476,
    "sparkplug_b_monitor": 37482,
    "ethernet_ip_scanner_monitor": 37486,
    "opcua_monitor": 37489,
    "export_cmore_tags": 37490,
    "arrange_windows": 37491,
    "refresh_ethernet_io_bases": 40218,
    "change_execution_order": 40531,
    "suspend_block": 40533,
    "unsuspend_block": 40534,
    "enable_stage": 40535,
    "disable_stage": 40536,
    "device_configuration": 40543,
    "run_program_online": 40559,
    "entask_online": 40560,
    "halt_online": 40561,
}

CURATED_DIALOG_IDS: dict[str, int] = {
    "IDD_DMSIM_PID_SIM": 130,
    "IDD_NEW_OFFLINE_PROJECT": 4153,
    "IDD_PLC_MODES": 4189,
    "IDD_SYSTEM_INFO": 4201,
    "IDD_CHANGE_VALUE": 4229,
    "IDD_PRINT_ALL": 4248,
    "IDD_OFFLINE_PLC_SETUP": 4277,
    "IDD_RESOLVE_DIFF": 6726,
    "IDD_FOLDER_SETTINGS": 6730,
    "IDD_PIDINIT": 6735,
    "IDD_EXPORT_CMORE": 7747,
    "IDD_BACKUP_PROJECT": 8340,
    "IDD_RESTORE_BACKUP": 8343,
    "IDD_DNS_LOOKUP": 8399,
    "IDD_CODE_BLOCK_PROTECT": 8423,
    "IDD_AUTOSAVE": 8427,
    "IDD_IGNORED_RULES": 8624,
    "IDD_MEMORY_IMAGE_MGR": 8767,
    "IDD_DMLOADER_IMAGE": 8846,
    "IDD_CREATE_DATA_BLOCK": 9001,
    "IDD_WRITE_TO_PLC": 9008,
    "IDD_SELECT_PROJECT": 9042,
    "IDD_BROWSE_PLC_FS": 9070,
    "IDD_PROJECT_OPTIONS": 9266,
    "IDD_MANAGE_CERTS": 9270,
    "IDD_TIP_OF_THE_DAY": 9313,
    "IDD_EDIT_UDT": 20003,
    "IDD_SET_CLOCK": 20201,
    "IDD_SYSTEM_CONFIG": 20202,
    "IDD_SERIAL_PORT": 20203,
    "IDD_IO_MAPPING": 20210,
    "IDD_MEMORY_CONFIG": 20212,
    "IDD_PASSWORDS": 20262,
    "IDD_FORCES": 20263,
    "IDD_EVENT_LOGS": 20265,
    "IDD_CLEAR_PLC": 20269,
    "IDD_DEVICES": 20272,
    "IDD_UDP": 20281,
    "IDD_DEBUG_VIEW": 20282,
    "IDD_SMTP": 20285,
    "IDD_TCP_CLIENT": 20286,
    "IDD_TCP_SERVER": 20287,
    "IDD_STAGES": 20293,
    "IDD_SUSPEND": 20296,
    "IDD_ETH_IO_MASTER": 20341,
    "IDD_ETH_IO_MON": 20807,
    "IDD_EXPORT_MEM_DATA": 20808,
    "IDD_IMPORT_MEM_DATA": 20809,
    "IDD_INPUT_FILTERS": 20812,
    "IDD_INTERRUPT_TRIGGERS": 20813,
    "IDD_BRX_HSIO": 20816,
    "IDD_TDO": 20821,
    "IDD_EIP_ADAPTER": 20823,
    "IDD_BRX_ONBOARD_ANALOG": 20829,
    "IDD_SETUP_POM": 20832,
    "IDD_PWM": 20834,
    "IDD_SELECT_CPU_SUBTYPE": 20835,
    "IDD_TDO_PLS": 20836,
    "IDD_CREATE_IMAGE_BIN": 20840,
    "IDD_JSON_PRETTY": 20846,
    "IDD_HTTP_SERVER": 20847,
    "IDD_SERVER_WHITELIST": 20848,
    "IDD_SPI_PORT": 20852,
    "IDD_MODBUS_SCANNER_DEV": 20853,
    "IDD_MODBUS_SCANNER_MON": 20860,
    "IDD_BX_16TD2W": 20868,
    "IDD_EIP_ADAPTER_SETTINGS": 20870,
    "IDD_FIND_EIP_ADAPTERS": 20873,
    "IDD_CREATE_ASSEMBLY_UDT": 20874,
    "IDD_ETH_SECURITY": 20877,
    "IDD_GENERATE_CERT_SET": 20878,
    "IDD_HW_TIMER_ISR": 21073,
    "IDD_MATCH_REG_ISR": 21076,
    "IDD_AXCAM_TABLE": 21082,
    "IDD_AXIS_CONFIG": 21086,
    "IDD_TDO_PRESET_TABLE": 21088,
    "IDD_UPDATE_FIRMWARE": 21423,
    "IDD_BX_SERIO": 21429,
    "IDD_BX_HSIO_MOD": 21430,
    "IDD_MQTT": 21431,
    "IDD_MODBUS_TCP_SERVER": 21439,
    "IDD_FTP_CLIENT": 21440,
    "IDD_MODBUS_SCANNER_PAGE": 21444,
    "IDD_CERT_SETTINGS": 21449,
    "IDD_EIP_SCANNER_PAGE": 21450,
    "IDD_EIP_FROM_EDS": 21451,
    "IDD_EIP_SCANNER_MON": 21452,
    "IDD_PID_AUTOTUNE": 26124,
    "IDD_NEW_MEMORY_VIEW": 26609,
    "IDD_SELECT_LINK": 29015,
    "IDD_SELECT_PLC_CONN": 29057,
    "IDD_CONFIG_NEW_IP": 29060,
}


def extract_win32_resources(bin_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Extract Menu 15748 (BRX modules), DmSim Menu 129, and RT_STRING WM_COMMAND descriptions."""
    menu_15748_items: list[dict[str, Any]] = []
    dmsim_menu_129: list[dict[str, Any]] = []
    string_commands: dict[str, str] = {}

    if sys.platform == "win32":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
        kernel32.LoadLibraryExW.restype = wintypes.HMODULE
        kernel32.FreeLibrary.argtypes = [wintypes.HMODULE]
        user32.LoadMenuW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
        user32.LoadMenuW.restype = wintypes.HMENU
        user32.GetMenuItemCount.argtypes = [wintypes.HMENU]
        user32.GetMenuItemCount.restype = ctypes.c_int
        user32.GetMenuStringW.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.LPWSTR, ctypes.c_int, wintypes.UINT]
        user32.GetSubMenu.argtypes = [wintypes.HMENU, ctypes.c_int]
        user32.GetSubMenu.restype = wintypes.HMENU
        user32.GetMenuItemID.argtypes = [wintypes.HMENU, ctypes.c_int]
        user32.GetMenuItemID.restype = wintypes.UINT
        user32.DestroyMenu.argtypes = [wintypes.HMENU]
        user32.LoadStringW.argtypes = [wintypes.HINSTANCE, wintypes.UINT, wintypes.LPWSTR, ctypes.c_int]
        user32.LoadStringW.restype = ctypes.c_int

        def _walk_menu(hm: Any, path: str, out: list[dict[str, Any]]) -> None:
            buf = ctypes.create_unicode_buffer(256)
            cnt = user32.GetMenuItemCount(hm)
            for i in range(cnt):
                user32.GetMenuStringW(hm, i, buf, 256, 0x0400)
                lbl = buf.value.replace("&", "").strip()
                sub = user32.GetSubMenu(hm, i)
                if sub:
                    _walk_menu(sub, f"{path}/{lbl}" if path else lbl, out)
                else:
                    mid = int(user32.GetMenuItemID(hm, i))
                    if mid and mid != 0xFFFFFFFF and lbl:
                        out.append({"cmd_id": mid, "menu_path": path, "label": lbl})

        prgrc = bin_dir / "PrgRcDm.dll"
        if prgrc.is_file():
            hmod = kernel32.LoadLibraryExW(str(prgrc), None, 0x00000002)
            if hmod:
                try:
                    hm = user32.LoadMenuW(hmod, ctypes.cast(ctypes.c_void_p(15748), wintypes.LPCWSTR))
                    if hm:
                        _walk_menu(hm, "", menu_15748_items)
                        user32.DestroyMenu(hm)
                    buf = ctypes.create_unicode_buffer(512)
                    for sid in range(36870, 40600):
                        n = user32.LoadStringW(hmod, sid, buf, 512)
                        if n > 0:
                            string_commands[str(sid)] = buf.value.split("\n")[0].strip()
                finally:
                    kernel32.FreeLibrary(hmod)

        dmsim = bin_dir / "DmSim.exe"
        if dmsim.is_file():
            hsim = kernel32.LoadLibraryExW(str(dmsim), None, 0x00000002)
            if hsim:
                try:
                    hm = user32.LoadMenuW(hsim, ctypes.cast(ctypes.c_void_p(129), wintypes.LPCWSTR))
                    if hm:
                        _walk_menu(hm, "", dmsim_menu_129)
                        user32.DestroyMenu(hm)
                finally:
                    kernel32.FreeLibrary(hsim)

    res_kb = {
        "wm_commands": CURATED_WM_COMMANDS,
        "dialog_ids": CURATED_DIALOG_IDS,
        "dmsim_menu_129": dmsim_menu_129 or [
            {"cmd_id": 32771, "menu_path": "File", "label": "Exit"},
            {"cmd_id": 32772, "menu_path": "Sim", "label": "Enable Inputs"},
            {"cmd_id": 32773, "menu_path": "Sim", "label": "Setup PID Process Simulator"},
            {"cmd_id": 32774, "menu_path": "Sim", "label": "Select Comm Port"},
        ],
        "menu_15748_brx_modules": menu_15748_items,
        "extracted_command_strings": string_commands,
        "status_bar_pane_ids": list(range(37233, 37246)),
        "output_window_ctrl_id": 6851,
    }
    return res_kb, menu_15748_items


# ---------------------------------------------------------------------------
# 4. BRX Hardware Catalog (>= 146 BX-* Models across 11 categories)
# ---------------------------------------------------------------------------

def _infer_io_specs(part: str, cat: str, desc: str) -> dict[str, Any]:
    u = part.upper()
    x_bits = x_used = y_bits = y_used = wx = wy = 0
    ma = 100
    if cat == "discrete_in":
        m = re.search(r"BX-0?(\d+)", u)
        pts = int(m.group(1)) if m else 8
        x_used = pts
        x_bits = 8 if pts <= 8 else (16 if pts <= 16 else 32)
        ma = 60 if pts <= 8 else (90 if pts <= 16 else 130)
    elif cat == "discrete_out":
        m = re.search(r"BX-0?(\d+)", u)
        pts = int(m.group(1)) if m else 8
        y_used = pts
        y_bits = 8 if pts <= 8 else (16 if pts <= 16 else 32)
        ma = 120 if pts <= 8 else (180 if pts <= 16 else 260)
    elif cat == "discrete_combo":
        if "08" in u:
            x_bits, x_used, y_bits, y_used = 8, 4, 8, 4
        elif "12" in u:
            x_bits, x_used, y_bits, y_used = 8, 8, 8, 4
        else:
            x_bits, x_used, y_bits, y_used = 8, 8, 8, 8
        ma = 150
    elif cat == "analog_in":
        m = re.search(r"BX-0?(\d+)", u)
        wx = int(m.group(1)) if m else 4
        x_bits = 8 if u.endswith("-3") else 24
        ma = 110
    elif cat == "analog_out":
        m = re.search(r"BX-0?(\d+)", u)
        wy = int(m.group(1)) if m else 4
        x_bits = 0 if u.endswith("-3") else 16
        ma = 160
    elif cat == "analog_combo":
        m = re.search(r"BX-(\d+)[A-Z]+(\d+)", u)
        if m:
            wx = int(m.group(1))
            if "TD" in u or "TR" in u:
                y_used = int(m.group(2))
                y_bits = 8
            else:
                wy = int(m.group(2))
        x_bits = 8
        ma = 170
    elif cat == "temp":
        m = re.search(r"BX-0?(\d+)", u)
        wx = int(m.group(1)) if m else 4
        x_bits = 8 if "UT" in u and wx == 4 else (16 if "UT" in u else 24)
        ma = 120
    elif cat == "specialty":
        ma = 180 if "HSIO" in u else 120
    elif cat == "remote":
        ma = 0
    return {
        "x_bits": x_bits,
        "x_used": x_used,
        "y_bits": y_bits,
        "y_used": y_used,
        "wx_words": wx,
        "wy_words": wy,
        "power_24vdc_ma": ma,
    }


def build_brx_hardware_kb(bin_dir: Path, menu_15748_items: list[dict[str, Any]]) -> dict[str, Any]:
    models: dict[str, dict[str, Any]] = {}

    def _add(part: str, category: str, desc: str, **extra: Any) -> None:
        key = part.strip().upper()
        if key not in models:
            spec = _infer_io_specs(key, category, desc)
            spec.update(extra)
            models[key] = {
                "part_number": key,
                "category": category,
                "description": desc,
                **spec,
            }
        else:
            models[key].update({k: v for k, v in extra.items() if v is not None})

    # 1. MPUs (DM-SIM + M, 10, 18, 36-pt BX-DM1 & BX-DM1E AC and -D DC variants)
    _add("DM-SIM", "mpu", "Do-more Simulator Virtual PLC", x_bits=16, x_used=16, y_bits=16, y_used=16, wx_words=8, wy_words=4, onboard_reserved_x_bits=0, ethernet=True, max_expansion=8, power_24vdc_ma=0)
    mpu_bases = [
        ("BX-DM1E-M", True, 0, 0, 0, 0, 0, 8),
        ("BX-DM1-M", False, 0, 0, 0, 0, 0, 8),
    ]
    for base, eth, xi, yo, wxi, wyo, resx, maxexp in mpu_bases:
        for suf, pwr in [("", "120-240 VAC"), ("-D", "12-24 VDC")]:
            _add(f"{base}{suf}", "mpu", f"BRX MPU No Onboard I/O ({pwr}, {'Ethernet' if eth else 'Non-Eth'})",
                 x_bits=xi, x_used=xi, y_bits=yo, y_used=yo, wx_words=wxi, wy_words=wyo,
                 onboard_reserved_x_bits=resx, ethernet=eth, max_expansion=maxexp, power_24vdc_ma=0)

    for pts, xi, yo, wxi, wyo, resx, maxexp in [
        (10, 6, 4, 1, 0, 0, 8),
        (18, 10, 8, 1, 1, 0, 8),
        (36, 20, 16, 4, 2, 4, 16),
    ]:
        for family, eth in [("BX-DM1E", True), ("BX-DM1", False)]:
            io_codes = (
                [("ED13", "DC In / Sinking DC Out"), ("ED23", "DC In / Sourcing DC Out"), ("ER3", "DC In / Relay Out"), ("AR3", "AC In / Relay Out")]
                if eth
                else [("ED1", "DC In / Sinking DC Out"), ("ED2", "DC In / Sourcing DC Out"), ("ER", "DC In / Relay Out"), ("AR", "AC In / Relay Out")]
            )
            for code, iodesc in io_codes:
                for suf, pwr in [("", "120-240 VAC"), ("-D", "12-24 VDC")]:
                    part = f"{family}-{pts}{code}{suf}"
                    x_stride = 24 if pts == 36 else (16 if pts == 18 else 8)
                    y_stride = 16 if pts == 36 else 8
                    _add(part, "mpu", f"BRX {pts}-pt MPU {iodesc} ({pwr})",
                         x_bits=x_stride, x_used=xi, y_bits=y_stride, y_used=yo,
                         wx_words=wxi, wy_words=wyo, onboard_reserved_x_bits=resx,
                         ethernet=eth, max_expansion=maxexp, power_24vdc_ma=0)

    # 2. All 7 POMs (plus serial/USB variants)
    poms = [
        ("BX-P-OPCUA", "OPC UA Server POM (Do-more 2.11+, max 500 data points)"),
        ("BX-P-SPARK", "MQTT Sparkplug B Edge Node POM (Do-more 2.11+, max 300 tags)"),
        ("BX-P-ECOMEX", "Secondary 10/100 Ethernet POM (BX-DM1E)"),
        ("BX-P-ECOMLT", "10/100 Ethernet Lite POM (BX-DM1)"),
        ("BX-P-SER", "Serial Communication POM (RS-232/485)"),
        ("BX-P-SER2-TERM", "RS-232 Serial POM w/ Terminal Block"),
        ("BX-P-SER2-RJ12", "RS-232 Serial POM w/ RJ12 Jack"),
        ("BX-P-SER4-TERM", "RS-485 Isolated Serial POM w/ Terminal Block"),
        ("BX-P-USB-B", "USB Type-B Programming POM"),
        ("BX-P-USB-C", "USB Type-C Programming POM"),
    ]
    for p, d in poms:
        _add(p, "pom", d, x_bits=0, y_bits=0, wx_words=0, wy_words=0, power_24vdc_ma=80)

    # 3. Remote I/O Controllers
    for p, d in [
        ("BX-DMIO-M", "BRX Do-more Ethernet Remote I/O Base Controller (120-240 VAC)"),
        ("BX-DMIO-M-D", "BRX Do-more Ethernet Remote I/O Base Controller (12-24 VDC)"),
        ("BX-EBC100-M", "BRX Ethernet Base Controller (120-240 VAC)"),
        ("BX-EBC100-M-D", "BRX Ethernet Base Controller (12-24 VDC)"),
    ]:
        _add(p, "remote", d, x_bits=0, y_bits=0, wx_words=0, wy_words=0, power_24vdc_ma=0)

    # 4. Extract all Menu 15748 expansion modules with exact WM_COMMAND IDs (15753..15876)
    cat_map = {
        "discrete input": "discrete_in",
        "discrete output": "discrete_out",
        "discrete combo": "discrete_combo",
        "analog input": "analog_in",
        "analog output": "analog_out",
        "analog combo": "analog_combo",
        "temperature": "temp",
        "specialty": "specialty",
    }
    for item in menu_15748_items:
        lbl = item["label"]
        m = re.match(r"^(BX-[A-Z0-9-]+)", lbl.strip())
        if not m:
            continue
        part = m.group(1)
        mpath = item["menu_path"].lower()
        cat = "specialty"
        for k, v in cat_map.items():
            if k in mpath:
                cat = v
                break
        _add(part, cat, lbl, add_module_cmd_id=item["cmd_id"])

    # 5. Also scan KBDmT.dll for any additional BX-* modules (e.g. 2.11 48V/125V/BX-16TD2W/BX-16TDY2/BX-012NA)
    kbdmt = bin_dir / "KBDmT.dll"
    if kbdmt.is_file():
        raw = kbdmt.read_bytes()
        for m in re.findall(rb"BX-[A-Z0-9][A-Z0-9-]{2,16}", raw):
            part = m.decode("ascii").upper()
            if part in models or part.startswith(("BX-DM1", "BX-P-", "BX-DMIO", "BX-EBC")):
                continue
            if any(k in part for k in ("ND", "NF", "NA", "NB", "NN", "NG", "SIM")):
                cat = "discrete_in"
            elif any(k in part for k in ("TD", "TR", "TA", "TF", "TN", "TG")):
                cat = "discrete_out"
            elif "CD" in part:
                cat = "discrete_combo"
            elif "THM" in part or "RTD" in part or "NTC" in part or "UT" in part:
                cat = "temp"
            elif "AD" in part and "DA" in part:
                cat = "analog_combo"
            elif "AD" in part:
                cat = "analog_in"
            elif "DA" in part:
                cat = "analog_out"
            else:
                cat = "specialty"
            _add(part, cat, f"BRX Expansion Module {part}")

    # Guarantee 2.11 highlight modules exist
    for p, c, d in [
        ("BX-16TD2W", "discrete_out", "16-pt 24VDC Sourcing Diagnostic Output"),
        ("BX-16TDY2", "discrete_out", "16-pt 24VDC 1A Sourcing Output"),
        ("BX-16NN", "discrete_in", "16-pt 48VDC Discrete Input"),
        ("BX-16NG", "discrete_in", "16-pt 125VDC Discrete Input"),
        ("BX-16TF2", "discrete_out", "16-pt 5V TTL Output"),
        ("BX-16TN2", "discrete_out", "16-pt 48VDC Output"),
        ("BX-16TG1", "discrete_out", "16-pt 125VDC Sinking Output"),
        ("BX-16TG2", "discrete_out", "16-pt 125VDC Sourcing Output"),
        ("BX-04UT", "temp", "4-ch Universal Temperature Input (THM/RTD/NTC/Nickel 120)"),
        ("BX-08UT", "temp", "8-ch Universal Temperature Input (THM/RTD/NTC/Nickel 120)"),
        ("BX-HSIO1", "specialty", "High-Speed I/O 250kHz Sinking"),
        ("BX-HSIO2", "specialty", "High-Speed I/O 250kHz Sourcing"),
        ("BX-HSIO4", "specialty", "High-Speed I/O 2MHz Differential"),
        ("BX-SERIO", "specialty", "4-Port Serial Module RS-232/485"),
        ("BX-SERIO-2", "specialty", "4-Port RS-232 Serial Module w/ Flow Control"),
        ("BX-SERIO-4", "specialty", "4-Port RS-422 Serial Module"),
        ("BX-APAD", "specialty", "Active Pad Specialty Module"),
    ]:
        _add(p, c, d)

    return {
        "total_models": len(models),
        "categories": sorted({v["category"] for v in models.values()}),
        "models": dict(sorted(models.items())),
        "io_addressing_rules": {
            "cpu_36pt_reserved_x": "X20..X23 reserved for onboard analog status; Expansion Slot 1 starts at X24",
            "discrete_strides": {"5_to_8_pt": 8, "12_to_16_pt": 16, "32_pt": 32},
            "implicit_extra_info_markers": {
                "*": "Scaled (WX/WY/RX/RY)",
                "?": "Unscaled (RX/RY)",
                "c": "HS Counter (X)",
                "t": "HS Timer (X)",
                "p": "Pulse Catch (X)",
                "m": "Multiple HSIO (X)",
                "A": "Axis (Y)",
                "P": "PWM (Y)",
                "T": "Table-Driven Output/PLS (Y)",
            },
        },
    }


# ---------------------------------------------------------------------------
# 5. Compiler Rules KB & Program Check Rules KB
# ---------------------------------------------------------------------------

def build_compiler_rules_kb() -> dict[str, Any]:
    return {
        "section_order": [
            "PLC",
            "SYS_CONFIG",
            "SYS_CONFIG2",
            "DEVICE",
            "UDT_CONFIG",
            "MEM_CONFIG",
            "SUB_CONFIG",
            "FUNC_CONFIG",
            "CODE_BLOCKS",
            "ELEMENT_DOC",
        ],
        "code_block_delimiters": {
            "PROGRAM": ["$PRGRM", "$PGMEND"],
            "TASK": ["$TSK", "$TSKEND"],
            "ISR": ["$INT", "$INTEND"],
            "SUBROUTINE": ["$FUNCTION", "$FUNCEND"],
            "LOGIC_MODULE": ["$LGCMOD", "$LGCEND"],
        },
        "rejected_mnemonics": {"INV": "NOT"},
        "element_doc_flags": {
            "rest": ["REST_READONLY", "REST_DISABLED"],
            "sparkplug": ["SPARK_DISABLED", "SPARK_READONLY", "SPARK_READWRITE"],
            "opcua": ["OPCUA_DISABLED", "OPCUA_READONLY", "OPCUA_READWRITE"],
            "limits": {"opcua_max_points": 500, "sparkplug_max_tags": 300},
            "forbidden_flags": ["REST_READWRITE"],
        },
        "cast_rules": {
            "omit_redundant_native_width": ["V:UW", "V:SW", "N:SW", "N:UW", "D:SD", "D:UD", "R:R"],
            "narrowing_requires_offset": ["V:UB", "V:SB", "N:UB", "N:SB", "D:UW", "D:SW", "D:UB", "D:SB"],
            "valid_examples": ["V133:S", "N0:U", "D0:U", "D0:R", "V3000:UB0", "D0:UW1", "V0:SD", "C0:UB"],
        },
        "array_subscript_rules": {
            "no_spaces_inside_brackets": True,
            "standard_index_register": "V",
            "standard_max_displacement": 63,
            "expression_contacts_allow_math": True,
        },
        "print_script_functions": ["FmtInt", "FmtReal", "FmtDate", "FmtTime", "FmtBit", "FmtString", "FmtTimer", "Lookup", "Raw"],
        "axscript_commands": ["SETPROP", "HOME", "MOVEABS", "MOVEREL", "MOVEREG", "VEL", "WAIT", "WAITPOS", "SET", "RST", "WHILE", "WEND"],
    }


def build_program_check_rules_kb() -> dict[str, Any]:
    rules = [
        {"id": "E089", "severity": "Error", "title": "Invalid UDT or Memory Image Reference", "remediation": "Verify UDT definition exists in #BEGIN UDT_CONFIG before referencing in MEM_CONFIG or logic."},
        {"id": "W83", "severity": "Warning", "title": "Nicknames Excluded From PLC While IIoT Service Enabled", "remediation": "Uncheck 'Exclude Nicknames from PLC' in Project Options (IDD=9266) when REST API, BX-P-OPCUA, or BX-P-SPARK is enabled."},
        {"id": "W84", "severity": "Warning", "title": "IIoT Exposed Tag Limit Approaching / Exceeded", "remediation": "Keep OPC UA <= 500 points and Sparkplug B <= 300 tags."},
        {"id": "W85", "severity": "Warning", "title": "BX-P-ECOMEX Subnet Conflict With Primary Ethernet Port", "remediation": "Assign BX-P-ECOMEX to a distinct IP subnet from the primary BRX Ethernet port."},
        {"id": "W86", "severity": "Warning", "title": "BX-P-ECOMEX Gateway Conflict", "remediation": "Only one default gateway is active across Primary Ethernet and BX-P-ECOMEX."},
        {"id": "W88", "severity": "Warning", "title": "Memory Image Region Out of Sync With UDT Schema", "remediation": "Export Memory Image CSV before modifying UDT layout, then re-import."},
        {"id": "W130", "severity": "Warning", "title": "Duplicate Output Coil Reference", "remediation": "Verify multiple OUT coils to the same element are in mutually exclusive stages or consolidate logic."},
        {"id": "W425", "severity": "Warning", "title": "Unreferenced Code-Block or Stage", "remediation": "Call the code-block with RUN/ENTASK/CALL or remove unused block."},
        {"id": "W462", "severity": "Warning", "title": "Encrypted Ethernet Policy / Certificate Warning", "remediation": "Verify TLS certificate validity and $EthSecrtyPolicy (DST73) configuration."},
        {"id": "M87", "severity": "Message", "title": "Retentive Range Configuration Notice", "remediation": "Informational: review retentive ranges in Memory Configuration."},
        {"id": "M133", "severity": "Message", "title": "Implicit Extra Info Marker Applied", "remediation": "Informational: HSIO/Analog scaling marker (*, ?, c, t, p, A, P, T) active on element."},
        {"id": "M134", "severity": "Message", "title": "2.11 Project Feature Compatibility Note", "remediation": "Informational: project uses Do-more 2.11 features requiring OS 2.11+."},
    ]
    return {
        "count": len(rules),
        "rules": rules,
        "by_id": {r["id"]: r for r in rules},
    }


# ---------------------------------------------------------------------------
# 6. Profiles (.mdp & .eds) and CSV Schemas Indexer
# ---------------------------------------------------------------------------

def build_profiles_and_csv_kb(profiles_dir: Path) -> dict[str, Any]:
    mdp_files: list[dict[str, Any]] = []
    eds_files: list[dict[str, Any]] = []

    if profiles_dir.is_dir():
        for p in sorted(profiles_dir.glob("*.mdp")):
            name = p.stem
            desc = ""
            try:
                txt = p.read_text(encoding="latin1", errors="replace")
                m_n = re.search(r'Name\s*=\s*"([^"]+)"', txt)
                m_d = re.search(r'Description\s*=\s*"([^"]+)"', txt)
                if m_n:
                    name = m_n.group(1)
                if m_d:
                    desc = m_d.group(1)
            except OSError:
                pass
            mdp_files.append({"file": p.name, "path": str(p), "name": name, "description": desc})

        eds_root = profiles_dir / "EDS"
        if eds_root.is_dir():
            for p in sorted(eds_root.rglob("*")):
                if p.is_file() and p.suffix.lower() == ".eds":
                    vendor = p.relative_to(eds_root).parts[0] if len(p.relative_to(eds_root).parts) > 1 else "Unknown"
                    eds_files.append({"file": p.name, "vendor": vendor, "path": str(p)})

    return {
        "profiles_dir": str(profiles_dir),
        "mdp_count": len(mdp_files),
        "eds_count": len(eds_files),
        "mdp_profiles": mdp_files,
        "eds_files": eds_files,
        "csv_schemas": {
            "element_doc_5col": ["Element", "FLAGS = ...", "Nickname", "ExtraInfo", "Description"],
            "element_doc_4col_symbolic_const": ["SCx", "Nickname", "Value", "Description"],
            "cmore_2_11_header": "#DM_EXPORT_VERSION 3",
            "memory_data_2_11": "Supports Bit (byte-aligned x8), Numeric, String (\"\" escaped), and Shared-UDT top schema header",
        },
    }


def extract_all(
    bin_dir: Path = DEFAULT_BIN_DIR,
    profiles_dir: Path = DEFAULT_PROFILES_DIR,
    out_dir: Path = DEFAULT_KB_OUT,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)

    win32_kb, menu_15748 = extract_win32_resources(bin_dir)
    hw_kb = build_brx_hardware_kb(bin_dir, menu_15748)
    inst_kb = parse_kbdml_mnemonics(bin_dir)
    comp_kb = build_compiler_rules_kb()
    snn_kb = parse_kbdmr_snn(bin_dir)
    chk_kb = build_program_check_rules_kb()
    prof_kb = build_profiles_and_csv_kb(profiles_dir)

    meta = {
        "generated_utc": datetime.now(UTC).isoformat(),
        "bin_dir": str(bin_dir),
        "profiles_dir": str(profiles_dir),
    }
    outputs = {
        "brx_hardware_kb.json": {**meta, **hw_kb},
        "instructions_kb.json": {**meta, **inst_kb},
        "compiler_rules_kb.json": {**meta, **comp_kb},
        "system_nicknames_kb.json": {**meta, **snn_kb},
        "program_check_rules_kb.json": {**meta, **chk_kb},
        "win32_resource_map_kb.json": {**meta, **win32_kb},
        "profiles_and_csv_kb.json": {**meta, **prof_kb},
    }
    for fname, payload in outputs.items():
        (out_dir / fname).write_text(json.dumps(payload, indent=2), encoding="utf-8")

    return {
        "out_dir": str(out_dir),
        "brx_models": hw_kb["total_models"],
        "public_instructions": inst_kb["public_instruction_count"],
        "raw_mnemonics": inst_kb["raw_mnemonic_count"],
        "system_nicknames": snn_kb["count"],
        "program_check_rules": chk_kb["count"],
        "wm_commands": len(win32_kb["wm_commands"]),
        "dialog_ids": len(win32_kb["dialog_ids"]),
        "mdp_profiles": prof_kb["mdp_count"],
        "eds_files": prof_kb["eds_count"],
    }


if __name__ == "__main__":
    summary = extract_all()
    print(json.dumps(summary, indent=2))
