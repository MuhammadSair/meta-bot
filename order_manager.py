"""
Order Manager — Translates grid engine decisions into MT5 API calls.

Handles placing limit orders, cancelling orders, closing positions,
and querying the bot's own orders/positions by magic number.
All functions validate retcode and log failures.
"""

import MetaTrader5 as mt5

from logger import setup_logger
from grid_engine import LevelSide, calculate_tp_price, calculate_sl_price
import config

log = setup_logger("OrderMgr")


# ──────────────────────────────────────────────
# Order placement
# ──────────────────────────────────────────────

def place_grid_order(level, symbol=None, volume=None, magic=None, dry_run=None):
    """
    Place a pending limit order for a grid level.

    BUY levels → BUY_LIMIT (placed below current price).
    SELL levels → SELL_LIMIT (placed above current price).

    Args:
        level:   GridLevel object with .price and .side.
        symbol:  Trading symbol. Defaults to config.SYMBOL.
        volume:  Order volume. Defaults to config.LOT_SIZE.
        magic:   Magic number. Defaults to config.MAGIC_NUMBER.
        dry_run: If True, log the order but don't send it.

    Returns:
        The order ticket (int) on success, None on failure.
    """
    symbol = symbol or config.SYMBOL
    volume = volume or config.LOT_SIZE
    magic = magic or config.MAGIC_NUMBER
    dry_run = dry_run if dry_run is not None else config.DRY_RUN

    # Determine order type
    if level.side == LevelSide.BUY:
        order_type = mt5.ORDER_TYPE_BUY_LIMIT
        type_str = "BUY_LIMIT"
    else:
        order_type = mt5.ORDER_TYPE_SELL_LIMIT
        type_str = "SELL_LIMIT"

    # Calculate TP and SL
    tp_price = calculate_tp_price(level)
    sl_price = calculate_sl_price(level)

    # Get symbol info for price normalization
    sym_info = mt5.symbol_info(symbol)
    if sym_info is None:
        log.error(f"Cannot get symbol info for '{symbol}': {mt5.last_error()}")
        return None

    digits = sym_info.digits
    price = round(level.price, digits)
    tp_price = round(tp_price, digits)
    sl_price = round(sl_price, digits) if sl_price != 0.0 else 0.0

    # Build order request
    request = {
        "action": mt5.TRADE_ACTION_PENDING,
        "symbol": symbol,
        "volume": float(volume),
        "type": order_type,
        "price": price,
        "sl": sl_price,
        "tp": tp_price,
        "deviation": 20,
        "magic": magic,
        "comment": f"grid {level.side.value} #{level.index}",
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": mt5.ORDER_FILLING_RETURN,
    }

    if dry_run:
        log.trade(
            f"[DRY RUN] Would place {type_str} @ {price:.{digits}f} | "
            f"TP={tp_price:.{digits}f} SL={sl_price:.{digits}f} | "
            f"vol={volume}"
        )
        # Return a fake ticket for dry run tracking
        return -1

    # Send the order
    result = mt5.order_send(request)

    if result is None:
        log.error(f"order_send returned None: {mt5.last_error()}")
        return None

    if result.retcode != mt5.TRADE_RETCODE_DONE:
        log.error(
            f"Order REJECTED: {type_str} @ {price:.{digits}f} | "
            f"retcode={result.retcode} | comment={result.comment}"
        )
        return None

    log.trade(
        f"Order PLACED: {type_str} @ {price:.{digits}f} | "
        f"ticket={result.order} | TP={tp_price:.{digits}f}"
    )
    return result.order


# ──────────────────────────────────────────────
# Order cancellation
# ──────────────────────────────────────────────

def cancel_order(ticket, dry_run=None):
    """
    Cancel a pending order by ticket number.

    Args:
        ticket:  The order ticket to cancel.
        dry_run: If True, log but don't actually cancel.

    Returns:
        True if cancelled (or dry run), False on failure.
    """
    dry_run = dry_run if dry_run is not None else config.DRY_RUN

    if dry_run:
        log.trade(f"[DRY RUN] Would cancel order ticket={ticket}")
        return True

    request = {
        "action": mt5.TRADE_ACTION_REMOVE,
        "order": ticket,
    }

    result = mt5.order_send(request)

    if result is None:
        log.error(f"cancel_order returned None: {mt5.last_error()}")
        return False

    if result.retcode != mt5.TRADE_RETCODE_DONE:
        log.error(f"Cancel FAILED: ticket={ticket} retcode={result.retcode}")
        return False

    log.trade(f"Order CANCELLED: ticket={ticket}")
    return True


