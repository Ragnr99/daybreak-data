"""Market health: turn raw prices into a readable state-of-the-market reading.

Pure scoring on top of data stocks.py already fetches, so there is no network in
this module and the whole thing is unit-testable. The headline is a 0-100 score
built from five pillars, each itself 0-100 and each explainable in one line:

    Breadth        how much of the market is actually participating today
    Trend          how much of it sits above its own 50-day average
    Momentum       what the S&P 500 did today
    Volatility     the VIX, inverted - calm is healthy
    Risk appetite  small caps vs large caps, credit vs Treasuries

A missing input drops its pillar and the remaining weights renormalize, so one
failed request degrades the reading instead of breaking the page.

Health is deliberately not "are stocks up". A market can rise on five megacaps
while 70% of it falls; breadth and trend are what catch that, which is why they
carry the most weight.
"""

from statistics import fmean

# Index quotes the reading needs. ^VIX is the fear gauge, ^RUT the small-cap
# tell - both are read as signals here, not as "stocks that went up".
INDICES = [
    ("^GSPC", "S&P 500"),
    ("^DJI", "Dow Jones"),
    ("^IXIC", "Nasdaq"),
    ("^RUT", "Russell 2000"),
    ("^VIX", "VIX"),
]

# Where money hides. Bid up together, they say risk-off louder than any index.
# tilt: 'on' means a rise is risk-seeking, 'off' means a rise is defensive.
RISK_ASSETS = [
    ("HYG", "High-yield credit", "on"),
    ("TLT", "20-yr Treasuries", "off"),
    ("GLD", "Gold", "off"),
]

QUOTE_SYMBOLS = [s for s, _ in INDICES] + [s for s, _, _ in RISK_ASSETS]
INDEX_NAMES = dict(INDICES)

# Breadth and trend outrank the index print on purpose - see the module note.
WEIGHTS = {"breadth": 0.28, "trend": 0.24, "momentum": 0.18,
           "volatility": 0.15, "risk": 0.15}

# upper bound (exclusive) -> label
BANDS = [(20, "Risk-off"), (40, "Under pressure"), (60, "Mixed"),
         (80, "Healthy"), (101, "Strong")]

FLAT_PCT = 0.05        # |change| under this counts as unchanged, not a decline
NEAR_EDGE_PCT = 2.0    # within 2% of the 52-week high/low counts as "near"


def _scale(value, lo, hi):
    """Map value from [lo, hi] onto 0-100, clamped at both ends."""
    if hi == lo:
        return 50.0
    return max(0.0, min(100.0, (value - lo) / (hi - lo) * 100.0))


def band_label(score):
    for upper, label in BANDS:
        if score < upper:
            return label
    return BANDS[-1][1]


def _day_pct(closes):
    prev = closes[-2]
    return ((closes[-1] - prev) / prev * 100.0) if prev else 0.0


def universe_rows(hist, info):
    """Per-symbol day move plus the trend facts breadth is scored from.

    hist is {symbol: {"closes": [...]}} of daily closes, oldest first - exactly
    what stocks.fetch_spark_batch returns for a 1y/1d batch.
    """
    rows = []
    for sym, data in hist.items():
        closes = data.get("closes") or []
        if len(closes) < 2:
            continue
        last = closes[-1]
        meta = info.get(sym, {})
        hi, lo = max(closes), min(closes)
        ma50 = fmean(closes[-50:]) if len(closes) >= 50 else None
        ma200 = fmean(closes[-200:]) if len(closes) >= 200 else None
        rows.append({
            "symbol": sym,
            "name": meta.get("name", sym),
            "sector": meta.get("sector", "Other"),
            "price": round(last, 2),
            "change": round(last - closes[-2], 2),
            "change_pct": round(_day_pct(closes), 2),
            "currency": "USD",
            "spark": [round(c, 4) for c in closes[-22:]],  # ~1 month of shape
            "above50": None if ma50 is None else last > ma50,
            "above200": None if ma200 is None else last > ma200,
            "near_high": last >= hi * (1 - NEAR_EDGE_PCT / 100),
            "near_low": last <= lo * (1 + NEAR_EDGE_PCT / 100),
        })
    return rows


def breadth_stats(rows):
    up = sum(1 for r in rows if r["change_pct"] > FLAT_PCT)
    down = sum(1 for r in rows if r["change_pct"] < -FLAT_PCT)
    rated50 = [r for r in rows if r["above50"] is not None]
    rated200 = [r for r in rows if r["above200"] is not None]
    return {
        "up": up,
        "down": down,
        "flat": len(rows) - up - down,
        "total": len(rows),
        "above50": sum(1 for r in rated50 if r["above50"]),
        "rated50": len(rated50),
        "above200": sum(1 for r in rated200 if r["above200"]),
        "rated200": len(rated200),
        "near_high": sum(1 for r in rows if r["near_high"]),
        "near_low": sum(1 for r in rows if r["near_low"]),
    }


def sector_stats(rows):
    """Average day move per sector, worst-to-best is the caller's business."""
    groups = {}
    for r in rows:
        groups.setdefault(r["sector"], []).append(r)
    out = []
    for sector, members in groups.items():
        pcts = [m["change_pct"] for m in members]
        out.append({
            "sector": sector,
            "avg_pct": round(fmean(pcts), 2),
            "up": sum(1 for p in pcts if p > FLAT_PCT),
            "down": sum(1 for p in pcts if p < -FLAT_PCT),
            "count": len(members),
        })
    out.sort(key=lambda s: s["avg_pct"], reverse=True)
    return out


def _pct_of(quotes, symbol):
    q = quotes.get(symbol)
    return None if q is None else q.get("change_pct")


