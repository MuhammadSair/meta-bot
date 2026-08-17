"""
Risk Manager — Safety circuit breakers for the grid bot.

Runs every poll cycle to check if any risk limits have been breached.
If a limit is hit, it signals the main loop to shut down gracefully
by cancelling all orders and closing all positions.
"""

from logger import setup_logger
import config
import order_manager

log = setup_logger("RiskMgr")


class RiskStatus:
    """Result of a risk check cycle."""

    def __init__(self):
        self.is_safe = True
        self.breach_reason = None

    def breach(self, reason):
        """Mark this status as breached with a reason."""
        self.is_safe = False
        self.breach_reason = reason
        return self


def check_risk(open_position_count, unrealized_pnl):
    """
    Run all risk checks and return a RiskStatus.

    This is the single entry point the main loop calls each cycle.

    Args:
        open_position_count: Current number of open positions for this bot.
        unrealized_pnl:      Current unrealized P&L in USD (can be None).

    Returns:
        RiskStatus with .is_safe and .breach_reason.
    """
    status = RiskStatus()

    # Check 1: Maximum open positions
    if open_position_count >= config.MAX_OPEN_POSITIONS:
        return status.breach(
            f"MAX_OPEN_POSITIONS breached: "
            f"{open_position_count} >= {config.MAX_OPEN_POSITIONS}"
        )

    # Check 2: Maximum drawdown
    if unrealized_pnl is not None and unrealized_pnl <= config.MAX_DRAWDOWN_USD:
        return status.breach(
            f"MAX_DRAWDOWN_USD breached: "
            f"${unrealized_pnl:.2f} <= ${config.MAX_DRAWDOWN_USD:.2f}"
        )

    return status


def emergency_close_all(magic=None, dry_run=None):
    """
    EMERGENCY: Close all positions and cancel all pending orders.

    This is the panic button. Called when a risk limit is breached
    or when the bot is shutting down unexpectedly.

    Args:
        magic:   Magic number filter. Defaults to config.MAGIC_NUMBER.
        dry_run: If True, log actions but don't execute them.

    Returns:
        Tuple of (positions_closed, orders_cancelled).
    """
    magic = magic or config.MAGIC_NUMBER
    dry_run = dry_run if dry_run is not None else config.DRY_RUN

    log.error("*** EMERGENCY CLOSE ALL -- Shutting down all bot activity! ***")

    # Close positions first (they carry the risk)
    positions_closed = order_manager.close_all_bot_positions(magic, dry_run)

    # Then cancel pending orders
    orders_cancelled = order_manager.cancel_all_bot_orders(magic, dry_run)

    log.error(
        f"Emergency result: {positions_closed} positions closed, "
        f"{orders_cancelled} orders cancelled."
    )

    return positions_closed, orders_cancelled
