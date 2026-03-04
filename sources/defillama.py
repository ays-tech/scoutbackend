"""
DeFiLlama API — new DeFi protocols + job listings
No API key needed. Completely free.
Best for: Web3 protocols with real TVL (proof they have money).
"""

import httpx
import logging
from datetime import datetime, timezone, timedelta

logger = logging.getLogger(__name__)

PROTOCOLS_URL = "https://api.llama.fi/protocols"
RAISES_URL    = "https://api.llama.fi/raises"


async def fetch_new_protocols(days_back: int = 30, min_tvl: float = 0) -> list[dict]:
    """
    Fetch newly listed DeFi protocols.
    Protocols with real TVL = they have users + money = can pay developers.
    days_back: how many days back to consider "new"
    min_tvl: minimum TVL in USD (0 = all, 100000 = $100k+)
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days_back)).timestamp()

    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get(PROTOCOLS_URL)
        r.raise_for_status()
        protocols = r.json()
    except Exception as e:
        logger.error(f"DeFiLlama protocols error: {e}")
        return []

    results = []
    for p in protocols:
        # Filter by date added
        added_ts = p.get("listedAt") or 0
        if added_ts < cutoff:
            continue

        tvl = p.get("tvl") or 0
        if tvl < min_tvl:
            continue

        name    = p.get("name","")
        desc    = p.get("description") or ""
        url     = p.get("url") or ""
        twitter = p.get("twitter") or ""
        github  = p.get("github") or ""
        chains  = p.get("chains") or []
        category = p.get("category") or "DeFi"
        slug    = p.get("slug","")

        results.append({
            "name": name,
            "tagline": f"{category} protocol on {', '.join(chains[:3]) if chains else 'multi-chain'}",
            "description": desc[:400] or f"{name} is a {category} protocol.",
            "website": url,
            "github_url": f"https://github.com/{github}" if github else None,
            "tg_community": None,
            "category": "Web3 / DeFi",
            "stage": "Live",
            "funding": f"${tvl:,.0f} TVL" if tvl > 0 else "Unknown",
            "funding_amount": None,
            "source": "DeFiLlama",
            "announced_at": datetime.fromtimestamp(added_ts, tz=timezone.utc).isoformat() if added_ts else "",
            "tvl": tvl,
            "chains": chains,
            "founder_names": [],
            "founder_twitters": [f"@{twitter}"] if twitter else [],
            "tech_stack": ["Solidity"] if any(c in str(chains) for c in ["Ethereum","BSC","Polygon"]) else [],
            "defillama_slug": slug,
        })

    results.sort(key=lambda x: x["tvl"], reverse=True)
    logger.info(f"DeFiLlama: {len(results)} new protocols found")
    return results


async def fetch_raises(days_back: int = 14) -> list[dict]:
    """
    Fetch recent funding rounds from DeFiLlama.
    These are Web3 startups that just raised — prime outreach window.
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days_back)).timestamp()

    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get(RAISES_URL)
        r.raise_for_status()
        data = r.json()
        raises = data.get("raises", []) if isinstance(data, dict) else data
    except Exception as e:
        logger.error(f"DeFiLlama raises error: {e}")
        return []

    results = []
    for raise_ in raises:
        date_str = raise_.get("date") or ""
        # date can be unix timestamp or ISO string
        try:
            if isinstance(date_str, (int, float)):
                raise_ts = float(date_str)
            else:
                raise_ts = datetime.fromisoformat(str(date_str).replace("Z","+00:00")).timestamp()
            if raise_ts < cutoff:
                continue
        except:
            continue

        amount    = raise_.get("amount") or 0  # in millions USD
        name      = raise_.get("name") or ""
        round_name = raise_.get("round") or "Seed"
        lead      = raise_.get("leadInvestors") or []
        chains    = raise_.get("chains") or []
        category  = raise_.get("category") or "Web3"

        results.append({
            "name": name,
            "tagline": f"Raised ${amount}M {round_name} round",
            "description": f"{name} raised ${amount}M in a {round_name} round. Category: {category}. Chains: {', '.join(chains) if chains else 'Unknown'}.",
            "website": raise_.get("projectUrl") or "",
            "category": "Web3 / Crypto",
            "stage": round_name,
            "funding": f"${amount}M",
            "funding_amount": float(amount) if amount else None,
            "source": "DeFiLlama Raises",
            "announced_at": datetime.fromtimestamp(raise_ts, tz=timezone.utc).isoformat(),
            "investors": lead[:3] if lead else [],
            "chains": chains,
            "founder_names": [],
            "tech_stack": [],
        })

    results.sort(key=lambda x: x.get("funding_amount") or 0, reverse=True)
    logger.info(f"DeFiLlama raises: {len(results)} rounds found")
    return results
