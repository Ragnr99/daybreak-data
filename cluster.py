"""Lightweight story clustering + blindspot detection - no AI, pure text.

Groups articles that are about the same story by weighted shared-keyword
similarity (rare shared words count for more, TF-IDF style), then flags clusters
that one side of the spectrum is covering and the other is ignoring.
"""

import math
import re
from collections import defaultdict

_WORD = re.compile(r"[a-z0-9]+")

STOPWORDS = {
    "the", "and", "for", "are", "but", "not", "you", "all", "any", "can", "her",
    "was", "one", "our", "out", "his", "has", "had", "him", "she", "who", "why",
    "how", "its", "did", "get", "got", "let", "put", "say", "says", "said", "new",
    "now", "two", "off", "per", "via", "amid", "into", "over", "with", "from",
    "that", "this", "they", "them", "then", "than", "were", "will", "what", "when",
    "your", "have", "been", "more", "most", "some", "such", "only", "also", "just",
    "about", "after", "again", "could", "would", "should", "their", "there", "these",
    "those", "which", "while", "still", "being", "other", "first", "years", "year",
    "week", "day", "days", "report", "reports", "news", "live", "video", "watch",
    "here", "how", "top", "may", "one", "back", "make", "made", "amid", "sets",
    "set", "get", "gets", "call", "calls", "plan", "plans", "move", "moves",
}


def _tokens(article):
    # Title only. Descriptions add generic filler words ("another", "month",
    # "social") that chain unrelated articles into one blob; headlines carry
    # the concentrated topic signal (names, places, events).
    text = article.get("title", "").lower()
    return {t for t in _WORD.findall(text) if len(t) >= 3 and t not in STOPWORDS}


class _UnionFind:
    def __init__(self, n):
        self.parent = list(range(n))

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb


def cluster_articles(articles, min_score=14.0, min_shared=2, df_min=2, df_max=12):
    """Return a list of clusters (each a list of article indices, size >= 2).

    Two articles are linked when they share at least `min_shared` distinctive
    title words whose combined rarity (IDF) clears `min_score`. Defaults tuned
    on live data to keep clusters coherent (one real story each) and avoid the
    transitive over-merge that collapses everything into one blob.
    """
    n = len(articles)
    if n == 0:
        return []
    toks = [_tokens(a) for a in articles]

    df = defaultdict(int)
    for ts in toks:
        for t in ts:
            df[t] += 1
    idf = {t: math.log(n / c) for t, c in df.items()}

    # inverted index over meaningful (not-too-common) tokens
    inverted = defaultdict(list)
    for i, ts in enumerate(toks):
        for t in ts:
            if df_min <= df[t] <= df_max:
                inverted[t].append(i)

    pair_score = defaultdict(float)
    pair_shared = defaultdict(int)
    for t, idxs in inverted.items():
        w = idf[t]
        for a in range(len(idxs)):
            for b in range(a + 1, len(idxs)):
                key = (idxs[a], idxs[b]) if idxs[a] < idxs[b] else (idxs[b], idxs[a])
                pair_score[key] += w
                pair_shared[key] += 1

    uf = _UnionFind(n)
    for key, s in pair_score.items():
        if s >= min_score and pair_shared[key] >= min_shared:
            uf.union(*key)

    clusters = defaultdict(list)
    for i in range(n):
        clusters[uf.find(i)].append(i)
    return [idxs for idxs in clusters.values() if len(idxs) >= 2]


LEFT_SIDE = {"left", "lean-left"}
RIGHT_SIDE = {"right", "lean-right"}


def _representative(articles, idxs, prefer):
    cand = [articles[i] for i in idxs if articles[i]["bias"] in prefer]
    if not cand:
        cand = [articles[i] for i in idxs]
    return max(cand, key=lambda a: len(a.get("title", "")))


