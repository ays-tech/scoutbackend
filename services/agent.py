"""
StartScout Agent System — powered by Agno

5 specialised agents:
  DiscoveryAgent  — browses web, finds startups autonomously
  ResearchAgent   — digs deep on each startup
  ScoringAgent    — scores developer fit
  DraftingAgent   — writes cold emails
  TimingAgent     — calculates best send window

All share switchable model (Groq/OpenAI/OpenRouter/Perplexity/Ollama).
"""

import json
import logging
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from typing import Optional
from pathlib import Path
import random

import aiosqlite
from pydantic import BaseModel, Field

from config import settings, DISCOVERY_SEED_QUERIES
from database import (
    upsert_startup, upsert_founder, log_agent,
    set_setting, get_setting, DB_PATH
)

logger = logging.getLogger(__name__)

YOUR_PROFILE = f"Developer: {settings.your_name} | Skills: {settings.your_skills}"


# ── Pydantic output models ─────────────────────────────────────────────────────

class FounderInfo(BaseModel):
    model_config = {"protected_namespaces": ()}
    name: str = ""
    role: str = "Founder"
    email: Optional[str] = None
    twitter: Optional[str] = None
    linkedin: Optional[str] = None
    bio: str = ""
    timezone: str = "UTC"
    location: str = ""

class ResearchOutput(BaseModel):
    model_config = {"protected_namespaces": ()}
    founders: list[FounderInfo] = Field(default_factory=list)
    tech_stack: list[str] = Field(default_factory=list)
    github_url: Optional[str] = None
    tg_community: Optional[str] = None
    funding_confirmed: str = ""
    extra_notes: str = ""

class FitScore(BaseModel):
    model_config = {"protected_namespaces": ()}
    score: str = "MEDIUM"
    is_good_fit: bool = True
    reason: str = ""
    skip_reason: str = ""

class GapAnalysis(BaseModel):
    model_config = {"protected_namespaces": ()}
    gaps: list[str] = Field(default_factory=list)
    best_pitch: str = ""
    urgency: str = ""
    angle: str = "cold_email"
    hook_line: str = ""

class EmailDraftOutput(BaseModel):
    model_config = {"protected_namespaces": ()}
    subject: str = ""
    body: str = ""
    ps: str = ""


# ── Model + tool resolver ──────────────────────────────────────────────────────

async def _get_model():
    provider = await get_setting("active_model_provider", settings.default_model_provider)
    model_id  = await get_setting("active_model_name", settings.default_model_name)
    if provider == "groq":
        from agno.models.groq import Groq
        return Groq(id=model_id, api_key=settings.groq_api_key), provider
    elif provider == "openai":
        from agno.models.openai import OpenAIChat
        return OpenAIChat(id=model_id, api_key=settings.openai_api_key), provider
    elif provider == "openrouter":
        from agno.models.openai import OpenAIChat
        return OpenAIChat(id=model_id, api_key=settings.openrouter_api_key, base_url="https://openrouter.ai/api/v1"), provider
    elif provider == "perplexity":
        from agno.models.openai import OpenAIChat
        return OpenAIChat(id=model_id, api_key=settings.perplexity_api_key, base_url="https://api.perplexity.ai"), provider
    elif provider == "ollama":
        from agno.models.ollama import Ollama
        return Ollama(id=model_id), provider
    elif provider == "cerebras":
        from agno.models.openai import OpenAIChat
        return OpenAIChat(
            id=model_id,
            api_key=settings.cerebras_api_key,
            base_url="https://api.cerebras.ai/v1",
        ), provider
    else:
        from agno.models.groq import Groq
        return Groq(id="llama-3.3-70b-versatile", api_key=settings.groq_api_key), "groq"


def _search_tools(provider: str) -> list:
    """
    Return Agno tools for the active provider.
    Uses TavilyTools exactly as documented: Agent(tools=[TavilyTools(api_key=...)])
    Requires: pip install -U tavily-python  (>=0.5.0)
    Perplexity has native web built-in so needs no tools.
    """
    if provider == "perplexity":
        return []

    tools = []

    if settings.tavily_api_key:
        from agno.tools.tavily import TavilyTools
        tools.append(TavilyTools(
            api_key=settings.tavily_api_key,
            search_depth="basic",   # basic = shorter results, fewer tokens
            include_answer=True,
            max_tokens=2000,        # hard cap per search call
        ))
    else:
        # DuckDuckGo fallback — no API key needed
        from agno.tools.duckduckgo import DuckDuckGoTools
        tools.append(DuckDuckGoTools())

    # Website reader — lets agent fetch full page content
    from agno.tools.website import WebsiteTools
    tools.append(WebsiteTools())

    # Custom tools: plain async functions, Agno auto-wraps them
    from tools.tools import find_email, search_twitter
    tools.append(find_email)
    tools.append(search_twitter)

    return tools


