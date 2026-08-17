"""
XAUUSD Grid Trading Bot — Main Entry Point.

This is the main loop that ties all modules together:
1. Connect to MT5
2. Validate symbol & account
3. Calculate initial grid around current price
4. Place pending orders on all grid levels
5. Poll loop: check risk, sync grid state, re-place TP'd orders
6. Clean shutdown on Ctrl+C

Usage:
    python bot.py

Configuration:
    Edit config.py before running. DRY_RUN=True by default (safe).
"""

import time
import signal
import sys

import mt5_connection as conn
from grid_engine import (
    GridState, LevelStatus, LevelSide,
    should_recenter, levels_needing_replacement,
)
import order_manager as om
import risk_manager as rm
from logger import setup_logger
import config

log = setup_logger("Bot")

# ──────────────────────────────────────────────
# Graceful shutdown flag
# ──────────────────────────────────────────────
_shutdown_requested = False


def _signal_handler(signum, frame):
    """Handle Ctrl+C for graceful shutdown."""
    global _shutdown_requested
    if _shutdown_requested:
        log.warning("Force quit — exiting immediately.")
        sys.exit(1)
    _shutdown_requested = True
    log.warning("Shutdown requested (Ctrl+C). Cleaning up after this cycle...")


signal.signal(signal.SIGINT, _signal_handler)


# ──────────────────────────────────────────────
# Core bot functions
# ──────────────────────────────────────────────

def print_banner():
    """Print a startup banner with configuration summary."""
    log.info("=" * 60)
    log.info("  XAUUSD Grid Trading Bot")
    log.info("=" * 60)
    log.info(f"  Symbol:          {config.SYMBOL}")
    log.info(f"  Grid Spacing:    ${config.GRID_SPACING}")
    log.info(f"  Grid Levels:     {config.GRID_LEVELS} per side ({config.GRID_LEVELS * 2} total)")
    log.info(f"  Lot Size:        {config.LOT_SIZE}")
    log.info(f"  TP Spacing:      ${config.TAKE_PROFIT_SPACING}")
    log.info(f"  SL:              {'$' + str(config.STOP_LOSS) if config.STOP_LOSS else 'Disabled'}")
    log.info(f"  Max Positions:   {config.MAX_OPEN_POSITIONS}")
    log.info(f"  Max Drawdown:    ${config.MAX_DRAWDOWN_USD}")
    log.info(f"  Poll Interval:   {config.POLL_INTERVAL_SEC}s")
    log.info(f"  Magic Number:    {config.MAGIC_NUMBER}")
    log.info(f"  DRY RUN:         {'YES (no real orders)' if config.DRY_RUN else 'NO (LIVE TRADING!)'}")
    log.info("=" * 60)


def place_initial_grid(grid_state):
    """
    Place pending orders on all empty grid levels.

    Returns:
        Number of orders successfully placed.
    """
    placed = 0
    for level in grid_state.get_empty_levels():
        ticket = om.place_grid_order(level)
        if ticket is not None:
            grid_state.mark_pending(level, ticket)
            placed += 1

    log.info(f"Initial grid: placed {placed} pending order(s).")
    return placed


def sync_grid_state(grid_state):
    """
    Synchronize the grid state with the actual MT5 orders/positions.

    This is the critical reconciliation step that runs each cycle:
    1. Check which pending orders still exist in MT5.
    2. Check which positions exist (orders that got filled).
    3. Check which positions have disappeared (TP/SL hit).
    4. Update grid level statuses accordingly.
    """
    if config.DRY_RUN:
        # In dry run, we can't query real orders — skip sync
        return

    # Get current state from MT5
    pending_orders = om.get_bot_pending_orders()
    open_positions = om.get_bot_positions()

    pending_tickets = {o.ticket for o in pending_orders}
    position_tickets = {p.ticket for p in open_positions}

    # Also build a map of position open prices for matching
    position_by_price = {}
    for p in open_positions:
        position_by_price[round(p.price_open, 2)] = p

    for level in grid_state.all_levels:
        if level.status == LevelStatus.PENDING:
            if level.ticket not in pending_tickets:
                # Pending order disappeared — either filled or cancelled
                # Check if a matching position exists
                matched_position = None

                # Try to match by open price (most reliable for grid)
                price_key = round(level.price, 2)
                if price_key in position_by_price:
                    pos = position_by_price[price_key]
                    # Verify direction matches
                    if (level.side == LevelSide.BUY and pos.type == 0) or \
                       (level.side == LevelSide.SELL and pos.type == 1):
                        matched_position = pos

                if matched_position:
                    log.trade(
                        f"Grid order FILLED: {level.side.value} #{level.index} "
                        f"@ {level.price:.2f} → position ticket={matched_position.ticket}"
                    )
                    grid_state.mark_filled(level, matched_position.ticket)
                else:
                    # Order vanished without a matching position
                    # Probably cancelled externally or expired
                    log.warning(
                        f"Pending order vanished: {level.side.value} #{level.index} "
                        f"ticket={level.ticket}. Resetting level."
                    )
                    grid_state.reset_level(level)

        elif level.status == LevelStatus.FILLED:
            if level.ticket not in position_tickets:
                # Position gone — TP or SL was hit
                log.trade(
                    f"Position CLOSED (TP/SL): {level.side.value} #{level.index} "
                    f"@ {level.price:.2f}"
                )
                grid_state.mark_tp_hit(level)


