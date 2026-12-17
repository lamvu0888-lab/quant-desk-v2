"""Shared long-option protection for all paper strategies."""
from decimal import Decimal

FEE = 0.65  # Per contract per side.
PREMIUM_STOP = "30% PREMIUM STOP"


def stop_bid(entry):
    """Use the actual paid premium per contract, before fees, including after partial exits."""
    return float(Decimal(str(entry)) * Decimal("0.70"))


def premium_stop_hit(entry, bid):
    return bool(entry and bid and 0 < bid <= stop_bid(entry))