async def _run_agent(agent, prompt: str) -> str:
    response = await agent.arun(prompt)
    return response.content if hasattr(response, "content") else str(response)


def _parse_list(text: str) -> list:
    try:
        text = text.strip()
        s, e = text.find("["), text.rfind("]") + 1
        if s >= 0 and e > s:
            return json.loads(text[s:e])
    except:
        pass
    return []


def _parse_obj(text: str) -> dict:
    try:
        text = text.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
        s, e = text.find("{"), text.rfind("}") + 1
        if s >= 0 and e > s:
            return json.loads(text[s:e])
    except:
        pass
    return {}


# ── Discovery Agent ────────────────────────────────────────────────────────────

async def run_discovery() -> list[dict]:
    """
    DiscoveryAgent browses the web using TavilyTools + WebsiteTools.
    Agent decides what to search, follows leads, returns startup list.
    """
    model, provider = await _get_model()
    tools = _search_tools(provider)

    month = datetime.now().strftime("%B %Y")
    year  = datetime.now().strftime("%Y")
    seeds = random.sample(DISCOVERY_SEED_QUERIES, min(3, len(DISCOVERY_SEED_QUERIES)))  # 3 seeds keeps total tokens low
    seeds = [q.replace("{current_month}", month).replace("{current_year}", year) for q in seeds]

    from agno.agent import Agent
    agent = Agent(
        model=model,
        tools=tools,
        description="Startup intelligence agent. Find newly launched or funded startups.",
        instructions=[
            "Search the web for AI, Web3, and developer tool startups launched or funded in the LAST 7 DAYS",
            "Use multiple varied search queries — search broadly then follow interesting leads",
            "Use web_search_using_tavily to search, then fetch company websites for full details",
            "Look at: ProductHunt, TechCrunch, CoinDesk, YC batches, GitHub trending",
            f"Finding startups for a developer: {YOUR_PROFILE}",
            "Return ONLY a raw JSON array of 20-30 startups. No markdown, no explanation.",
            "Each item needs: name, tagline, description, website, category, stage, funding, funding_amount, source, announced_at, founder_names",
        ],
        
        markdown=False,
    )

    await log_agent("Discovery agent browsing web...", "discovery")
    try:
        prompt = f"""Find 20-30 newly launched or funded startups in AI, Web3, or dev tools.

Start with these searches but follow your own leads:
{chr(10).join(f'- {q}' for q in seeds)}

Return ONLY a JSON array. No explanation."""
        r = await agent.arun(prompt)
        content_str = r.content if hasattr(r, "content") else str(r)
        result = _parse_list(content_str)
        await log_agent(f"Discovery: {len(result)} startups found", "discovery")
        return result
    except Exception as e:
        await log_agent(f"Discovery error: {e}", "discovery", "error")
        return []


async def research_startup(startup: dict) -> dict:
    """
    ResearchAgent digs into a specific startup.
    Fetches website, finds founders, emails, tech stack.
    """
    model, provider = await _get_model()
    tools = _search_tools(provider)

    from agno.agent import Agent
    agent = Agent(
        model=model,
        tools=tools,
        description="Startup researcher. Find founder contacts and company details.",
        instructions=[
            "Find founder names, emails, Twitter handles, LinkedIn profiles",
            "Get tech stack from their website or GitHub repo",
            "Find GitHub org, Telegram community, Discord if they exist",
            "Fetch their website first — most info is there",
            "Return ONLY a raw JSON object. No markdown, no backticks.",
            "Format: {founders:[{name,role,email,twitter,linkedin}], tech_stack:[], github_url:null, tg_community:null}",
        ],
    )
    try:
        r = await agent.arun(
            f"Research {startup.get('name')} ({startup.get('website','')}).\n"
            f"Known founders: {startup.get('founder_names',[])}\n"
            f"Find: founder emails + Twitter, tech stack, GitHub, Telegram. Return JSON only."
        )
        return _parse_obj(r.content if hasattr(r, "content") else str(r))
    except Exception as e:
        logger.debug(f"Research error for {startup.get('name')}: {e}")
        return {"founders": [], "tech_stack": [], "github_url": None, "tg_community": None}


