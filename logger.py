"""
Structured console logging with color-coded severity levels.

Uses Python's built-in logging module — no extra dependencies.
Log levels:
    INFO   — General operational messages (cyan)
    TRADE  — Order placement/fill/cancel events (green)
    WARN   — Non-critical issues (yellow)
    ERROR  — Failures requiring attention (red)
"""

import logging
import sys
from datetime import datetime

# ──────────────────────────────────────────────
# Custom TRADE log level (between INFO and WARNING)
# ──────────────────────────────────────────────
TRADE_LEVEL = 25
logging.addLevelName(TRADE_LEVEL, "TRADE")


def _trade(self, message, *args, **kwargs):
    if self.isEnabledFor(TRADE_LEVEL):
        self._log(TRADE_LEVEL, message, args, **kwargs)


logging.Logger.trade = _trade

# ──────────────────────────────────────────────
# ANSI color codes for Windows 10+ terminal
# ──────────────────────────────────────────────
COLORS = {
    "RESET": "\033[0m",
    "CYAN": "\033[96m",
    "GREEN": "\033[92m",
    "YELLOW": "\033[93m",
    "RED": "\033[91m",
    "BOLD": "\033[1m",
    "DIM": "\033[2m",
}

LEVEL_COLORS = {
    "DEBUG": COLORS["DIM"],
    "INFO": COLORS["CYAN"],
    "TRADE": COLORS["GREEN"],
    "WARNING": COLORS["YELLOW"],
    "ERROR": COLORS["RED"],
    "CRITICAL": COLORS["RED"] + COLORS["BOLD"],
}


class ColorFormatter(logging.Formatter):
    """Formatter that adds ANSI colors based on log level."""

    def format(self, record):
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        level = record.levelname
        color = LEVEL_COLORS.get(level, COLORS["RESET"])
        reset = COLORS["RESET"]
        dim = COLORS["DIM"]

        # Pad level name for alignment
        padded_level = f"{level:<7}"

        formatted = (
            f"{dim}{timestamp}{reset} "
            f"{color}{padded_level}{reset} "
            f"{record.getMessage()}"
        )
        return formatted


def setup_logger(name="GridBot", level=logging.DEBUG):
    """
    Create and return a configured logger instance.

    Args:
        name:  Logger name (appears in log output).
        level: Minimum log level to display.

    Returns:
        logging.Logger configured with color console output.
    """
    logger = logging.getLogger(name)

    # Avoid duplicate handlers if called multiple times
    if logger.handlers:
        return logger

    logger.setLevel(level)

    # Console handler with color formatting
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(level)
    console.setFormatter(ColorFormatter())
    logger.addHandler(console)

    # Enable ANSI escape codes on Windows
    _enable_windows_ansi()

    return logger


def _enable_windows_ansi():
    """Enable ANSI escape code processing on Windows 10+."""
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        # STD_OUTPUT_HANDLE = -11
        handle = kernel32.GetStdHandle(-11)
        # ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        mode = ctypes.c_ulong()
        kernel32.GetConsoleMode(handle, ctypes.byref(mode))
        kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:
        pass  # Non-Windows or unsupported terminal — colors may not render
