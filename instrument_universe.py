"""Canonical dashboard symbols, provider identity checks and worker permissions."""
import re

from data_utils import DataError

DEFAULT_MONITORED = ("SPY", "SPX", "QQQ")
INDEX_SYMBOLS = {"SPX", "XSP", "NDX", "RUT", "DJI", "VIX"}
FUTURES = {"/ES", "/MES"}
FEATURES = ("monitor", "discord", "ai", "paper", "history", "ml")
SYMBOL = re.compile(r"[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,2})?")
OCC = re.compile(r"([A-Z][A-Z0-9.\-]{0,6})(\d{6})([CP])(\d{8})")


def ticker_symbol(value):
    symbol = str(value or "").strip().upper()
    if symbol in FUTURES:
        return symbol
    if re.fullmatch(r"[A-Z]{1,5}/[A-Z]", symbol):
        symbol = symbol.replace("/", ".")
    if not SYMBOL.fullmatch(symbol):
        raise DataError("Enter a US ticker, a share class such as BRK.B, or a supported future (/ES or /MES).")
    return symbol


def is_security(symbol):
    return isinstance(symbol, str) and bool(SYMBOL.fullmatch(symbol))


def root_matches(root, symbol, row):
    if not is_security(symbol) or row.get("symbol") not in (None, symbol):
        return False
    if symbol == "SPX":
        return root in {"SPX", "SPXW", "SPXO"}
    if (row.get("deliverable_symbol")==symbol and row.get("verified_root")==root
            and row.get("standard") is True and row.get("symbol")==symbol):
        return True
    if root == symbol:
        return True
    # A broker-scoped standard share-class series may spell BRK.B as BRKB.
    canonical = lambda s: re.sub(r"[.\-]", "", s)
    return (("." in symbol or "-" in symbol) and row.get("symbol") == symbol and
            row.get("standard") is True and canonical(root) == canonical(symbol))


def feature_map(config):
    """Existing monitor configurations keep their original enabled behavior."""
    symbols = config.get("symbols", []) if config.get("enabled") else []
    settings = config.get("features")
    if settings is not None and not isinstance(settings, dict):
        raise ValueError("Invalid watchlist features")
    out = {}
    for symbol in symbols:
        if settings is None:
            flags = FEATURES
        else:
            flags = settings.get(symbol, ["monitor"])
            if not isinstance(flags, list) or any(flag not in FEATURES for flag in flags):
                raise ValueError("Invalid monitor flags")
        out[symbol] = frozenset(flags) if "monitor" in flags else frozenset()
    return out


def worker_permissions(journal):
    """Only a persisted, well-formed permission list authorizes background work."""
    rows = journal.records("DESK", "watch_permissions", scope="watchlist", limit=1)
    config = rows[0]["payload"] if rows else {}
    permissions = {}
    for key in FEATURES:
        members = config.get(key) if isinstance(config, dict) else None
        permissions[key] = tuple(dict.fromkeys(s for s in members if is_security(s))) if isinstance(members, list) else ()
    return permissions