async def score_fit(startup: dict) -> dict:
    from agno.agent import Agent
    model, _ = await _get_model()
    agent = Agent(
        model=model,
        description="Score startup fit for a developer offering AI/engineering services.",
        instructions=[
            "HIGH=clear tech gap+early stage, MEDIUM=some fit, LOW=unlikely, SKIP=no fit",
            "Be honest. Return ONLY raw JSON, no markdown.",
            "Format: {score:HIGH|MEDIUM|LOW|SKIP, is_good_fit:true/false, reason:string, skip_reason:string}",
        ],
    )
    try:
        r = await agent.arun(f"""Score: {startup.get('name')} | {startup.get('description','')[:250]}
Category: {startup.get('category')} Stage: {startup.get('stage')} Tech: {startup.get('tech_stack',[])}
Developer: {settings.your_skills}
Return JSON only.""")
        return _parse_obj(r.content if hasattr(r, "content") else str(r))
    except:
        return {"score": "MEDIUM", "is_good_fit": True, "reason": "Unable to score", "skip_reason": ""}


# ── Gap Analysis Agent ─────────────────────────────────────────────────────────

async def analyze_gaps(startup: dict) -> dict:
    from agno.agent import Agent
    model, _ = await _get_model()
    agent = Agent(
        model=model,
        description="Identify specific gaps a developer can pitch to a startup.",
        instructions=[
            "Be SPECIFIC to their actual product — no generic advice",
            "Hook line must reference something real about their product",
            "Return ONLY raw JSON, no markdown.",
            "Format: {gaps:[string], best_pitch:string, urgency:string, angle:cold_email|contribute|both, hook_line:string}",
        ],
    )
    try:
        r = await agent.arun(f"""Gaps for {startup.get('name')}: {startup.get('description','')[:350]}
Stage: {startup.get('stage')} | Stack: {startup.get('tech_stack',[])}
Developer skills: {settings.your_skills}
Return JSON only.""")
        return _parse_obj(r.content if hasattr(r, "content") else str(r))
    except:
        return {"gaps": ["AI integration gap"], "best_pitch": "I can add AI features", "urgency": "Early stage", "angle": "cold_email", "hook_line": f"Saw what you're building at {startup.get('name')}."}


# ── Drafting Agent ─────────────────────────────────────────────────────────────

async def draft_email(startup: dict, founder: dict, gap: dict = None) -> dict:
    from agno.agent import Agent
    model, _ = await _get_model()
    g = gap or {}
    agent = Agent(
        model=model,
        description="Write cold emails to startup founders that get replies.",
        instructions=[
            "Subject: specific to their product. Never generic.",
            "Body: 100-140 words MAX. No fluff.",
            "Tone: genuine, peer-to-peer, not salesy",
            "CTA: 15 min call or async reply",
            "Return ONLY raw JSON, no markdown.",
            "Format: {subject:string, body:string, ps:string}",
        ],
    )
    try:
        r = await agent.arun(f"""Write cold email:
FROM: {settings.your_name}
TO: {founder.get('name','Founder')}, {founder.get('role','CEO')} @ {startup.get('name')}
ABOUT: {startup.get('description','')[:200]}
GAP: {g.get('best_pitch','')}
HOOK: {g.get('hook_line','')}
SKILLS: {settings.your_skills}
Return JSON only.""")
        return _parse_obj(r.content if hasattr(r, "content") else str(r))
    except:
        return {"subject": f"Quick idea for {startup.get('name','')}", "body": f"Hi {founder.get('name','')},\n\n{g.get('best_pitch','I can help with AI.')}\n\nOpen to a quick call?\n\nBest,\n{settings.your_name}", "ps": ""}


# ── Send Window ────────────────────────────────────────────────────────────────

