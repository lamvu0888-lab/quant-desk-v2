"""Per-account limits for simulated options, shared by intraday and multi-day books."""
MAX_DEBIT = 10_000  # Intraday only, including entry fees. Swing and LEAPS share a separate cap.
DAILY_STOP = -5_000  # ET session P/L. Halts persist for the session.
FEE = 0.65  # Per contract per side.
