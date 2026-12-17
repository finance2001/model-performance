#!/usr/bin/env python3
"""Daily % move of one liquid style ETF per Morningstar style-box cell -> data/style_returns.json.

Percentages only (no dollars, shares or account data). Stdlib only.

Session logic (by Yahoo marketState of the quotes, America/New_York clock):
  PRE      before 9:30 AM ET  -> pre-market % vs previous close (label "Pre-market")
  REGULAR  9:30 AM-4:00 PM    -> regular-session day % (label "Live")
  otherwise (after close, overnight, weekends, holidays) -> last regular-session day % ("Close")
If an ETF has no fresh pre-market print (none, or older than FRESH_MIN minutes), the next
candidate ETF for the SAME cell is tried; if none is fresh the cell is null (site shows a dash).

Usage:
  python3 scripts/update_style_returns.py            # write data/style_returns.json
  python3 scripts/update_style_returns.py --verify   # check each candidate's Morningstar box cell
  SESSION=live|pre|close python3 ... # PREVIEW ONLY: force a session label (marks file simulated)
"""
import json, os, re, sys, urllib.request, urllib.error, http.cookiejar
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "style_returns.json"
TZ = ZoneInfo("America/New_York")
FRESH_MIN = 30
# Candidates per cell, in order of preference. Every one is verified (see --verify) to have the
# same Morningstar style-box cell as the cell it represents (Yahoo fundProfile styleBoxUrl).
CELLS = [
  ("Large", "Value",  ["IWD", "VTV", "SPYV", "SCHV", "IVE"]),
  ("Large", "Blend",  ["IWB", "IVV", "SPY", "VV", "SCHX"]),
  ("Large", "Growth", ["IWF", "SCHG", "VUG", "SPYG", "IVW"]),
  ("Mid",   "Value",  ["IWS", "VOE"]),
  ("Mid",   "Blend",  ["IWR", "VO"]),
  ("Mid",   "Growth", ["IWP", "VOT"]),
  ("Small", "Value",  ["IWN", "VBR", "IJS"]),
  ("Small", "Blend",  ["IWM", "VB", "IJR"]),
  ("Small", "Growth", ["IWO", "VBK", "IJT"]),
]
BOX = {1:("Large","Value"),2:("Large","Blend"),3:("Large","Growth"),4:("Mid","Value"),5:("Mid","Blend"),
       6:("Mid","Growth"),7:("Small","Value"),8:("Small","Blend"),9:("Small","Growth")}

jar = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
op.addheaders = [("User-Agent", "Mozilla/5.0")]
try: op.open("https://fc.yahoo.com", timeout=20)
except Exception: pass
import time
def _open(url, timeout):
    # Yahoo sometimes answers 429 Too Many Requests; back off and retry before giving up.
    for i in range(4):
        try: return op.open(url, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code != 429 or i == 3: raise
            time.sleep(5 * (i + 1))
crumb = _open("https://query2.finance.yahoo.com/v1/test/getcrumb", 20).read().decode()

def get(url): return json.load(_open(url, 25))

def verify():
    bad = 0
    for size, style, etfs in CELLS:
        for e in etfs:
            fp = get("https://query2.finance.yahoo.com/v10/finance/quoteSummary/%s?modules=fundProfile&crumb=%s" % (e, crumb))["quoteSummary"]["result"][0]["fundProfile"]
            n = int(re.search(r"stylelargeeq(\d)", fp["styleBoxUrl"]).group(1))
            ok = BOX[n] == (size, style)
            bad += not ok
            print("%-5s wanted %-5s %-6s box=%s category=%r %s" % (e, size, style, BOX[n], fp.get("categoryName"), "OK" if ok else "MISMATCH"))
    return 1 if bad else 0

def main():
    if "--verify" in sys.argv: return verify()
    syms = [e for _, _, es in CELLS for e in es]
    res = get("https://query2.finance.yahoo.com/v7/finance/quote?symbols=%s&crumb=%s" % (",".join(syms), crumb))["quoteResponse"]["result"]
    Q = {r["symbol"]: r for r in res}
    now = datetime.now(timezone.utc)
    states = [Q[s].get("marketState") for s in ("SPY", "IWM", "IWD") if s in Q]
    state = states[0] if states else "CLOSED"
    session = "pre" if state == "PRE" else "live" if state == "REGULAR" else "close"
    forced = os.environ.get("SESSION", "").strip().lower()
    simulated = bool(forced) and forced != session
    if forced in ("pre", "live", "close"): session = forced
    label = {"pre": "Pre-market", "live": "Live", "close": "Close"}[session]
    cells = []
    for size, style, etfs in CELLS:
        pct, used, qt = None, None, None
        for e in etfs:
            q = Q.get(e)
            if not q: continue
            if session == "pre":
                t, p = q.get("preMarketTime"), q.get("preMarketChangePercent")
                if t is None or p is None: continue
                if (now.timestamp() - t) > FRESH_MIN * 60: continue
                pct, used, qt = p, e, t
            else:
                p = q.get("regularMarketChangePercent")
                if p is None: continue
                pct, used, qt = p, e, q.get("regularMarketTime")
            break
        cells.append({"size": size, "style": style, "etf": used or etfs[0],
                      "pct": None if pct is None else round(pct, 4),
                      "quote_et": None if qt is None else datetime.fromtimestamp(qt, TZ).strftime("%-I:%M %p")})
    t = datetime.now(TZ)
    out = {"updated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
           "updated_et_label": "%s, %s %d, %d, %s ET" % (t.strftime("%a"), t.strftime("%b"), t.day, t.year, t.strftime("%-I:%M %p")),
           "session": session, "session_label": label, "simulated": simulated, "cells": cells}
    OUT.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(session, simulated, [(c["etf"], c["pct"]) for c in cells])
    return 0

if __name__ == "__main__":
    sys.exit(main())
