"""
Telegram conversational agent.
No hardcoded commands — the AI understands everything you say naturally.
"""

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Optional

from telegram import Update, Bot
from telegram.ext import Application, MessageHandler, filters, ContextTypes
from telegram.constants import ParseMode

from config import settings
from database import (
    get_startups, get_startup_detail, get_analytics,
    log_agent, get_setting
)
from services.agent import switch_model, get_active_model
from services.agent import run_agent_pipeline, draft_email, analyze_gaps
import aiosqlite
from pathlib import Path

logger = logging.getLogger(__name__)
DB_PATH = Path(settings.database_path)

# Conversation history per chat (in-memory, session-based)
_conversations: dict[int, list[dict]] = {}

SYSTEM_PROMPT = """You are StartScout, an agentic startup intelligence assistant running in Telegram.

Your user is a developer ({name}) who finds newly launched/funded startups and reaches out to offer:
{skills}

You have access to a database of discovered startups. When the user asks you something, you:
1. Understand their intent naturally (no hardcoded commands)
2. Use the provided context/data to answer
3. Format responses clearly for Telegram (use bold, emojis, line breaks)
4. Be concise and action-oriented

You can:
- Show startup details, funding news, gap analyses
- Show/regenerate email drafts
- Switch AI models
- Save leads, skip startups
- Set send reminders
- Run the agent
- Show analytics
- Answer "what should I work on today?"

Always be helpful, direct, and specific. You know the user wants to close deals fast.
""".format(name=settings.your_name, skills=settings.your_skills)


def get_history(chat_id: int) -> list:
    if chat_id not in _conversations:
        _conversations[chat_id] = []
    return _conversations[chat_id]


def add_to_history(chat_id: int, role: str, content: str):
    history = get_history(chat_id)
    history.append({"role": role, "content": content})
    # Keep last 20 messages
    if len(history) > 20:
        _conversations[chat_id] = history[-20:]


async def get_context_data() -> str:
    """Pull relevant data from DB to inject into AI context."""
    try:
        startups = await get_startups(limit=10, only_fit=True)
        analytics = await get_analytics()

        # Recent HIGH score startups
        high = [s for s in startups if s.get("score") == "HIGH"][:5]

        startup_summary = []
        for i, s in enumerate(high, 1):
            startup_summary.append(
                f"{i}. {s['name']} | {s.get('category','')} | {s.get('funding','')} | "
                f"Score: {s['score']} | Drafts: {s.get('draft_count',0)}"
            )

        context = f"""
CURRENT DATA SNAPSHOT:
- Total startups in DB: {analytics['total_startups']}
- HIGH fit opportunities: {analytics['high_fit']}
- Emails drafted today: {analytics['total_drafts']}
- Sent: {analytics['sent']} | Replied: {analytics['replied']} | Reply rate: {analytics['reply_rate']}%
- Saved leads: {analytics['saved_leads']}

TOP HIGH-PRIORITY STARTUPS RIGHT NOW:
{chr(10).join(startup_summary) if startup_summary else 'None yet — run the agent first'}

Last agent run: {await get_setting('last_agent_run', 'Never')}
Active model: {'/'.join(await get_active_model())}
"""
        return context
    except Exception as e:
        return f"Context unavailable: {e}"