def handle_replacements(grid_state):
    """
    Re-place pending orders on levels where TP was hit.

    This is the grid's self-healing mechanism: when a position
    closes at TP, a new pending order goes back at the same level.

    Returns:
        Number of orders re-placed.
    """
    levels = levels_needing_replacement(grid_state)
    replaced = 0

    for level in levels:
        grid_state.reset_level(level)  # Reset to EMPTY first
        ticket = om.place_grid_order(level)
        if ticket is not None:
            grid_state.mark_pending(level, ticket)
            replaced += 1
            log.trade(
                f"Grid level RE-PLACED: {level.side.value} #{level.index} "
                f"@ {level.price:.2f}"
            )

    return replaced


def handle_recenter(grid_state, current_price):
    """
    Re-center the grid around the current price if it has drifted too far.

    This cancels all existing bot orders, recalculates levels, and places
    new pending orders. Open positions are NOT closed — only pending orders
    are affected.

    Returns:
        New GridState if re-centered, original if not.
    """
    if not should_recenter(current_price, grid_state):
        return grid_state

    log.warning(f"Re-centering grid from {grid_state.center_price:.2f} to {current_price:.2f}")

    # Cancel all pending orders (positions stay open)
    om.cancel_all_bot_orders()

    # Build new grid
    digits = conn.get_price_digits(config.SYMBOL)
    new_grid = GridState(current_price, config.GRID_SPACING, config.GRID_LEVELS, digits)

    # Place orders on the new grid
    place_initial_grid(new_grid)

    return new_grid


def print_cycle_status(grid_state, cycle_count):
    """Print a status line each poll cycle."""
    positions = om.get_bot_positions() if not config.DRY_RUN else []
    pending = om.get_bot_pending_orders() if not config.DRY_RUN else []

    unrealized = sum(p.profit for p in positions) if positions else 0.0

    status = grid_state.get_status_summary()
    log.info(
        f"[Cycle {cycle_count}] {status} | "
        f"MT5: {len(positions)} pos, {len(pending)} pending | "
        f"PnL: ${unrealized:.2f}"
    )


# ──────────────────────────────────────────────
# Main loop
# ──────────────────────────────────────────────

def main():
    """Main entry point — run the grid bot."""
    global _shutdown_requested

    print_banner()

    # Step 1: Connect to MT5
    if not conn.connect():
        log.error("Cannot start bot — MT5 connection failed.")
        return

    try:
        # Step 2: Validate symbol
        if not conn.ensure_symbol(config.SYMBOL):
            log.error(f"Cannot trade {config.SYMBOL}. Exiting.")
            return

        # Step 3: Get current price and build the grid
        mid_price = conn.get_mid_price(config.SYMBOL)
        if mid_price is None:
            log.error("Cannot get current price. Exiting.")
            return

        log.info(f"Current {config.SYMBOL} mid-price: ${mid_price:.2f}")

        digits = conn.get_price_digits(config.SYMBOL)
        grid_state = GridState(mid_price, config.GRID_SPACING, config.GRID_LEVELS, digits)

        # Step 4: Place initial pending orders
        place_initial_grid(grid_state)

        # Step 5: Main poll loop
        cycle_count = 0

        while not _shutdown_requested:
            cycle_count += 1

            try:
                # Check if connection is still alive
                if not config.DRY_RUN and not conn.is_connected():
                    if not conn.reconnect():
                        log.error("Reconnect failed. Shutting down.")
                        break

                # 5a: Risk checks
                if not config.DRY_RUN:
                    pos_count = om.get_position_count()
                    unrealized = conn.get_unrealized_pnl()

                    risk_status = rm.check_risk(pos_count, unrealized)

                    if not risk_status.is_safe:
                        log.error(f"RISK BREACH: {risk_status.breach_reason}")
                        rm.emergency_close_all()
                        break

                # 5b: Sync grid state with MT5 reality
                sync_grid_state(grid_state)

                # 5c: Re-place orders where TP was hit
                handle_replacements(grid_state)

                # 5d: Check if grid needs re-centering
                current_price = conn.get_mid_price(config.SYMBOL)
                if current_price is not None:
                    grid_state = handle_recenter(grid_state, current_price)

                # 5e: Status report
                print_cycle_status(grid_state, cycle_count)

            except Exception as e:
                log.error(f"Error in cycle {cycle_count}: {e}")
                # Don't crash on transient errors — log and continue
                time.sleep(1)

            # Wait for next cycle
            time.sleep(config.POLL_INTERVAL_SEC)

    except Exception as e:
        log.error(f"Fatal error: {e}")

    finally:
        # Step 6: Clean shutdown
        log.info("Shutting down...")

        if not config.DRY_RUN:
            log.info("Cancelling all bot pending orders...")
            om.cancel_all_bot_orders()

        conn.disconnect()
        log.info("Bot stopped. Goodbye.")


if __name__ == "__main__":
    main()
