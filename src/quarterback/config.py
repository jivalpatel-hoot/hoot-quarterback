"""Runtime configuration, loaded from the environment and .env. No secrets in code."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

SRC_DIR = Path(__file__).resolve().parents[1]
CONTENT_DIR = SRC_DIR / "content"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True)

    hoot_api_key: str = ""
    hoot_api_base: str = "http://localhost:9999"
    hoot_webhook_secret: str = ""
    synthesia_api_key: str = ""
    synthesia_avatar_id: str = ""
    synthesia_api_base: str = "https://api.synthesia.io/v2"
    anthropic_api_key: str = ""
    database_url: str = "postgresql+psycopg://quarterback:quarterback@localhost:5432/quarterback"

    model: str = Field(default="claude-sonnet-5-5", validation_alias="QB_MODEL")
    safety_model: str = Field(default="claude-opus-5-5", validation_alias="QB_SAFETY_MODEL")
    send_cap_per_week: int = Field(default=4, validation_alias="QB_SEND_CAP_PER_WEEK")
    dry_run: bool = Field(default=False, validation_alias="QB_DRY_RUN")
    run_worker: bool = Field(default=True, validation_alias="QB_RUN_WORKER")
    timer_interval_seconds: int = Field(default=60, validation_alias="QB_TIMER_INTERVAL")
    content_dir: Path = Field(default=CONTENT_DIR, validation_alias="QB_CONTENT_DIR")
    render_cost_per_minute_usd: float | None = Field(
        default=None, validation_alias="QB_RENDER_COST_PER_MINUTE_USD"
    )
    audit_username: str = Field(default="", validation_alias="AUDIT_USERNAME")
    audit_password: str = Field(default="", validation_alias="AUDIT_PASSWORD")
    predictor: str = Field(
        default="agent_sdk",
        validation_alias="QB_PREDICTOR",
        description="agent_sdk (per-patient session) or heuristic (no model calls)",
    )
    refusal_fallbacks: bool = Field(default=True, validation_alias="QB_REFUSAL_FALLBACKS")
    agent_sessions_dir: Path = Field(
        default=Path(".agent_sessions"), validation_alias="QB_AGENT_SESSIONS_DIR"
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
