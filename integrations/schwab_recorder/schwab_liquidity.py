"""Schwab full-book snapshots and observed liquidity lifetimes, in quote-time coordinates."""
from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
import uuid
from collections import defaultdict
from contextlib import closing, nullcontext


class BridgeError(RuntimeError):
    def __init__(self, message, retry_seconds=30):
        super().__init__(message)
        self.retry_seconds = retry_seconds


def positive(value, allow_zero=False):
    if isinstance(value, bool) or value is None:
        raise ValueError('Missing number')
    result = float(value)
    if not math.isfinite(result) or result < 0 or (not allow_zero and result == 0):
        raise ValueError('Invalid number')
    return result


def normalize_book(row, service, now=None):
    now = time.time() if now is None else now
    symbol = row.get('key') or row.get('0')
    stamp = positive(row.get('1')) / 1000
    if not isinstance(symbol, str) or stamp > now + 5 or now - stamp > 86400:
        raise ValueError('Invalid book symbol or timestamp')
    result = {'t': stamp, 'symbol': symbol, 'service': service}
    for code, name in [('2', 'bids'), ('3', 'asks')]:
        if not isinstance(row.get(code), list):
            raise ValueError('A whole book requires both sides')
        prices = {}
        for level in row[code]:
            price = positive(level.get('0'))
            size = positive(level.get('1'), allow_zero=True)
            if price in prices:
                raise ValueError('Duplicate book price')
            prices[price] = size
        result[name] = [[price, size] for price, size in sorted(prices.items(), reverse=name == 'bids') if size]
    return result


class LiquidityStore:
    """Keep quantity changes, removals, touches and stream gaps as separate intervals."""
    def __init__(self, path=':memory:'):
        self.path=path
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('''CREATE TABLE IF NOT EXISTS liquidity
            (id TEXT PRIMARY KEY, symbol TEXT, service TEXT, side TEXT, price REAL,
             quantity REAL, start REAL, last REAL, end REAL, reason TEXT)''')
        self.db.execute('CREATE INDEX IF NOT EXISTS liquidity_window ON liquidity(symbol,last)')
        # Previously open intervals become recorded history after a recorder restart.
        self.db.execute("UPDATE liquidity SET end=last,reason='recorder restart' WHERE end IS NULL")
        self.db.commit()
        self.active = defaultdict(dict)
        self.books = {}
        self.trades = {}
        self.quotes = {}
        self.status = 'waiting'
        self.message = 'Waiting for Schwab book snapshots.'
        self.dirty = {}
        self.last_flush = 0
        self.last_prune = 0

    def _close(self, symbol, key, stamp, reason):
        run = self.active[symbol].pop(key)
        run['last'] = max(run['last'], stamp)
        run['end'] = max(run['start'], stamp)
        run['reason'] = reason
        self.dirty[run['id']] = dict(run)

    def unsubscribe(self, symbol):
        with self.lock:
            for key,run in list(self.active[symbol].items()):
                self._close(symbol,key,run['last'],'unsubscribed')
            self.books.pop(symbol,None)
            self.trades.pop(symbol,None)
            self.quotes.pop(symbol,None)
            self.flush(force=True)

    def gap(self, message):
        with self.lock:
            for symbol, levels in list(self.active.items()):
                for key, run in list(levels.items()):
                    self._close(symbol, key, run['last'], 'stream gap')
            self.trades.clear()
            self.quotes.clear()
            self.status = 'offline'
            self.message = message
            self.flush(force=True)

    def book(self, book):
        symbol, stamp = book['symbol'], book['t']
        with self.lock:
            previous = self.books.get(symbol)
            trade=self.trades.get(symbol)
            if (previous and stamp <= previous['t']) or (trade and stamp < trade['t']):
                return
            if previous and book['service'] != previous['service']:
                for key, run in list(self.active[symbol].items()):
                    self._close(symbol, key, run['last'], 'book source changed')
            current = {(side, price): quantity for side in ('bids', 'asks') for price, quantity in book[side]}
            for key in list(self.active[symbol]):
                if key not in current:
                    self._close(symbol, key, stamp, 'removed')
            for (side, price), quantity in current.items():
                key = (side, price)
                run = self.active[symbol].get(key)
                if run and run['quantity'] != quantity:
                    self._close(symbol, key, stamp, 'size changed')
                    run = None
                if run is None:
                    run = {'id': uuid.uuid4().hex, 'symbol': symbol, 'service': book['service'], 'side': side,
                           'price': price, 'quantity': quantity, 'start': stamp, 'last': stamp,
                           'end': None, 'reason': 'resting'}
                    self.active[symbol][key] = run
                run['last'] = stamp
                self.dirty[run['id']] = dict(run)
            self.books[symbol] = book
            self.status = 'ok'
            self.message = ''
            self.flush()

    def quote(self, row, now=None):
        # LEVELONE_EQUITIES updates are partial; only a new trade timestamp can touch a level.
        symbol = row.get('key') or row.get('0')
        with self.lock:
            quote=self.quotes.setdefault(symbol,{})
            quote.update(row)
            if '35' not in row or '3' not in quote:
                return
            price, stamp = positive(quote['3']), positive(quote['35']) / 1000
        now = time.time() if now is None else now
        if stamp > now + 5 or now - stamp > 86400:
            return
        with self.lock:
            previous = self.trades.get(symbol)
            if previous and stamp <= previous['t']:
                return
            self.trades[symbol] = {'price': price, 't': stamp}
            for key, run in list(self.active[symbol].items()):
                reached = price <= run['price'] if run['side'] == 'bids' else price >= run['price']
                if stamp >= run['start'] and reached:
                    self._close(symbol, key, stamp, 'price reached')
            self.flush()

    def flush(self, force=False):
        now = time.time()
        with self.lock:
            if not force and now - self.last_flush < 1:
                return
            with self.db:
                if self.dirty:
                    self.db.executemany('INSERT OR REPLACE INTO liquidity VALUES (?,?,?,?,?,?,?,?,?,?)',
                        [tuple(run[k] for k in ('id','symbol','service','side','price','quantity','start','last','end','reason'))
                         for run in self.dirty.values()])
            self.dirty.clear()
            self.last_flush = now

    def view(self, symbol, start, end):
        with self.lock:
            self.flush(force=True)
            latest = self.books.get(symbol)
            trade = self.trades.get(symbol)
            status,message=self.status,self.message
        with (self.lock if self.path==':memory:' else nullcontext()), (nullcontext(self.db) if self.path==':memory:' else closing(sqlite3.connect(self.path,timeout=4))) as reader:
            columns = ('id','service','side','price','quantity','start','last','end','reason')
            # Range includes open levels that began before the visible window.
            rows = reader.execute('''SELECT id,service,side,price,quantity,start,last,end,reason FROM liquidity
                WHERE symbol=? AND start<=? AND (end IS NULL OR end>=?) ORDER BY start DESC LIMIT 20001''',
                (symbol, end, start)).fetchall()
            segments = [dict(zip(columns, row)) for row in rows[:20000]]
            return {'version': 2, 'provider': 'schwab', 'symbol': symbol, 'status': status,
                    'message': message, 'latest': latest, 'trade': trade, 'segments': segments,
                    'truncated': len(rows) > 20000,
                    'cvd': {'available': False,
                            'message': 'CVD unavailable · this Schwab connection supplies books and Level One quote updates.'}}
