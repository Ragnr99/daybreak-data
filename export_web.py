"""Export Daybreak's data as static JSON for the web version (stdlib only).

Runs the same fetching, clustering and rating code the desktop app uses and
writes plain JSON files that the browser reads (see ui/web-api.js):

  articles.json   30-day rolling store, merged with the previous run so history grows
  insights.json   precomputed hot, blindspots, read-across and story-sides data
  markets.json    snapshot for the default watchlist, charts, and the market-health read
  meta.json       when it ran, counts, failed sources

Anything that depends on the reader (already-read stories) is NOT applied here;
the browser does that part. If a run looks broken (too few articles) nothing is
written, so the last good data stays in place.

Usage:  python tools/export_web.py --out <dir> [--no-markets] [--min-articles N]
"""

import argparse
import html
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (HERE, HERE.parent):  # works from daily-news/tools and from the flat data repo
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import cluster  # noqa: E402
import news  # noqa: E402

WINDOW_DAYS = 30
RECENT_DAYS = 3
STORE_CAP = 5000
DEFAULT_WATCHLIST = ["^GSPC", "^DJI", "^IXIC", "AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "TSLA"]
CHART_KEYS = ["1D", "5D", "1M", "6M", "1Y"]
RANGE_N = {"1D": 1, "1W": 5, "1M": 21, "1Y": 250}
HEALTH_KEEP_DAYS = 180


def _find(name):
    for d in (HERE, HERE.parent):
        if (d / name).is_file():
            return d / name
    return None


def load_factual():
    levels = {"VERY HIGH": ("high", "Highly factual"), "HIGH": ("high", "Highly factual"),
              "MOSTLY FACTUAL": ("mostly", "Mostly factual"), "MIXED": ("mixed", "Mixed accuracy"),
              "LOW": ("low", "Often inaccurate"), "VERY LOW": ("low", "Rarely accurate")}
    path = _find("ratings.json")
    try:
        data = json.loads(path.read_text(encoding="utf8"))
    except Exception:
        return {}
    return {n: levels[r["factual"]] for n, r in data.items() if r.get("factual") in levels}


def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf8"))
    except Exception:
        return default


def write_json(path, obj):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(obj, separators=(",", ":"), ensure_ascii=False), encoding="utf8")
    tmp.replace(path)


# ---------- articles ----------

def make_article(s, factual, first_seen):
    dt = s["when"].astimezone(timezone.utc)
    f = factual.get(s["source"], ("", ""))
    return {
        "first_seen": first_seen,
        "source": s["source"],
        "title": html.unescape(s["title"] or ""),
        "link": s["link"],
        "description": (s.get("description") or "")[:200],
        "category": s.get("category") or "",
        "iso": dt.isoformat(),
        "time": dt.strftime("%I:%M %p").lstrip("0"),   # UTC fallback; the browser re-localizes from iso
        "day": dt.strftime("%a %b %d"),
        "bias": s.get("bias", "unknown"),
        "bias_label": news.BIAS_LABELS.get(s.get("bias", "unknown"), "Unrated"),
        "factual": f[0],
        "factual_label": f[1],
    }


def merge_articles(prev, stories, factual, now):
    """Previous store + fresh fetch, deduped by link, trimmed to the 30-day window."""
    store = {a["link"]: a for a in prev if isinstance(a, dict) and a.get("link")}
    for s in stories:
        if not s.get("link"):
            continue
        old = store.get(s["link"])
        fs = old["first_seen"] if old else now
        store[s["link"]] = make_article(s, factual, fs)
    floor = datetime.fromtimestamp(now - WINDOW_DAYS * 86400, tz=timezone.utc).isoformat()
    rows = [a for a in store.values() if a["iso"] >= floor]
    rows.sort(key=lambda a: a["iso"], reverse=True)
    return rows[:STORE_CAP]


# ---------- clustering outputs ----------

