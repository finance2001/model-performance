#!/usr/bin/env python3
"""Fetch delayed Yahoo quotes for model holdings and write data/prices.json.

Stdlib only. Set FORCE=1 to run outside 9:25 AM–4:20 PM America/New_York.

Also writes index_ytd: year-to-date % return for the S&P 500, Nasdaq and Dow,
(latest price / last trading-day close of the prior calendar year - 1) * 100.
Only percentages and the base date are stored (no index levels).

Also writes since_inception: for holdings with "invested_date" (and/or a private
"inception_ref") the since-inception % return, keyed "<model slug>|<symbol>".
Percentages only.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
MODELS_PATH = ROOT / "data" / "models.json"
PRICES_PATH = ROOT / "data" / "prices.json"
TZ = ZoneInfo("America/New_York")
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)
BATCH_SIZE = 20
# Market index benchmarks shown at the bottom of the daily list.
INDEX_SYMBOLS = ["^GSPC", "^IXIC", "^DJI"]
# Magnificent 7 stocks for the equal-weight Mag 7 benchmark row.
MAG7_SYMBOLS = ["AAPL", "MSFT", "GOOGL", "AMZN", "NVDA", "META", "TSLA"]
TIMEOUT = 20
RETRIES = 3


def log(msg: str) -> None:
    print(msg, flush=True)


def in_market_window(now: datetime | None = None) -> bool:
    if os.environ.get("FORCE", "").strip() in {"1", "true", "TRUE", "yes", "YES"}:
        return True
    now = now or datetime.now(TZ)
    if now.weekday() >= 5:
        return False
    start = now.replace(hour=9, minute=25, second=0, microsecond=0)
    end = now.replace(hour=16, minute=20, second=0, microsecond=0)
    return start <= now <= end


def et_label(now: datetime) -> str:
    hour = now.strftime("%I").lstrip("0") or "12"
    return f"{now.strftime('%a %b')} {now.day}, {now.year}, {hour}{now.strftime(':%M %p')} ET"


def load_json(path: Path):
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def symbols_from_models(models_data: dict) -> list[str]:
    seen = []
    got = set()
    for m in models_data.get("models") or []:
        for h in m.get("holdings") or []:
            if h.get("unpriced"):
                continue
            sym = (h.get("symbol") or "").strip()
            if not sym or sym.upper() == "CASH" or sym in got:
                continue
            got.add(sym)
            seen.append(sym)
    return seen


def http_get_json(url: str) -> dict | None:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    last_err = None
    for attempt in range(1, RETRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError, json.JSONDecodeError) as e:
            last_err = e
            time.sleep(0.6 * attempt)
    log(f"  request failed after {RETRIES} tries: {last_err}")
    return None


def quote_from_meta(meta: dict | None) -> dict | None:
    if not meta:
        return None
    price = meta.get("regularMarketPrice")
    if price is None:
        price = meta.get("fulldayPrice")
    prev = meta.get("chartPreviousClose")
    if prev is None:
        prev = meta.get("previousClose")
    if price is None:
        return None
    try:
        price = float(price)
    except (TypeError, ValueError):
        return None
    prev_f = None
    if prev is not None:
        try:
            prev_f = float(prev)
        except (TypeError, ValueError):
            prev_f = None
    change_pct = 0.0
    if prev_f not in (None, 0):
        change_pct = (price - prev_f) / prev_f * 100.0
    return {"price": price, "prev_close": prev_f, "change_pct": change_pct}


def fetch_spark(batch: list[str]) -> tuple[dict[str, dict], str | None]:
    quotes = {}
    market_state = None
    qs = urllib.parse.urlencode({"symbols": ",".join(batch), "range": "1d", "interval": "5m"})
    url = f"https://query1.finance.yahoo.com/v7/finance/spark?{qs}"
    data = http_get_json(url)
    if not data:
        return quotes, market_state
    results = (data.get("spark") or {}).get("result") or []
    for item in results:
        sym = item.get("symbol")
        responses = item.get("response") or []
        meta = responses[0].get("meta") if responses else None
        q = quote_from_meta(meta)
        if q and sym:
            quotes[sym] = q
        if meta and not market_state:
            market_state = meta.get("marketState")
    return quotes, market_state


def fetch_chart(sym: str) -> tuple[dict | None, str | None]:
    qs = urllib.parse.urlencode({"range": "1d", "interval": "5m"})
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?{qs}"
    data = http_get_json(url)
    if not data:
        return None, None
    results = (data.get("chart") or {}).get("result") or []
    if not results:
        return None, None
    meta = results[0].get("meta") or {}
    return quote_from_meta(meta), meta.get("marketState")


def fetch_index_ytd(sym: str, current_price: float | None, year: int) -> dict | None:
    """YTD % for an index: latest price vs. the last daily close of the prior calendar year.

    Uses explicit period1/period2 (from Dec 1 of the prior year) so the prior-year close
    is always in the window, including right after New Year and late in the year.
    """
    start = datetime(year - 1, 12, 1, tzinfo=TZ)
    end = datetime.now(TZ) + timedelta(days=1)
    qs = urllib.parse.urlencode({
        "period1": int(start.timestamp()),
        "period2": int(end.timestamp()),
        "interval": "1d",
    })
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?{qs}"
    data = http_get_json(url)
    results = ((data or {}).get("chart") or {}).get("result") or []
    if not results:
        return None
    res = results[0]
    meta = res.get("meta") or {}
    try:
        tz = ZoneInfo(meta.get("exchangeTimezoneName") or "America/New_York")
    except Exception:
        tz = TZ
    stamps = res.get("timestamp") or []
    closes = (((res.get("indicators") or {}).get("quote") or [{}])[0]).get("close") or []
    base_close = None
    base_date = None
    for t, c in zip(stamps, closes):
        if c is None:
            continue
        d = datetime.fromtimestamp(t, tz).date()
        if d.year == year - 1 and (base_date is None or d > base_date):
            try:
                base_close = float(c)
                base_date = d
            except (TypeError, ValueError):
                continue
    price = current_price
    if price is None:
        price = meta.get("regularMarketPrice")
    try:
        price = float(price)
    except (TypeError, ValueError):
        return None
    if base_close in (None, 0) or base_date is None:
        return None
    return {
        "ytd_pct": round((price / base_close - 1.0) * 100.0, 4),
        "base_date": base_date.isoformat(),
    }


def build_index_ytd(quotes: dict, previous: dict | None, now: datetime) -> dict | None:
    """index_ytd block for prices.json. Keeps the previous value for an index if Yahoo fails."""
    year = now.year
    prev = previous if isinstance(previous, dict) and previous.get("year") == year else {}
    prev_items = {i.get("symbol"): i for i in (prev.get("indexes") or []) if isinstance(i, dict)}
    items = []
    for sym in INDEX_SYMBOLS:
        row = quotes.get(sym) or {}
        cur = row.get("price")
        got = None
        try:
            got = fetch_index_ytd(sym, cur, year)
        except Exception as e:  # never let YTD break the price update
            log(f"  YTD fetch error for {sym}: {e}")
        time.sleep(0.25)
        if got:
            items.append({"symbol": sym, **got})
            log(f"  YTD {sym}: {got['ytd_pct']:+.2f}% vs {got['base_date']} close")
        elif sym in prev_items:
            items.append(prev_items[sym])
            log(f"  YTD {sym}: kept previous value")
        else:
            log(f"  YTD {sym}: unavailable")
    if not items:
        return previous if isinstance(previous, dict) else None
    return {"year": year, "indexes": items}



# ---------------------------------------------------------------------------
# Since-inception return per position
# ---------------------------------------------------------------------------
# A holding in data/models.json may carry:
#   "invested_date": "YYYY-MM-DD"   -> baseline is the market close ON that date
#                                      (or the first trading day after it, e.g. a
#                                      Jan 1 holiday rolls to Jan 2), total return.
#   "inception_ref": "<id>"         -> baseline is a private entry price kept in the
#                                      INCEPTION_BASIS_JSON secret / env (or the
#                                      git-ignored local file data/inception_basis.local.json),
#                                      shape {"<id>": <entry price per share>}.
# Only the invested date (models.json) and the resulting percentage
# (prices.json "since_inception") are ever written. No prices, entry prices,
# dollar amounts or share counts are stored in the published files.
BASIS_LOCAL_PATH = ROOT / "data" / "inception_basis.local.json"


def load_private_basis() -> dict:
    raw = os.environ.get("INCEPTION_BASIS_JSON", "").strip()
    data = None
    if raw:
        try:
            data = json.loads(raw)
        except ValueError:
            log("  INCEPTION_BASIS_JSON is not valid JSON; ignoring it.")
    if data is None and BASIS_LOCAL_PATH.exists():
        try:
            data = json.loads(BASIS_LOCAL_PATH.read_text(encoding="utf-8"))
        except ValueError:
            log("  local inception basis file is not valid JSON; ignoring it.")
    if isinstance(data, dict) and isinstance(data.get("basis"), dict):
        data = data["basis"]
    return data if isinstance(data, dict) else {}


def inception_positions(models_data: dict) -> list[dict]:
    out = []
    for m in models_data.get("models") or []:
        slug = m.get("slug")
        for h in m.get("holdings") or []:
            if h.get("unpriced"):
                continue
            sym = (h.get("symbol") or "").strip()
            if not sym or sym.upper() == "CASH" or not slug:
                continue
            date = (h.get("invested_date") or "").strip() or None
            ref = (h.get("inception_ref") or "").strip() or None
            if not date and not ref:
                continue
            out.append({"key": f"{slug}|{sym}", "symbol": sym, "date": date, "ref": ref})
    return out


def fetch_daily_history(sym: str, start: datetime) -> dict | None:
    end = datetime.now(TZ) + timedelta(days=1)
    qs = urllib.parse.urlencode({
        "period1": int(start.timestamp()),
        "period2": int(end.timestamp()),
        "interval": "1d",
        "events": "div,split",
    })
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?{qs}"
    data = http_get_json(url)
    results = ((data or {}).get("chart") or {}).get("result") or []
    if not results:
        return None
    res = results[0]
    meta = res.get("meta") or {}
    try:
        tz = ZoneInfo(meta.get("exchangeTimezoneName") or "America/New_York")
    except Exception:
        tz = TZ
    ind = res.get("indicators") or {}
    closes = ((ind.get("quote") or [{}])[0]).get("close") or []
    adjs = ((ind.get("adjclose") or [{}])[0]).get("adjclose") or []
    bars = []
    for i, t in enumerate(res.get("timestamp") or []):
        c = closes[i] if i < len(closes) else None
        if c is None:
            continue
        a = adjs[i] if i < len(adjs) else None
        try:
            c = float(c)
            a = float(a) if a is not None else c
        except (TypeError, ValueError):
            continue
        if c <= 0:
            continue
        bars.append((datetime.fromtimestamp(t, tz).date(), c, a))
    splits = []
    raw_splits = []
    for k, v in ((res.get("events") or {}).get("splits") or {}).items():
        try:
            num = float(v.get("numerator"))
            den = float(v.get("denominator"))
            if num > 0 and den > 0:
                raw_splits.append((datetime.fromtimestamp(int(k), tz).date(), num / den))
        except (TypeError, ValueError, AttributeError):
            continue
    # Keep only real splits: the close must actually drop (or jump) by roughly the
    # split ratio. Yahoo also lists small stock dividends (e.g. 101:100) and other
    # events that do not change the share price, and those must not rescale cost basis.
    for sd, ratio in raw_splits:
        before = [b for b in bars if b[0] < sd]
        after = [b for b in bars if b[0] >= sd]
        if abs(ratio - 1.0) < 0.2 or not before or not after:
            continue
        observed = before[-1][1] / after[0][1] if after[0][1] else None
        if observed and 0.6 * ratio <= observed <= 1.4 * ratio:
            splits.append((sd, ratio))
    first_trade = None
    if meta.get("firstTradeDate"):
        try:
            first_trade = datetime.fromtimestamp(int(meta["firstTradeDate"]), tz).date()
        except (TypeError, ValueError, OSError):
            first_trade = None
    return {"bars": bars, "splits": splits, "first_trade": first_trade}


def _latest_adj_factor(hist: dict) -> float:
    bars = hist["bars"]
    if not bars:
        return 1.0
    _, c, a = bars[-1]
    return a / c if c else 1.0


def inception_from_date(hist: dict, date_str: str, current: float) -> dict | None:
    """Total return from the close on invested_date (or the next trading day) to now.

    Dividends are included through Yahoo's adjclose: the baseline is the adjusted close
    on the baseline day, and today's price is scaled by the latest adjclose/close ratio
    (normally 1) so both ends are on the same adjusted basis.
    """
    try:
        d0 = datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        return None
    bars = hist["bars"]
    base = next((b for b in bars if b[0] >= d0), None)
    if base is None or base[2] <= 0:
        return None
    if hist.get("first_trade") and base[0] == hist["first_trade"] and base[0] > d0:
        pass  # launched after the invested date; measured from its first trading day
    pct = (current * _latest_adj_factor(hist) / base[2] - 1.0) * 100.0
    return {"pct": round(pct, 4), "baseline_date": base[0].isoformat(), "basis": "close"}


def inception_from_entry(hist: dict | None, entry: float, date_str: str | None, current: float) -> dict | None:
    """Price return vs. a private average entry price, adjusted for later splits."""
    if not entry or entry <= 0:
        return None
    adj_entry = float(entry)
    if hist and date_str:
        try:
            d0 = datetime.strptime(date_str, "%Y-%m-%d").date()
            for sd, ratio in hist["splits"]:
                if sd > d0:
                    adj_entry /= ratio
        except ValueError:
            pass
    pct = (current / adj_entry - 1.0) * 100.0
    return {"pct": round(pct, 4), "basis": "entry"}


def build_since_inception(models_data: dict, quotes: dict, previous: dict | None) -> dict | None:
    positions = inception_positions(models_data)
    prev = previous if isinstance(previous, dict) else {}
    if not positions:
        return None
    basis = load_private_basis()
    histories: dict[str, dict | None] = {}
    out = {}
    for p in positions:
        sym = p["symbol"]
        row = quotes.get(sym) or {}
        cur = row.get("price")
        got = None
        try:
            cur = float(cur) if cur is not None else None
        except (TypeError, ValueError):
            cur = None
        if cur is not None:
            try:
                if p["ref"]:
                    entry = basis.get(p["ref"])
                    if entry is not None:
                        hist = None
                        if p["date"]:
                            if sym not in histories:
                                histories[sym] = fetch_daily_history(sym, datetime.now(TZ) - timedelta(days=365 * 15))
                                time.sleep(0.2)
                            hist = histories[sym]
                        got = inception_from_entry(hist, float(entry), p["date"], cur)
                elif p["date"]:
                    d0 = datetime.strptime(p["date"], "%Y-%m-%d").replace(tzinfo=TZ)
                    hk = sym
                    if hk not in histories or histories.get(hk + "#start", d0) > d0:
                        histories[hk] = fetch_daily_history(sym, d0 - timedelta(days=7))
                        histories[hk + "#start"] = d0
                        time.sleep(0.2)
                    hist = histories[hk]
                    if hist:
                        got = inception_from_date(hist, p["date"], cur)
            except Exception as e:  # never let inception returns break the price update
                log(f"  inception error for {p['key']}: {e}")
        if got:
            if p["date"]:
                got["invested_date"] = p["date"]
            out[p["key"]] = got
        elif p["key"] in prev:
            out[p["key"]] = prev[p["key"]]
            log(f"  inception {p['key']}: kept previous value")
        else:
            log(f"  inception {p['key']}: unavailable")
    return out or None

def infer_market_state(now: datetime) -> str:
    if now.weekday() >= 5:
        return "CLOSED"
    t = now.hour * 60 + now.minute
    if 4 * 60 <= t < 9 * 60 + 30:
        return "PRE"
    if 9 * 60 + 30 <= t < 16 * 60:
        return "REGULAR"
    if 16 * 60 <= t < 20 * 60:
        return "POST"
    return "CLOSED"


def main() -> int:
    now = datetime.now(TZ)
    if not in_market_window(now):
        log(f"Outside 9:25 AM–4:20 PM ET window ({et_label(now)}); skipping (no write).")
        return 0

    models = load_json(MODELS_PATH)
    if not models:
        log(f"Missing {MODELS_PATH}")
        return 1

    symbols = symbols_from_models(models)
    symbols += [s for s in INDEX_SYMBOLS + MAG7_SYMBOLS if s not in symbols]
    previous = (load_json(PRICES_PATH) or {}).get("quotes") or {}
    quotes: dict[str, dict] = {}
    market_state = None
    fetched = 0

    for i in range(0, len(symbols), BATCH_SIZE):
        batch = symbols[i : i + BATCH_SIZE]
        log(f"Spark batch {i // BATCH_SIZE + 1}: {', '.join(batch)}")
        batch_quotes, state = fetch_spark(batch)
        if state and not market_state:
            market_state = state
        quotes.update(batch_quotes)
        fetched += len(batch_quotes)
        time.sleep(0.25)

    missing = [s for s in symbols if s not in quotes]
    for sym in missing:
        log(f"Chart fallback for {sym}")
        q, state = fetch_chart(sym)
        if state and not market_state:
            market_state = state
        if q:
            quotes[sym] = q
            fetched += 1
        time.sleep(0.2)

    kept_prev = 0
    for sym in symbols:
        if sym not in quotes and sym in previous:
            quotes[sym] = previous[sym]
            kept_prev += 1
            log(f"Kept previous quote for {sym}")

    if not quotes:
        log("Nothing could be fetched and no previous quotes are available.")
        return 1

    if not market_state:
        # Try one chart call for a liquid symbol to read marketState.
        probe = "AAPL" if "AAPL" in symbols else (symbols[0] if symbols else None)
        if probe:
            _, state = fetch_chart(probe)
            if state:
                market_state = state
    if not market_state:
        market_state = infer_market_state(now)

    out = {
        "updated_utc": datetime.now(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "updated_et_label": et_label(datetime.now(TZ)),
        "market_state": market_state,
        "quotes": {s: quotes[s] for s in symbols if s in quotes},
    }
    prev_file = load_json(PRICES_PATH) or {}
    index_ytd = build_index_ytd(out["quotes"], prev_file.get("index_ytd"), now)
    if index_ytd:
        out["index_ytd"] = index_ytd
    try:
        since_inception = build_since_inception(models, out["quotes"], prev_file.get("since_inception"))
    except Exception as e:  # never let inception returns break the price update
        log(f"Since-inception update failed: {e}")
        since_inception = prev_file.get("since_inception")
    if since_inception:
        out["since_inception"] = since_inception
        log(f"Since-inception returns: {len(since_inception)} positions")
    PRICES_PATH.parent.mkdir(parents=True, exist_ok=True)
    PRICES_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    still_missing = [s for s in symbols if s not in out["quotes"]]
    log(
        f"Wrote {PRICES_PATH}: {len(out['quotes'])} quotes "
        f"({fetched} fetched this run, {kept_prev} kept from previous, "
        f"{len(still_missing)} missing). market_state={market_state}"
    )
    if still_missing:
        log("Missing: " + ", ".join(still_missing))
    return 0


if __name__ == "__main__":
    sys.exit(main())