async def calculate_send_window(founder: dict, startup: dict) -> dict:
    tz_str = founder.get("timezone") or "UTC"
    try: tz = ZoneInfo(tz_str)
    except: tz = ZoneInfo("UTC")

    now = datetime.now(timezone.utc)
    hours_since = 999
    try:
        ann = startup.get("announced_at","")
        if ann:
            hours_since = (now - datetime.fromisoformat(ann.replace("Z","+00:00"))).total_seconds() / 3600
    except: pass

    urgency = hours_since < 48
    best_hour = 10 if "Web3" in startup.get("category","") or "Crypto" in startup.get("category","") else 9
    today = now.astimezone(tz)
    days_add = 0
    wd = today.weekday()
    if wd == 4: days_add = 4
    elif wd == 5: days_add = 3
    elif wd == 6: days_add = 2
    elif wd == 0 and today.hour >= best_hour: days_add = 1
    if urgency and days_add > 1: days_add = 0 if today.hour < best_hour else 1

    best_local = (today + timedelta(days=days_add)).replace(hour=best_hour, minute=0, second=0, microsecond=0)
    best_utc = best_local.astimezone(timezone.utc)

    try:
        from agno.agent import Agent
        model, _ = await _get_model()
        agent = Agent(model=model, description="Email timing advisor. One sentence answers only.")
        r = await agent.arun(f"One sentence (max 20 words): why send email to {founder.get('name','founder')} at {startup.get('name')} on {best_local.strftime('%A %I:%M %p')}? Category: {startup.get('category')}. Urgent: {urgency}.")
        reason = (r.content if hasattr(r,"content") else str(r)).strip().strip('"')
    except:
        reason = "Funding window open — reach out fast." if urgency else "Mid-week morning maximises founder reply rate."

    return {
        "best_datetime": best_utc.isoformat(),
        "urgency_flag": int(urgency),
        "reason": reason,
        "day_of_week": best_local.strftime("%A"),
        "local_time": best_local.strftime("%I:%M %p"),
        "founder_tz": tz_str,
    }


# ── Model switching ────────────────────────────────────────────────────────────

async def switch_model(provider: str, model_name: str) -> dict:
    await set_setting("active_model_provider", provider)
    await set_setting("active_model_name", model_name)
    await log_agent(f"Model switched → {provider}/{model_name}", "settings")
    return {"provider": provider, "model": model_name}


async def get_active_model() -> tuple[str, str]:
    return (
        await get_setting("active_model_provider", settings.default_model_provider),
        await get_setting("active_model_name", settings.default_model_name),
    )


# ── Jobs helper ───────────────────────────────────────────────────────────────

