"""
Configuration for the XAUUSD Grid Trading Bot.

All tunable parameters are defined here. Adjust these values
before running the bot. Never hard-code trading parameters
in other modules — always reference this config.
"""


# ──────────────────────────────────────────────
# Symbol & Market
# ──────────────────────────────────────────────
SYMBOL = "XAUUSD"

# ──────────────────────────────────────────────
# Grid Parameters
# ──────────────────────────────────────────────
GRID_SPACING = 5.0          # Price gap between each grid level (in USD for gold)
GRID_LEVELS = 5             # Number of levels on EACH side (5 buy + 5 sell = 10 total)
LOT_SIZE = 0.01             # Volume per grid order (0.01 = micro lot)
TAKE_PROFIT_SPACING = 5.0   # TP distance from entry; defaults to same as grid spacing
STOP_LOSS = None            # Optional SL per order in price units (None = disabled)

# ──────────────────────────────────────────────
# Bot Identity
# ──────────────────────────────────────────────
MAGIC_NUMBER = 900100       # Unique ID so the bot can filter its own orders/positions

# ──────────────────────────────────────────────
# Risk Management
# ──────────────────────────────────────────────
MAX_OPEN_POSITIONS = 10     # Circuit breaker: max simultaneous open positions
MAX_DRAWDOWN_USD = -500.0   # Circuit breaker: shutdown if unrealized PnL hits this

# ──────────────────────────────────────────────
# Execution
# ──────────────────────────────────────────────
POLL_INTERVAL_SEC = 5       # Seconds between each main-loop cycle
DRY_RUN = True              # True = log orders without sending them. START HERE.

# ──────────────────────────────────────────────
# MT5 Terminal
# ──────────────────────────────────────────────
MT5_PATH = None             # Path to terminal64.exe. None = auto-detect.
                            # Example: r"C:\Program Files\MetaTrader 5\terminal64.exe"

# ──────────────────────────────────────────────
# Grid Re-centering
# ──────────────────────────────────────────────
RECENTER_THRESHOLD = 3      # Re-center the grid when price drifts beyond this many
                            # grid spacings from the grid center price.
