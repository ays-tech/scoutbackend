"""
Web3 Job Board Sources — for finding your own gigs
Sources:
  - web3.career API (official, free with email signup)
  - DeFiLlama job board (free JSON)
  - cryptojobslist.com RSS feed (free)
  - remote3.co RSS (free)
"""

import httpx
import logging
import re
from datetime import datetime, timezone, timedelta
from xml.etree import ElementTree as ET

logger = logging.getLogger(__name__)

# Skills to match against job listings
DEFAULT_SKILLS = [
    "full-stack", "fullstack", "full stack",
    "react", "next.js", "nextjs", "typescript",
    "node", "python", "fastapi",
    "ai", "llm", "agent", "ml",
    "solidity", "smart contract", "web3",
    "remote",
]


async def fetch_web3_jobs(
    web3career_token: str = "",
    your_skills: list[str] = None,
    hours_back: int = 72,
) -> list[dict]:
    """
    Fetch fresh Web3 job listings from all sources.
    Returns jobs scored by skill match.
    """
    skills = your_skills or DEFAULT_SKILLS
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours_back)

    all_jobs = []

    # Source 1: web3.career API
    if web3career_token:
        jobs = await _fetch_web3career(web3career_token, skills)
        all_jobs.extend(jobs)

    # Source 2: DeFiLlama jobs (no key needed)
    llama_jobs = await _fetch_defillama_jobs(skills)
    all_jobs.extend(llama_jobs)

    # Source 3: cryptojobslist RSS (no key needed)
    crypto_jobs = await _fetch_rss_jobs(
        "https://cryptojobslist.com/rss",
        "CryptoJobsList", skills, cutoff,
    )
    all_jobs.extend(crypto_jobs)

    # Source 4: remote3.co RSS
    remote_jobs = await _fetch_rss_jobs(
        "https://remote3.co/feed",
        "Remote3", skills, cutoff,
    )
    all_jobs.extend(remote_jobs)

    # Deduplicate by title + company
    seen = set()
    unique = []
    for job in all_jobs:
        key = f"{job.get('title','').lower()}|{job.get('company','').lower()}"
        if key not in seen:
            seen.add(key)
            unique.append(job)

    # Sort by skill match score then date
    unique.sort(key=lambda x: (x.get("match_score",0), x.get("posted_at","")), reverse=True)
    logger.info(f"Web3 jobs: {len(unique)} total found")
    return unique


async def _fetch_web3career(token: str, skills: list) -> list[dict]:
    """web3.career official API — requires free token from web3.career/web3-jobs-api"""
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(
                "https://web3.career/api/v1",
                params={"token": token, "limit": 50},
            )
        r.raise_for_status()
        jobs = r.json() if isinstance(r.json(), list) else r.json().get("jobs", [])

        results = []
        for job in jobs:
            tags  = " ".join(job.get("tags", [])).lower()
            title = (job.get("title") or "").lower()
            desc  = (job.get("text") or "").lower()
            combined = f"{title} {tags} {desc}"

            score = sum(1 for s in skills if s.lower() in combined)
            if score == 0:
                continue

            results.append({
                "title": job.get("title",""),
                "company": job.get("company",""),
                "location": job.get("location","Remote"),
                "salary": job.get("salary",""),
                "url": job.get("url",""),
                "tags": job.get("tags",[]),
                "posted_at": job.get("date",""),
                "source": "web3.career",
                "match_score": score,
                "is_remote": "remote" in combined,
            })
        logger.info(f"web3.career: {len(results)} matching jobs")
        return results
    except Exception as e:
        logger.error(f"web3.career error: {e}")
        return []


async def _fetch_defillama_jobs(skills: list) -> list[dict]:
    """DeFiLlama job board — no key needed."""
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get("https://api.llama.fi/jobs")
        if r.status_code != 200:
            # Try alternate endpoint
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.get("https://defillama.com/jobs/jobboard")
        r.raise_for_status()
        data = r.json()
        jobs = data if isinstance(data, list) else data.get("jobs", [])

        results = []
        for job in jobs:
            title   = (job.get("title") or job.get("name") or "").lower()
            company = job.get("company") or job.get("org") or ""
            desc    = (job.get("description") or "").lower()
            combined = f"{title} {desc}"

            score = sum(1 for s in skills if s.lower() in combined)
            if score == 0 and not any(w in combined for w in ["developer","engineer","engineer"]):
                continue

            results.append({
                "title": job.get("title") or job.get("name",""),
                "company": company,
                "location": job.get("location","Remote"),
                "salary": "",
                "url": job.get("url") or job.get("link",""),
                "tags": [],
                "posted_at": job.get("date",""),
                "source": "DeFiLlama Jobs",
                "match_score": score,
                "is_remote": True,
            })
        logger.info(f"DeFiLlama jobs: {len(results)} found")
        return results
    except Exception as e:
        logger.error(f"DeFiLlama jobs error: {e}")
        return []


async def _fetch_rss_jobs(url: str, source: str, skills: list, cutoff: datetime) -> list[dict]:
    """Generic RSS job feed parser."""
    headers = {"User-Agent": "Mozilla/5.0 (compatible; StartScout/1.0)"}
    try:
        async with httpx.AsyncClient(timeout=12, follow_redirects=True, headers=headers) as c:
            r = await c.get(url)
        r.raise_for_status()
        root = ET.fromstring(r.content)
        items = root.findall(".//item")

        results = []
        for item in items[:40]:
            title   = (item.findtext("title") or "").strip()
            link    = (item.findtext("link") or "").strip()
            desc    = (item.findtext("description") or "").strip()
            pub     = (item.findtext("pubDate") or "").strip()
            combined = f"{title} {desc}".lower()

            score = sum(1 for s in skills if s.lower() in combined)
            if score == 0:
                continue

            # Extract company from title "Role at Company" or "Company - Role"
            company = ""
            m = re.search(r'\bat\s+([A-Z][a-zA-Z0-9\s]+)', title)
            if m:
                company = m.group(1).strip()

            results.append({
                "title": title,
                "company": company,
                "location": "Remote" if "remote" in combined else "Unknown",
                "salary": "",
                "url": link,
                "tags": [],
                "posted_at": pub,
                "source": source,
                "match_score": score,
                "is_remote": "remote" in combined,
            })
        logger.info(f"{source}: {len(results)} matching jobs")
        return results
    except Exception as e:
        logger.error(f"{source} RSS error: {e}")
        return []