def find_blindspots(articles, clusters, min_side=2):
    """Split clusters into stories missed by the right vs missed by the left.

    A story is "missed by the right" when 2+ left-leaning sources cover it and
    no right-leaning source does (and vice versa). Center coverage doesn't
    disqualify it - the point is the imbalance between left and right.
    """
    missed_by_right, missed_by_left = [], []
    for idxs in clusters:
        left_src, right_src, center_src = set(), set(), set()
        for i in idxs:
            a = articles[i]
            if a["bias"] in LEFT_SIDE:
                left_src.add(a["source"])
            elif a["bias"] in RIGHT_SIDE:
                right_src.add(a["source"])
            elif a["bias"] == "center":
                center_src.add(a["source"])
        L, R, C = len(left_src), len(right_src), len(center_src)

        if L >= min_side and R == 0:
            rep = _representative(articles, idxs, LEFT_SIDE)
        elif R >= min_side and L == 0:
            rep = _representative(articles, idxs, RIGHT_SIDE)
        else:
            continue

        info = {
            "headline": rep["title"],
            "link": rep["link"],
            "bias": rep["bias"],
            "bias_label": rep.get("bias_label", ""),
            "source": rep["source"],
            "time": rep.get("time", ""),
            "day": rep.get("day", ""),
            "left": L, "center": C, "right": R,
            "sources": sorted({articles[i]["source"] for i in idxs}),
            "count": len(idxs),
        }
        (missed_by_right if R == 0 else missed_by_left).append(info)

    missed_by_right.sort(key=lambda x: (x["left"] + x["center"], x["count"]), reverse=True)
    missed_by_left.sort(key=lambda x: (x["right"] + x["center"], x["count"]), reverse=True)
    return missed_by_right, missed_by_left


def _slim(a):
    return {"source": a["source"], "title": a["title"], "link": a["link"],
            "bias": a["bias"], "bias_label": a.get("bias_label", ""),
            "time": a.get("time", ""), "day": a.get("day", "")}


def _cluster_sides(articles, idxs):
    """Group a cluster's articles into left/center/right, one per source (longest title)."""
    by_side = {"left": {}, "center": {}, "right": {}}
    for i in idxs:
        a = articles[i]
        if a["bias"] in LEFT_SIDE:
            side = "left"
        elif a["bias"] in RIGHT_SIDE:
            side = "right"
        elif a["bias"] == "center":
            side = "center"
        else:
            continue
        prev = by_side[side].get(a["source"])
        if prev is None or len(a.get("title", "")) > len(prev.get("title", "")):
            by_side[side][a["source"]] = a
    return (list(by_side["left"].values()),
            list(by_side["center"].values()),
            list(by_side["right"].values()))


def coverage_map(articles, clusters):
    """link -> {left, center, right, sources} for articles in multi-source stories.

    Lets the app show, on each article, how many left/center/right sources cover
    the same story. Built from the same clustering pass as blindspots/read-across.
    """
    cov = {}
    for idxs in clusters:
        left, center, right = _cluster_sides(articles, idxs)
        total = len(left) + len(center) + len(right)
        if total < 2:
            continue
        summary = {"left": len(left), "center": len(center), "right": len(right), "sources": total}
        for i in idxs:
            cov[articles[i]["link"]] = summary
    return cov


def sides_for_link(articles, clusters, link):
    """Return the full left/center/right coverage for the story containing `link`."""
    for idxs in clusters:
        if any(articles[i]["link"] == link for i in idxs):
            left, center, right = _cluster_sides(articles, idxs)
            if len(left) + len(center) + len(right) < 2:
                return None
            pool = center or left or right
            rep = max(pool, key=lambda a: len(a["title"]))
            return {
                "headline": rep["title"],
                "left": [_slim(a) for a in left],
                "center": [_slim(a) for a in center],
                "right": [_slim(a) for a in right],
            }
    return None