async def handle_intent(chat_id: int, user_message: str) -> str:
    """
    Core NLU handler. Understands intent and returns appropriate response.
    """
    history = get_history(chat_id)
    context = await get_context_data()

    # Build the message with context injected
    context_message = f"""
USER MESSAGE: {user_message}

LIVE CONTEXT:
{context}

Based on the user's message, determine their intent and respond helpfully.
If they want to see startups/emails/data, include it from the context.
If they want to switch models, confirm and do it.
If they want to run the agent, confirm you're triggering it.
If they ask "what should I work on?", give them a prioritized action plan.
Format response for Telegram: use *bold*, emojis, line breaks. Keep it readable on mobile.
"""

    messages = history + [{"role": "user", "content": context_message}]
    provider, model = await get_active_model()

    # Check for model switch intent first
    switch_keywords = ["switch to", "use ", "change model", "try ", "switch model"]
    if any(kw in user_message.lower() for kw in switch_keywords):
        return await handle_model_switch(user_message)

    # Check for agent run intent
    run_keywords = ["run agent", "scan now", "check for", "find new", "start scan", "trigger"]
    if any(kw in user_message.lower() for kw in run_keywords):
        asyncio.create_task(run_agent_pipeline())
        return "🤖 Agent pipeline triggered! I'll scan all 9 sources and get back to you.\nThis usually takes 2-3 minutes. I'll send you a summary when done."

    from agno.agent import Agent
    from services.agent import _get_model
    agno_model, _ = await _get_model()
    tg_agent = Agent(model=agno_model, description='StartScout Telegram assistant.', show_tool_calls=False, markdown=False)
    full_prompt = SYSTEM_PROMPT + chr(10) + chr(10)
    for m in messages[-6:]:
        full_prompt += m["role"].upper() + ": " + m["content"] + chr(10)
    r = tg_agent.run(full_prompt)
    response = r.content if hasattr(r, "content") else str(r)
    return response


async def handle_model_switch(message: str) -> str:
    """Detect and execute model switch from natural language."""
    msg = message.lower()
    model_map = {
        "gpt-4o-mini": ("openai", "gpt-4o-mini"),
        "gpt-4o": ("openai", "gpt-4o"),
        "gpt4": ("openai", "gpt-4o"),
        "llama": ("groq", "llama-3.3-70b-versatile"),
        "llama 70b": ("groq", "llama-3.3-70b-versatile"),
        "llama 8b": ("groq", "llama-3.1-8b-instant"),
        "mixtral": ("groq", "mixtral-8x7b-32768"),
        "mistral": ("openrouter", "mistralai/mistral-7b-instruct:free"),
        "ollama": ("ollama", "llama3"),
        "local": ("ollama", "llama3"),
        "openrouter": ("openrouter", "meta-llama/llama-3.1-70b-instruct:free"),
    }
    for keyword, (provider, model) in model_map.items():
        if keyword in msg:
            await switch_model(provider, model)
            return f"✅ Switched to *{provider}/{model}*\nAll future responses will use this model."

    current_p, current_m = await get_active_model()
    return f"I'm not sure which model you want. I'm currently using *{current_p}/{current_m}*.\n\nAvailable: gpt-4o, gpt-4o-mini, llama (70b or 8b), mixtral, mistral, ollama/local"


