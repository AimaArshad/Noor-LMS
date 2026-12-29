"""Application configuration loaded from environment variables / ``.env``."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from limits import parse as parse_rate_limit
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Strongly-typed application settings.

    Values are read from process environment variables first, then from the
    ``.env`` file in the current working directory.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # ---- Core ----
    PROJECT_NAME: str = "EduConnect"
    VERSION: str = "0.1.0"
    ENVIRONMENT: Literal["development", "staging", "production", "test"] = "development"
    DEBUG: bool = False
    API_V1_PREFIX: str = "/api/v1"

    # ---- Database ----
    DATABASE_URL: str

    # ---- JWT ----
    JWT_SECRET: str = Field(min_length=32)
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=15, gt=0)
    REFRESH_TOKEN_EXPIRE_DAYS: int = Field(default=7, gt=0)

    # ---- Storage ----
    STORAGE_DIR: Path = Path("./storage")
    MAX_UPLOAD_SIZE_MB: int = Field(default=25, gt=0)

    # ---- CORS ----
    CORS_ORIGINS: Annotated[list[str], NoDecode] = ["http://localhost:5173"]

    # ---- Redis / rate limiting ----
    REDIS_URL: str = "redis://localhost:6379/0"
    RATE_LIMIT_DEFAULT: str = "120/minute"
    RATE_LIMIT_STORAGE_URI: str = "memory://"

    # ---- Logging ----
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    #: auto = JSON in production/staging, readable text elsewhere
    LOG_FORMAT: Literal["auto", "json", "text"] = "auto"

    # ---- TTS (Text-to-Speech) ----
    #: Provider selection: auto tries piper → espeak; "piper"/"local" force one.
    TTS_PROVIDER: Literal["auto", "piper", "local"] = "auto"
    #: Directory containing Piper .onnx + .onnx.json voice model files.
    PIPER_VOICES_DIR: Path = Path("./voices")
    #: Default Piper voice (file stem, e.g. "en_US-lessac-medium").
    PIPER_DEFAULT_VOICE: str = "en_US-lessac-medium"
    #: Offline Urdu voice (Matcha + Vocos ONNX). Text in Urdu script is spoken with it,
    #: English runs in the same sentence keep the Piper voice. Download once with
    #: `python -m app.ai.download_urdu_voice`.
    URDU_TTS_ENABLED: bool = True
    URDU_TTS_DIR: Path = Path("./voices/urdu")
    #: Speaking pace of the Urdu voice: 1.0 = as trained, higher = slower.
    URDU_TTS_LENGTH_SCALE: float = Field(default=1.0, ge=0.5, le=2.0)
    #: Disk cache directory for synthesised audio (must NOT be under STORAGE_DIR).
    TTS_CACHE_DIR: Path = Path("./tts_cache")
    #: Per-IP rate limit for POST /accessibility/tts (slowapi syntax).
    TTS_RATE_LIMIT: str = "20/minute"

    # ---- Celery ----
    #: Broker URL for Celery (defaults to the same Redis instance as REDIS_URL).
    CELERY_BROKER_URL: str = "redis://localhost:6379/2"

    # ---- Audiobook ----
    #: Minimum segment size in characters (soft lower bound for packing).
    AUDIOBOOK_SEGMENT_MIN_CHARS: int = Field(default=800, gt=0)
    #: Maximum segment size in characters (hard upper bound).
    AUDIOBOOK_SEGMENT_MAX_CHARS: int = Field(default=1500, gt=0)
    #: Number of concurrent synthesis workers in the Celery worker process.
    AUDIOBOOK_BUILD_CONCURRENCY: int = Field(default=2, gt=0)
    #: Directory where the worker writes synthesised audiobook segment MP3s.
    AUDIOBOOK_AUDIO_DIR: Path = Path("./storage/audiobooks")

    # ---- Voice / Whisper (Speech-to-Text) ----
    #: faster-whisper model name (e.g. "base.en", "small.en", "medium.en").
    WHISPER_MODEL: str = "base.en"
    #: Directory where faster-whisper caches downloaded model files.
    WHISPER_CACHE_DIR: Path = Path("./whisper_cache")

    # ---- LLM (summaries + study Q&A) ----
    #: Providers are tried in this order; ones without an API key are skipped.
    #: Values: groq, gemini, deepseek, ollama.
    LLM_SUMMARY_PROVIDERS: str = "gemini,groq,deepseek,ollama"
    LLM_CHAT_PROVIDERS: str = "groq,gemini,deepseek,ollama"
    LLM_TIMEOUT_SECONDS: float = Field(default=240.0, gt=0)
    #: Estimated tokens one user may spend per day (Redis counter; 0 = unlimited).
    LLM_DAILY_TOKEN_BUDGET: int = Field(default=300_000, ge=0)
    #: Tokens all users together may spend per calendar month (Redis counter).
    LLM_MONTHLY_TOKEN_LIMIT: int = Field(default=500_000, ge=1)
    #: Optional per-user monthly limit (empty / unset = off).
    LLM_USER_MONTHLY_TOKEN_LIMIT: int | None = Field(default=None, ge=1)
    #: Per-IP limit for the /study endpoints that call an LLM.
    STUDY_RATE_LIMIT: str = "20/minute"

    #: Groq (free tier, very fast) — https://console.groq.com/keys
    GROQ_API_KEY: str = ""
    GROQ_MODEL: str = "openai/gpt-oss-120b"
    GROQ_BASE_URL: str = "https://api.groq.com/openai/v1"
    #: Google Gemini (free tier, 1M-token context) — https://aistudio.google.com/apikey
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-3.5-flash"
    GEMINI_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta"
    #: DeepSeek (OpenAI-compatible). Point DEEPSEEK_BASE_URL at OpenRouter
    #: (https://openrouter.ai/api/v1, model "deepseek/deepseek-chat-v3-0324:free") for free use.
    DEEPSEEK_API_KEY: str = ""
    DEEPSEEK_MODEL: str = "deepseek-chat"
    DEEPSEEK_BASE_URL: str = "https://api.deepseek.com/v1"
    #: Local Ollama (no key; used only when OLLAMA_ENABLED is true).
    OLLAMA_ENABLED: bool = False
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "qwen3-vl:4b"
    OLLAMA_NUM_CTX: int = Field(default=8192, gt=0)
    #: Optional 768-dim embedding model (e.g. "nomic-embed-text"); empty = keyword search only.
    OLLAMA_EMBED_MODEL: str = ""
    # ---- AI: local models served by Ollama (handwriting OCR + voice Q&A) ----
    #: Vision model that reads handwritten/scanned pages and describes images.
    OCR_MODEL: str = "qwen3-vl:4b-instruct"
    #: Model that answers questions; the same warm model as OCR by default (saves RAM).
    QA_MODEL: str = "qwen3-vl:4b-instruct"
    #: How long Ollama keeps a model loaded: -1 = always (no reload delay), or e.g. "30m".
    OLLAMA_KEEP_ALIVE: str = "-1"
    #: CPU threads Ollama uses per request; 0 = Ollama's own choice. Try the number of
    #: physical cores (see app.ai.ocr_benchmark). Sent on every call, so the model is never reloaded.
    OLLAMA_NUM_THREAD: int = Field(default=0, ge=0, le=64)
    #: Request timeout; page OCR on a CPU can take a minute or more.
    OLLAMA_TIMEOUT_SECONDS: float = Field(default=300.0, gt=0)
    #: Page images are shrunk so the longest side is at most this many pixels before OCR.
    #: Smaller = faster on a CPU; 1280 keeps phone photos of handwriting readable.
    OCR_MAX_IMAGE_SIDE: int = Field(default=1280, ge=512, le=4096)
    #: Safety cap on pages read per upload (handwritten notes are usually short).
    OCR_MAX_PAGES: int = Field(default=60, gt=0)
    #: Embedding model for the voice Q&A search index (ONNX on CPU, MIT licence).
    EMBEDDING_MODEL: str = "intfloat/multilingual-e5-small"
    EMBEDDING_THREADS: int = Field(default=2, ge=1, le=32)
    # Load the vision model when the Celery worker starts, so the first upload is not slowed by loading
    OCR_WARM_UP_ON_START: bool = True
    # Most tokens the model may write for one page. A dense page needs well under
    # 1500; the cap stops a page that starts repeating itself from running for 30 min.
    # Printed Urdu pages are read with Tesseract (much more accurate on Urdu than
    # the vision model); other pages are unaffected. Needs the tesseract packages.
    URDU_OCR_ENABLED: bool = True
    OCR_MAX_TOKENS: int = Field(default=2500, ge=256, le=8000)

    # ---- Per-IP limits for /auth/* (slowapi syntax, e.g. "10/minute") ----
    AUTH_RATE_LIMIT_REGISTER: str = "5/minute"
    AUTH_RATE_LIMIT_LOGIN: str = "10/minute"
    AUTH_RATE_LIMIT_REFRESH: str = "30/minute"
    AUTH_RATE_LIMIT_LOGOUT: str = "30/minute"
    AUTH_RATE_LIMIT_ME: str = "60/minute"

    # ------------------------------------------------------------------ #
    # Validators
    # ------------------------------------------------------------------ #
    @field_validator(
        "RATE_LIMIT_DEFAULT",
        "AUTH_RATE_LIMIT_REGISTER",
        "AUTH_RATE_LIMIT_LOGIN",
        "AUTH_RATE_LIMIT_REFRESH",
        "AUTH_RATE_LIMIT_LOGOUT",
        "AUTH_RATE_LIMIT_ME",
        "TTS_RATE_LIMIT",
        "STUDY_RATE_LIMIT",
    )
    @classmethod
    def _validate_rate_limit(cls, value: str) -> str:
        """Fail at startup (not on the first request) when a limit string is malformed."""
        try:
            parse_rate_limit(value)
        except ValueError as exc:
            raise ValueError(f"Invalid rate limit {value!r}; use e.g. '10/minute'") from exc
        return value

    @field_validator("LLM_USER_MONTHLY_TOKEN_LIMIT", mode="before")
    @classmethod
    def _empty_is_off(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("DATABASE_URL")
    @classmethod
    def _validate_database_url(cls, value: str) -> str:
        """Ensure the async asyncpg driver is used."""
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError("DATABASE_URL must start with 'postgresql+asyncpg://'")
        return value

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: Any) -> Any:
        """Accept a comma-separated string or a JSON array."""
        if isinstance(value, str):
            value = value.strip()
            if value.startswith("["):
                value = json.loads(value)
            else:
                value = [origin.strip() for origin in value.split(",") if origin.strip()]
        if isinstance(value, list) and "*" in value:
            raise ValueError("Wildcard CORS origin is not allowed when credentials are enabled")
        return value

    @model_validator(mode="after")
    def _validate_production_secrets(self) -> "Settings":
        """Refuse to boot in production with a placeholder JWT secret."""
        if self.ENVIRONMENT == "production" and "change-me" in self.JWT_SECRET.lower():
            raise ValueError("JWT_SECRET must be changed in production")
        return self

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @property
    def is_production(self) -> bool:
        """Return ``True`` when running in production."""
        return self.ENVIRONMENT == "production"

    @property
    def max_upload_size_bytes(self) -> int:
        """Maximum upload size in bytes."""
        return self.MAX_UPLOAD_SIZE_MB * 1024 * 1024

    @property
    def json_logs(self) -> bool:
        """JSON log lines in production/staging (or when forced)."""
        if self.LOG_FORMAT == "auto":
            return self.ENVIRONMENT in ("production", "staging")
        return self.LOG_FORMAT == "json"


@lru_cache
def get_settings() -> Settings:
    """Return a cached :class:`Settings` instance (use as a FastAPI dependency)."""
    return Settings()  # type: ignore[call-arg]


settings: Settings = get_settings()