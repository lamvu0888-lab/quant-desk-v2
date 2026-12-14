"""Dated research universe shared by Market Overview and Swing & LEAPS.

SPY holdings, 2026-12-11, grouped by issuer. Use the larger listed share
class for Alphabet. Updating this list is independent of worker permissions.
https://stockanalysis.com/etf/spy/holdings/
"""
AS_OF = "2026-12-11"
TOP_COMPANIES = ("AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "AVGO", "META", "LLY", "BRK.B", "TSLA")
FOCUS_SYMBOLS = ("SPX", "QQQ", "SPY", *TOP_COMPANIES)


def eligible_symbols(mode, universe=FOCUS_SYMBOLS):
    """A cash index has no stock screen. LEAPS requires company fundamentals."""
    excluded = {"SPX", "QQQ", "SPY"} if mode == "LEAPS" else {"SPX"}
    return tuple(ticker for ticker in universe if ticker not in excluded)
