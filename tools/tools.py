"""
All StartScout agent tools as plain async Python functions.

Agno 1.x auto-wraps any function with type hints + a docstring into a FunctionTool.
We call external APIs directly via httpx — no agno.tools.tavily, no tavily-python,
no version conflicts.

Tools:
  web_search     — Tavily REST API (primary) or DuckDuckGo HTML (fallback)
  fetch_page     — Read and clean any webpage
  find_email     — Hunter.io lookup with pattern-guess fallback
  search_twitter — Find founder Twitter/X profile
"""

import httpx
import json
import re
import logging
from bs4 import BeautifulSoup
from config import settings

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}


# ── Tool 1: web_search ────────────────────────────────────────────────────────

async def web_search(query: str, depth: str = "basic") -> str:
    """
    Search the web for information about startups, funding news, and founders.
    Use this to discover new startups, find funding announcements, or research a company.
    query: the search query e.g. 'AI startup raised seed funding this week'
    depth: 'basic' for quick results or 'advanced' for deeper research
    """
    # Try Tavily REST API directly (no tavily-python library needed)
    if settings.tavily_api_key:
        try:
            async with httpx.AsyncClient(timeout=20) as c:
                r = await c.post(
                    "https://api.tavily.com/search",
                    json={
                        "api_key": settings.tavily_api_key,
                        "query": query,
                        "search_depth": depth,
                        "include_answer": True,
                        "include_raw_content": False,
                        "max_results": 8,
                    },
                )
            if r.status_code == 200:
                data = r.json()
                results = []
                if data.get("answer"):
                    results.append(f"Summary: {data['answer']}\n")
                for item in data.get("results", []):
                    results.append(
                        f"Title: {item.get('title','')}\n"
                        f"URL: {item.get('url','')}\n"
                        f"Snippet: {item.get('content','')[:300]}\n"
                    )
                return "\n---\n".join(results) if results else "No results found."
        except Exception as e:
            logger.warning(f"Tavily error: {e} — falling back to DuckDuckGo")

    # Fallback: DuckDuckGo HTML search (no API key needed)
    return await _ddg_search(query)


async def _ddg_search(query: str) -> str:
    """DuckDuckGo HTML fallback — always available, no API key needed."""
    try:
        async with httpx.AsyncClient(
            timeout=15, follow_redirects=True, headers=HEADERS
        ) as c:
            r = await c.get(
                "https://html.duckduckgo.com/html/",
                params={"q": query}
            )
        soup = BeautifulSoup(r.text, "lxml")
        results = []
        for item in soup.select(".result")[:8]:
            title = item.select_one(".result__title")
            snip  = item.select_one(".result__snippet")
            url   = item.select_one(".result__url")
            if title:
                results.append(
                    f"Title: {title.get_text(strip=True)}\n"
                    f"URL: {url.get_text(strip=True) if url else ''}\n"
                    f"Snippet: {snip.get_text(strip=True) if snip else ''}\n"
                )
        return "\n---\n".join(results) if results else "No results found."
    except Exception as e:
        logger.error(f"DDG search error: {e}")
        return f"Search failed: {e}"


# ── Tool 2: fetch_page ────────────────────────────────────────────────────────

async def fetch_page(url: str) -> str:
    """
    Fetch and read the full text content of a webpage.
    Use this to read a startup's website, a TechCrunch article, or a GitHub repo.
    Automatically extracts emails, Twitter handles, and tech stack hints.
    url: full URL starting with https://
    """
    if not url.startswith("http"):
        return f"Invalid URL: {url} — must start with https://"

    try:
        async with httpx.AsyncClient(
            timeout=15, follow_redirects=True, headers=HEADERS
        ) as c:
            r = await c.get(url)

        soup = BeautifulSoup(r.text, "lxml")
        for tag in soup(["script", "style", "nav", "footer", "iframe", "noscript"]):
            tag.decompose()

        text = soup.get_text(separator="\n", strip=True)
        text = re.sub(r"\n{3,}", "\n\n", text)[:5000]

        # Extract useful structured data from raw HTML
        raw = r.text
        emails = list(set(re.findall(
            r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b", raw
        )))
        skip = {"noreply", "no-reply", "support", "info", "hello",
                "contact", "privacy", "legal", "press", "team"}
        emails = [e for e in emails if not any(s in e.lower() for s in skip)][:4]

        twitter  = list(set(re.findall(r"twitter\.com/([a-zA-Z0-9_]{2,30})", raw)))[:3]
        linkedin = list(set(re.findall(r"linkedin\.com/in/([a-zA-Z0-9_-]{2,40})", raw)))[:3]
        github   = list(set(re.findall(r"github\.com/([a-zA-Z0-9_-]{2,39})(?!/[a-zA-Z])", raw)))[:3]
        telegram = list(set(re.findall(r"t\.me/([a-zA-Z0-9_]{3,32})", raw)))[:2]

        tech_map = {
            "React": r"react", "Vue": r"vue\.js", "Next.js": r"next\.js",
            "Solidity": r"solidity", "Ethereum": r"ethereum", "Rust": r"rust\b",
            "Python": r"python", "TypeScript": r"typescript", "Go": r"golang",
            "Node.js": r"node\.js", "GraphQL": r"graphql", "Postgres": r"postgres",
        }
        tech = [name for name, pat in tech_map.items() if re.search(pat, raw, re.I)]

        extras = []
        if emails:    extras.append(f"Emails found: {', '.join(emails)}")
        if twitter:   extras.append(f"Twitter: {', '.join('@'+h for h in twitter)}")
        if linkedin:  extras.append(f"LinkedIn: {', '.join(linkedin)}")
        if github:    extras.append(f"GitHub: {', '.join(github)}")
        if telegram:  extras.append(f"Telegram: {', '.join(telegram)}")
        if tech:      extras.append(f"Tech stack: {', '.join(tech)}")

        result = text
        if extras:
            result += "\n\n=== EXTRACTED DATA ===\n" + "\n".join(extras)
        return result

    except Exception as e:
        logger.warning(f"fetch_page failed for {url}: {e}")
        return f"Could not fetch {url}: {e}"


