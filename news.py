"""Daybreak news source.

Fetches many free RSS/Atom feeds in parallel and extracts full article text on
demand (reader-mode style). No API keys needed.

Every feed carries a political-lean rating (5-point, AllSides / Media Bias-Fact
Check style) and a category, so the app can color and filter by them. The
ratings are third-party opinions, not objective fact - edit the "bias" values
freely to match your own read.
"""

import html
import re
import threading
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

# 5-point lean scale: "left", "lean-left", "center", "lean-right", "right"
FEEDS = [
    # ---- Left ----
    {"name": "Vox", "url": "https://www.vox.com/rss/index.xml", "bias": "left", "category": "Top"},
    {"name": "Mother Jones", "url": "https://www.motherjones.com/feed/", "bias": "left", "category": "Politics"},
    {"name": "The Nation", "url": "https://www.thenation.com/feed/?post_type=article", "bias": "left", "category": "Politics"},
    {"name": "The Intercept", "url": "https://theintercept.com/feed/?rss", "bias": "left", "category": "Politics"},
    {"name": "Democracy Now", "url": "https://www.democracynow.org/democracynow.rss", "bias": "left", "category": "Politics"},
    {"name": "Common Dreams", "url": "https://www.commondreams.org/feeds/news.rss", "bias": "left", "category": "Politics"},
    {"name": "Truthout", "url": "https://truthout.org/feed/", "bias": "left", "category": "Politics"},
    {"name": "Salon", "url": "https://www.salon.com/feed/", "bias": "left", "category": "Politics"},
    {"name": "AlterNet", "url": "https://www.alternet.org/feeds/feed.rss", "bias": "left", "category": "Politics"},
    {"name": "The New Republic", "url": "https://newrepublic.com/rss.xml", "bias": "left", "category": "Politics"},
    {"name": "Slate", "url": "https://slate.com/feeds/all.rss", "bias": "left", "category": "Culture"},

    # ---- Lean Left ----
    {"name": "The Guardian", "url": "https://www.theguardian.com/world/rss", "bias": "lean-left", "category": "World"},
    {"name": "The Guardian", "url": "https://www.theguardian.com/us-news/rss", "bias": "lean-left", "category": "US"},
    {"name": "The Guardian", "url": "https://www.theguardian.com/uk/business/rss", "bias": "lean-left", "category": "Business"},
    {"name": "The Guardian", "url": "https://www.theguardian.com/uk/technology/rss", "bias": "lean-left", "category": "Tech"},
    {"name": "The Guardian", "url": "https://www.theguardian.com/science/rss", "bias": "lean-left", "category": "Science"},
    {"name": "NPR", "url": "https://feeds.npr.org/1001/rss.xml", "bias": "lean-left", "category": "Top"},
    {"name": "NPR", "url": "https://feeds.npr.org/1004/rss.xml", "bias": "lean-left", "category": "World"},
    {"name": "NPR", "url": "https://feeds.npr.org/1006/rss.xml", "bias": "lean-left", "category": "Business"},
    {"name": "NPR", "url": "https://feeds.npr.org/1019/rss.xml", "bias": "lean-left", "category": "Tech"},
    {"name": "NPR", "url": "https://feeds.npr.org/1007/rss.xml", "bias": "lean-left", "category": "Science"},
    {"name": "New York Times", "url": "https://rss.nytimes.com/services/xml/rss/nyt/World.xml", "bias": "lean-left", "category": "World"},
    {"name": "New York Times", "url": "https://rss.nytimes.com/services/xml/rss/nyt/US.xml", "bias": "lean-left", "category": "US"},
    {"name": "New York Times", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Business.xml", "bias": "lean-left", "category": "Business"},
    {"name": "New York Times", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Technology.xml", "bias": "lean-left", "category": "Tech"},
    {"name": "New York Times", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Science.xml", "bias": "lean-left", "category": "Science"},
    {"name": "Washington Post", "url": "https://feeds.washingtonpost.com/rss/world", "bias": "lean-left", "category": "World"},
    {"name": "Washington Post", "url": "https://feeds.washingtonpost.com/rss/business/technology", "bias": "lean-left", "category": "Tech"},
    {"name": "ABC News", "url": "https://abcnews.go.com/abcnews/topstories", "bias": "lean-left", "category": "Top"},
    {"name": "CBS News", "url": "https://www.cbsnews.com/latest/rss/main", "bias": "lean-left", "category": "Top"},
    {"name": "Politico", "url": "https://rss.politico.com/politics-news.xml", "bias": "lean-left", "category": "Politics"},
    {"name": "The Atlantic", "url": "https://www.theatlantic.com/feed/all/", "bias": "lean-left", "category": "Culture"},
    {"name": "Time", "url": "https://time.com/feed/", "bias": "lean-left", "category": "Top"},
    {"name": "Al Jazeera", "url": "https://www.aljazeera.com/xml/rss/all.xml", "bias": "lean-left", "category": "World"},
    {"name": "The Verge", "url": "https://www.theverge.com/rss/index.xml", "bias": "lean-left", "category": "Tech"},
    {"name": "Wired", "url": "https://www.wired.com/feed/rss", "bias": "lean-left", "category": "Tech"},

    # ---- Center ----
    {"name": "BBC", "url": "http://feeds.bbci.co.uk/news/world/rss.xml", "bias": "center", "category": "World"},
    {"name": "BBC", "url": "http://feeds.bbci.co.uk/news/business/rss.xml", "bias": "center", "category": "Business"},
    {"name": "BBC", "url": "http://feeds.bbci.co.uk/news/technology/rss.xml", "bias": "center", "category": "Tech"},
    {"name": "BBC", "url": "http://feeds.bbci.co.uk/news/science_and_environment/rss.xml", "bias": "center", "category": "Science"},
    {"name": "BBC", "url": "http://feeds.bbci.co.uk/sport/rss.xml", "bias": "center", "category": "Sports"},
    {"name": "The Hill", "url": "https://thehill.com/news/feed/", "bias": "center", "category": "Politics"},
    {"name": "Newsweek", "url": "https://www.newsweek.com/rss", "bias": "center", "category": "Top"},
    {"name": "CNBC", "url": "https://www.cnbc.com/id/100003114/device/rss/rss.html", "bias": "center", "category": "Business"},
    {"name": "CNBC", "url": "https://www.cnbc.com/id/19746125/device/rss/rss.html", "bias": "center", "category": "Tech"},
    {"name": "Christian Science Monitor", "url": "https://rss.csmonitor.com/feeds/all", "bias": "center", "category": "Top"},
    {"name": "Bellingcat", "url": "https://www.bellingcat.com/feed/", "bias": "center", "category": "World"},
    {"name": "MarketWatch", "url": "http://feeds.marketwatch.com/marketwatch/topstories", "bias": "center", "category": "Business"},
    {"name": "Ars Technica", "url": "https://feeds.arstechnica.com/arstechnica/index", "bias": "center", "category": "Tech"},
    {"name": "ScienceDaily", "url": "https://www.sciencedaily.com/rss/all.xml", "bias": "center", "category": "Science"},
    {"name": "ESPN", "url": "https://www.espn.com/espn/rss/news", "bias": "center", "category": "Sports"},

    # ---- Lean Right ----
    {"name": "Washington Examiner", "url": "https://www.washingtonexaminer.com/feed", "bias": "lean-right", "category": "Politics"},
    {"name": "New York Post", "url": "https://nypost.com/feed/", "bias": "lean-right", "category": "Top"},
    {"name": "The Dispatch", "url": "https://thedispatch.com/feed/", "bias": "lean-right", "category": "Politics"},
    {"name": "Reason", "url": "https://www.reason.com/latest/feed/", "bias": "lean-right", "category": "Politics"},
    {"name": "Washington Times", "url": "https://www.washingtontimes.com/rss/headlines/news/politics/", "bias": "lean-right", "category": "Politics"},

    # ---- Right ----
    {"name": "Fox News", "url": "https://feeds.foxnews.com/foxnews/latest", "bias": "right", "category": "Top"},
    {"name": "Fox News", "url": "https://moxie.foxnews.com/google-publisher/world.xml", "bias": "right", "category": "World"},
    {"name": "National Review", "url": "https://www.nationalreview.com/feed/", "bias": "right", "category": "Politics"},
    {"name": "Breitbart", "url": "https://feeds.feedburner.com/breitbart", "bias": "right", "category": "Politics"},
    {"name": "Daily Wire", "url": "https://www.dailywire.com/feeds/rss.xml", "bias": "right", "category": "Politics"},
    {"name": "The Daily Caller", "url": "https://feeds.feedburner.com/dailycaller", "bias": "right", "category": "Politics"},
    {"name": "The Federalist", "url": "https://thefederalist.com/feed/", "bias": "right", "category": "Politics"},
]

BIAS_LABELS = {
    "left": "Left",
    "lean-left": "Lean Left",
    "center": "Center",
    "lean-right": "Lean Right",
    "right": "Right",
    "unknown": "Unrated",
}

MAX_PER_SOURCE = 40  # capture as much as each feed exposes, to grow history faster
MAX_AGE_DAYS = 45    # ignore items with junk/ancient dates
FETCH_TIMEOUT = 12

_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(text):
    """Turn an RSS/Atom description (often HTML) into a short plain-text teaser."""
    text = _TAG_RE.sub("", text or "")
    # unescape twice: some feeds double-encode entities (&amp;#039; -> &#039; -> ')
    return re.sub(r"\s+", " ", html.unescape(html.unescape(text)).strip())


def _local(tag):
    """Local tag name without the XML namespace."""
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else tag


def _child_text(el, *names):
    for child in el:
        if _local(child.tag) in names and (child.text or "").strip():
            return child.text.strip()
    return ""


def _child_link(el):
    """RSS uses <link>text</link>; Atom uses <link href=... rel=alternate/>."""
    fallback = ""
    for child in el:
        if _local(child.tag) != "link":
            continue
        href = child.get("href")
        if href:
            if child.get("rel", "alternate") == "alternate":
                return href.strip()
            fallback = fallback or href.strip()
        elif (child.text or "").strip():
            return child.text.strip()
    return fallback


def _parse_date(s):
    s = (s or "").strip()
    if s:
        try:  # RFC 822 (RSS)
            dt = parsedate_to_datetime(s)
            if dt:
                return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            pass
        try:  # ISO 8601 (Atom)
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def fetch_feed(name, url):
    """Fetch one RSS or Atom feed and return a list of story dicts."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (DailyNews personal reader)"})
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
        data = resp.read()
    root = ET.fromstring(data)

    stories = []
    for el in root.iter():
        if _local(el.tag) not in ("item", "entry"):
            continue
        title = _child_text(el, "title")
        link = _child_link(el)
        if not title or not link:
            continue
        when = _parse_date(_child_text(el, "pubDate", "published", "updated", "date"))
        desc = _strip_html(_child_text(el, "description", "summary", "content"))
        stories.append({"source": name, "title": title, "link": link,
                        "when": when, "description": desc})
        if len(stories) >= MAX_PER_SOURCE:
            break
    return stories


def fetch_all():
    """Fetch every feed in parallel, tag with bias/category, dedupe, and sort.

    Returns (stories, failed_source_names).
    """
    results = []
    failed = []
    lock = threading.Lock()

    def worker(feed):
        try:
            stories = fetch_feed(feed["name"], feed["url"])
            for s in stories:
                s["bias"] = feed["bias"]
                s["category"] = feed["category"]
            with lock:
                results.extend(stories)
        except Exception:
            with lock:
                failed.append(feed["name"])

    with ThreadPoolExecutor(max_workers=16) as ex:
        list(ex.map(worker, FEEDS))

    # Dedupe by link (topic feeds within an outlet overlap), keep the freshest.
    by_link = {}
    for s in results:
        prev = by_link.get(s["link"])
        if prev is None or s["when"] > prev["when"]:
            by_link[s["link"]] = s

    # Keep everything with a sane date (drop junk/ancient and far-future dates);
    # the app's date-range filter decides what's actually shown.
    now = datetime.now(timezone.utc)
    floor = now - timedelta(days=MAX_AGE_DAYS)
    ceil = now + timedelta(days=1)
    stories = [s for s in by_link.values() if floor <= s["when"] <= ceil]
    stories.sort(key=lambda s: s["when"], reverse=True)

    # failed can contain duplicate outlet names (multiple feeds per outlet)
    failed = sorted(set(f for f in failed if f not in {s["source"] for s in stories}))
    return stories, failed


def fetch_article(url):
    """Fetch and extract the readable full text of an article (like browser reader mode).

    Returns {"text": <str or None>, "error": <str or None>}.
    """
    try:
        import trafilatura
    except ImportError:
        return {"text": None, "error": "text extraction is not available"}

    try:
        downloaded = trafilatura.fetch_url(url)
        if not downloaded:
            return {"text": None, "error": "couldn't load the article page"}
        text = trafilatura.extract(downloaded, include_comments=False,
                                   include_tables=False, favor_precision=True)
        if not text or len(text.strip()) < 40:
            return {"text": None, "error": "couldn't extract readable text from this page"}
        return {"text": text.strip(), "error": None}
    except Exception as exc:
        return {"text": None, "error": f"{type(exc).__name__}"}


if __name__ == "__main__":
    stories, failed = fetch_all()
    sources = sorted(set(s["source"] for s in stories))
    print(f"{len(stories)} articles from {len(sources)} sources")
    if failed:
        print(f"failed: {', '.join(failed)}")
