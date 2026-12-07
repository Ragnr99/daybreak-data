"""Free live-ish stock quotes via Yahoo Finance's public chart endpoint.

No API key. Quotes are exchange-delayed (typically ~15 min). One request per
symbol, fetched in parallel; the app caches results and only fetches on open or
manual refresh (never polls in the background).

The same endpoint also returns the intraday price series, so each quote ships
with a `spark` (today's closes for the row sparkline), and fetch_chart() pulls
a longer series on demand for the expanded per-symbol chart.
"""

import http.cookiejar
import json
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) DaybreakMarkets"}
_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
_TIMEOUT = 10

# The quote endpoint (the only free one carrying market cap) wants a browser
# cookie plus a matching "crumb"; the chart endpoint above needs neither. The
# handshake is cheap but fails often enough that callers must treat market caps
# as optional - nothing in the app breaks without them.
_QUOTE = "https://query1.finance.yahoo.com/v7/finance/quote"
_CRUMB = "https://query1.finance.yahoo.com/v1/test/getcrumb"
_COOKIE_SEED = "https://fc.yahoo.com"
_BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
_session = None  # (opener, crumb), reused until it goes stale

# range -> (yahoo range, yahoo interval) for the expanded chart
CHART_RANGES = {
    "1D": ("1d", "5m"),
    "5D": ("5d", "30m"),
    "1M": ("1mo", "1d"),
    "6M": ("6mo", "1d"),
    "1Y": ("1y", "1d"),
}


def _get_json(url):
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
        return json.loads(resp.read())


def _series(result):
    """Extract (timestamps, closes) from a chart result, dropping null ticks."""
    stamps = result.get("timestamp") or []
    closes = (result.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
    pts = [(t, c) for t, c in zip(stamps, closes) if c is not None]
    return [p[0] for p in pts], [round(p[1], 4) for p in pts]


def _fetch_one(symbol):
    url = _CHART.format(urllib.parse.quote(symbol)) + "?range=1d&interval=15m&includePrePost=false"
    data = _get_json(url)
    result = data["chart"]["result"][0]
    meta = result["meta"]
    price = meta.get("regularMarketPrice")
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    if price is None or prev is None:
        return None
    change = price - prev
    pct = (change / prev * 100) if prev else 0.0
    _, closes = _series(result)
    return {
        "symbol": symbol,
        "name": meta.get("shortName") or meta.get("longName") or symbol,
        "price": round(price, 2),
        "change": round(change, 2),
        "change_pct": round(pct, 2),
        "currency": meta.get("currency", "USD"),
        "prev_close": round(prev, 4),
        "spark": closes,  # today's intraday closes, oldest -> newest
    }


def fetch_quotes(symbols):
    """Fetch quotes for a list of symbols in parallel. Skips any that fail."""
    out = {}

    def work(sym):
        try:
            out[sym] = _fetch_one(sym)
        except Exception:
            out[sym] = None

    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(work, symbols))
    return [out[s] for s in symbols if out.get(s)]


def fetch_chart(symbol, range_key="1D"):
    """Price series for one symbol over a chosen range, for the expanded chart."""
    rng, interval = CHART_RANGES.get(range_key, CHART_RANGES["1D"])
    url = (_CHART.format(urllib.parse.quote(symbol))
           + f"?range={rng}&interval={interval}&includePrePost=false")
    data = _get_json(url)
    result = data["chart"]["result"][0]
    meta = result["meta"]
    stamps, closes = _series(result)
    prev = meta.get("chartPreviousClose") or meta.get("previousClose")
    return {
        "symbol": symbol,
        "range": range_key,
        "currency": meta.get("currency", "USD"),
        "prev_close": round(prev, 4) if prev is not None else None,
        "timestamps": stamps,   # epoch seconds, oldest -> newest
        "closes": closes,
    }


_SPARK = "https://query1.finance.yahoo.com/v8/finance/spark"
_SCREENER = "https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved"

