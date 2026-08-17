"""
Grid Engine — Pure strategy logic for grid trading.

This module contains NO MT5 API calls. It calculates grid levels,
tracks grid state, and decides when to place/replace/re-center orders.
The order_manager module translates these decisions into MT5 actions.
"""

from enum import Enum
from logger import setup_logger
import config

log = setup_logger("GridEngine")


class LevelSide(Enum):
    """Which side of the grid a level is on."""
    BUY = "BUY"
    SELL = "SELL"


class LevelStatus(Enum):
    """Current state of a single grid level."""
    EMPTY = "EMPTY"           # No order at this level
    PENDING = "PENDING"       # Limit order placed, waiting to fill
    FILLED = "FILLED"         # Order filled, position is open
    TP_HIT = "TP_HIT"         # Position hit take-profit, level can be re-used


class GridLevel:
    """
    Represents a single price level in the grid.

    Attributes:
        price:    The target price for this level.
        side:     BUY or SELL.
        status:   Current lifecycle status.
        ticket:   MT5 order/position ticket (None if no active order).
        index:    Grid level index (1 = closest to center, N = furthest).
    """

    def __init__(self, price, side, index):
        self.price = price
        self.side = side
        self.index = index
        self.status = LevelStatus.EMPTY
        self.ticket = None

    def __repr__(self):
        return (
            f"GridLevel({self.side.value} #{self.index} "
            f"@ {self.price:.2f} [{self.status.value}] "
            f"ticket={self.ticket})"
        )


class GridState:
    """
    Tracks the full state of the grid.

    The grid is symmetrical: `grid_levels` buy levels below the center
    and `grid_levels` sell levels above the center.
    """

    def __init__(self, center_price, spacing, levels, digits=2):
        """
        Initialize the grid around a center price.

        Args:
            center_price: The mid-market price when the grid was created.
            spacing:      Price distance between adjacent grid levels.
            levels:       Number of levels on EACH side.
            digits:       Decimal places for price rounding.
        """
        self.center_price = round(center_price, digits)
        self.spacing = spacing
        self.num_levels = levels
        self.digits = digits
        self.buy_levels = []
        self.sell_levels = []

        self._calculate_levels()

    def _calculate_levels(self):
        """Compute buy/sell level prices based on center, spacing, and count."""
        self.buy_levels = []
        self.sell_levels = []

        for i in range(1, self.num_levels + 1):
            # Buy levels go below the center price
            buy_price = round(self.center_price - (i * self.spacing), self.digits)
            self.buy_levels.append(GridLevel(buy_price, LevelSide.BUY, i))

            # Sell levels go above the center price
            sell_price = round(self.center_price + (i * self.spacing), self.digits)
            self.sell_levels.append(GridLevel(sell_price, LevelSide.SELL, i))

        log.info(f"Grid calculated: center={self.center_price:.2f}, "
                 f"spacing={self.spacing}, levels={self.num_levels}/side")
        log.info(f"  Buy range:  {self.buy_levels[-1].price:.2f} to "
                 f"{self.buy_levels[0].price:.2f}")
        log.info(f"  Sell range: {self.sell_levels[0].price:.2f} to "
                 f"{self.sell_levels[-1].price:.2f}")

    @property
    def all_levels(self):
        """Return all grid levels (buy + sell) as a single list."""
        return self.buy_levels + self.sell_levels

    def get_empty_levels(self):
        """Return levels that need orders placed on them."""
        return [lvl for lvl in self.all_levels if lvl.status == LevelStatus.EMPTY]

    def get_pending_levels(self):
        """Return levels with active pending orders."""
        return [lvl for lvl in self.all_levels if lvl.status == LevelStatus.PENDING]

    def get_filled_levels(self):
        """Return levels where orders have been filled (positions open)."""
        return [lvl for lvl in self.all_levels if lvl.status == LevelStatus.FILLED]

    def mark_pending(self, level, ticket):
        """Mark a level as having a pending order with the given ticket."""
        level.status = LevelStatus.PENDING
        level.ticket = ticket

    def mark_filled(self, level, position_ticket=None):
        """Mark a level as filled (order executed, position open)."""
        level.status = LevelStatus.FILLED
        if position_ticket is not None:
            level.ticket = position_ticket

    def mark_tp_hit(self, level):
        """Mark a level as TP hit — ready to be re-placed."""
        level.status = LevelStatus.TP_HIT
        level.ticket = None

    def reset_level(self, level):
        """Reset a level to empty so a new order can be placed."""
        level.status = LevelStatus.EMPTY
        level.ticket = None

    def find_level_by_ticket(self, ticket):
        """Find a grid level by its order/position ticket."""
        for lvl in self.all_levels:
            if lvl.ticket == ticket:
                return lvl
        return None

    def find_level_by_price(self, price, tolerance=0.01):
        """Find a grid level closest to a given price (within tolerance)."""
        for lvl in self.all_levels:
            if abs(lvl.price - price) <= tolerance:
                return lvl
        return None

    def get_status_summary(self):
        """Return a human-readable summary of the grid state."""
        empty = len(self.get_empty_levels())
        pending = len(self.get_pending_levels())
        filled = len(self.get_filled_levels())
        tp_hit = len([l for l in self.all_levels if l.status == LevelStatus.TP_HIT])

        return (
            f"Grid Status: center={self.center_price:.2f} | "
            f"empty={empty} pending={pending} filled={filled} tp_hit={tp_hit}"
        )


