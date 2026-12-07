"""Footprint is an optional, separately entitled data product."""
import os

DISABLED = "Disabled · no footprint subscription"


def footprint_enabled():
    """Do not request or require paid footprint unless explicitly configured."""
    return os.getenv("QD_FOOTPRINT_ENABLED", "false").strip().lower() in ("true", "yes", "1")