# ~90 heavily traded large caps + household names, with display names and
# coarse sectors baked in (no extra requests needed). This is the browseable
# "All" universe and what week/month/year movers rank. Day movers use
# Yahoo's true market-wide screener instead.
UNIVERSE = [
    ("AAPL", "Apple", "Tech"), ("MSFT", "Microsoft", "Tech"),
    ("NVDA", "NVIDIA", "Tech"), ("GOOGL", "Alphabet", "Tech"),
    ("AMZN", "Amazon", "Consumer"), ("META", "Meta Platforms", "Tech"),
    ("TSLA", "Tesla", "Auto & EV"), ("BRK-B", "Berkshire Hathaway", "Finance"),
    ("LLY", "Eli Lilly", "Healthcare"), ("JPM", "JPMorgan Chase", "Finance"),
    ("V", "Visa", "Finance"), ("UNH", "UnitedHealth", "Healthcare"),
    ("XOM", "Exxon Mobil", "Energy"), ("MA", "Mastercard", "Finance"),
    ("JNJ", "Johnson & Johnson", "Healthcare"), ("PG", "Procter & Gamble", "Consumer"),
    ("HD", "Home Depot", "Consumer"), ("COST", "Costco", "Consumer"),
    ("ORCL", "Oracle", "Tech"), ("ABBV", "AbbVie", "Healthcare"),
    ("MRK", "Merck", "Healthcare"), ("CVX", "Chevron", "Energy"),
    ("CRM", "Salesforce", "Tech"), ("BAC", "Bank of America", "Finance"),
    ("KO", "Coca-Cola", "Consumer"), ("PEP", "PepsiCo", "Consumer"),
    ("AMD", "AMD", "Tech"), ("NFLX", "Netflix", "Media"),
    ("WMT", "Walmart", "Consumer"), ("DIS", "Disney", "Media"),
    ("ADBE", "Adobe", "Tech"), ("TMO", "Thermo Fisher", "Healthcare"),
    ("CSCO", "Cisco", "Tech"), ("ACN", "Accenture", "Tech"),
    ("MCD", "McDonald's", "Consumer"), ("ABT", "Abbott Labs", "Healthcare"),
    ("INTC", "Intel", "Tech"), ("INTU", "Intuit", "Tech"),
    ("IBM", "IBM", "Tech"), ("TXN", "Texas Instruments", "Tech"),
    ("QCOM", "Qualcomm", "Tech"), ("CAT", "Caterpillar", "Industrial"),
    ("GE", "GE Aerospace", "Industrial"), ("AMGN", "Amgen", "Healthcare"),
    ("NOW", "ServiceNow", "Tech"), ("PFE", "Pfizer", "Healthcare"),
    ("UBER", "Uber", "Tech"), ("SPGI", "S&P Global", "Finance"),
    ("HON", "Honeywell", "Industrial"), ("BA", "Boeing", "Industrial"),
    ("UNP", "Union Pacific", "Industrial"), ("GS", "Goldman Sachs", "Finance"),
    ("RTX", "RTX", "Industrial"), ("BLK", "BlackRock", "Finance"),
    ("SBUX", "Starbucks", "Consumer"), ("PLTR", "Palantir", "Tech"),
    ("LOW", "Lowe's", "Consumer"), ("T", "AT&T", "Media"),
    ("VZ", "Verizon", "Media"), ("NKE", "Nike", "Consumer"),
    ("C", "Citigroup", "Finance"), ("MS", "Morgan Stanley", "Finance"),
    ("AXP", "American Express", "Finance"), ("DE", "John Deere", "Industrial"),
    ("BMY", "Bristol Myers", "Healthcare"), ("MDT", "Medtronic", "Healthcare"),
    ("SCHW", "Charles Schwab", "Finance"), ("LMT", "Lockheed Martin", "Industrial"),
    ("ADP", "ADP", "Tech"), ("MU", "Micron", "Tech"),
    ("PYPL", "PayPal", "Finance"), ("SNOW", "Snowflake", "Tech"),
    ("SHOP", "Shopify", "Tech"), ("COIN", "Coinbase", "Finance"),
    ("GME", "GameStop", "Consumer"), ("AMC", "AMC Entertainment", "Media"),
    ("RIVN", "Rivian", "Auto & EV"), ("LCID", "Lucid", "Auto & EV"),
    ("F", "Ford", "Auto & EV"), ("GM", "General Motors", "Auto & EV"),
    ("MRNA", "Moderna", "Healthcare"), ("ABNB", "Airbnb", "Consumer"),
    ("DASH", "DoorDash", "Consumer"), ("ROKU", "Roku", "Media"),
    ("HOOD", "Robinhood", "Finance"), ("SOFI", "SoFi", "Finance"),
    ("CRWD", "CrowdStrike", "Tech"), ("PANW", "Palo Alto Networks", "Tech"),
    ("NET", "Cloudflare", "Tech"), ("DDOG", "Datadog", "Tech"),
    ("SPOT", "Spotify", "Media"), ("DKNG", "DraftKings", "Consumer"),
    ("CVNA", "Carvana", "Consumer"),
]
UNIVERSE_SYMBOLS = [u[0] for u in UNIVERSE]
UNIVERSE_INFO = {u[0]: {"name": u[1], "sector": u[2]} for u in UNIVERSE}
# UNIVERSE is listed heaviest-first, so its index doubles as a market-weight
# rank - good enough to order "the stocks that actually move the market".
UNIVERSE_RANK = {sym: i for i, sym in enumerate(UNIVERSE_SYMBOLS)}


