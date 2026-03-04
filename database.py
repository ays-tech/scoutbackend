"""
Database layer — SQLite via aiosqlite
All tables, migrations, and async CRUD helpers live here.
"""

import aiosqlite
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from config import settings

logger = logging.getLogger(__name__)
DB_PATH = Path(settings.database_path)


# ── Init & Migration ────────────────────────────────────────────────────────

async def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA foreign_keys=ON;

            CREATE TABLE IF NOT EXISTS settings (
                key     TEXT PRIMARY KEY,
                value   TEXT NOT NULL,
                updated_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS startups (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                name            TEXT NOT NULL,
                tagline         TEXT,
                description     TEXT,
                website         TEXT,
                category        TEXT,
                stage           TEXT,
                funding         TEXT,
                funding_amount  REAL,
                tech_stack      TEXT DEFAULT '[]',
                source          TEXT,
                github_url      TEXT,
                tg_community    TEXT,
                twitter_url     TEXT,
                score           TEXT DEFAULT 'MEDIUM',
                fit_reason      TEXT,
                is_good_fit     INTEGER DEFAULT 1,
                discovered_at   TEXT DEFAULT (datetime('now')),
                announced_at    TEXT,
                UNIQUE(name, website)
            );

            CREATE TABLE IF NOT EXISTS founders (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                startup_id  INTEGER REFERENCES startups(id) ON DELETE CASCADE,
                name        TEXT NOT NULL,
                role        TEXT,
                email       TEXT,
                twitter     TEXT,
                linkedin    TEXT,
                bio         TEXT,
                timezone    TEXT,
                location    TEXT
            );

            CREATE TABLE IF NOT EXISTS gap_analyses (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                startup_id  INTEGER REFERENCES startups(id) ON DELETE CASCADE UNIQUE,
                gaps        TEXT DEFAULT '[]',
                best_pitch  TEXT,
                urgency     TEXT,
                angle       TEXT,
                hook_line   TEXT,
                skip_reason TEXT,
                model_used  TEXT,
                created_at  TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS send_windows (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                founder_id      INTEGER REFERENCES founders(id) ON DELETE CASCADE,
                best_datetime   TEXT,
                urgency_flag    INTEGER DEFAULT 0,
                reason          TEXT,
                day_of_week     TEXT,
                local_time      TEXT,
                founder_tz      TEXT,
                created_at      TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS email_drafts (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                startup_id  INTEGER REFERENCES startups(id) ON DELETE CASCADE,
                founder_id  INTEGER REFERENCES founders(id),
                subject     TEXT,
                body        TEXT,
                ps          TEXT,
                model_used  TEXT,
                status      TEXT DEFAULT 'draft',
                sent_at     TEXT,
                replied_at  TEXT,
                created_at  TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS leads (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                startup_id  INTEGER REFERENCES startups(id) ON DELETE CASCADE UNIQUE,
                status      TEXT DEFAULT 'new',
                notes       TEXT,
                saved_at    TEXT DEFAULT (datetime('now')),
                updated_at  TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS agent_logs (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                level       TEXT DEFAULT 'info',
                message     TEXT NOT NULL,
                source      TEXT DEFAULT 'agent',
                meta        TEXT,
                created_at  TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS reminders (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                draft_id    INTEGER REFERENCES email_drafts(id),
                remind_at   TEXT NOT NULL,
                sent        INTEGER DEFAULT 0,
                created_at  TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS analytics_events (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type  TEXT NOT NULL,
                startup_id  INTEGER,
                draft_id    INTEGER,
                meta        TEXT,
                created_at  TEXT DEFAULT (datetime('now'))
            );

            CREATE INDEX IF NOT EXISTS idx_startups_discovered  ON startups(discovered_at DESC);
            CREATE INDEX IF NOT EXISTS idx_startups_score       ON startups(score);
            CREATE INDEX IF NOT EXISTS idx_startups_category    ON startups(category);
            CREATE INDEX IF NOT EXISTS idx_logs_created         ON agent_logs(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_drafts_status        ON email_drafts(status);
            CREATE INDEX IF NOT EXISTS idx_leads_status         ON leads(status);
        """)

        # Seed default settings
        defaults = {
            "active_model_provider": settings.default_model_provider,
            "active_model_name": settings.default_model_name,
            "agent_running": "false",
            "last_agent_run": "",
            "total_startups_found": "0",
            "total_emails_drafted": "0",
        }
        for key, value in defaults.items():
            await db.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, value)
            )
        await db.commit()
    logger.info(f"Database ready at {DB_PATH}")


# ── Generic Helpers ─────────────────────────────────────────────────────────

async def get_setting(key: str, default: Any = None) -> Any:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT value FROM settings WHERE key=?", (key,)) as cur:
            row = await cur.fetchone()
            return row["value"] if row else default


async def set_setting(key: str, value: Any):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?,?,datetime('now'))",
            (key, str(value))
        )
        await db.commit()


async def log_agent(message: str, source: str = "agent", level: str = "info", meta: dict = None):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO agent_logs (level, message, source, meta) VALUES (?,?,?,?)",
            (level, message, source, json.dumps(meta) if meta else None)
        )
        await db.commit()


# ── Startup CRUD ─────────────────────────────────────────────────────────────

async def upsert_startup(data: dict) -> Optional[int]:
    """Insert or ignore duplicate startup. Returns startup_id."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        try:
            cur = await db.execute("""
                INSERT INTO startups
                    (name, tagline, description, website, category, stage,
                     funding, funding_amount, tech_stack, source,
                     github_url, tg_community, twitter_url, announced_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(name, website) DO UPDATE SET
                    tagline=excluded.tagline,
                    description=excluded.description,
                    funding=excluded.funding,
                    funding_amount=excluded.funding_amount,
                    stage=excluded.stage
                """,
                (
                    data.get("name"), data.get("tagline"), data.get("description"),
                    data.get("website",""), data.get("category"), data.get("stage"),
                    data.get("funding"), data.get("funding_amount"),
                    json.dumps(data.get("tech_stack", [])),
                    data.get("source"), data.get("github_url"),
                    data.get("tg_community"), data.get("twitter_url"),
                    data.get("announced_at") or data.get("discovered_at"),
                )
            )
            await db.commit()
            # Get the id (inserted or existing)
            async with db.execute(
                "SELECT id FROM startups WHERE name=? AND website=?",
                (data.get("name"), data.get("website",""))
            ) as c:
                row = await c.fetchone()
                return row["id"] if row else None
        except Exception as e:
            logger.error(f"upsert_startup error: {e}")
            return None


async def upsert_founder(startup_id: int, data: dict) -> Optional[int]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        # Check if founder already exists for this startup
        async with db.execute(
            "SELECT id FROM founders WHERE startup_id=? AND name=?",
            (startup_id, data.get("name",""))
        ) as cur:
            row = await cur.fetchone()
            if row:
                return row["id"]

        cur = await db.execute("""
            INSERT INTO founders (startup_id, name, role, email, twitter, linkedin, bio, timezone, location)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                startup_id, data.get("name"), data.get("role"),
                data.get("email"), data.get("twitter"), data.get("linkedin"),
                data.get("bio"), data.get("timezone"), data.get("location"),
            )
        )
        await db.commit()
        return cur.lastrowid


async def get_startups(
    limit: int = 50,
    offset: int = 0,
    category: str = None,
    score: str = None,
    source: str = None,
    search: str = None,
    only_fit: bool = False,
) -> list:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        conditions = ["1=1"]
        params = []

        if category:
            conditions.append("category = ?"); params.append(category)
        if score:
            conditions.append("score = ?"); params.append(score)
        if source:
            conditions.append("source = ?"); params.append(source)
        if only_fit:
            conditions.append("is_good_fit = 1")
        if search:
            conditions.append("(name LIKE ? OR tagline LIKE ? OR description LIKE ?)")
            params += [f"%{search}%", f"%{search}%", f"%{search}%"]

        where = " AND ".join(conditions)
        params += [limit, offset]

        async with db.execute(f"""
            SELECT s.*, 
                   ga.best_pitch, ga.gaps, ga.hook_line,
                   COUNT(DISTINCT f.id) as founder_count,
                   COUNT(DISTINCT ed.id) as draft_count,
                   l.status as lead_status
            FROM startups s
            LEFT JOIN gap_analyses ga ON ga.startup_id = s.id
            LEFT JOIN founders f ON f.startup_id = s.id
            LEFT JOIN email_drafts ed ON ed.startup_id = s.id
            LEFT JOIN leads l ON l.startup_id = s.id
            WHERE {where}
            GROUP BY s.id
            ORDER BY 
                CASE s.score WHEN 'HIGH' THEN 1 WHEN 'MEDIUM' THEN 2 ELSE 3 END,
                s.discovered_at DESC
            LIMIT ? OFFSET ?
        """, params) as cur:
            rows = await cur.fetchall()
            return [dict(r) for r in rows]


async def get_startup_detail(startup_id: int) -> Optional[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM startups WHERE id=?", (startup_id,)) as cur:
            s = await cur.fetchone()
            if not s:
                return None
        startup = dict(s)
        startup["tech_stack"] = json.loads(startup.get("tech_stack") or "[]")

        async with db.execute("SELECT * FROM founders WHERE startup_id=?", (startup_id,)) as cur:
            startup["founders"] = [dict(r) for r in await cur.fetchall()]

        async with db.execute("SELECT * FROM gap_analyses WHERE startup_id=?", (startup_id,)) as cur:
            row = await cur.fetchone()
            if row:
                ga = dict(row)
                ga["gaps"] = json.loads(ga.get("gaps") or "[]")
                startup["gap_analysis"] = ga

        async with db.execute("""
            SELECT ed.*, f.name as founder_name, f.email as founder_email
            FROM email_drafts ed
            LEFT JOIN founders f ON f.id = ed.founder_id
            WHERE ed.startup_id=?
            ORDER BY ed.created_at DESC
        """, (startup_id,)) as cur:
            startup["drafts"] = [dict(r) for r in await cur.fetchall()]

        async with db.execute("""
            SELECT sw.*, f.name as founder_name
            FROM send_windows sw
            JOIN founders f ON f.id = sw.founder_id
            WHERE f.startup_id=?
        """, (startup_id,)) as cur:
            startup["send_windows"] = [dict(r) for r in await cur.fetchall()]

        async with db.execute("SELECT * FROM leads WHERE startup_id=?", (startup_id,)) as cur:
            row = await cur.fetchone()
            startup["lead"] = dict(row) if row else None

        return startup


async def get_analytics() -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row

        async def scalar(q, p=()):
            async with db.execute(q, p) as c:
                r = await c.fetchone()
                return list(r)[0] if r else 0

        total         = await scalar("SELECT COUNT(*) FROM startups")
        high_fit      = await scalar("SELECT COUNT(*) FROM startups WHERE score='HIGH'")
        total_drafts  = await scalar("SELECT COUNT(*) FROM email_drafts")
        sent          = await scalar("SELECT COUNT(*) FROM email_drafts WHERE status='sent'")
        replied       = await scalar("SELECT COUNT(*) FROM email_drafts WHERE status='replied'")
        saved_leads   = await scalar("SELECT COUNT(*) FROM leads")

        async with db.execute("""
            SELECT category, COUNT(*) as count
            FROM startups GROUP BY category ORDER BY count DESC
        """) as cur:
            by_category = [dict(r) for r in await cur.fetchall()]

        async with db.execute("""
            SELECT source, COUNT(*) as count
            FROM startups GROUP BY source ORDER BY count DESC
        """) as cur:
            by_source = [dict(r) for r in await cur.fetchall()]

        async with db.execute("""
            SELECT DATE(discovered_at) as day, COUNT(*) as count
            FROM startups
            WHERE discovered_at >= datetime('now', '-7 days')
            GROUP BY day ORDER BY day
        """) as cur:
            daily_found = [dict(r) for r in await cur.fetchall()]

        return {
            "total_startups": total,
            "high_fit": high_fit,
            "total_drafts": total_drafts,
            "sent": sent,
            "replied": replied,
            "reply_rate": round(replied / sent * 100, 1) if sent > 0 else 0,
            "saved_leads": saved_leads,
            "by_category": by_category,
            "by_source": by_source,
            "daily_found": daily_found,
        }
