"""
HackerNews Algolia API — Show HN posts
Free, no key, no rate limits. Updates in real time.
Show HN = founders self-announcing their product. Highest signal source.
"""

import httpx
import logging
from datetime import datetime, timezone, timedelta

logger = logging.getLogger(__name__)

ALGOLIA_URL = "https://hn.algolia.com/api/v1/search_by_date"

# Categories we care about based on title keywords
RELEVANT_KEYWORDS = [
    "ai", "llm", "agent", "gpt", "ml", "neural",
    "web3", "crypto", "defi", "nft", "blockchain", "solana", "ethereum",
    "saas", "api", "sdk", "tool", "dev", "open source", "platform",
    "startup", "launch", "beta", "app", "bot", "automation",
]

SKIP_KEYWORDS = [
    "hiring", "who is hiring", "ask hn", "tell hn", "freelancer",
    "looking for work", "book", "course", "tutorial",
]


async def fetch_show_hn(hours_back: int = 48, min_points: int = 0) -> list[dict]:
    """
    Fetch recent Show HN posts from HackerNews.
    Returns structured startup candidates — zero tokens needed.

    hours_back: how far back to look (default 48hrs)
    min_points: minimum upvotes filter (0 = all, 10 = some validation)
    """
    cutoff = int((datetime.now(timezone.utc) - timedelta(hours=hours_back)).timestamp())

    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(ALGOLIA_URL, params={
                "query": "Show HN",
                "tags": "story",
                "hitsPerPage": 50,
                "numericFilters": f"created_at_i>{cutoff},points>={min_points}",
            })
        r.raise_for_status()
        hits = r.json().get("hits", [])
    except Exception as e:
        logger.error(f"HN fetch error: {e}")
        return []

    results = []
    for hit in hits:
        title = hit.get("title", "")

        # Must start with Show HN
        if not title.lower().startswith("show hn"):
            continue

        # Skip noise
        if any(kw in title.lower() for kw in SKIP_KEYWORDS):
            continue

        # Extract clean product name (after "Show HN: ")
        clean_title = title
        for prefix in ["Show HN: ", "Show HN - ", "Show HN– "]:
            if title.startswith(prefix):
                clean_title = title[len(prefix):]
                break

        # Score relevance
        title_lower = title.lower()
        story_text  = (hit.get("story_text") or "").lower()
        combined    = title_lower + " " + story_text
        relevance   = sum(1 for kw in RELEVANT_KEYWORDS if kw in combined)

        url      = hit.get("url") or ""
        hn_url   = f"https://news.ycombinator.com/item?id={hit.get('objectID','')}"
        author   = hit.get("author", "")
        points   = hit.get("points") or 0
        comments = hit.get("num_comments") or 0

        # Guess category from keywords
        category = _guess_category(combined)

        results.append({
            "name": _extract_name(clean_title),
            "tagline": clean_title,
            "description": (hit.get("story_text") or clean_title)[:400],
            "website": url,
            "hn_url": hn_url,
            "hn_author": author,
            "category": category,
            "stage": "Early",
            "funding": "Bootstrapped",
            "source": "HackerNews",
            "announced_at": hit.get("created_at", ""),
            "points": points,
            "comments": comments,
            "relevance_score": relevance,
            "founder_names": [],
            "founder_hn_username": author,
            "raw_title": title,
        })

    # Sort by relevance then points
    results.sort(key=lambda x: (x["relevance_score"], x["points"]), reverse=True)
    logger.info(f"HN: {len(results)} Show HN posts found")
    return results


def _extract_name(tagline: str) -> str:
    """Extract likely product name — usually the first word(s) before a verb."""
    import re
    # Pattern: "ProductName – description" or "ProductName: description"
    for sep in [" – ", " - ", ": ", " | "]:
        if sep in tagline:
            return tagline.split(sep)[0].strip()
    # Fallback: first 3 words
    words = tagline.split()
    return " ".join(words[:3]) if len(words) >= 3 else tagline


def _guess_category(text: str) -> str:
    if any(w in text for w in ["web3","crypto","defi","blockchain","solana","ethereum","nft","token"]):
        return "Web3 / Crypto"
    if any(w in text for w in ["llm","gpt","ai","agent","neural","ml","openai","anthropic"]):
        return "AI / Dev Tools"
    if any(w in text for w in ["saas","b2b","crm","erp","dashboard"]):
        return "AI / SaaS"
    return "Tech / SaaS"