async def _save_jobs(jobs: list[dict]):
    """Save Web3 job listings to DB for Telegram digest + dashboard."""
    import json as _json
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS web3_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT,
                company TEXT,
                location TEXT,
                salary TEXT,
                url TEXT UNIQUE,
                tags TEXT,
                posted_at TEXT,
                source TEXT,
                match_score INTEGER DEFAULT 0,
                is_remote INTEGER DEFAULT 1,
                discovered_at TEXT DEFAULT (datetime('now')),
                applied INTEGER DEFAULT 0
            )
        """)
        for job in jobs:
            try:
                await db.execute("""
                    INSERT OR IGNORE INTO web3_jobs
                        (title, company, location, salary, url, tags, posted_at, source, match_score, is_remote)
                    VALUES (?,?,?,?,?,?,?,?,?,?)
                """, (
                    job.get("title",""),
                    job.get("company",""),
                    job.get("location","Remote"),
                    job.get("salary",""),
                    job.get("url",""),
                    _json.dumps(job.get("tags",[])),
                    job.get("posted_at",""),
                    job.get("source",""),
                    job.get("match_score",0),
                    int(job.get("is_remote",True)),
                ))
            except Exception as e:
                logger.debug(f"Job insert error: {e}")
        await db.commit()


# ── Full pipeline ──────────────────────────────────────────────────────────────

async def run_agent_pipeline():
    await set_setting("agent_running", "true")
    await log_agent("🚀 Agno pipeline starting...", "pipeline")
    start = datetime.now(timezone.utc)
    stats = {"discovered":0,"saved":0,"good_fit":0,"drafted":0,"errors":0}
    try:
        # Phase 1a: Structured API sources (zero tokens)
        from sources.orchestrator import run_all_sources
        source_data = await run_all_sources()
        raw      = source_data["startups"]
        jobs     = source_data["jobs"]
        src_stats = source_data["stats"]

        await log_agent(
            f"Sources: HN={src_stats['hackernews']} PH={src_stats['producthunt']} "
            f"GH={src_stats['github']} DeFi={src_stats['defillama']} "
            f"RSS={src_stats['rss']} Jobs={src_stats['jobs']}",
            "discovery"
        )

        # Save jobs to DB for Telegram digest
        if jobs:
            await _save_jobs(jobs)
            await log_agent(f"Saved {len(jobs)} Web3 job listings", "jobs")

        # Phase 1b: Agent Tavily discovery for anything not covered by APIs
        agent_startups = await run_discovery()
        # Merge — deduplicate by name
        existing_names = {s.get("name","").lower() for s in raw}
        for s in agent_startups:
            if s.get("name","").lower() not in existing_names:
                raw.append(s)

        stats["discovered"] = len(raw)

        if not raw:
            await log_agent("No startups found. Check API keys.", "pipeline", "warning")
            await set_setting("agent_running", "false")
            return stats

        for s in raw[:settings.agent_target_startups]:
            try:
                name = s.get("name","?")
                sid = await upsert_startup(s)
                if not sid: continue
                stats["saved"] += 1

                fit = await score_fit(s)
                async with aiosqlite.connect(DB_PATH) as db:
                    await db.execute("UPDATE startups SET score=?,is_good_fit=?,fit_reason=? WHERE id=?",
                        (fit["score"],int(fit["is_good_fit"]),fit["reason"],sid))
                    await db.commit()

                if fit["score"] == "SKIP":
                    await log_agent(f"⏭ {name}: {fit.get('skip_reason','')}", "scorer")
                    continue
                stats["good_fit"] += 1
                await log_agent(f"✅ {name} → {fit['score']}", "scorer")

                research = await research_startup(s)
                if research.get("tech_stack"):
                    s["tech_stack"] = list(set(s.get("tech_stack",[]) + research["tech_stack"]))
                for f in ("github_url","tg_community"):
                    if research.get(f): s[f] = research[f]
                async with aiosqlite.connect(DB_PATH) as db:
                    await db.execute("UPDATE startups SET tech_stack=?,github_url=?,tg_community=? WHERE id=?",
                        (json.dumps(s.get("tech_stack",[])),s.get("github_url"),s.get("tg_community"),sid))
                    await db.commit()

                gaps = await analyze_gaps(s)
                prov = await get_setting("active_model_provider","groq")
                mname = await get_setting("active_model_name","llama")
                async with aiosqlite.connect(DB_PATH) as db:
                    await db.execute("""INSERT OR REPLACE INTO gap_analyses
                        (startup_id,gaps,best_pitch,urgency,angle,hook_line,model_used) VALUES (?,?,?,?,?,?,?)""",
                        (sid,json.dumps(gaps.get("gaps",[])),gaps.get("best_pitch",""),gaps.get("urgency",""),
                         gaps.get("angle","cold_email"),gaps.get("hook_line",""),f"{prov}/{mname}"))
                    await db.commit()

                founders = research.get("founders",[])
                if not founders:
                    fns = s.get("founder_names",[])
                    founders = [{"name":n,"role":"Founder"} for n in fns[:2]] if fns else [{"name":"Founder","role":"CEO"}]

                for fd in founders[:2]:
                    fid = await upsert_founder(sid, fd)
                    if not fid: continue
                    edraft = await draft_email(s, fd, gaps)
                    async with aiosqlite.connect(DB_PATH) as db:
                        await db.execute(
                            "INSERT INTO email_drafts (startup_id,founder_id,subject,body,ps,model_used) VALUES (?,?,?,?,?,?)",
                            (sid,fid,edraft["subject"],edraft["body"],edraft.get("ps",""),f"{prov}/{mname}"))
                        await db.commit()
                    stats["drafted"] += 1

                    win = await calculate_send_window(fd, s)
                    async with aiosqlite.connect(DB_PATH) as db:
                        await db.execute("""INSERT OR REPLACE INTO send_windows
                            (founder_id,best_datetime,urgency_flag,reason,day_of_week,local_time,founder_tz)
                            VALUES (?,?,?,?,?,?,?)""",
                            (fid,win["best_datetime"],win["urgency_flag"],win["reason"],
                             win["day_of_week"],win["local_time"],win["founder_tz"]))
                        await db.commit()

                    await log_agent(f"📧 {name} → {fd.get('name','Founder')} | {win['day_of_week']} {win['local_time']}", "drafter")

            except Exception as e:
                stats["errors"] += 1
                await log_agent(f"⚠ {s.get('name','?')}: {str(e)[:100]}", "pipeline", "error")

        elapsed = (datetime.now(timezone.utc) - start).seconds
        await log_agent(f"✅ {elapsed}s | Found:{stats['discovered']} Fit:{stats['good_fit']} Drafted:{stats['drafted']} Errors:{stats['errors']}", "pipeline")
        await set_setting("last_agent_run", datetime.now(timezone.utc).isoformat())
        await set_setting("agent_running","false")
        return stats

    except Exception as e:
        await log_agent(f"Crashed: {str(e)[:200]}", "pipeline", "error")
        await set_setting("agent_running","false")
        raise