def cancel_all_bot_orders(magic=None, dry_run=None):
    """
    Cancel ALL pending orders belonging to this bot (by magic number).

    Args:
        magic:   Magic number filter. Defaults to config.MAGIC_NUMBER.
        dry_run: If True, log but don't cancel.

    Returns:
        Number of orders cancelled.
    """
    magic = magic or config.MAGIC_NUMBER
    dry_run = dry_run if dry_run is not None else config.DRY_RUN

    orders = get_bot_pending_orders(magic)
    cancelled = 0

    for order in orders:
        if cancel_order(order.ticket, dry_run=dry_run):
            cancelled += 1

    if cancelled > 0:
        log.info(f"Cancelled {cancelled} pending order(s).")
    return cancelled


# ──────────────────────────────────────────────
# Position closing
# ──────────────────────────────────────────────

def close_position(position, dry_run=None):
    """
    Close an open position with a market order.

    Args:
        position: MT5 position object (from positions_get).
        dry_run:  If True, log but don't close.

    Returns:
        True if closed, False on failure.
    """
    dry_run = dry_run if dry_run is not None else config.DRY_RUN

    if dry_run:
        log.trade(
            f"[DRY RUN] Would close position ticket={position.ticket} "
            f"vol={position.volume} profit={position.profit:.2f}"
        )
        return True

    # Close direction is opposite of position direction
    if position.type == mt5.ORDER_TYPE_BUY:
        close_type = mt5.ORDER_TYPE_SELL
        price = mt5.symbol_info_tick(position.symbol).bid
    else:
        close_type = mt5.ORDER_TYPE_BUY
        price = mt5.symbol_info_tick(position.symbol).ask

    request = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": position.symbol,
        "volume": float(position.volume),
        "type": close_type,
        "position": position.ticket,
        "price": price,
        "deviation": 20,
        "magic": position.magic,
        "comment": "grid close",
        "type_filling": mt5.ORDER_FILLING_IOC,
    }

    result = mt5.order_send(request)

    if result is None:
        log.error(f"close_position returned None: {mt5.last_error()}")
        return False

    if result.retcode != mt5.TRADE_RETCODE_DONE:
        log.error(
            f"Close FAILED: ticket={position.ticket} "
            f"retcode={result.retcode} comment={result.comment}"
        )
        return False

    log.trade(
        f"Position CLOSED: ticket={position.ticket} "
        f"profit={position.profit:.2f}"
    )
    return True


def close_all_bot_positions(magic=None, dry_run=None):
    """
    Close ALL open positions belonging to this bot.

    Args:
        magic:   Magic number filter. Defaults to config.MAGIC_NUMBER.
        dry_run: If True, log but don't close.

    Returns:
        Number of positions closed.
    """
    magic = magic or config.MAGIC_NUMBER
    dry_run = dry_run if dry_run is not None else config.DRY_RUN

    positions = get_bot_positions(magic)
    closed = 0

    for pos in positions:
        if close_position(pos, dry_run=dry_run):
            closed += 1

    if closed > 0:
        log.info(f"Closed {closed} position(s).")
    return closed


# ──────────────────────────────────────────────
# Querying bot's orders and positions
# ──────────────────────────────────────────────

def get_bot_pending_orders(magic=None, symbol=None):
    """
    Get all pending orders belonging to this bot.

    Filters by magic number to only return orders placed by this bot,
    ignoring any orders placed manually or by other EAs.

    Returns:
        List of mt5.TradeOrder objects (may be empty).
    """
    magic = magic or config.MAGIC_NUMBER
    symbol = symbol or config.SYMBOL

    orders = mt5.orders_get(symbol=symbol)

    if orders is None:
        error = mt5.last_error()
        # Error code (1, "Success") with None just means "no orders" in MT5
        if error[0] == 1:
            return []
        log.error(f"orders_get failed: {error}")
        return []

    # Filter by magic number
    return [o for o in orders if o.magic == magic]


def get_bot_positions(magic=None, symbol=None):
    """
    Get all open positions belonging to this bot.

    Returns:
        List of mt5.TradePosition objects (may be empty).
    """
    magic = magic or config.MAGIC_NUMBER
    symbol = symbol or config.SYMBOL

    positions = mt5.positions_get(symbol=symbol)

    if positions is None:
        error = mt5.last_error()
        if error[0] == 1:
            return []
        log.error(f"positions_get failed: {error}")
        return []

    # Filter by magic number
    return [p for p in positions if p.magic == magic]


def get_position_count(magic=None):
    """Get the number of open positions for this bot."""
    return len(get_bot_positions(magic))


def get_pending_order_count(magic=None):
    """Get the number of pending orders for this bot."""
    return len(get_bot_pending_orders(magic))
