"""Industrial PLC safety guardrails, pre-write backups, and redacted JSONL audit logging."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .config import ServerConfig


class SafetyViolationError(RuntimeError):
    """Raised when a live-PLC or destructive operation is blocked by safety policy."""


class SafetyManager:
    """Enforces confirmation locks, read-only mode, backups, and JSONL audit logs."""

    SIMULATOR_TARGETS = {"mysim", "dm-sim", "dmsim", "simulator", "127.0.0.1", "localhost", "::1"}
    SENSITIVE_KEYS = {"password", "new_password", "secret", "private_key", "token"}

    def __init__(self, config: ServerConfig | None = None) -> None:
        cfg = config or ServerConfig.from_env()
        self.read_only_mode = cfg.read_only_mode
        self.require_live_confirmation = cfg.require_live_confirmation
        self.auto_backup_before_write = cfg.auto_backup_before_write
        self.backup_dir = Path(
            cfg.backup_dir or (Path.home() / ".domore-designer-brx-mcp" / "backups")
        )
        self.audit_log_path = Path(
            cfg.audit_log_path or (Path.home() / ".domore-designer-brx-mcp" / "audit.jsonl")
        )

    @staticmethod
    def _target_host(norm: str) -> str:
        """Reduce a URL (``opc.tcp://host:4840/path``) or ``host:port`` / ``[v6]:port`` to its bare host."""
        if "://" in norm:
            try:
                return (urlparse(norm).hostname or norm).strip("[]")
            except ValueError:
                return norm
        if norm.startswith("[") and "]" in norm:
            return norm[1 : norm.index("]")]
        if norm.count(":") == 1:
            host, _, port = norm.partition(":")
            if port.isdigit():
                return host
        return norm

    def is_simulator_target(self, target: str | None) -> bool:
        if not target:
            return False
        norm = target.strip().lower()
        host = self._target_host(norm)
        return (
            norm in self.SIMULATOR_TARGETS
            or host in self.SIMULATOR_TARGETS
            or "mysim" in norm
            or "dm-sim" in norm
        )

    def check_write_allowed(
        self,
        action: str,
        *,
        target: str | None = None,
        confirm_live_plc: bool = False,
        is_live_plc_action: bool = True,
    ) -> None:
        if self.read_only_mode:
            self.record_audit(action, target=target, status="blocked_readonly")
            raise SafetyViolationError(
                f"Operation '{action}' blocked: MCP server is in READ-ONLY mode "
                "(disable via dmd_configure_safety_guardrails)."
            )

        if (
            is_live_plc_action
            and self.require_live_confirmation
            and not confirm_live_plc
            and not self.is_simulator_target(target)
        ):
            self.record_audit(
                action,
                target=target,
                status="blocked_needs_confirmation",
                details={"reason": "confirm_live_plc is False"},
            )
            raise SafetyViolationError(
                f"SAFETY INTERLOCK: '{action}' affects a live physical BRX PLC (target={target!r}). "
                "Test in DmSim.exe first, verify physical machine safety, and re-invoke with "
                "confirm_live_plc=True to proceed."
            )

    def backup_file(self, file_path: str | Path | None, reason: str = "pre_write") -> str | None:
        if not self.auto_backup_before_write or not file_path:
            return None
        src = Path(file_path)
        if not src.is_file():
            return None
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        safe_reason = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in reason)
        dst = self.backup_dir / f"{src.stem}__{ts}__{safe_reason}{src.suffix}"
        shutil.copy2(src, dst)
        self.record_audit("backup_file", target=str(src), status="ok", details={"backup_path": str(dst)})
        return str(dst)

    def _redact(self, obj: Any) -> Any:
        if isinstance(obj, dict):
            return {
                k: ("***REDACTED***" if k.lower() in self.SENSITIVE_KEYS else self._redact(v))
                for k, v in obj.items()
            }
        if isinstance(obj, list):
            return [self._redact(v) for v in obj]
        return obj

    def record_audit(
        self,
        action: str,
        *,
        target: str | None = None,
        status: str = "ok",
        details: dict[str, Any] | None = None,
    ) -> None:
        try:
            self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
            entry = {
                "timestamp_utc": datetime.now(UTC).isoformat(),
                "action": action,
                "target": target,
                "status": status,
                "details": self._redact(details or {}),
            }
            with self.audit_log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, default=str) + "\n")
        except OSError:
            pass

    def configure(
        self,
        *,
        read_only_mode: bool | None = None,
        require_live_confirmation: bool | None = None,
        auto_backup_before_write: bool | None = None,
        backup_dir: str | None = None,
        audit_log_path: str | None = None,
    ) -> dict[str, Any]:
        if read_only_mode is not None:
            self.read_only_mode = read_only_mode
        if require_live_confirmation is not None:
            self.require_live_confirmation = require_live_confirmation
        if auto_backup_before_write is not None:
            self.auto_backup_before_write = auto_backup_before_write
        if backup_dir is not None:
            self.backup_dir = Path(backup_dir)
        if audit_log_path is not None:
            self.audit_log_path = Path(audit_log_path)
        return self.get_status(tail_audit_entries=0)

    def get_status(self, *, tail_audit_entries: int = 20) -> dict[str, Any]:
        recent_audit: list[dict[str, Any]] = []
        if tail_audit_entries > 0 and self.audit_log_path.is_file():
            try:
                lines = self.audit_log_path.read_text(encoding="utf-8").splitlines()
                for ln in lines[-tail_audit_entries:]:
                    if ln.strip():
                        recent_audit.append(json.loads(ln))
            except Exception:
                pass
        recent_backups: list[str] = []
        if self.backup_dir.is_dir():
            files = sorted(self.backup_dir.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
            recent_backups = [str(p) for p in files[:10]]
        return {
            "ok": True,
            "read_only_mode": self.read_only_mode,
            "require_live_confirmation": self.require_live_confirmation,
            "auto_backup": self.auto_backup_before_write,
            "backup_dir": str(self.backup_dir),
            "audit_log_path": str(self.audit_log_path),
            "recent_backups": recent_backups,
            "recent_audit_entries": recent_audit,
        }
