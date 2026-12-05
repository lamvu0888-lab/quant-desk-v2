"""Observed ES trade imbalance from Level One updates; NOT exchange-complete CVD."""
from collections import deque
from datetime import datetime, timedelta
import math
import threading
import time
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')


def number(value):
    if isinstance(value, bool):
        raise ValueError()
    result = float(value)
    if not math.isfinite(result) or result < 0:
        raise ValueError()
    return result


def session_key(stamp):
    local = datetime.fromtimestamp(stamp, ET)
    day = local.date() - timedelta(days=local.hour*60+local.minute < 570)
    return day.isoformat()


class FuturesCVD:
    """Count only the last observed trade size, never assign a volume jump one side."""
    def __init__(self, enabled=True):
        self.lock = threading.RLock()
        self.enabled = enabled
        self.contract = None
        self.resets = 0
        self._reset('Waiting for Schwab /ES futures updates.' if enabled else 'ES CVD disabled in recorder settings.')

    def _reset(self, message):
        self.cache = {}
        self.last_time = self.last_volume = self.last_received = None
        self.session = self.started = None
        self.buy = self.sell = self.unknown = 0
        self.points = deque(maxlen=1440)
        self.message = message

    def gap(self, message='Futures stream gap; waiting for a new baseline.'):
        with self.lock:
            self.resets += 1
            self._reset(message)

    def quote(self, row, now=None):
        if not self.enabled or (row.get('key') or row.get('0')) != '/ES':
            return
        now = time.time() if now is None else now
        with self.lock:
            try:
                self._quote(row, now)
            except (ValueError, TypeError, OverflowError, OSError):
                # A bad update must never produce artificial delta or crash stock DOM.
                return

    def _quote(self, row, now):
        if row.get('delayed') is True:
            self.gap('Schwab marked ES data delayed; CVD paused.')
            return
        if '11' in row and self.last_time is not None and number(row['11'])/1000 < self.last_time:
            return
        if '10' in row and '10' in self.cache and number(row['10']) < number(self.cache['10']):
            return
        contract = row.get('34')
        if isinstance(contract, str) and contract.startswith('/ES'):
            if self.contract and contract != self.contract:
                self.gap('Active ES contract changed; new CVD baseline.')
            self.contract = contract
        # Classify against the PREVIOUS quote, avoiding a post-trade quote in this row.
        previous = self.cache.copy()
        self.cache.update({key:row[key] for key in ('1','2','3','9','10','37','38') if key in row})
        # Never re-use a stale trade timestamp or cumulative-volume update.
        if '11' not in row or '8' not in row:
            return
        stamp = number(row['11']) / 1000
        volume = number(row['8'])
        if stamp > now+5 or now-stamp > 15:
            self.gap('ES trade timestamp is stale or invalid; CVD paused.')
            return
        if self.last_time is not None and stamp < self.last_time:
            return
        session = session_key(stamp)
        if self.session and self.session != session:
            self.gap('09:30 ET reset; waiting for new ES observations.')
            previous = {}
            self.cache.update({key:row[key] for key in ('1','2','3','9','10','37','38') if key in row})
        self.session = session
        self.last_received = stamp
        if self.last_time is None or volume < self.last_volume:
            if self.last_time is not None:
                self.gap('ES cumulative volume reset; new CVD baseline.')
                self.session, self.last_received = session, stamp
                self.cache.update({key:row[key] for key in ('1','2','3','9','10','37','38') if key in row})
            self.last_time, self.last_volume, self.started = stamp, volume, stamp
            self.message = 'Baseline received; waiting for classifiable ES trades.'
            return
        increment = volume-self.last_volume
        old_time = self.last_time
        if increment <= 0:
            return
        self.last_time, self.last_volume = stamp, volume
        # Millisecond timestamps are not unique trade IDs. Same-time changes are ambiguous.
        side = 0
        size = 0
        try:
            size = number(self.cache.get('9'))
            price = number(self.cache.get('3'))
            bid, ask = number(previous.get('1')), number(previous.get('2'))
            bid_time = number(previous.get('38', previous.get('10'))) / 1000
            ask_time = number(previous.get('37', previous.get('10'))) / 1000
            if (stamp > old_time and 0 < size <= increment and 0 < bid < ask and
                    0 <= stamp-bid_time <= 2 and 0 <= stamp-ask_time <= 2):
                side = 1 if price >= ask else -1 if price <= bid else 0
        except (ValueError, TypeError):
            pass
        counted = size if side else 0
        if side == 1:
            self.buy += counted
        elif side == -1:
            self.sell += counted
        self.unknown += increment-counted
        point = {'t':int(stamp//60)*60, 'as_of':stamp, 'value':self.buy-self.sell}
        if self.points and self.points[-1]['t'] == point['t']:
            self.points[-1] = point
        else:
            self.points.append(point)
        self.message = 'Estimated from observed ES last trades; unclassified/missed volume is excluded.'

    def view(self, chart_symbol, now=None):
        now = time.time() if now is None else now
        with self.lock:
            classified = self.buy+self.sell
            total = classified+self.unknown
            fresh = self.last_received is not None and 0 <= now-self.last_received <= 15
            available = self.enabled and classified > 0 and fresh
            return {
                'version':2, 'provider':'schwab', 'symbol':chart_symbol, 'source':'/ES',
                'contract':self.contract, 'mode':'estimated', 'exact':False,
                'available':available, 'status':'ok' if available else 'waiting' if fresh else 'unavailable',
                'value':self.buy-self.sell if classified else None,
                'buy':self.buy, 'sell':self.sell, 'unclassified':self.unknown,
                'classified_fraction':classified/total if total else None,
                'last_trade':self.last_received, 'started':self.started,
                'session':self.session, 'reset':'09:30 America/New_York', 'resets':self.resets,
                'points':list(self.points),
                'message':('ES data stale; showing recorded partial values. ' if self.last_received and not fresh else '') + self.message,
                'limitation':'SPX proxy, not SPX volume. Level One may omit trades; quote-test sides are inferred. Resets on gaps/restarts; no historical backfill.',
            }
