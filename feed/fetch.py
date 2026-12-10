#!/usr/bin/env python3
"""The feed. Runs on GitHub Actions every few minutes and saves what the pack's
tools would fetch from Yahoo, so a machine with no Yahoo access (Claude's cloud
sessions) can run the whole chain offline through offline.py.

    python3 feed/fetch.py                  # every symbol in SYMBOLS, every window
    python3 feed/fetch.py GC=F EURUSD=X    # just these

Files: feed/data/<symbol>__<range>__<interval>.json   (Yahoo v8 chart JSON, as is)
       feed/data/news__<symbol>.xml                   (Yahoo RSS headlines)
       feed/data/manifest.json                        (what was saved, when)
Standard library only."""

import json
import os
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "data")
SYMBOLS = ["GC=F", "XAUUSD=X", "SI=F", "EURUSD=X", "GBPUSD=X", "USDJPY=X", "ES=F", "NQ=F", "CL=F", "BTC-USD", "SPY", "QQQ", "IAU"]
WINDOWS = [("1d", "5m"), ("5d", "5m"), ("60d", "5m"), ("1y", "1d")]
HOSTS = ("https://query2.finance.yahoo.com", "https://query1.finance.yahoo.com")
UA = "Mozilla/5.0 (day-trader feed; github actions)"


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def chart(sym, rng, interval):
    path = "/v8/finance/chart/%s?range=%s&interval=%s" % (urllib.parse.quote(sym, safe="=-^."), rng, interval)
    last = None
    for host in HOSTS:
        try:
            raw = get(host + path)
            doc = json.loads(raw.decode("utf-8"))
            if doc.get("chart", {}).get("result"):
                return raw
            last = "empty result"
        except Exception as e:  # noqa: BLE001
            last = str(e)
            time.sleep(1)
    raise RuntimeError("%s %s/%s: %s" % (sym, rng, interval, last))


def news(sym):
    url = "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%s&region=US&lang=en-US" % urllib.parse.quote(sym, safe="=-^.")
    return get(url)


STOOQ = ["xauusd", "xagusd", "eurusd", "gbpusd"]   # spot, 5-minute CSV: Date,Time,Open,High,Low,Close,Volume


def stooq(sym, interval=5):
    return get("https://stooq.com/q/d/l/?s=%s&i=%d" % (sym, interval))


def fname(sym, rng=None, interval=None):
    safe = sym.replace("/", "_")
    return "news__%s.xml" % safe if rng is None else "%s__%s__%s.json" % (safe, rng, interval)


def main(argv):
    syms = argv or SYMBOLS
    os.makedirs(OUT, exist_ok=True)
    manifest = {"saved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "files": {}, "errors": {}}
    for sym in syms:
        for rng, interval in WINDOWS:
            name = fname(sym, rng, interval)
            try:
                raw = chart(sym, rng, interval)
                with open(os.path.join(OUT, name), "wb") as fh:
                    fh.write(raw)
                manifest["files"][name] = len(raw)
            except Exception as e:  # noqa: BLE001
                manifest["errors"][name] = str(e)[:200]
        name = fname(sym)
        try:
            raw = news(sym)
            with open(os.path.join(OUT, name), "wb") as fh:
                fh.write(raw)
            manifest["files"][name] = len(raw)
        except Exception as e:  # noqa: BLE001
            manifest["errors"][name] = str(e)[:200]
    for sym in STOOQ:
        name = "stooq__%s__5.csv" % sym
        try:
            raw = stooq(sym)
            if len(raw) < 200 or b"Open" not in raw[:200]:
                raise RuntimeError("no CSV: %r" % raw[:80])
            with open(os.path.join(OUT, name), "wb") as fh:
                fh.write(raw)
            manifest["files"][name] = len(raw)
        except Exception as e:  # noqa: BLE001
            manifest["errors"][name] = str(e)[:200]
    with open(os.path.join(OUT, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    print("saved %d files, %d errors at %s" % (len(manifest["files"]), len(manifest["errors"]), manifest["saved_at"]))
    for k, v in manifest["errors"].items():
        print("  ERR %s: %s" % (k, v))
    return 0 if manifest["files"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
