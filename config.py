from pydantic_settings import BaseSettings
from typing import Optional


class Settings(BaseSettings):
    # AI Models
    groq_api_key: Optional[str] = None
    openai_api_key: Optional[str] = None
    openrouter_api_key: Optional[str] = None
    perplexity_api_key: Optional[str] = None
    ollama_base_url: str = "http://localhost:11434"
    default_model_provider: str = "groq"
    default_model_name: str = "llama-3.3-70b-versatile"

    # Telegram
    telegram_bot_token: Optional[str] = None
    telegram_chat_id: Optional[str] = None

    # Search & Tools
    tavily_api_key: Optional[str] = None
    hunter_api_key: Optional[str] = None

    # Structured Sources (free APIs — no tokens needed)
    producthunt_token: Optional[str] = None     # producthunt.com/v2/oauth/applications
    github_token: Optional[str] = None          # github.com/settings/tokens (free, 5k req/hr)
    web3career_token: Optional[str] = None      # web3.career/web3-jobs-api (free)

    # App
    database_path: str = "./data/startscout.db"
    frontend_url: str = "http://localhost:3000"
    port: int = 8000
    debug: bool = False

    # Your Profile
    your_name: str = "Founder"
    your_skills: str = "Full-stack development, AI integration, building AI agents and features into products"
    your_timezone: str = "Africa/Lagos"

    # Agent Behavior
    agent_schedule_hours: int = 6
    daily_digest_time: str = "08:00"
    agent_max_tool_calls: int = 40
    agent_target_startups: int = 25

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        extra = "ignore"


settings = Settings()

AVAILABLE_MODELS = [
    {"provider":"groq","id":"llama-3.3-70b-versatile","label":"Llama 3.3 70B","quality":4,"speed":5,"cost":"free","description":"Best free model. Fast, strong reasoning. Default.","requires":"GROQ_API_KEY","supports_tools":True},
    {"provider":"groq","id":"llama-3.1-8b-instant","label":"Llama 3.1 8B","quality":3,"speed":5,"cost":"free","description":"Ultra-fast. Good for quick scoring.","requires":"GROQ_API_KEY","supports_tools":True},
    {"provider":"groq","id":"mixtral-8x7b-32768","label":"Mixtral 8x7B","quality":3,"speed":5,"cost":"free","description":"Long context. Good for reading full pages.","requires":"GROQ_API_KEY","supports_tools":False},
    {"provider":"perplexity","id":"llama-3.1-sonar-large-128k-online","label":"Perplexity Sonar Large","quality":5,"speed":3,"cost":"low","description":"Built-in real-time web. No Tavily needed.","requires":"PERPLEXITY_API_KEY","supports_tools":False,"has_native_web":True},
    {"provider":"perplexity","id":"llama-3.1-sonar-small-128k-online","label":"Perplexity Sonar Small","quality":4,"speed":4,"cost":"low","description":"Faster Perplexity with web search built in.","requires":"PERPLEXITY_API_KEY","supports_tools":False,"has_native_web":True},
    {"provider":"openai","id":"gpt-4o","label":"GPT-4o","quality":5,"speed":3,"cost":"paid","description":"Best email quality and analysis.","requires":"OPENAI_API_KEY","supports_tools":True},
    {"provider":"openai","id":"gpt-4o-mini","label":"GPT-4o Mini","quality":4,"speed":4,"cost":"low","description":"Great quality/cost balance.","requires":"OPENAI_API_KEY","supports_tools":True},
    {"provider":"openrouter","id":"meta-llama/llama-3.1-70b-instruct:free","label":"Llama 3.1 70B (OpenRouter)","quality":4,"speed":3,"cost":"free","description":"Free 70B via OpenRouter.","requires":"OPENROUTER_API_KEY","supports_tools":False},
    {"provider":"openrouter","id":"mistralai/mistral-7b-instruct:free","label":"Mistral 7B (OpenRouter)","quality":3,"speed":4,"cost":"free","description":"Free fallback.","requires":"OPENROUTER_API_KEY","supports_tools":False},
    {"provider":"cerebras","id":"llama-3.3-70b","label":"Llama 3.3 70B (Cerebras)","quality":4,"speed":5,"cost":"free","description":"Free unlimited TPM. Best alternative to Groq free tier.","requires":"CEREBRAS_API_KEY","supports_tools":False},
    {"provider":"cerebras","id":"llama-3.1-8b","label":"Llama 3.1 8B (Cerebras)","quality":3,"speed":5,"cost":"free","description":"Ultra-fast, free, no rate limits.","requires":"CEREBRAS_API_KEY","supports_tools":False},
    {"provider":"ollama","id":"llama3","label":"Llama 3 (Local)","quality":4,"speed":3,"cost":"free","description":"100% local. No API costs.","requires":"OLLAMA_BASE_URL","supports_tools":False},
]

DISCOVERY_SEED_QUERIES = [
    "AI startup launched funding announcement this week",
    "web3 crypto startup seed round raised",
    "new AI developer tool launched ProductHunt",
    "blockchain DeFi protocol launched funding",
    "YC W25 batch startup AI developer tools",
    "new SaaS startup raised pre-seed seed round",
    "AI agent startup founder building launched",
    "web3 startup funding round CoinDesk",
    "new open source AI project GitHub trending",
    "crypto project token launch funding round",
    "LLM AI agent framework startup funding",
    "DeFi protocol new launch TVL",
]