def build_insights(articles, now):
    floor = datetime.fromtimestamp(now - RECENT_DAYS * 86400, tz=timezone.utc).isoformat()
    for a in articles:   # drop badges carried over from the previous run's store
        a.pop("coverage", None)
    arts = [a for a in articles if a["iso"] >= floor][:1500]
    clusters = cluster.cluster_articles(arts)
    coverage = cluster.coverage_map(arts, clusters)
    by_link = {a["link"]: a for a in arts}

    def fix_time(obj):
        """Slim items carry time/day; add iso so the browser can show local time."""
        if isinstance(obj, dict):
            a = by_link.get(obj.get("link"))
            if a and "time" in obj:
                obj["iso"] = a["iso"]
            for v in obj.values():
                fix_time(v)
        elif isinstance(obj, list):
            for v in obj:
                fix_time(v)
        return obj

    mr, ml = cluster.find_blindspots(arts, clusters)
    blind = {"missed_by_right": mr[:15], "missed_by_left": ml[:15], "story_count": len(clusters)}
    across = {"stories": cluster.read_across(arts, clusters)[:20]}

    # hot: every story as unread; the browser drops/resurfaces using the reader's own history
    link_cluster = {}
    for ci, idxs in enumerate(clusters):
        for i in idxs:
            link_cluster[arts[i]["link"]] = ci
    hot_all, _ = cluster.hot_stories(arts, clusters, {})
    for st in hot_all[:60]:
        ci = link_cluster.get(st["rep"]["link"])
        st["members"] = [{"source": arts[i]["source"], "link": arts[i]["link"],
                          "title": arts[i]["title"], "bias": arts[i]["bias"],
                          "bias_label": arts[i].get("bias_label", ""),
                          "first_seen": arts[i].get("first_seen") or 0,
                          "iso": arts[i]["iso"]}
                         for i in (clusters[ci] if ci is not None else [])]
    hot = {"stories": hot_all[:60], "total_all": len(hot_all)}

    # story sides keyed by cluster id, plus link -> cluster id
    sides, side_index = {}, {}
    for ci, idxs in enumerate(clusters):
        link0 = arts[idxs[0]]["link"]
        s = cluster.sides_for_link(arts, clusters, link0)
        if not s:
            continue
        sides[str(ci)] = s
        for i in idxs:
            side_index[arts[i]["link"]] = ci

    # per-article coverage badge, same as the desktop get_articles
    for a in articles:
        c = coverage.get(a["link"])
        if c:
            a["coverage"] = c

    out = {"generated": now, "hot": hot, "blindspots": blind,
           "read_across": across, "sides": sides, "side_index": side_index}
    return fix_time(out)


# ---------- markets ----------

