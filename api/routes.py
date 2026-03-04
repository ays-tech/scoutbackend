"""
FastAPI routes — all REST endpoints + SSE live stream.
"""

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Optional, AsyncGenerator

from fastapi import APIRouter, HTTPException, Query, BackgroundTasks
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from config import AVAILABLE_MODELS
from database import (
    init_db, get_startups, get_startup_detail, get_analytics,
    log_agent, get_setting, set_setting
)
from services.agent import switch_model, get_active_model
from services.agent import run_agent_pipeline, draft_email, analyze_gaps
from services.scheduler import get_scheduler_status
import aiosqlite
from pathlib import Path
from config import settings

logger = logging.getLogger(__name__)
router = APIRouter()
DB_PATH = Path(settings.database_path)

# ── Health & Status ───────────────────────────────────────────────────────────

@router.get("/status")
async def get_status():
    await init_db()
    agent_running = await get_setting("agent_running", "false")
    last_run      = await get_setting("last_agent_run", "")
    provider, model = await get_active_model()
    return {
        "agent_running": agent_running == "true",
        "last_run": last_run,
        "active_model": {"provider": provider, "model": model},
        "scheduler": get_scheduler_status(),
    }


# ── Models ────────────────────────────────────────────────────────────────────

@router.get("/models")
async def get_models():
    provider, model = await get_active_model()
    return {
        "active": {"provider": provider, "model": model},
        "available": AVAILABLE_MODELS,
    }


class SwitchModelRequest(BaseModel):
    provider: str
    model: str


@router.post("/models/switch")
async def switch_active_model(req: SwitchModelRequest):
    result = await switch_model(req.provider, req.model)
    await log_agent(f"Model switched to {req.provider}/{req.model}", "settings")
    return result


# ── Startups ──────────────────────────────────────────────────────────────────

@router.get("/startups")
async def list_startups(
    limit: int = Query(50, le=200),
    offset: int = 0,
    category: Optional[str] = None,
    score: Optional[str] = None,
    source: Optional[str] = None,
    search: Optional[str] = None,
    only_fit: bool = False,
):
    await init_db()
    startups = await get_startups(
        limit=limit, offset=offset, category=category,
        score=score, source=source, search=search, only_fit=only_fit
    )
    # Parse tech_stack JSON string
    for s in startups:
        if isinstance(s.get("tech_stack"), str):
            try: s["tech_stack"] = json.loads(s["tech_stack"])
            except: s["tech_stack"] = []
        if isinstance(s.get("gaps"), str):
            try: s["gaps"] = json.loads(s["gaps"])
            except: s["gaps"] = []
    return {"startups": startups, "count": len(startups)}


