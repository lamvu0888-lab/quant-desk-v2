"""Ephemeral TradingView images for the premarket planner. No network calls."""
import base64
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
import re

from PIL import Image

from market_session import ET, rth_bounds


KIND = "abc_chart_capture"
SYMBOLS = {"SPX": "SPREADEX:SPX", "SPY": "AMEX:SPY", "QQQ": "NASDAQ:QQQ"}
FEEDS = {ticker: (primary,) if ticker == "SPX" else (primary, "BATS:"+ticker)
         for ticker,primary in SYMBOLS.items()}
INTERVALS = ("5", "10", "15", "60", "120", "240", "1D")
PREFIX = "data:image/jpeg;base64,"
MAX_JPEG_BYTES = 220 * 1024
MAX_URL = len(PREFIX) + 4 * ((MAX_JPEG_BYTES + 2) // 3)
MAX_PAYLOAD = 7 * MAX_URL + 2048
MINUTE = timedelta(minutes=1)
INVALID = "Expected seven fresh 960×540 JPEG charts for today's supported ticker and intervals."
UNAVAILABLE = "The chart inbox is unavailable."


def _error(reason):
    return {"ok": False, "reason": reason}


def _utc(value):
    if isinstance(value, str) and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)", value):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError
    return value.astimezone(timezone.utc)


def _window(now):
    day = _utc(now).astimezone(ET).date().isoformat()
    bounds = rth_bounds(day)
    return day, bounds[0] if bounds else None


def _eligible(now, opened):
    return bool(opened and opened-45*MINUTE <= now < opened-30*MINUTE)


def _ident(symbol, day):
    return f"{KIND}:{day}:{symbol}"


def _jpeg(url, *, sanitize):
    if not isinstance(url, str) or not url.startswith(PREFIX) or len(url) > MAX_URL:
        raise ValueError
    raw = base64.b64decode(url[len(PREFIX):], validate=True)
    if len(raw) > MAX_JPEG_BYTES or not raw.endswith(b"\xff\xd9"):
        raise ValueError
    with Image.open(BytesIO(raw), formats=("JPEG",)) as image:
        if image.format != "JPEG" or image.size != (960, 540):
            raise ValueError
        image.load()
        if not sanitize:
            if any(tag != "APP0" for tag, _ in image.applist):
                raise ValueError
            return url
        # Encode pixels alone. Do not forward EXIF, comments, thumbnails or trailing data.
        clean = image.convert("RGB")
        clean.info.clear()
        for quality in (88, 75):
            out = BytesIO()
            clean.save(out, format="JPEG", quality=quality)
            if out.tell() <= MAX_JPEG_BYTES:
                return PREFIX + base64.b64encode(out.getvalue()).decode("ascii")
    raise ValueError


def _capture(frames, source, day, received, opened, *, sanitize):
    if not _eligible(received, opened) or not isinstance(frames, list) or len(frames) != len(INTERVALS):
        raise ValueError
    normalized, seen = [], set()
    previous = max(opened-45*MINUTE, received-15*MINUTE)
    for interval, frame in zip(INTERVALS, frames):
        if (not isinstance(frame, dict) or set(frame) != {"interval", "captured_at", "image"}
                or frame["interval"] != interval or not isinstance(frame["captured_at"], str)):
            raise ValueError
        at = _utc(frame["captured_at"])
        if not previous <= at <= received:
            raise ValueError
        previous = at
        image = _jpeg(frame["image"], sanitize=sanitize)
        if image in seen:
            raise ValueError
        seen.add(image)
        normalized.append(dict(interval=interval, captured_at=at.isoformat(), image=image))
    payload = dict(symbol=source, session=day, frames=normalized)
    content = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    payload["digest"] = sha256(content).hexdigest()
    return payload


def status(journal, now):
    """Inspect three primary keys without reading any image payload."""
    try:
        day, opened = _window(now)
        received = []
        with journal.connection() as db:
            if _eligible(now, opened):
                ids = tuple(_ident(s, day) for s in SYMBOLS)
                rows = db.execute(journal.sql("""SELECT id, symbol, origin FROM qd25_observation
                    WHERE kind=? AND scope=? AND outcome IS NULL AND id IN (?,?,?)"""),
                    (KIND, day, *ids)).fetchall()
                received = [s for s in SYMBOLS if any(ident == _ident(s, day) and ticker == s
                            and _eligible(_utc(origin), opened) and _utc(origin) <= now
                            for ident, ticker, origin in rows)]
            else:
                # Pairing can be checked outside the upload window without exposing any rows.
                db.execute("SELECT id FROM qd25_observation WHERE 1=0")
        return dict(ok=True, session=day, eligible=_eligible(now, opened), received=received)
    except Exception:
        return _error(UNAVAILABLE)


