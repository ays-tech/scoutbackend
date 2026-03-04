"""
StartScout — Agentic Startup Intelligence Backend
FastAPI + APScheduler + 9 scrapers + Multi-model AI + Telegram bot
"""

import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from database import init_db
from api.routes import router
from services.scheduler import start_scheduler, stop_scheduler
from services.telegram_bot import start_bot, stop_bot
from config import settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s"
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("🚀 StartScout backend starting...")
    await init_db()
    await start_scheduler()
    await start_bot()
    logger.info("✅ All systems ready")
    yield
    logger.info("🛑 Shutting down...")
    await stop_bot()
    await stop_scheduler()


app = FastAPI(
    title="StartScout API",
    description="Agentic startup intelligence & outreach engine",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_url, "http://localhost:3000", "http://localhost:3001"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router, prefix="/api")


@app.get("/health")
async def health():
    return {"status": "ok", "service": "startscout", "version": "1.0.0"}