async def send_daily_digest(bot: Bot):
    """Send the daily digest to the user."""
    if not settings.telegram_chat_id:
        logger.warning("TELEGRAM_CHAT_ID not set — skipping digest")
        return

    chat_id = int(settings.telegram_chat_id)
    await log_agent("Preparing daily Telegram digest...", "telegram")

    try:
        startups = await get_startups(limit=30, only_fit=True)
        analytics = await get_analytics()

        high   = [s for s in startups if s.get("score") == "HIGH"]
        medium = [s for s in startups if s.get("score") == "MEDIUM"]

        today = datetime.now(timezone.utc).strftime("%A %b %d")
        header = (
            f"🎯 *STARTSCOUT DAILY BRIEF — {today}*\n\n"
            f"📊 Pipeline: *{analytics['total_startups']}* startups found\n"
            f"✅ Good fit: *{analytics['high_fit']}* HIGH priority\n"
            f"📧 Drafted: *{analytics['total_drafts']}* emails ready\n"
            f"━━━━━━━━━━━━━━━━━━━━\n\n"
        )
        await bot.send_message(chat_id=chat_id, text=header, parse_mode=ParseMode.MARKDOWN)

        # Send top 5 HIGH priority
        for i, s in enumerate(high[:5], 1):
            detail = await get_startup_detail(s["id"])
            send_windows = detail.get("send_windows", [])
            window_str = ""
            if send_windows:
                w = send_windows[0]
                urgent = "⚡ URGENT — " if w.get("urgency_flag") else ""
                window_str = f"\n⏰ Send: {urgent}{w.get('day_of_week','')} {w.get('local_time','')} ({w.get('founder_tz','UTC')})"

            founders = detail.get("founders", [])
            founder_str = ""
            if founders:
                f0 = founders[0]
                email_str = f"✉️ {f0['email']}" if f0.get("email") else "📭 Email: find manually"
                founder_str = f"\n👤 {f0['name']} ({f0['role']}) — {email_str}"

            gap = detail.get("gap_analysis", {})
            pitch = gap.get("best_pitch","") if gap else ""

            msg = (
                f"*{i}. ⚡ {s['name']}* — {s.get('category','')}\n"
                f"💰 {s.get('funding','')} {s.get('stage','')}\n"
                f"📝 {s.get('tagline','')[:100]}"
                f"{founder_str}"
                f"\n🎯 _{pitch}_"
                f"{window_str}\n"
            )
            await bot.send_message(chat_id=chat_id, text=msg, parse_mode=ParseMode.MARKDOWN)
            await asyncio.sleep(0.3)  # rate limit

        footer = (
            f"\n━━━━━━━━━━━━━━━━━━━━\n"
            f"*+{len(medium)} MEDIUM priority* startups also ready.\n\n"
            f"💬 Just tell me what you need:\n"
            f'_"Show me the NeuralPay email"_\n'
            f'_"Who raised money today?"_\n'
            f'_"What should I work on first?"_\n'
            f'_"Switch to GPT-4o and redraft #2"_'
        )
        await bot.send_message(chat_id=chat_id, text=footer, parse_mode=ParseMode.MARKDOWN)
        await log_agent(f"Daily digest sent: {len(high)} HIGH, {len(medium)} MEDIUM", "telegram")

    except Exception as e:
        logger.error(f"Digest send error: {e}")
        await log_agent(f"Digest send failed: {e}", "telegram", "error")


async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle all incoming Telegram messages."""
    if not update.message or not update.message.text:
        return

    chat_id = update.message.chat_id
    user_text = update.message.text.strip()

    # Only respond to authorized user
    if settings.telegram_chat_id and str(chat_id) != settings.telegram_chat_id:
        await update.message.reply_text("⛔ Unauthorized")
        return

    await context.bot.send_chat_action(chat_id=chat_id, action="typing")

    try:
        add_to_history(chat_id, "user", user_text)
        response = await handle_intent(chat_id, user_text)
        add_to_history(chat_id, "assistant", response)
        # Split long messages
        if len(response) > 4096:
            for chunk in [response[i:i+4096] for i in range(0, len(response), 4096)]:
                await update.message.reply_text(chunk, parse_mode=ParseMode.MARKDOWN)
        else:
            await update.message.reply_text(response, parse_mode=ParseMode.MARKDOWN)
    except Exception as e:
        logger.error(f"Message handler error: {e}")
        await update.message.reply_text(f"⚠️ Something went wrong: {str(e)[:200]}")


# ── Bot lifecycle ─────────────────────────────────────────────────────────────

_app: Optional[Application] = None


async def start_bot():
    global _app
    if not settings.telegram_bot_token:
        logger.warning("TELEGRAM_BOT_TOKEN not set — Telegram bot disabled")
        return

    _app = Application.builder().token(settings.telegram_bot_token).build()
    _app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, message_handler))

    await _app.initialize()
    await _app.start()
    await _app.updater.start_polling(drop_pending_updates=True)
    logger.info("✅ Telegram bot started (polling mode)")


async def stop_bot():
    global _app
    if _app:
        await _app.updater.stop()
        await _app.stop()
        await _app.shutdown()


async def notify(message: str):
    """Send a one-off notification to the user."""
    if not settings.telegram_bot_token or not settings.telegram_chat_id:
        return
    try:
        bot = Bot(token=settings.telegram_bot_token)
        await bot.send_message(
            chat_id=int(settings.telegram_chat_id),
            text=message,
            parse_mode=ParseMode.MARKDOWN
        )
    except Exception as e:
        logger.error(f"Telegram notify error: {e}")