# ──────────────────────────────────────────────
# Grid decisions (stateless helpers)
# ──────────────────────────────────────────────

def should_recenter(current_price, grid_state, threshold=None):
    """
    Check if the price has drifted far enough from the grid center
    to warrant re-centering.

    Args:
        current_price: Latest mid-market price.
        grid_state:    Current GridState object.
        threshold:     Number of grid spacings of drift before re-centering.
                       Defaults to config.RECENTER_THRESHOLD.

    Returns:
        True if the grid should be re-centered around current_price.
    """
    if threshold is None:
        threshold = config.RECENTER_THRESHOLD

    drift = abs(current_price - grid_state.center_price)
    max_drift = threshold * grid_state.spacing

    if drift >= max_drift:
        log.warning(
            f"Price drifted {drift:.2f} from grid center "
            f"(threshold: {max_drift:.2f}). Re-center recommended."
        )
        return True

    return False


def levels_needing_replacement(grid_state):
    """
    Return levels that had their TP hit and are ready for new orders.

    After a position at a grid level hits take-profit, the level is
    marked TP_HIT. This function identifies those levels so the main
    loop can place fresh pending orders on them.
    """
    replacements = []
    for lvl in grid_state.all_levels:
        if lvl.status == LevelStatus.TP_HIT:
            replacements.append(lvl)
    return replacements


def calculate_tp_price(level, tp_spacing=None):
    """
    Calculate the take-profit price for a grid level.

    For BUY orders, TP is above the entry.
    For SELL orders, TP is below the entry.

    Args:
        level:      The GridLevel to calculate TP for.
        tp_spacing: TP distance in price units. Defaults to config value.

    Returns:
        The take-profit price, rounded to proper digits.
    """
    if tp_spacing is None:
        tp_spacing = config.TAKE_PROFIT_SPACING

    if level.side == LevelSide.BUY:
        return level.price + tp_spacing
    else:
        return level.price - tp_spacing


def calculate_sl_price(level, sl_distance=None):
    """
    Calculate the stop-loss price for a grid level.

    For BUY orders, SL is below the entry.
    For SELL orders, SL is above the entry.

    Args:
        level:       The GridLevel to calculate SL for.
        sl_distance: SL distance in price units. None = no SL.

    Returns:
        The stop-loss price, or 0.0 if SL is disabled.
    """
    if sl_distance is None:
        sl_distance = config.STOP_LOSS

    if sl_distance is None:
        return 0.0

    if level.side == LevelSide.BUY:
        return level.price - sl_distance
    else:
        return level.price + sl_distance
