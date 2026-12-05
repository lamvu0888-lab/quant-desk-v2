"""Front-contract ES top of book, plus a time-matched cash/futures basis."""
import sqlite3
from contextlib import closing
import math
import re
import threading
import time
from collections import deque

from schwab_liquidity import LiquidityStore


def contract_name(value):
    match = re.fullmatch(r'/?ES([HMUZ])(\d{2}|\d{4})(?::[A-Z]+)?', str(value))
    if match:
        return 'ES' + match[1] + (('20' + match[2]) if len(match[2]) == 2 else match[2])
    return None


def paired_basis(quotes, now):
    prices = []
    times = []
    for key in ('$SPX', '/ES'):
        item = quotes[key]
        if item.get('realtime') is not True:
            return None
        quote = item['quote']
        price = float(quote['lastPrice'])
        stamp = float(quote['tradeTime']) / 1000
        if not (math.isfinite(price) and price > 0 and 0 <= now - stamp <= 45):
            return None
        prices.append(price)
        times.append(stamp)
    if abs(times[0] - times[1]) > 10:
        return None
    return {'points': prices[1] - prices[0], 'asOf': min(times),
            'contract': contract_name(quotes['/ES'].get('reference', {}).get('futureActiveSymbol'))}


class ESMap:
    def __init__(self, tokens, path):
        self.tokens = tokens
        self.history = LiquidityStore(path)
        self.path=path
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS basis_samples(stamp REAL PRIMARY KEY, source_time REAL, contract TEXT, points REAL)")
            db.commit()
        self.fields = {}
        self.contract = None
        self.lock = threading.RLock()
        self.basis_lock = threading.Lock()
        self.basis = None
        self.next_check = 0
        self.prints = deque(maxlen=4000)
        self.last_trade = 0

    def gap(self, message):
        with self.lock:
            self.fields.clear()
            self.history.unsubscribe(self.contract or 'ES1!')
            self.history.gap(message)
            self.last_trade = 0

    def update(self, row, now=None):
        now = time.time() if now is None else now
        if row.get('key', row.get('0')) != '/ES':
            return
        with self.lock:
            if row.get('delayed') is True:
                self.gap('Delayed ES quotes.')
                return
            contract = contract_name(row.get('34'))
            if contract and contract != self.contract:
                if self.fields:
                    self.gap('ES contract changed.')
                self.contract = contract
            if '10' in row and '10' in self.fields:
                try:
                    age = float(row['10']) - float(self.fields['10'])
                    if age < 0:
                        return
                    if age > 30000:
                        self.gap('Gap in ES quotes.')
                except (TypeError, ValueError):
                    return
            prev = self.fields.copy()
            self.fields.update(row)
            f = self.fields
            try:
                ts = float(f['10']) / 1000
                bid, ask = float(f['1']), float(f['2'])
                bs, az = float(f['4']), float(f['5'])
                if not (0 <= now-ts <= 30 and 0 < bid < ask and min(bs, az) >= 0 and
                        all(map(math.isfinite, (bid, ask, bs, az)))):
                    return
                if '10' in row:
                    self.history.book({'symbol':self.contract or 'ES1!', 'service':'ES best bid/ask', 't':ts,
                                       'bids':[[bid,bs]] if bs else [], 'asks':[[ask,az]] if az else []})
                if '11' in row and '8' in row and '8' in prev:
                    stamp = float(f['11']) / 1000
                    size, price = float(f['9']), float(f['3'])
                    if (self.last_trade < stamp and 0 <= now-stamp <= 15 and 0 < price < math.inf
                            and 0 < size <= float(f['8']) - float(prev['8'])):
                        self.history.quote({'key':self.contract or 'ES1!', '35':stamp*1000, '3':price}, now)
                        side = 'unknown'
                        if all(key in prev for key in ('1','2','10')):
                            b, a = float(prev['1']), float(prev['2'])
                            bt, at = float(prev.get('38',prev['10']))/1000, float(prev.get('37',prev['10']))/1000
                            if 0 < b < a and 0 <= stamp-bt <= 2 and 0 <= stamp-at <= 2:
                                side = 'buy' if price >= a else 'sell' if price <= b else 'unknown'
                        self.prints.append({'t':stamp,'price':price,'size':size,'side':side,'contract':self.contract})
                    self.last_trade = max(stamp,self.last_trade)
            except (TypeError, ValueError, KeyError, OverflowError):
                return

    def current_basis(self):
        import requests
        with self.basis_lock:
            now = time.time()
            if now >= self.next_check:
                self.next_check = now + 15
                self.basis = None
                try:
                    res = requests.get('https://api.schwabapi.com/marketdata/v1/quotes',
                        params={'symbols':'$SPX,/ES'}, headers={'Authorization':'Bearer '+self.tokens.access_token()},
                        timeout=(2,3), allow_redirects=False)
                    if res.status_code == 200:
                        self.basis = paired_basis(res.json(), time.time())
                        if self.basis and self.basis['contract']:
                            with closing(sqlite3.connect(self.path,timeout=2)) as db:
                                db.execute("insert into basis_samples values(?,?,?,?)",(time.time(),self.basis['asOf'],self.basis['contract'],self.basis['points']))
                                db.commit()
                    elif res.status_code == 429:
                        self.next_check = now + 90
                except Exception:
                    pass  # Other ES data remains usable if cash reference quotes are unavailable.
            return self.basis if self.basis and time.time()-self.basis['asOf'] <= 45 else None

    def cash_view(self,start,end):
        """Map recorded ES level lifetimes only during a matching sampled basis's validity."""
        now=time.time()
        basis=self.current_basis()
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory=sqlite3.Row
            rows=db.execute("""WITH samples AS (
                SELECT stamp,source_time,contract,points,lead(stamp) over(order by stamp) following
                FROM basis_samples WHERE stamp>=? AND stamp<=?)
                SELECT l.*,s.points,s.stamp,s.source_time,s.following
                FROM samples s JOIN liquidity l ON l.symbol=s.contract AND l.start<=min(s.stamp+45,s.source_time+45,coalesce(s.following,s.stamp+45))
                 AND l.last>=s.stamp
                WHERE l.start<=? AND l.last>=? ORDER BY s.stamp DESC,l.start DESC LIMIT 20001""",
                (start-45,end,end,start)).fetchall()
        segments=[]
        for row in rows[:20000]:
            a=max(row['stamp'],row['start'])
            limit=min(row['following'] or now+45,row['source_time']+45)
            b=min(row['end'] if row['end'] is not None else row['last'],limit)
            if b<a:continue
            live=bool(basis and row['end'] is None and row['following'] is None and row['symbol']==basis['contract'] and
                      row['source_time']==basis['asOf'] and self.contract==row['symbol'] and now-row['last']<=15 and now<=limit)
            segments.append(dict(id=row['id']+str(row['stamp']),service='ES L1 mapped to SPX',side=row['side'],
                price=row['price']-row['points'],quantity=row['quantity'],start=a,last=b,end=None if live else b,reason='basis interval'))
        live_book=self.history.books.get(self.contract)
        latest=None
        if basis and live_book and basis['contract']==self.contract and now-live_book['t']<=15:
            latest=dict(live_book,service='ES best bid/ask mapped to SPX')
            for side in ('bids','asks'):latest[side]=[[price-basis['points'],qty] for price,qty in live_book[side]]
        return dict(version=2,provider='schwab',symbol='SPX',segments=segments,latest=latest,
                    status='ok' if latest else 'waiting',basis=basis,truncated=len(rows)>20000,
                    message='ES best bid/ask projected using recorded ES minus SPX basis')

    def view(self, symbol, start, end):
        basis = self.current_basis()
        with self.lock:
            active=self.contract
        contract=active
        if self.path!=':memory:':
            with closing(sqlite3.connect(self.path,timeout=3)) as db:
                if symbol!='ES1!' and (end<time.time()-60 or not active):contract=symbol
                elif symbol=='ES1!' and (end<time.time()-60 or not active):
                    row=db.execute('select symbol from liquidity where start<=? and last>=? order by last desc limit 1',(end,start)).fetchone()
                    contract=row[0] if row else active
        data=self.history.view(contract or 'ES1!',start,end)
        with self.lock:
            data.update(symbol=symbol, contract=contract, basis=basis if contract==active else None,
                        prints=[p for p in self.prints if start <= p['t'] <= end and p['contract']==contract])
            if symbol != 'ES1!' and contract != symbol:
                data.update(segments=[],latest=None,basis=None,prints=[],status='waiting',
                            message='Select ES1! or the current Schwab front contract.')
            if basis and basis['contract'] and self.contract and self.contract != basis['contract']:
                data['basis'] = None
            return data
