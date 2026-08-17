"""
MT5 Connection Manager.

Handles the MetaTrader 5 bridge lifecycle: initialization, reconnection,
symbol validation, and data retrieval. All other modules go through this
layer instead of calling MetaTrader5 directly.
"""

import time
import MetaTrader5 as mt5

from logger import setup_logger
import config

log = setup_logger("MT5Conn")

# ──────────────────────────────────────────────
# Connection lifecycle
# ──────────────────────────────────────────────

def connect(max_retries=3, retry_delay=5):
    """
    Initialize connection to the running MT5 terminal.

    Retries up to `max_retries` times with `retry_delay` seconds between
    attempts. The terminal must be open and logged in before calling this.

    Args:
        max_retries:  Number of connection attempts before giving up.
        retry_delay:  Seconds to wait between retries.

    Returns:
        True if connection succeeded, False otherwise.
    """
    for attempt in range(1, max_retries + 1):
        log.info(f"Connecting to MT5 terminal (attempt {attempt}/{max_retries})...")

        kwargs = {}
        if config.MT5_PATH:
            kwargs["path"] = config.MT5_PATH

        if mt5.initialize(**kwargs):
            terminal = mt5.terminal_info()
            account = mt5.account_info()

            if terminal is None or account is None:
                log.error("Connected but terminal/account info unavailable.")
                mt5.shutdown()
                continue

            log.info(f"Connected to MT5 build {terminal.build}")
            log.info(f"Account: {account.login} | Server: {account.server}")
            log.info(f"Balance: ${account.balance:.2f} | Equity: ${account.equity:.2f}")

            # Check algo trading
            if not terminal.trade_allowed:
                log.warning(
                    "WARNING: Algorithmic trading is DISABLED in the terminal. "
                    "Enable it via the toolbar button or Tools > Options > Expert Advisors."
                )

            return True
        else:
            error = mt5.last_error()
            log.error(f"initialize() failed: {error}")

            if attempt < max_retries:
                log.info(f"Retrying in {retry_delay}s...")
                time.sleep(retry_delay)

    log.error("Failed to connect after all retries.")
    return False


def disconnect():
    """Cleanly shut down the MT5 connection."""
    mt5.shutdown()
    log.info("MT5 connection closed.")


def is_connected():
    """Check if the MT5 terminal connection is still alive."""
    info = mt5.terminal_info()
    return info is not None


def reconnect():
    """Attempt to re-establish a dropped connection."""
    log.warning("Connection lost -- attempting reconnect...")
    mt5.shutdown()
    return connect()


# ──────────────────────────────────────────────
# Symbol management
# ──────────────────────────────────────────────

def ensure_symbol(symbol):
    """
    Make sure a symbol is visible in Market Watch.

    MT5 will silently fail order_send() if the symbol isn't selected.

    Args:
        symbol: The symbol name (e.g., "XAUUSD").

    Returns:
        True if the symbol is available for trading, False otherwise.
    """
    info = mt5.symbol_info(symbol)

    if info is None:
        log.error(f"Symbol '{symbol}' not found. Check your broker's symbol list.")
        return False

    if not info.visible:
        log.info(f"Symbol '{symbol}' not in Market Watch -- adding it...")
        if not mt5.symbol_select(symbol, True):
            log.error(f"Failed to add '{symbol}' to Market Watch.")
            return False
        # Wait for MT5 to start streaming tick data for the newly added symbol.
        # Without this delay, symbol_info_tick() returns bid/ask = 0.0.
        log.info(f"'{symbol}' added to Market Watch. Waiting for tick data...")
        time.sleep(2)

    if not info.trade_mode == mt5.SYMBOL_TRADE_MODE_FULL:
        log.warning(
            f"Symbol '{symbol}' trade mode is {info.trade_mode}, "
            f"not FULL. Orders may be restricted."
        )

    return True


def get_symbol_info(symbol):
    """
    Get full symbol information.

    Returns:
        mt5.SymbolInfo object or None if unavailable.
    """
    info = mt5.symbol_info(symbol)
    if info is None:
        log.error(f"symbol_info('{symbol}') returned None: {mt5.last_error()}")
    return info


# ──────────────────────────────────────────────
# Market data
# ──────────────────────────────────────────────

def get_tick(symbol):
    """
    Get the latest bid/ask tick for a symbol.

    Returns:
        mt5.Tick object with .bid, .ask, .last, .time, etc.
        None if the tick couldn't be retrieved.
    """
    tick = mt5.symbol_info_tick(symbol)
    if tick is None:
        log.error(f"symbol_info_tick('{symbol}') returned None: {mt5.last_error()}")
    return tick


def get_bid(symbol):
    """Get the current bid price."""
    tick = get_tick(symbol)
    return tick.bid if tick else None


def get_ask(symbol):
    """Get the current ask price."""
    tick = get_tick(symbol)
    return tick.ask if tick else None


def get_mid_price(symbol):
    """Get the mid-market price (average of bid and ask)."""
    tick = get_tick(symbol)
    if tick is None:
        return None
    return round((tick.bid + tick.ask) / 2, get_price_digits(symbol))


def get_price_digits(symbol):
    """
    Get the number of decimal places for price rounding.

    This is critical — MT5 will reject orders with prices that
    have more decimal places than the symbol supports.
    """
    info = get_symbol_info(symbol)
    return info.digits if info else 2


# ──────────────────────────────────────────────
# Account data
# ──────────────────────────────────────────────

def get_account_info():
    """
    Get current account information.

    Returns:
        mt5.AccountInfo object with .balance, .equity, .margin,
        .margin_free, .profit, etc. None if unavailable.
    """
    info = mt5.account_info()
    if info is None:
        log.error(f"account_info() returned None: {mt5.last_error()}")
    return info


def get_unrealized_pnl():
    """Get the current unrealized profit/loss across all positions."""
    account = get_account_info()
    if account is None:
        return None
    return account.profit
