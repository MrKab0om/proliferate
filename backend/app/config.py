"""
Application configuration, loaded from environment variables / a .env file.
Copy .env.example to .env and adjust values for your machine.
"""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Always resolve .env relative to the project root (two levels above this
# file: backend/app/config.py -> backend -> project root), regardless of
# the working directory the app happens to be started from.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_ENV_FILE = _PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE), env_file_encoding="utf-8", extra="ignore"
    )

    # --- Database -----------------------------------------------------
    # Postgres connection string. Example:
    # postgresql+psycopg2://mtg:mtg@localhost:5432/mtg_manager
    database_url: str = "postgresql+psycopg2://mtg:mtg@localhost:5432/mtg_manager"

    # --- Ollama ---------------------------------------------------------
    # Base URL of your local Ollama server (default install listens here).
    ollama_host: str = "http://localhost:11434"
    # Model tag as it appears in `ollama list`. Adjust to match exactly what
    # you have pulled (e.g. "gemma3:12b", "gemma4:12b", "gemma2:12b").
    ollama_model: str = "gemma4:12b"
    # Seconds to wait for the model to respond before giving up.
    ollama_timeout_seconds: float = 180.0
    # Context window (tokens) explicitly requested on every deck-suggestion
    # chat call. Ollama's per-model default is often only 2048-4096 tokens; a
    # large candidate pool can exceed that and leave no room to generate a
    # response (the model emits a token or two, then stops). We set this
    # explicitly, and scale up toward ``ollama_num_ctx_max`` when the estimated
    # prompt needs it (see deck_ai.plan_suggest_request).
    ollama_num_ctx: int = 8192
    # Safety cap on the dynamically-scaled context window.
    ollama_num_ctx_max: int = 32768
    # Hard cap on how many candidate cards are ever placed into a suggestion
    # prompt, regardless of how many are legal in a large synced database.
    ollama_max_candidates: int = 400

    # --- MTGJSON --------------------------------------------------------
    mtgjson_base_url: str = "https://mtgjson.com/api/v5"
    # If true, the app checks MTGJSON's Meta.json on startup and re-syncs
    # automatically whenever a newer version is published.
    mtgjson_auto_sync: bool = True
    # Minimum hours between automatic sync checks (avoids hammering the
    # server if you restart the app often).
    mtgjson_sync_min_interval_hours: int = 12

    # --- App --------------------------------------------------------------
    app_host: str = "0.0.0.0"
    app_port: int = 8420
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
