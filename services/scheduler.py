"""
Scheduler — runs the agent pipeline and daily digest on schedule.
"""

import logging
from datetime import datetime
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from config import settings
from database import log_agent

logger = logging.getLogger(__name__)
_scheduler: AsyncIOScheduler | None = None


async def _run_pipeline_job():
    from services.agent import run_agent_pipeline
    from services.telegram_bot import notify
    try:
        await log_agent("⏰ Scheduled agent run starting...", "scheduler")
        stats = await run_agent_pipeline()
        await notify(
            f"✅ *Scheduled scan complete*\n"
            f"Found: {stats['discovered']} | Fit: {stats['good_fit']} | Drafted: {stats['drafted']}"
        )
    except Exception as e:
        logger.error(f"Scheduled pipeline error: {e}")
        await notify(f"⚠️ Scheduled scan failed: {str(e)[:200]}")


async def _send_digest_job():
    from services.telegram_bot import send_daily_digest
    from telegram import Bot
    if not settings.telegram_bot_token:
        return
    try:
        bot = Bot(token=settings.telegram_bot_token)
        await send_daily_digest(bot)
    except Exception as e:
        logger.error(f"Digest job error: {e}")


async def start_scheduler():
    global _scheduler
    _scheduler = AsyncIOScheduler(timezone=settings.your_timezone)

    # Agent pipeline every N hours
    _scheduler.add_job(
        _run_pipeline_job,
        trigger=IntervalTrigger(hours=settings.agent_schedule_hours),
        id="agent_pipeline",
        name="Agent Pipeline",
        replace_existing=True,
        misfire_grace_time=300,
    )

    # Daily digest at configured time
    hour, minute = settings.daily_digest_time.split(":")
    _scheduler.add_job(
        _send_digest_job,
        trigger=CronTrigger(hour=int(hour), minute=int(minute), timezone=settings.your_timezone),
        id="daily_digest",
        name="Daily Digest",
        replace_existing=True,
    )

    _scheduler.start()
    logger.info(
        f"Scheduler started: pipeline every {settings.agent_schedule_hours}h, "
        f"digest at {settings.daily_digest_time} {settings.your_timezone}"
    )


async def stop_scheduler():
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")


def get_scheduler_status() -> dict:
    if not _scheduler:
        return {"running": False, "jobs": []}
    jobs = []
    for job in _scheduler.get_jobs():
        jobs.append({
            "id": job.id,
            "name": job.name,
            "next_run": job.next_run_time.isoformat() if job.next_run_time else None,
        })
    return {"running": _scheduler.running, "jobs": jobs}
