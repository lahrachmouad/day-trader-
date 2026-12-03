#!/usr/bin/env python3
"""Run any tool of the pack with Yahoo replaced by the feed's saved files.

    python3 feed/offline.py trader-entry/entry.py check GC=F --setup orb
    python3 feed/offline.py trader-exit/exit.py plan --symbol GC=F --stop or-mid --target 1.5R --write
    python3 feed/offline.py trader-timemachine/timemachine.py run --write
    python3 feed/offline.py trader-news/news.py --tickers GC=F

It patches urllib.request.urlopen: a request to *.finance.yahoo.com/v8/finance/chart/<sym>?range=R&interval=I
is answered from feed/data/<sym>__R__I.json, and the RSS headline feed from feed/data/news__<sym>.xml.
Anything else raises, so a tool can never quietly reach the network. The clock is the real one unless the
tool is given --now; the feed's age is printed first so a stale feed is never mistaken for live data.
Standard library only."""

import io
import json
import os
import runpy
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")


class _Headers(dict):
    def get(self, k, d=None):
        return dict.get(self, k, d)

    def get_content_charset(self, failobj="utf-8"):
        return failobj


class _Resp(io.BytesIO):
    status = 200
    headers = _Headers()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False

    def read(self, n=-1):
        return io.BytesIO.read(self, n)

    def getcode(self):
        return 200

    def info(self):
        return self.headers


def _path_for(url):
    u = urllib.parse.urlsplit(url)
    host = u.netloc.lower()
    if host.endswith("finance.yahoo.com") and u.path.startswith("/v8/finance/chart/"):
        sym = urllib.parse.unquote(u.path[len("/v8/finance/chart/"):])
        q = urllib.parse.parse_qs(u.query)
        rng, interval = q.get("range", ["1d"])[0], q.get("interval", ["5m"])[0]
        return os.path.join(DATA, "%s__%s__%s.json" % (sym.replace("/", "_"), rng, interval))
    if host == "feeds.finance.yahoo.com":
        q = urllib.parse.parse_qs(u.query)
        sym = q.get("s", [""])[0]
        return os.path.join(DATA, "news__%s.xml" % sym.replace("/", "_"))
    return None


def _urlopen(req, timeout=None, *a, **k):
    url = req.full_url if hasattr(req, "full_url") else str(req)
    p = _path_for(url)
    if p is None:
        raise urllib.error.URLError("offline: no feed file for %s" % url)
    if not os.path.exists(p):
        raise urllib.error.URLError("offline: feed has no %s (run feed/fetch.py or wait for the next Actions run)"
                                    % os.path.basename(p))
    with open(p, "rb") as fh:
        return _Resp(fh.read())


def feed_age():
    m = os.path.join(DATA, "manifest.json")
    if not os.path.exists(m):
        return None
    with open(m, encoding="utf-8") as fh:
        saved = json.load(fh).get("saved_at")
    try:
        t = time.strptime(saved, "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return None
    import calendar
    return (time.time() - calendar.timegm(t)) / 60.0, saved


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    age = feed_age()
    if age is None:
        print("offline: no feed manifest in %s" % DATA, file=sys.stderr)
    else:
        mins, saved = age
        flag = "" if mins <= 10 else "   <-- STALE, more than 10 minutes old"
        print("feed saved %s (%.0f min ago)%s" % (saved, mins, flag), file=sys.stderr)
    import urllib.error  # noqa: F401
    urllib.request.urlopen = _urlopen
    script = sys.argv[1]
    sys.argv = sys.argv[1:]
    sys.path.insert(0, os.path.dirname(os.path.abspath(script)))
    runpy.run_path(script, run_name="__main__")
    return 0


if __name__ == "__main__":
    sys.exit(main())