def submit(journal, now, request):
    """First valid batch wins for this session and symbol. Identical retries are safe."""
    try:
        day, opened = _window(now)
        if not _eligible(now, opened):
            return _error("Capture is open from 8:45 until 9:00 a.m. ET on exchange days.")
        if (not isinstance(request, dict) or set(request) != {"action", "symbol", "session", "frames"}
                or request["action"] != "submit" or request["session"] != day):
            return _error(INVALID)
        symbol = next(s for s in SYMBOLS if request["symbol"] in FEEDS[s])
        payload = _capture(request["frames"], request["symbol"], day, now, opened, sanitize=True)
    except Exception:
        return _error(INVALID)
    ident = _ident(symbol, day)
    try:
        if not journal.insert(ident, symbol, KIND, day, now, payload):
            with journal.connection() as db:
                same = db.execute(journal.sql("""SELECT origin FROM qd25_observation
                    WHERE id=? AND symbol=? AND kind=? AND scope=? AND outcome IS NULL AND payload=?"""),
                    (ident, symbol, KIND, day, json.dumps(payload, separators=(",", ":")))).fetchone()
            if not same or not _eligible(_utc(same[0]), opened) or _utc(same[0]) > now:
                return _error("A different chart batch is already locked for this session.")
        return status(journal, now)
    except Exception:
        return _error(UNAVAILABLE)


def load(journal, symbol, day, now):
    """Return validated metadata and images only during today's premarket planning window."""
    try:
        today, opened = _window(now)
        if symbol not in SYMBOLS or day != today or not opened or not opened-30*MINUTE <= now < opened:
            return None
        with journal.connection() as db:
            row = db.execute(journal.sql("""SELECT origin,payload FROM qd25_observation
                WHERE id=? AND symbol=? AND kind=? AND scope=? AND outcome IS NULL AND length(payload)<=?"""),
                (_ident(symbol, day), symbol, KIND, day, MAX_PAYLOAD)).fetchone()
        if not row or _utc(row[0]) > now:
            return None
        raw = json.loads(row[1])
        if raw["symbol"] not in FEEDS[symbol]:
            return None
        check = _capture(raw["frames"], raw["symbol"], day, _utc(row[0]), opened, sanitize=False)
        if raw != check:
            return None
        frames = check["frames"]
        meta = dict(symbol=check["symbol"], session=day, digest=check["digest"], intervals=list(INTERVALS),
                    captured_at=max(_utc(f["captured_at"]) for f in frames).isoformat())
        return meta, [f["image"] for f in frames]
    except Exception:
        return None


def cleanup(journal, now):
    """Scrub image bytes at the open, catching up on earlier days after downtime."""
    try:
        day, opened = _window(now)
        through = day if opened and now >= opened else (date.fromisoformat(day)-timedelta(days=1)).isoformat()
        count = 0
        with journal.connection() as db:
            for symbol in SYMBOLS:
                rows = db.execute(journal.sql("""SELECT id,scope,origin FROM qd25_observation
                    WHERE symbol=? AND kind=? AND scope<=? AND outcome IS NULL
                    AND id=? || scope || ? ORDER BY scope LIMIT 12"""),
                    (symbol, KIND, through, KIND+":", ":"+symbol)).fetchall()
                for ident, session, origin in rows:
                    try:
                        received = _utc(origin)
                        actual, start = _window(received)
                        if (actual != session or not _eligible(received, start) or now < start
                                or ident != _ident(symbol, session)):
                            continue
                    except (TypeError, ValueError):
                        continue
                    count += db.execute(journal.sql("""UPDATE qd25_observation
                        SET payload='{"expired":true}', outcome='{"expired":true}'
                        WHERE id=? AND symbol=? AND kind=? AND scope=? AND origin=? AND outcome IS NULL"""),
                        (ident, symbol, KIND, session, origin)).rowcount
        return count
    except Exception:
        return 0