def read_across(articles, clusters, min_sources=3):
    """Return cross-spectrum stories: the same event grouped into left/center/right.

    One article per source per side. Sorted so the most broadly-covered stories
    (all three sides, both left and right) come first.
    """
    stories = []
    for idxs in clusters:
        left, center, right = _cluster_sides(articles, idxs)
        total = len(left) + len(center) + len(right)
        sides = sum(1 for s in (left, center, right) if s)
        if total < min_sources or sides < 2:
            continue

        pool = center or left or right
        rep = max(pool, key=lambda a: len(a["title"]))
        stories.append({
            "headline": rep["title"],
            "left": [_slim(a) for a in left],
            "center": [_slim(a) for a in center],
            "right": [_slim(a) for a in right],
            "sides": sides,
            "has_both": bool(left) and bool(right),
            "total": total,
        })

    stories.sort(key=lambda s: (s["sides"], s["has_both"], s["total"]), reverse=True)
    return stories


def hot_stories(articles, clusters, read_ts_by_link, min_sources=3, resurface_min=3):
    """The most-covered stories right now, split into unread vs already-read.

    "Hot" = a cluster many distinct sources are covering. A story counts as read
    when the user has opened ANY article in its cluster (read_ts_by_link comes
    from the media-diet tracker, so reading it via one source clears it
    everywhere). A read story RESURFACES when `resurface_min`+ sources first
    joined the story after the read (by the archive's first_seen), i.e. the
    story blew up again since they read it.
    Returns (unread, read_count) with unread sorted most-covered first.
    """
    unread, read_count = [], 0
    for idxs in clusters:
        left, center, right = _cluster_sides(articles, idxs)
        total = len(left) + len(center) + len(right)
        if total < min_sources:
            continue

        last_read = max((read_ts_by_link.get(articles[i]["link"], 0) for i in idxs), default=0)
        new_sources = []
        if last_read:
            first_by_source = {}
            for i in idxs:
                a = articles[i]
                fs = a.get("first_seen") or 0
                s = a["source"]
                if s not in first_by_source or fs < first_by_source[s]:
                    first_by_source[s] = fs
            new_sources = sorted(s for s, fs in first_by_source.items() if fs > last_read)
            if len(new_sources) < resurface_min:
                read_count += 1
                continue

        # rep: for a resurfaced story point at the NEW coverage, else the cluster;
        # prefer a center source, longest title
        if new_sources:
            fresh = [articles[i] for i in idxs if articles[i]["source"] in new_sources]
            pool = [a for a in fresh if a["bias"] == "center"] or fresh
        else:
            pool = center or left or right
        rep = max(pool, key=lambda a: len(a["title"]))
        newest = max((articles[i].get("iso", "") for i in idxs), default="")
        unread.append({
            "headline": rep["title"],
            "rep": _slim(rep),
            "left": len(left), "center": len(center), "right": len(right),
            "total": total,
            "count": len(idxs),
            "sources": sorted({articles[i]["source"] for i in idxs}),
            "newest_iso": newest,
            "resurfaced": bool(new_sources),
            "new_sources": new_sources,
        })

    unread.sort(key=lambda s: (s["total"], s["count"], s["newest_iso"]), reverse=True)
    return unread, read_count


if __name__ == "__main__":
    import news
    stories, _ = news.fetch_all()
    arts = []
    for s in stories:
        arts.append({"title": s["title"], "description": s.get("description", ""),
                     "link": s["link"], "bias": s.get("bias", "unknown"), "source": s["source"]})
    clusters = cluster_articles(arts)
    print(f"{len(arts)} articles -> {len(clusters)} multi-source clusters")
    print("\nlargest clusters:")
    for idxs in sorted(clusters, key=len, reverse=True)[:8]:
        srcs = sorted({arts[i]["source"] for i in idxs})
        print(f"  ({len(idxs)} articles, {len(srcs)} sources) {arts[idxs[0]]['title'][:55]}")
        print(f"      sources: {', '.join(srcs)}")
    mr, ml = find_blindspots(arts, clusters)
    print(f"\nMissed by the right: {len(mr)} | Missed by the left: {len(ml)}")
    for b in mr[:5]:
        print(f"  [R blindspot L{b['left']}/C{b['center']}/R{b['right']}] {b['headline'][:55]}")
    for b in ml[:5]:
        print(f"  [L blindspot L{b['left']}/C{b['center']}/R{b['right']}] {b['headline'][:55]}")
