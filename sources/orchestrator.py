"""
Source Orchestrator — runs all structured API sources in parallel.
Replaces the token-hungry Tavily discovery loop with zero-token structured data.

Flow:
  1. Run all sources in parallel (HN + PH + GitHub + DeFiLlama + RSS)
  2. Deduplicate by name
  3. Sort by urgency (hours since announced) + signal strength
  4. Return top N candidates for agent enrichment

Token savings: ~90% vs pure Tavily discovery
  Before: Agent searches → reads 5 pages → 20k tokens per run
  After:  APIs return structured data → Agent enriches top 5 only → ~2k tokens
"""

import asyncio
import logging
from datetime import datetime, timezone
from config import settings

logger = logging.getLogger(__name__)


async def run_all_sources() -> dict:
    """
    Run all structured sources in parallel.
    Returns:
    {
        "startups": [...],   # deduplicated startup candidates
        "jobs": [...],       # Web3 job listings (for your own gigs)
        "stats": {...}       # per-source counts
    }
    """
    from sources.hackernews    import fetch_show_hn
    from sources.producthunt   import fetch_launches
    from sources.github_trending import fetch_trending_repos
    from sources.defillama     import fetch_new_protocols, fetch_raises
    from sources.rss_feeds     import fetch_funding_news
    from sources.web3_jobs     import fetch_web3_jobs

    logger.info("Running all sources in parallel...")

    # Fire everything at once
    tasks = await asyncio.gather(
        fetch_show_hn(hours_back=48, min_points=0),
        fetch_launches(
            ph_token=settings.producthunt_token or "",
            days_back=3,
            min_votes=0,
        ),
        fetch_trending_repos(
            github_token=settings.github_token or "",
            days_back=7,
            min_stars=30,
        ),
        fetch_new_protocols(days_back=30, min_tvl=0),
        fetch_raises(days_back=14),
        fetch_funding_news(hours_back=48),
        fetch_web3_jobs(
            web3career_token=settings.web3career_token or "",
            your_skills=_skills_list(),
            hours_back=72,
        ),
        return_exceptions=True,
    )

    hn_results, ph_results, gh_results, dl_protocols, dl_raises, rss_results, jobs = tasks

    # Handle exceptions gracefully
    def safe(result, name):
        if isinstance(result, Exception):
            logger.error(f"{name} failed: {result}")
            return []
        return result or []

    hn_list      = safe(hn_results,    "HackerNews")
    ph_list      = safe(ph_results,    "ProductHunt")
    gh_list      = safe(gh_results,    "GitHub")
    dl_proto     = safe(dl_protocols,  "DeFiLlama Protocols")
    dl_raise     = safe(dl_raises,     "DeFiLlama Raises")
    rss_list     = safe(rss_results,   "RSS")
    jobs_list    = safe(jobs,          "Web3 Jobs")

    stats = {
        "hackernews":   len(hn_list),
        "producthunt":  len(ph_list),
        "github":       len(gh_list),
        "defillama":    len(dl_proto) + len(dl_raise),
        "rss":          len(rss_list),
        "jobs":         len(jobs_list),
    }
    logger.info(f"Source stats: {stats}")

    # Combine all startup candidates
    all_startups = hn_list + ph_list + gh_list + dl_proto + dl_raise + rss_list

    # Deduplicate by name (case-insensitive)
    seen_names = set()
    unique = []
    for s in all_startups:
        name_key = s.get("name","").lower().strip()
        if not name_key or name_key in seen_names:
            continue
        seen_names.add(name_key)
        unique.append(s)

    # Score and rank
    ranked = _rank_candidates(unique)

    logger.info(f"Total unique candidates: {len(ranked)} | Jobs: {len(jobs_list)}")

    return {
        "startups": ranked,
        "jobs": jobs_list,
        "stats": stats,
    }


def _rank_candidates(startups: list[dict]) -> list[dict]:
    """
    Score each startup by urgency and signal strength.
    Urgency = hours since announced (lower = more urgent)
    Signal  = votes/stars/TVL + source quality
    """
    source_weight = {
        "DeFiLlama Raises": 10,  # just raised = prime window
        "ProductHunt": 8,
        "HackerNews": 8,
        "TechCrunch": 7,
        "CoinDesk": 6,
        "The Block": 6,
        "VentureBeat": 5,
        "CoinTelegraph": 5,
        "DeFiLlama": 4,
        "GitHub": 3,
    }

    now = datetime.now(timezone.utc)

    for s in startups:
        score = source_weight.get(s.get("source",""), 3)

        # Recency bonus (higher score = more recent)
        try:
            ann = s.get("announced_at","")
            if ann:
                dt = datetime.fromisoformat(ann.replace("Z","+00:00"))
                hours_old = (now - dt).total_seconds() / 3600
                if hours_old < 6:   score += 5
                elif hours_old < 24: score += 3
                elif hours_old < 48: score += 1
        except:
            pass

        # Traction signals
        score += min(int((s.get("votes",0)  or 0) / 50), 5)
        score += min(int((s.get("stars",0)  or 0) / 100), 5)
        score += min(int((s.get("points",0) or 0) / 20), 3)

        # Has website = reachable
        if s.get("website"):
            score += 2

        # Has Twitter = easier outreach
        if s.get("founder_twitters") or s.get("founder_hn_username"):
            score += 2

        s["_rank_score"] = score

    return sorted(startups, key=lambda x: x.get("_rank_score", 0), reverse=True)


def _skills_list() -> list[str]:
    """Parse YOUR_SKILLS from settings into a list for job matching."""
    raw = settings.your_skills or ""
    return [s.strip().lower() for s in raw.replace(",", " ").split() if len(s.strip()) > 2]