@router.get("/startups/{startup_id}")
async def get_startup(startup_id: int):
    await init_db()
    detail = await get_startup_detail(startup_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Startup not found")
    if isinstance(detail.get("tech_stack"), str):
        try: detail["tech_stack"] = json.loads(detail["tech_stack"])
        except: detail["tech_stack"] = []
    return detail


@router.post("/startups/{startup_id}/analyze")
async def trigger_analysis(startup_id: int, background_tasks: BackgroundTasks):
    detail = await get_startup_detail(startup_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Not found")

    async def _analyze():
        gaps = await analyze_gaps(detail)
        provider, model = await get_active_model()
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("""
                INSERT OR REPLACE INTO gap_analyses
                    (startup_id, gaps, best_pitch, urgency, angle, hook_line, model_used)
                VALUES (?,?,?,?,?,?,?)
            """, (startup_id, json.dumps(gaps.get("gaps",[])),
                  gaps.get("best_pitch",""), gaps.get("urgency",""),
                  gaps.get("angle",""), gaps.get("hook_line",""),
                  f"{provider}/{model}"))
            await db.commit()
        await log_agent(f"Gap analysis complete for {detail['name']}", "api")

    background_tasks.add_task(_analyze)
    return {"message": "Analysis started"}


# ── Email Drafts ──────────────────────────────────────────────────────────────

class DraftRequest(BaseModel):
    founder_id: int
    regenerate: bool = False
    tone: Optional[str] = None  # casual|formal|technical


@router.post("/startups/{startup_id}/draft")
async def create_draft(startup_id: int, req: DraftRequest):
    detail = await get_startup_detail(startup_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Not found")

    founder = next((f for f in detail.get("founders",[]) if f["id"] == req.founder_id), None)
    if not founder:
        raise HTTPException(status_code=404, detail="Founder not found")

    gap = detail.get("gap_analysis")
    draft = await draft_email(detail, founder, gap)

    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""
            INSERT INTO email_drafts (startup_id, founder_id, subject, body, ps, model_used)
            VALUES (?,?,?,?,?,?)
        """, (startup_id, req.founder_id, draft["subject"], draft["body"],
              draft.get("ps",""), draft.get("model_used","")))
        await db.commit()
        draft_id = cur.lastrowid

    await log_agent(f"Email drafted for startup {startup_id} → founder {req.founder_id}", "api")
    return {"id": draft_id, **draft}


@router.get("/drafts")
async def list_drafts(status: Optional[str] = None, limit: int = 50):
    await init_db()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        q = "SELECT ed.*, s.name as startup_name, f.name as founder_name, f.email as founder_email FROM email_drafts ed LEFT JOIN startups s ON s.id=ed.startup_id LEFT JOIN founders f ON f.id=ed.founder_id"
        params = []
        if status:
            q += " WHERE ed.status=?"; params.append(status)
        q += " ORDER BY ed.created_at DESC LIMIT ?"
        params.append(limit)
        async with db.execute(q, params) as cur:
            rows = await cur.fetchall()
    return {"drafts": [dict(r) for r in rows]}


class UpdateDraftRequest(BaseModel):
    subject: Optional[str] = None
    body: Optional[str] = None
    ps: Optional[str] = None
    status: Optional[str] = None


@router.patch("/drafts/{draft_id}")
async def update_draft(draft_id: int, req: UpdateDraftRequest):
    updates = {k: v for k, v in req.dict().items() if v is not None}
    if not updates:
        raise HTTPException(status_code=400, detail="Nothing to update")
    set_clause = ", ".join(f"{k}=?" for k in updates)
    values = list(updates.values()) + [draft_id]
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(f"UPDATE email_drafts SET {set_clause} WHERE id=?", values)
        await db.commit()
    if req.status == "sent":
        await log_agent(f"Email draft {draft_id} marked as sent", "user")
    return {"updated": draft_id}


# ── Leads ─────────────────────────────────────────────────────────────────────

class SaveLeadRequest(BaseModel):
    startup_id: int
    notes: Optional[str] = None


@router.post("/leads")
async def save_lead(req: SaveLeadRequest):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT OR IGNORE INTO leads (startup_id, notes)
            VALUES (?,?)
        """, (req.startup_id, req.notes))
        await db.commit()
    await log_agent(f"Lead saved: startup {req.startup_id}", "user")
    return {"saved": req.startup_id}


@router.get("/leads")
async def get_leads_list():
    await init_db()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT l.*, s.name, s.tagline, s.category, s.funding, s.score,
                   COUNT(ed.id) as draft_count
            FROM leads l
            JOIN startups s ON s.id = l.startup_id
            LEFT JOIN email_drafts ed ON ed.startup_id = l.startup_id
            GROUP BY l.id
            ORDER BY l.saved_at DESC
        """) as cur:
            rows = await cur.fetchall()
    return {"leads": [dict(r) for r in rows]}


class UpdateLeadRequest(BaseModel):
    status: Optional[str] = None
    notes: Optional[str] = None


@router.patch("/leads/{lead_id}")
async def update_lead(lead_id: int, req: UpdateLeadRequest):
    updates = {k: v for k, v in req.dict().items() if v is not None}
    if not updates:
        raise HTTPException(status_code=400, detail="Nothing to update")
    updates["updated_at"] = datetime.now(timezone.utc).isoformat()
    set_clause = ", ".join(f"{k}=?" for k in updates)
    values = list(updates.values()) + [lead_id]
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(f"UPDATE leads SET {set_clause} WHERE id=?", values)
        await db.commit()
    return {"updated": lead_id}


# ── Analytics ─────────────────────────────────────────────────────────────────

@router.get("/analytics")
async def get_analytics_data():
    await init_db()
    return await get_analytics()


# ── Settings ──────────────────────────────────────────────────────────────────

@router.get("/settings")
async def get_settings_data():
    provider, model = await get_active_model()
    return {
        "active_model_provider": provider,
        "active_model_name": model,
        "agent_schedule_hours": settings.agent_schedule_hours,
        "daily_digest_time": settings.daily_digest_time,
        "your_name": settings.your_name,
        "your_skills": settings.your_skills,
        "your_timezone": settings.your_timezone,
        "telegram_configured": bool(settings.telegram_bot_token),
        "hunter_configured": bool(settings.hunter_api_key),
        "groq_configured": bool(settings.groq_api_key),
        "openai_configured": bool(settings.openai_api_key),
        "openrouter_configured": bool(settings.openrouter_api_key),
    }


# ── Agent ─────────────────────────────────────────────────────────────────────

@router.post("/agent/run")
async def trigger_agent(background_tasks: BackgroundTasks):
    running = await get_setting("agent_running", "false")
    if running == "true":
        return {"message": "Agent already running"}
    background_tasks.add_task(run_agent_pipeline)
    await log_agent("Manual agent run triggered via API", "api")
    return {"message": "Agent pipeline started"}


@router.get("/agent/logs")
async def get_agent_logs(limit: int = 100, level: Optional[str] = None):
    await init_db()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        q = "SELECT * FROM agent_logs"
        params = []
        if level:
            q += " WHERE level=?"; params.append(level)
        q += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        async with db.execute(q, params) as cur:
            rows = await cur.fetchall()
    return {"logs": [dict(r) for r in reversed(rows)]}


@router.get("/agent/stream")
async def stream_logs():
    """SSE endpoint — streams live agent logs to frontend."""
    async def event_generator() -> AsyncGenerator[str, None]:
        last_id = 0
        while True:
            try:
                async with aiosqlite.connect(DB_PATH) as db:
                    db.row_factory = aiosqlite.Row
                    async with db.execute(
                        "SELECT * FROM agent_logs WHERE id > ? ORDER BY id ASC LIMIT 20",
                        (last_id,)
                    ) as cur:
                        rows = await cur.fetchall()
                for row in rows:
                    d = dict(row)
                    last_id = d["id"]
                    yield f"data: {json.dumps(d)}\n\n"
                await asyncio.sleep(1.5)
            except Exception:
                await asyncio.sleep(3)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )
