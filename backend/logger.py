"""Structured, contextual logging for VajraMesh."""
from __future__ import annotations

import contextvars
import logging
import sys
from typing import Any, Optional

ctx_peer_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("ctx_peer_id", default=None)
ctx_transfer_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("ctx_transfer_id", default=None)
ctx_workspace_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("ctx_workspace_id", default=None)


class VajraMeshLogFilter(logging.Filter):
    """Injects contextual attributes into log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.peer_id = ctx_peer_id.get() or "-"
        record.transfer_id = ctx_transfer_id.get() or "-"
        record.workspace_id = ctx_workspace_id.get() or "-"
        return True


class VajraMeshFormatter(logging.Formatter):
    """Custom human-readable formatter with context brackets."""

    def format(self, record: logging.LogRecord) -> str:
        ctx_parts = []
        if getattr(record, "peer_id", "-") != "-":
            ctx_parts.append(f"peer={record.peer_id[:8]}")
        if getattr(record, "transfer_id", "-") != "-":
            ctx_parts.append(f"xfer={record.transfer_id[:8]}")
        if getattr(record, "workspace_id", "-") != "-":
            ctx_parts.append(f"ws={record.workspace_id[:8]}")

        ctx_str = f" [{ ' '.join(ctx_parts) }]" if ctx_parts else ""
        asctime = self.formatTime(record, self.datefmt or "%Y-%m-%d %H:%M:%S")
        levelname = record.levelname.ljust(5)
        name = record.name
        message = record.getMessage()

        res = f"{asctime} [{levelname}] [{name}]{ctx_str} {message}"
        if record.exc_info:
            res += "\n" + self.formatException(record.exc_info)
        return res


def setup_logger(name: str = "vajramesh", level: int = logging.INFO) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.setLevel(level)
    logger.propagate = False

    # Avoid duplicate handlers
    if not any(isinstance(h, logging.StreamHandler) for h in logger.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.addFilter(VajraMeshLogFilter())
        handler.setFormatter(VajraMeshFormatter())
        logger.addHandler(handler)

    return logger


logger = setup_logger()


class LogContext:
    """Context manager for setting logging context variables."""

    def __init__(
        self,
        peer_id: Optional[str] = None,
        transfer_id: Optional[str] = None,
        workspace_id: Optional[str] = None,
    ) -> None:
        self.peer_id = peer_id
        self.transfer_id = transfer_id
        self.workspace_id = workspace_id
        self._tokens: list[tuple[contextvars.ContextVar[Any], Any]] = []

    def __enter__(self) -> LogContext:
        if self.peer_id is not None:
            self._tokens.append((ctx_peer_id, ctx_peer_id.set(self.peer_id)))
        if self.transfer_id is not None:
            self._tokens.append((ctx_transfer_id, ctx_transfer_id.set(self.transfer_id)))
        if self.workspace_id is not None:
            self._tokens.append((ctx_workspace_id, ctx_workspace_id.set(self.workspace_id)))
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        for var, token in reversed(self._tokens):
            var.reset(token)
