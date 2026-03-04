"""
GitHub Search API — newly created repos with fast-growing stars.
Free tier: 5000 requests/hr with token, 60/hr without.
Best for: dev tools, AI frameworks, open-source startups.
"""

import httpx
import logging
from datetime import datetime, timezone, timedelta

logger = logging.getLogger(__name__)

GITHUB_API = "https://api.github.com/search/repositories"

# Topics / languages that signal startup-relevant repos
RELEVANT_TOPICS = [
    "llm", "ai", "machine-learning", "gpt", "openai", "langchain",
    "web3", "blockchain", "defi", "solidity", "ethereum", "solana",
    "developer-tools", "devtools", "api", "sdk", "cli", "saas",
    "agent", "automation", "chatbot",
]

SKIP_NAMES = [
    "awesome-", "learn-", "tutorial", "course", "book",
    "roadmap", "interview", "cheatsheet",
]


async def fetch_trending_repos(
    github_token: str = "",
    days_back: int = 7,
    min_stars: int = 50,
    max_results: int = 30,
) -> list[dict]:
    """
    Find newly created repos gaining stars fast.
    github_token: personal access token (optional but increases rate limit)
    days_back: repos created within this many days
    min_stars: minimum stars (50 = some traction, 0 = everything new)
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days_back)).strftime("%Y-%m-%d")

    headers = {"Accept": "application/vnd.github+json"}
    if github_token:
        headers["Authorization"] = f"Bearer {github_token}"

    # Run two searches: AI/ML repos and Web3/blockchain repos
    queries = [
        f"created:>{cutoff} stars:>={min_stars} topic:llm OR topic:ai OR topic:gpt OR topic:agent",
        f"created:>{cutoff} stars:>={min_stars} topic:web3 OR topic:defi OR topic:blockchain OR topic:solana",
        f"created:>{cutoff} stars:>={min_stars} topic:developer-tools OR topic:cli OR topic:sdk",
    ]

    all_repos = {}  # dedup by id

    for query in queries:
        try:
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.get(
                    GITHUB_API,
                    params={
                        "q": query,
                        "sort": "stars",
                        "order": "desc",
                        "per_page": 15,
                    },
                    headers=headers,
                )
            if r.status_code == 403:
                logger.warning("GitHub rate limit hit — add GITHUB_TOKEN to .env")
                break
            r.raise_for_status()
            items = r.json().get("items", [])

            for repo in items:
                rid = repo.get("id")
                if rid in all_repos:
                    continue

                name     = repo.get("name", "")
                full     = repo.get("full_name","")
                desc     = repo.get("description") or ""
                homepage = repo.get("homepage") or ""
                url      = repo.get("html_url","")
                stars    = repo.get("stargazers_count", 0)
                language = repo.get("language") or ""
                owner    = repo.get("owner", {})
                topics   = repo.get("topics", [])
                created  = repo.get("created_at","")

                # Skip obvious non-startups
                name_lower = name.lower()
                if any(s in name_lower for s in SKIP_NAMES):
                    continue

                # Only orgs or users with multiple repos are likely startups
                owner_type = owner.get("type","")  # "Organization" or "User"
                owner_name = owner.get("login","")

                category = _topics_to_category(topics, desc.lower())

                all_repos[rid] = {
                    "name": _clean_name(name),
                    "tagline": desc[:120] or name,
                    "description": desc[:400],
                    "website": homepage or url,
                    "github_url": url,
                    "category": category,
                    "stage": "Early",
                    "funding": "Bootstrapped",
                    "source": "GitHub",
                    "announced_at": created,
                    "stars": stars,
                    "language": language,
                    "topics": topics,
                    "owner_name": owner_name,
                    "owner_type": owner_type,
                    "founder_names": [owner_name] if owner_type == "User" else [],
                    "tech_stack": [language] if language else [],
                }

        except Exception as e:
            logger.error(f"GitHub fetch error for query '{query[:40]}': {e}")

    results = sorted(all_repos.values(), key=lambda x: x["stars"], reverse=True)
    results = results[:max_results]
    logger.info(f"GitHub: {len(results)} repos found")
    return results


def _clean_name(name: str) -> str:
    """Convert repo-name to Title Case product name."""
    return name.replace("-", " ").replace("_", " ").title()


def _topics_to_category(topics: list, desc: str) -> str:
    t = set(topics)
    if t & {"web3","blockchain","defi","solana","ethereum","solidity"}:
        return "Web3 / Crypto"
    if t & {"llm","ai","gpt","machine-learning","agent","openai"}:
        return "AI / Dev Tools"
    if "developer-tools" in t or "cli" in t or "sdk" in t:
        return "AI / Dev Tools"
    return "Tech / SaaS"
