#!/usr/bin/env python3
"""Capture the Morningstar style-box category Yahoo Finance reports for index-tracking ETFs.
Writes data/market_style.json (no dollars/shares; one dominant cell per proxy)."""
import json, re, sys, datetime, urllib.request, http.cookiejar
PROXIES = [
  {"id": "total", "label": "Total US market", "etf": "VTI"},
  {"id": "sp500", "label": "S&P 500", "etf": "VOO"},
  {"id": "nasdaq", "label": "Nasdaq-100", "etf": "QQQ"},
  {"id": "dow", "label": "Dow", "etf": "DIA"},
]
CELLS = {1:("Large","Value"),2:("Large","Blend"),3:("Large","Growth"),4:("Mid","Value"),5:("Mid","Blend"),
         6:("Mid","Growth"),7:("Small","Value"),8:("Small","Blend"),9:("Small","Growth")}
jar = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
op.addheaders = [("User-Agent", "Mozilla/5.0")]
try: op.open("https://fc.yahoo.com", timeout=20)
except Exception: pass
crumb = op.open("https://query2.finance.yahoo.com/v1/test/getcrumb", timeout=20).read().decode()
out = []
for p in PROXIES:
    d = json.load(op.open("https://query2.finance.yahoo.com/v10/finance/quoteSummary/%s?modules=fundProfile&crumb=%s" % (p["etf"], crumb), timeout=25))
    fp = d["quoteSummary"]["result"][0]["fundProfile"]
    n = int(re.search(r"stylelargeeq(\d)", fp["styleBoxUrl"]).group(1))
    size, style = CELLS[n]
    assert fp["categoryName"] == size + " " + style, (fp["categoryName"], size, style)
    out.append({"id": p["id"], "label": p["label"], "etf": p["etf"], "size": size, "style": style})
json.dump({"as_of": datetime.date.today().isoformat(),
           "source": "Morningstar style box category as reported by Yahoo Finance for index-tracking ETFs",
           "proxies": out}, open("data/market_style.json", "w"), indent=2)
print(json.dumps(out))
