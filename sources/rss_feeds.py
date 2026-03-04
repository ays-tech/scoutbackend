"""
RSS Feed parser — TechCrunch, CoinDesk, VentureBeat, The Block
No API key. No rate limits. Clean structured data.
Best for: funding announcements (Series A, Seed rounds) with company names.
"""

import httpx
import logging
import re
from datetime import datetime, timezone, timedelta
from xml.etree import ElementTree as ET

logger = logging.getLogger(__name__)

FEEDS = [
    {
        "url": "https://techcrunch.com/feed/",
        "source": "TechCrunch",
        "category": "AI / SaaS",
    },
    {
        "url": "https://www.coindesk.com/arc/outboundfeeds/rss/",
        "source": "CoinDesk",
        "category": "Web3 / Crypto",
    },
    {
        "url": "https://venturebeat.com/feed/",
        "source": "VentureBeat",
        "category": "AI / Dev Tools",
    },
    {
        "url": "https://cointelegraph.com/rss",
        "source": "CoinTelegraph",
        "category": "Web3 / Crypto",
    },
    {
        "url": "https://www.theblock.co/rss.xml",
        "source": "The Block",
        "category": "Web3 / Crypto",
    },
]

# Signals that an article is about a funding round or new launch
FUNDING_SIGNALS = [
    "raises", "raised", "seed", "series a", "series b", "funding",
    "million", "launch", "launches", "launched", "debuts",
    "announces", "unveils", "new startup", "backed by",
]

SKIP_SIGNALS = [
    "price", "market", "bitcoin price", "ethereum price",
    "hack", "exploit", "scam", "fraud", "arrested",
    "obituary", "dies", "death",
]


async def fetch_funding_news(hours_back: int = 48) -> list[dict]:
    """
    Fetch funding + launch news from top tech/crypto RSS feeds.
    Returns articles likely about a startup funding round or product launch.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours_back)
    results = []

    for feed in FEEDS:
        try:
            articles = await _parse_feed(feed["url"], feed["source"], feed["category"], cutoff)
            results.extend(articles)
        except Exception as e:
            logger.warning(f"RSS error for {feed['source']}: {e}")

    # Sort by date, newest first
    results.sort(key=lambda x: x.get("announced_at",""), reverse=True)
    logger.info(f"RSS: {len(results)} funding/launch articles found")
    return results


async def _parse_feed(url: str, source: str, default_category: str, cutoff: datetime) -> list[dict]:
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; StartScout/1.0; +https://startscout.app)",
        "Accept": "application/rss+xml, application/xml, text/xml",
    }

    async with httpx.AsyncClient(timeout=15, follow_redirects=True, headers=headers) as c:
        r = await c.get(url)
    r.raise_for_status()

    root = ET.fromstring(r.content)
    ns = {"atom": "http://www.w3.org/2005/Atom"}

    # Handle both RSS and Atom
    items = root.findall(".//item") or root.findall(".//atom:entry", ns)

    results = []
    for item in items[:30]:
        title   = _text(item, "title")
        link    = _text(item, "link") or _text(item, "atom:link", ns)
        summary = _text(item, "description") or _text(item, "atom:summary", ns) or ""
        pub_str = _text(item, "pubDate") or _text(item, "atom:published", ns) or ""

        if not title or not link:
            continue

        # Parse date
        pub_dt = _parse_date(pub_str)
        if pub_dt and pub_dt < cutoff:
            continue

        title_lower   = title.lower()
        summary_lower = summary.lower()
        combined      = title_lower + " " + summary_lower

        # Skip noise
        if any(s in combined for s in SKIP_SIGNALS):
            continue

        # Must have funding/launch signal
        if not any(s in combined for s in FUNDING_SIGNALS):
            continue

        # Extract company name from title
        name    = _extract_company_name(title)
        funding = _extract_funding(combined)

        results.append({
            "name": name,
            "tagline": title,
            "description": _clean_html(summary)[:400],
            "website": "",  # agent will find this
            "article_url": link,
            "category": _guess_category(combined, default_category),
            "stage": _guess_stage(combined),
            "funding": funding,
            "funding_amount": _extract_amount(combined),
            "source": source,
            "announced_at": pub_dt.isoformat() if pub_dt else "",
            "founder_names": [],
            "tech_stack": [],
        })

    return results


def _text(el, tag: str, ns: dict = None) -> str:
    child = el.find(tag, ns) if ns else el.find(tag)
    if child is not None:
        return (child.text or "").strip()
    return ""


def _parse_date(s: str) -> datetime | None:
    if not s:
        return None
    formats = [
        "%a, %d %b %Y %H:%M:%S %z",
        "%a, %d %b %Y %H:%M:%S GMT",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S%z",
    ]
    for fmt in formats:
        try:
            dt = datetime.strptime(s.strip(), fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except:
            continue
    return None


def _extract_company_name(title: str) -> str:
    """Best-effort company name extraction from article titles."""
    # "CompanyName Raises $5M..." or "CompanyName Launches..."
    patterns = [
        r"^([A-Z][a-zA-Z0-9]+(?:\s[A-Z][a-zA-Z0-9]+)?)\s+(?:Raises?|Launches?|Debuts?|Unveils?|Announces?|Secures?|Closes?)",
        r"^([A-Z][a-zA-Z0-9\s]{2,30}?)\s+(?:raises|launches|debuts)",
    ]
    for pat in patterns:
        m = re.match(pat, title)
        if m:
            return m.group(1).strip()
    # Fallback: first two words
    words = title.split()
    return " ".join(words[:2]) if len(words) >= 2 else title[:40]


def _extract_funding(text: str) -> str:
    m = re.search(r'\$(\d+(?:\.\d+)?)\s*(million|m\b|billion|b\b)', text, re.I)
    if m:
        amt   = m.group(1)
        unit  = m.group(2).lower()
        suffix = "B" if unit.startswith("b") else "M"
        return f"${amt}{suffix}"
    return "Unknown"


def _extract_amount(text: str) -> float | None:
    m = re.search(r'\$(\d+(?:\.\d+)?)\s*(million|m\b|billion|b\b)', text, re.I)
    if m:
        val  = float(m.group(1))
        unit = m.group(2).lower()
        return val * 1000 if unit.startswith("b") else val
    return None


def _guess_stage(text: str) -> str:
    if "series b" in text or "series c" in text: return "Series B+"
    if "series a" in text:                        return "Series A"
    if "seed" in text:                            return "Seed"
    if "pre-seed" in text:                        return "Pre-Seed"
    return "Unknown"


def _guess_category(text: str, default: str) -> str:
    if any(w in text for w in ["crypto","web3","defi","blockchain","nft","token","ethereum","solana"]):
        return "Web3 / Crypto"
    if any(w in text for w in ["ai","llm","gpt","machine learning","artificial intelligence","agent"]):
        return "AI / SaaS"
    return default


def _clean_html(text: str) -> str:
    return re.sub(r'<[^>]+>', '', text).strip()
