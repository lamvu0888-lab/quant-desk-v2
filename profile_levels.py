"""Value area, POC and nodes shared by paper research and the local recorder."""


def profile_levels(bins,tick):
    prices = sorted(p for p in bins if bins[p] > 0)
    if not prices:
        return None
    peak = max(range(len(prices)), key=lambda i: bins[prices[i]])
    lo = hi = peak
    total = sum(bins.values())
    covered = bins[prices[peak]]
    while covered < .70 * total and (lo or hi < len(prices) - 1):
        if hi < len(prices) - 1 and (lo == 0 or bins[prices[hi+1]] > bins[prices[lo-1]]):
            hi += 1
            covered += bins[prices[hi]]
        else:
            lo -= 1
            covered += bins[prices[lo]]
    nodes = [prices[i] for i in range(1, len(prices)-1)
             if i != peak and bins[prices[i]] > max(bins[prices[i-1]], bins[prices[i+1]])
             and bins[prices[i]] >= .5 * bins[prices[peak]]]
    low_nodes = [prices[i] for i in range(1, len(prices)-1)
                 if bins[prices[i]] < min(bins[prices[i-1]], bins[prices[i+1]])
                 and bins[prices[i]] <= .25 * bins[prices[peak]]]
    return {"poc": round(prices[peak]*tick, 2), "val": round(prices[lo]*tick, 2),
            "vah": round(prices[hi]*tick, 2),
            "nodes": [round(p*tick, 2) for p in sorted(nodes, key=bins.get, reverse=True)[:2]],
            "low_volume_nodes": [round(p*tick, 2) for p in sorted(low_nodes, key=bins.get)[:2]],
            "volume": total}