def build_markets(prev, now):
    import market_health
    import stocks
    out = {"generated": now, "ok": False, "error": None, "watchlist": DEFAULT_WATCHLIST}
    try:
        quotes = stocks.fetch_quotes(DEFAULT_WATCHLIST)
        hist = stocks.fetch_spark_batch(stocks.UNIVERSE_SYMBOLS, range_="1y", interval="1d")
        hq = {q["symbol"]: q for q in stocks.fetch_quotes(market_health.QUOTE_SYMBOLS)}
        if not quotes or len(hist) < 20:
            out["error"] = "Yahoo returned too little data"
            return out
        health = market_health.build(hist, hq, stocks.UNIVERSE_INFO,
                                     asof=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        # day-by-day score history, carried over from the previous snapshot
        rows = [r for r in ((prev or {}).get("health") or {}).get("history", []) if isinstance(r, dict)]
        if health.get("score") is not None:
            b = health.get("breadth") or {}
            traded = (b.get("up", 0) + b.get("down", 0)) or 1
            today = datetime.now(timezone.utc).date().isoformat()
            rows = [r for r in rows if r.get("date") != today]
            rows.append({"date": today, "score": health["score"], "label": health["label"],
                         "breadth_pct": round(b.get("up", 0) / traded * 100)})
            rows.sort(key=lambda r: r["date"])
        health["history"] = rows[-HEALTH_KEEP_DAYS:]

        charts = {}
        for sym in DEFAULT_WATCHLIST:
            charts[sym] = {}
            for rk in CHART_KEYS:
                try:
                    c = stocks.fetch_chart(sym, rk)
                    c["error"] = None
                    charts[sym][rk] = c
                except Exception:
                    pass
        try:
            caps = stocks.fetch_market_caps(stocks.UNIVERSE_SYMBOLS)
        except Exception:
            caps = {}
        if not caps:  # keep the last known caps rather than lose tile sizes
            caps = (prev or {}).get("caps") or {}

        all_stocks, movers = {}, {}
        total_cap = 0
        for rk, n in RANGE_N.items():
            rws = []
            for sym, d in hist.items():
                closes = d["closes"]
                if len(closes) < 2:
                    continue
                ref = closes[-(n + 1)] if len(closes) > n else closes[0]
                last = closes[-1]
                if not ref:
                    continue
                info = stocks.UNIVERSE_INFO.get(sym, {})
                rws.append({"symbol": sym, "name": info.get("name", sym),
                            "sector": info.get("sector", "Other"),
                            "rank": stocks.UNIVERSE_RANK.get(sym, 999),
                            "market_cap": caps.get(sym), "price": round(last, 2),
                            "change": round(last - ref, 2),
                            "change_pct": round((last - ref) / ref * 100, 2),
                            "currency": "USD", "spark": closes[-max(n + 1, 22):]})
            total_cap = sum(r["market_cap"] for r in rws if r["market_cap"]) or 0
            for r in rws:
                r["weight_pct"] = (round(r["market_cap"] / total_cap * 100, 2)
                                   if r["market_cap"] and total_cap else None)
            rws.sort(key=lambda r: r["change_pct"], reverse=True)
            all_stocks[rk] = {"range": rk, "stocks": rws,
                              "sectors": sorted({r["sector"] for r in rws}),
                              "total_cap": total_cap, "error": None}
            if rk != "1D":
                movers[rk] = {"range": rk, "top": rws[:10],
                              "bottom": sorted(rws[-10:], key=lambda r: r["change_pct"]),
                              "error": None}
        try:  # market-wide day movers (screener); fall back to the tracked universe
            top = stocks.fetch_day_movers("day_gainers")
            bottom = stocks.fetch_day_movers("day_losers")
            movers["1D"] = {"range": "1D", "top": top, "bottom": bottom, "error": None}
        except Exception:
            r1 = all_stocks["1D"]["stocks"]
            movers["1D"] = {"range": "1D", "top": r1[:10],
                            "bottom": sorted(r1[-10:], key=lambda r: r["change_pct"]), "error": None}

        out.update({"ok": True, "quotes": quotes, "health": health, "charts": charts,
                    "all_stocks": all_stocks, "movers": movers, "caps": caps})
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-markets", action="store_true")
    ap.add_argument("--min-articles", type=int, default=150,
                    help="refuse to write if the store ends up smaller than this")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    now = time.time()
    factual = load_factual()

    stories, failed = news.fetch_all()
    prev = read_json(out / "articles.json", [])
    articles = merge_articles(prev, stories, factual, now)
    fresh = sum(1 for a in articles if a["first_seen"] == now)
    print(f"fetched {len(stories)} stories ({len(failed)} failed sources), store {len(articles)} (+{fresh} new)")
    if len(stories) < 50 or len(articles) < args.min_articles or len(articles) < 0.5 * len(prev):
        print("ERROR: too little data, keeping the last good files", file=sys.stderr)
        return 1

    insights = build_insights(articles, now)   # also tags articles with coverage
    oldest = min(a["iso"] for a in articles)
    meta = {"generated": now,
            "generated_iso": datetime.fromtimestamp(now, tz=timezone.utc).isoformat(timespec="seconds"),
            "article_count": len(articles), "new_this_run": fresh, "failed": failed,
            "history_days": int((now - datetime.fromisoformat(oldest).timestamp()) / 86400),
            "stories": insights["blindspots"]["story_count"],
            "markets_ok": None}

    if not args.no_markets:
        prev_m = read_json(out / "markets.json", None)
        m = build_markets(prev_m, now)
        if m["ok"]:
            write_json(out / "markets.json", m)
            meta["markets_ok"] = True
        elif prev_m and prev_m.get("ok"):
            print(f"markets failed ({m['error']}), keeping the previous snapshot")
            meta["markets_ok"] = True
        else:
            write_json(out / "markets.json", m)
            meta["markets_ok"] = False
            print(f"markets unavailable: {m['error']}")

    write_json(out / "articles.json", articles)
    write_json(out / "insights.json", insights)
    write_json(out / "meta.json", meta)
    print("wrote", ", ".join(sorted(p.name for p in out.glob("*.json"))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