def fetch_spark_batch(symbols, range_="1y", interval="1d", chunk=20):
    """Close history for many symbols, 20 per request (Yahoo's cap). -> {sym: closes}"""
    out = {}

    def work(group):
        url = _SPARK + "?" + urllib.parse.urlencode(
            {"symbols": ",".join(group), "range": range_, "interval": interval})
        try:
            data = _get_json(url)
        except Exception:
            return
        for sym in group:
            res = data.get(sym)
            if not res:
                continue
            closes = [c for c in (res.get("close") or []) if c is not None]
            if closes:
                out[sym] = {"closes": [round(c, 4) for c in closes],
                            "prev_close": res.get("previousClose")}

    groups = [symbols[i:i + chunk] for i in range(0, len(symbols), chunk)]
    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(work, groups))
    return out


def fetch_day_movers(kind, count=10):
    """Market-wide top day movers via Yahoo's predefined screener.
    kind: 'day_gainers' or 'day_losers'."""
    url = _SCREENER + "?" + urllib.parse.urlencode(
        {"scrIds": kind, "count": count})
    data = _get_json(url)
    rows = []
    for q in data["finance"]["result"][0]["quotes"][:count]:
        sym = q.get("symbol")
        price = q.get("regularMarketPrice")
        if not sym or price is None:
            continue
        rows.append({
            "symbol": sym,
            "name": q.get("shortName") or q.get("longName") or sym,
            "price": round(price, 2),
            "change": round(q.get("regularMarketChange") or 0, 2),
            "change_pct": round(q.get("regularMarketChangePercent") or 0, 2),
            "currency": q.get("currency", "USD"),
        })
    return rows


def _quote_session(force=False):
    """A cookie jar plus a crumb that matches it, for the quote endpoint."""
    global _session
    if _session and not force:
        return _session
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [("User-Agent", _BROWSER_UA)]
    try:
        opener.open(_COOKIE_SEED, timeout=_TIMEOUT)
    except Exception:
        pass  # this host always errors; opening it is only how we get the cookie
    crumb = opener.open(_CRUMB, timeout=_TIMEOUT).read().decode().strip()
    if not crumb or "<" in crumb:  # an HTML body here means we got a block page
        raise ValueError("no crumb")
    _session = (opener, crumb)
    return _session


