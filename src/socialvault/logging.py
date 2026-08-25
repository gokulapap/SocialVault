"""Structured logging setup. JSON in prod, console in dev."""

from __future__ import annotations

import logging
import os
import sys
from io import TextIOBase
from typing import Any, TextIO, cast

import structlog


class _StderrProxy(TextIOBase):
    """Resolve stderr at write time so redirected/captured streams stay valid."""

    def write(self, value: str) -> int:
        return sys.stderr.write(value)

    def flush(self) -> None:
        sys.stderr.flush()


_STDERR = _StderrProxy()


def configure_logging(level: str = "INFO") -> None:
    # Always log to stderr — never stdout. The MCP server multiplexes
    # JSONRPC frames over stdout; any stray bytes there corrupt the stream
    # and the MCP client disconnects.
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stderr,
        level=getattr(logging, level.upper(), logging.INFO),
    )
    is_tty = sys.stderr.isatty() and os.environ.get("LOG_FORMAT") != "json"
    processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]
    processors.append(
        structlog.dev.ConsoleRenderer() if is_tty else structlog.processors.JSONRenderer()
    )
    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, level.upper(), logging.INFO)
        ),
        # Pin output to stderr. structlog's default PrintLoggerFactory
        # writes to stdout, which corrupts the MCP stdio JSONRPC stream.
        logger_factory=structlog.PrintLoggerFactory(file=cast(TextIO, _STDERR)),
        cache_logger_on_first_use=False,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    return cast(structlog.stdlib.BoundLogger, structlog.get_logger(name))