# ── Tool 3: find_email ────────────────────────────────────────────────────────

async def find_email(domain: str, first_name: str = "", last_name: str = "") -> str:
    """
    Find a founder or executive email address given their company domain.
    Uses Hunter.io if API key is configured, otherwise guesses common patterns.
    domain: company website domain e.g. 'neuralpay.io' (no https://)
    first_name: founder first name (optional but improves accuracy)
    last_name: founder last name (optional)
    """
    if not domain:
        return json.dumps({"error": "No domain provided"})

    domain = (
        domain.replace("https://", "").replace("http://", "")
        .split("/")[0].split("?")[0]
    )

    if settings.hunter_api_key:
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                if first_name or last_name:
                    r = await c.get(
                        "https://api.hunter.io/v2/email-finder",
                        params={
                            "domain": domain,
                            "first_name": first_name,
                            "last_name": last_name,
                            "api_key": settings.hunter_api_key,
                        },
                    )
                    data = r.json().get("data", {})
                    if data.get("email"):
                        return json.dumps({
                            "email": data["email"],
                            "confidence": data.get("score", 0),
                            "source": "hunter",
                        })

                # Domain-level search
                r = await c.get(
                    "https://api.hunter.io/v2/domain-search",
                    params={"domain": domain, "api_key": settings.hunter_api_key, "limit": 5},
                )
            emails = r.json().get("data", {}).get("emails", [])
            if emails:
                priority = ["ceo", "founder", "co-founder", "cto"]
                for e in emails:
                    if any(p in (e.get("position") or "").lower() for p in priority):
                        return json.dumps({
                            "email": e["value"],
                            "name": f"{e.get('first_name','')} {e.get('last_name','')}".strip(),
                            "role": e.get("position", ""),
                            "source": "hunter",
                        })
                e = emails[0]
                return json.dumps({"email": e["value"], "source": "hunter"})
        except Exception as ex:
            logger.warning(f"Hunter.io error for {domain}: {ex}")

    # Pattern guess fallback
    if first_name:
        fn = first_name.lower().strip()
        ln = last_name.lower().strip() if last_name else ""
        email = f"{fn}.{ln}@{domain}" if ln else f"{fn}@{domain}"
        return json.dumps({
            "email": email,
            "alternatives": [f"{fn}@{domain}", f"{fn[0]}{ln}@{domain}"] if ln else [],
            "source": "pattern_guess",
            "confidence": 25,
        })

    return json.dumps({"error": "No email found", "domain": domain})


# ── Tool 4: search_twitter ────────────────────────────────────────────────────

async def search_twitter(query: str) -> str:
    """
    Search for a founder's Twitter or X profile by name and company.
    Returns matching profile handles, URLs and bio snippets.
    query: e.g. 'James Obi NeuralPay CEO' or 'founder name startup name twitter'
    """
    try:
        async with httpx.AsyncClient(
            timeout=12, follow_redirects=True, headers=HEADERS
        ) as c:
            r = await c.get(
                "https://html.duckduckgo.com/html/",
                params={"q": f"site:twitter.com OR site:x.com {query}"},
            )
        soup = BeautifulSoup(r.text, "lxml")
        profiles = []
        for item in soup.select(".result")[:6]:
            url_el  = item.select_one(".result__url")
            snip_el = item.select_one(".result__snippet")
            url = url_el.get_text(strip=True) if url_el else ""
            if "twitter.com/" in url or "x.com/" in url:
                m = re.search(r"(?:twitter|x)\.com/([a-zA-Z0-9_]+)", url)
                if m:
                    handle = m.group(1)
                    if handle.lower() not in {
                        "search", "hashtag", "i", "explore", "home", "intent", "share"
                    }:
                        profiles.append(
                            f"@{handle} — {url}\n"
                            f"{(snip_el.get_text(strip=True) if snip_el else '')[:150]}"
                        )
        if profiles:
            return "Twitter profiles found:\n\n" + "\n\n".join(profiles)
        return "No Twitter profiles found for this query."
    except Exception as e:
        logger.debug(f"search_twitter error: {e}")
        return f"Twitter search failed: {e}"
