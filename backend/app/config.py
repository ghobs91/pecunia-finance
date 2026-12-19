"""Application settings loaded from environment variables (.env in compose)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Deployment
    env: str = "development"
    tz: str = "America/New_York"

    # Database
    database_url: str = "postgresql+psycopg2://pecunia:change_me_dev_only@localhost:5432/pecunia"

    # Secrets
    secret_key: str = "dev-only-insecure-secret-change-me"
    encryption_key: str = ""  # base64 Fernet key; empty = encryption disabled (dev only)

    # HTTP / CORS
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Session cookies
    cookie_secure: bool = False
    session_ttl_hours: int = 24 * 7  # 7 days

    # Login rate limiting
    login_max_attempts: int = 5
    login_window_seconds: int = 900  # 15 minutes

    # Open registration: anonymous users may create their own household.
    # Set false to restrict to invited members only (owner invites).
    allow_open_registration: bool = True

    # Local LLM
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1"
    ollama_timeout: float = 120.0
    llm_mock_mode: bool = False  # deterministic canned responses (tests, no GPU)
    # Qwen3-style models stream a long `reasoning_content` before the answer. The
    # client discards it, so thinking is pure latency here and can starve the
    # answer at max_tokens; disable it unless an operator asks for it.
    llm_enable_thinking: bool = False

    # SimpleFIN connector
    simplefin_base_url: str = "https://beta-bridge.simplefin.org"
    # How far back a first sync (and a sync after a long gap) reaches. The
    # bridge only keeps recent history and caps a request at 90 days.
    simplefin_lookback_days: int = 180

    # Seed / demo
    seed_demo: bool = True
    demo_user_email: str = "demo@pecunia.home"
    demo_user_password: str = "pecunia-demo-password"

    # Jobs
    jobs_enabled: bool = True

    # Short-lived import session files (defaults to the system temp dir).
    import_dir: str = ""

    @property
    def is_production(self) -> bool:
        return self.env.lower() in {"production", "prod"}

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