def fetch_market_caps(symbols, chunk=50):
    """Market cap per symbol, for weighting the treemap and the market-share sort.

    Returns {symbol: cap} and simply omits anything Yahoo didn't answer for. A
    stale crumb is the usual failure, so one retry with a fresh session; after
    that it gives up and returns {} rather than raising - callers fall back to
    the universe's own ordering.
    """
    for attempt in (0, 1):
        out = {}
        try:
            opener, crumb = _quote_session(force=attempt > 0)
            for i in range(0, len(symbols), chunk):
                url = _QUOTE + "?" + urllib.parse.urlencode(
                    {"symbols": ",".join(symbols[i:i + chunk]), "crumb": crumb})
                data = json.loads(opener.open(url, timeout=_TIMEOUT).read())
                for q in data.get("quoteResponse", {}).get("result", []):
                    cap, sym = q.get("marketCap"), q.get("symbol")
                    if sym and cap:
                        out[sym] = int(cap)
            return out
        except Exception:
            continue
    return {}


_SEARCH = "https://query1.finance.yahoo.com/v1/finance/search"
_KEEP_TYPES = {"EQUITY", "ETF", "INDEX", "MUTUALFUND", "CRYPTOCURRENCY"}

# The major indices never surface in Yahoo's search (their symbols are ^GSPC
# style), so match the names people actually type ourselves.
_INDEX_ALIASES = [
    ("sp500", "^GSPC", "S&P 500"), ("sp", "^GSPC", "S&P 500"), ("spx", "^GSPC", "S&P 500"),
    ("dowjones", "^DJI", "Dow Jones Industrial Average"), ("dow", "^DJI", "Dow Jones Industrial Average"),
    ("djia", "^DJI", "Dow Jones Industrial Average"),
    ("nasdaq", "^IXIC", "NASDAQ Composite"),
    ("russell2000", "^RUT", "Russell 2000"), ("russell", "^RUT", "Russell 2000"),
    ("vix", "^VIX", "CBOE Volatility Index"),
]


def _norm(s):
    return "".join(c for c in s.lower() if c.isalnum())


def search_symbols(query, limit=8):
    """Symbol lookup by company name ('apple' -> AAPL). Same free endpoint family."""
    query = (query or "").strip()
    if len(query) < 2:
        return []
    nq = _norm(query)

    out, seen = [], set()
    for key, sym, name in _INDEX_ALIASES:
        if nq and (key.startswith(nq) or nq.startswith(key)) and sym not in seen:
            out.append({"symbol": sym, "name": name, "exchange": "Index", "type": "Index"})
            seen.add(sym)

    url = _SEARCH + "?" + urllib.parse.urlencode(
        {"q": query, "quotesCount": 12, "newsCount": 0, "listsCount": 0,
         "enableFuzzyQuery": "true"})
    data = _get_json(url)
    ranked = []
    for i, q in enumerate(data.get("quotes", [])):
        sym = q.get("symbol")
        name = q.get("shortname") or q.get("longname")
        if not sym or not name or q.get("quoteType") not in _KEEP_TYPES or sym in seen:
            continue
        ns, nn = _norm(sym), _norm(name)
        rank = (0 if ns == nq else 1 if ns.startswith(nq) else
                2 if nn.startswith(nq) else 3 if nq in nn else 4)
        ranked.append((rank, i, {"symbol": sym, "name": name,
                                 "exchange": q.get("exchDisp", ""), "type": q.get("typeDisp", "")}))
        seen.add(sym)
    ranked.sort(key=lambda r: (r[0], r[1]))
    out.extend(r[2] for r in ranked)
    return out[:limit]


if __name__ == "__main__":
    for q in fetch_quotes(["^GSPC", "^DJI", "^IXIC", "AAPL", "NVDA", "TSLA"]):
        print(f"  {q['symbol']:7s} {q['name'][:22]:22s} {q['price']:>10.2f}  {q['change']:+.2f} ({q['change_pct']:+.2f}%)  spark:{len(q['spark'])}pts")
    c = fetch_chart("AAPL", "1M")
    print(f"  chart AAPL 1M: {len(c['closes'])} pts, {c['closes'][0]} -> {c['closes'][-1]}")