def score_pillars(rows, breadth, quotes):
    """The five 0-100 pillars. Any pillar whose inputs are missing is omitted."""
    pillars = []

    traded = breadth["up"] + breadth["down"]
    if traded:
        value = breadth["up"] / traded * 100.0
        pillars.append({
            "key": "breadth", "label": "Breadth",
            "value": round(value),
            "detail": f"{breadth['up']} of {traded} moving stocks are advancing",
            "hint": "How many stocks are participating, not just the big ones.",
        })

    if breadth["rated50"]:
        value = breadth["above50"] / breadth["rated50"] * 100.0
        pillars.append({
            "key": "trend", "label": "Trend",
            "value": round(value),
            "detail": f"{breadth['above50']} of {breadth['rated50']} sit above their 50-day average",
            "hint": "A market above its own average is still in an uptrend.",
        })

    spx = _pct_of(quotes, "^GSPC")
    if spx is not None:
        pillars.append({
            "key": "momentum", "label": "Momentum",
            "value": round(_scale(spx, -1.5, 1.5)),
            "detail": f"S&P 500 {spx:+.2f}% today",
            "hint": "Today's move in the headline index.",
        })

    vix = quotes.get("^VIX", {}).get("price")
    if vix is not None:
        mood = "calm" if vix < 16 else "watchful" if vix < 22 else "stressed"
        pillars.append({
            "key": "volatility", "label": "Volatility",
            "value": round(_scale(30 - vix, 0, 18)),
            "detail": f"VIX {vix:.1f} - {mood}",
            "hint": "The fear gauge, inverted: a low VIX scores high.",
        })

    spreads, notes = [], []
    rut = _pct_of(quotes, "^RUT")
    if rut is not None and spx is not None:
        spreads.append(_scale(rut - spx, -1.2, 1.2))
        notes.append(f"small caps {rut - spx:+.2f}pt vs large")
    hyg, tlt = _pct_of(quotes, "HYG"), _pct_of(quotes, "TLT")
    if hyg is not None and tlt is not None:
        spreads.append(_scale(hyg - tlt, -1.2, 1.2))
        notes.append(f"credit {hyg - tlt:+.2f}pt vs Treasuries")
    if spreads:
        pillars.append({
            "key": "risk", "label": "Risk appetite",
            "value": round(fmean(spreads)),
            "detail": "; ".join(notes),
            "hint": "Money reaching for risk, or hiding in the safe stuff.",
        })

    return pillars


def overall_score(pillars):
    """Weighted mean of whatever pillars survived, renormalized."""
    weighted = [(WEIGHTS[p["key"]], p["value"]) for p in pillars if p["key"] in WEIGHTS]
    total = sum(w for w, _ in weighted)
    if not total:
        return None
    return round(sum(w * v for w, v in weighted) / total)


def verdict(score, breadth, pillars):
    """One plain sentence naming what is actually driving the reading."""
    if score is None:
        return "Not enough market data to score today."
    by_key = {p["key"]: p["value"] for p in pillars}
    traded = breadth["up"] + breadth["down"]
    share = (breadth["up"] / traded * 100) if traded else 50

    lead = {
        "Risk-off": "The market is under real stress today.",
        "Under pressure": "The market is on the back foot today.",
        "Mixed": "The market is split today.",
        "Healthy": "The market is in decent shape today.",
        "Strong": "The market is broadly strong today.",
    }[band_label(score)]

    # The interesting case is when the index and the average stock disagree.
    momentum = by_key.get("momentum")
    if momentum is not None and momentum >= 55 and share < 45:
        return lead + " The index is up, but most stocks are not - the gain is narrow."
    if momentum is not None and momentum <= 45 and share > 55:
        return lead + " The index is down while most stocks rose - the drag is a handful of heavyweights."
    if by_key.get("volatility", 100) < 30:
        return lead + " Volatility is elevated, so treat single-day moves carefully."
    if by_key.get("trend", 50) >= 65 and share >= 55:
        return lead + " Breadth and trend agree, which is the healthy combination."
    if by_key.get("trend", 50) < 35:
        return lead + " Most stocks are below their 50-day average, so the damage is not just today."
    return lead + f" {breadth['up']} of {breadth['total']} tracked stocks are advancing."


def build(hist, quotes, info, history=None, asof=None):
    """Assemble the whole dashboard payload.

    hist    {symbol: {"closes": [...]}} - 1y of daily closes for the universe
    quotes  {symbol: quote} - live-ish quotes for QUOTE_SYMBOLS
    info    {symbol: {"name", "sector"}} - universe metadata
    history [{"date","score"}, ...] - previous days' scores, oldest first
    """
    rows = universe_rows(hist, info)
    breadth = breadth_stats(rows)
    sectors = sector_stats(rows)
    pillars = score_pillars(rows, breadth, quotes)
    score = overall_score(pillars)

    ranked = sorted(rows, key=lambda r: r["change_pct"], reverse=True)
    indices = [dict(quotes[s], display=name)
               for s, name in INDICES if s in quotes]
    risk = [dict(quotes[s], display=name, tilt=tilt)
            for s, name, tilt in RISK_ASSETS if s in quotes]

    return {
        "score": score,
        "label": band_label(score) if score is not None else "Unknown",
        "verdict": verdict(score, breadth, pillars),
        "pillars": pillars,
        "indices": indices,
        "risk": risk,
        "breadth": breadth,
        "sectors": sectors,
        "leaders": ranked[:5],
        "laggards": list(reversed(ranked[-5:])),
        "history": history or [],
        "asof": asof,
        "error": None,
    }
