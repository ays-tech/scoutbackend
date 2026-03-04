"""
ProductHunt GraphQL API v2
Free OAuth token from producthunt.com/v2/oauth/applications
Returns today's launches with vote counts and website URLs.
Note: maker Twitter/email redacted since 2023 — use for launch detection only.
"""

import httpx
import logging
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

PH_GRAPHQL = "https://api.producthunt.com/v2/api/graphql"

QUERY = """
query GetPosts($after: String) {
  posts(order: NEWEST, first: 20, after: $after) {
    pageInfo { hasNextPage endCursor }
    edges {
      node {
        id
        name
        tagline
        description
        url
        website
        votesCount
        commentsCount
        createdAt
        featuredAt
        topics {
          edges { node { name slug } }
        }
        makers {
          id
          name
          username
          headline
          websiteUrl
          twitterUsername
        }
        thumbnail { url }
      }
    }
  }
}
"""

RELEVANT_TOPICS = {
    "artificial-intelligence", "developer-tools", "open-source",
    "web3", "crypto", "defi", "blockchain", "saas", "productivity",
    "machine-learning", "bots", "api", "developer-tools",
    "no-code", "automation", "analytics",
}


async def fetch_launches(
    ph_token: str,
    days_back: int = 3,
    min_votes: int = 0,
) -> list[dict]:
    """
    Fetch recent ProductHunt launches.
    ph_token: Bearer token from producthunt.com/v2/oauth/applications (free)
    days_back: how many days back to look
    min_votes: filter by minimum upvotes
    """
    if not ph_token:
        logger.warning("No PH token — skipping ProductHunt")
        return []

    headers = {
        "Authorization": f"Bearer {ph_token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    results = []
    cursor = None

    try:
        for page in range(3):  # max 3 pages = 60 posts
            variables = {"after": cursor} if cursor else {}
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.post(
                    PH_GRAPHQL,
                    json={"query": QUERY, "variables": variables},
                    headers=headers,
                )
            r.raise_for_status()
            data = r.json()

            if "errors" in data:
                logger.error(f"PH API errors: {data['errors']}")
                break

            posts_data = data.get("data", {}).get("posts", {})
            edges      = posts_data.get("edges", [])
            page_info  = posts_data.get("pageInfo", {})

            for edge in edges:
                node = edge.get("node", {})

                votes    = node.get("votesCount", 0) or 0
                if votes < min_votes:
                    continue

                # Topic filter
                topics = [
                    e["node"]["slug"]
                    for e in node.get("topics", {}).get("edges", [])
                ]
                topic_names = [
                    e["node"]["name"]
                    for e in node.get("topics", {}).get("edges", [])
                ]
                if not any(t in RELEVANT_TOPICS for t in topics):
                    continue

                # Makers
                makers     = node.get("makers", []) or []
                maker_names = [m.get("name","") for m in makers if m.get("name")]
                maker_twitters = [
                    f"@{m['twitterUsername']}"
                    for m in makers
                    if m.get("twitterUsername")
                ]

                category = _topics_to_category(topics)

                results.append({
                    "name": node.get("name", ""),
                    "tagline": node.get("tagline", ""),
                    "description": (node.get("description") or node.get("tagline",""))[:400],
                    "website": node.get("website") or node.get("url",""),
                    "ph_url": node.get("url",""),
                    "category": category,
                    "stage": "Early",
                    "funding": "Bootstrapped",
                    "source": "ProductHunt",
                    "announced_at": node.get("createdAt",""),
                    "votes": votes,
                    "comments": node.get("commentsCount", 0) or 0,
                    "topics": topic_names,
                    "founder_names": maker_names,
                    "founder_twitters": maker_twitters,
                    "thumbnail": (node.get("thumbnail") or {}).get("url",""),
                })

            if not page_info.get("hasNextPage"):
                break
            cursor = page_info.get("endCursor")

    except Exception as e:
        logger.error(f"ProductHunt fetch error: {e}")

    # Sort by votes
    results.sort(key=lambda x: x["votes"], reverse=True)
    logger.info(f"ProductHunt: {len(results)} launches found")
    return results


def _topics_to_category(topics: list[str]) -> str:
    if any(t in topics for t in ["web3","crypto","defi","blockchain"]):
        return "Web3 / Crypto"
    if any(t in topics for t in ["artificial-intelligence","machine-learning"]):
        return "AI / Dev Tools"
    if "developer-tools" in topics or "open-source" in topics:
        return "AI / Dev Tools"
    return "Tech / SaaS"
