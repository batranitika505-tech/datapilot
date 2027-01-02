from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Optional full database URL (takes precedence over individual DB_* settings)
    DATABASE_URL: str | None = None

    # Individual database credentials
    DB_USER: str | None = None
    DB_PASSWORD: str | None = None
    DB_HOST: str = "localhost"
    DB_PORT: int = Field(default=5432, ge=1, le=65535)
    DB_NAME: str = "datapilot"

    # Connection pool configuration
    DB_POOL_SIZE: int = Field(default=5, ge=1, le=100)
    DB_MAX_OVERFLOW: int = Field(default=10, ge=0, le=100)
    DB_POOL_TIMEOUT: int = Field(default=30, ge=1, le=300)
    DB_POOL_RECYCLE: int = Field(default=1800, ge=60, le=86400)

    # Encryption key for external database credentials (Fernet base64 key)
    DATAPILOT_ENCRYPTION_KEY: str | None = None

    # Maximum CSV upload size in bytes (default 10 MB, configurable up to 500 MB)
    MAX_UPLOAD_SIZE_BYTES: int = Field(default=10 * 1024 * 1024, ge=1024, le=500 * 1024 * 1024)

    # Phase 5 SQL query execution configuration
    QUERY_EXECUTION_DATABASE_URL: str | None = None
    QUERY_MAX_ROWS: int = Field(default=1000, ge=1, le=10000)
    QUERY_MAX_RESULT_BYTES: int = Field(default=1024 * 1024, ge=1024, le=50 * 1024 * 1024)
    QUERY_TIMEOUT_SECONDS: int = Field(default=10, ge=1, le=300)
    QUERY_MAX_SQL_LENGTH: int = Field(default=20000, ge=100, le=100000)
    QUERY_CONNECTION_TIMEOUT_SECONDS: int = Field(default=5, ge=1, le=60)

    # Phase 6 database context retrieval limits
    CONTEXT_MAX_TABLES: int = Field(default=10, ge=1, le=50)
    CONTEXT_MAX_COLUMNS: int = Field(default=50, ge=1, le=500)
    CONTEXT_MAX_RELATIONSHIPS: int = Field(default=20, ge=1, le=100)
    CONTEXT_MAX_JOIN_DEPTH: int = Field(default=3, ge=1, le=6)
    CONTEXT_MAX_RESPONSE_BYTES: int = Field(default=256 * 1024, ge=4096, le=2 * 1024 * 1024)

    # Phase 7 LLM / NL-to-SQL settings (Google Gemini)
    GEMINI_API_KEY: str | None = None
    GEMINI_MODEL: str = "gemini-3.5-flash-lite"
    GEMINI_TIMEOUT_SECONDS: int = Field(default=30, ge=1, le=120)
    GEMINI_MAX_RETRIES: int = Field(default=2, ge=0, le=5)
    GEMINI_MAX_OUTPUT_TOKENS: int = Field(default=4000, ge=256, le=16000)
    NL_SQL_MAX_CORRECTION_ATTEMPTS: int = Field(default=2, ge=0, le=5)
    NL_SQL_MAX_QUESTION_LENGTH: int = Field(default=2000, ge=50, le=10000)

    # Phase 10 Document ingestion, embeddings & RAG settings
    DOCUMENT_MAX_UPLOAD_SIZE_BYTES: int = Field(default=10 * 1024 * 1024, ge=1024, le=500 * 1024 * 1024)
    DOCUMENT_CHUNK_SIZE: int = Field(default=1200, ge=200, le=8000)
    DOCUMENT_CHUNK_OVERLAP: int = Field(default=200, ge=0, le=2000)
    DOCUMENT_MAX_CHUNKS: int = Field(default=500, ge=1, le=5000)
    GEMINI_EMBEDDING_MODEL: str = Field(default="gemini-embedding-2", min_length=1)
    GEMINI_EMBEDDING_DIMENSIONS: int = Field(default=1536, ge=1, le=3072)
    DOCUMENT_EMBEDDING_BATCH_SIZE: int = Field(default=64, ge=1, le=512)
    RAG_DEFAULT_TOP_K: int = Field(default=5, ge=1, le=20)
    RAG_MAX_CONTEXT_CHARS: int = Field(default=12000, ge=1000, le=50000)
    RAG_MIN_RELEVANCE_SCORE: float = Field(default=0.18, ge=0.0, le=1.0)
    RAG_HYBRID_ENABLED: bool = True
    RAG_RERANK_ENABLED: bool = True

    # Phase 13 Python statistical analysis & ML resource limits
    ANALYSIS_MAX_INPUT_ROWS: int = Field(default=10000, ge=10, le=100000)
    ANALYSIS_MAX_INPUT_COLUMNS: int = Field(default=50, ge=1, le=200)
    ANALYSIS_MAX_CORRELATION_COLUMNS: int = Field(default=15, ge=2, le=50)
    ANALYSIS_MAX_HISTOGRAM_BINS: int = Field(default=50, ge=2, le=200)
    ANALYSIS_MAX_EXAMPLES: int = Field(default=20, ge=1, le=100)
    ANALYSIS_MAX_FEATURES: int = Field(default=20, ge=1, le=50)
    ANALYSIS_MAX_RESULT_BYTES: int = Field(default=262144, ge=4096, le=2097152)

    # Phase 16 Authentication, Session & Operational Security settings
    APP_ENV: Literal["development", "test", "production"] = "development"
    AUTH_SESSION_TTL_HOURS: int = Field(default=24, ge=1, le=720)
    AUTH_COOKIE_NAME: str = "datapilot_session"
    AUTH_CSRF_COOKIE_NAME: str = "datapilot_csrf"
    AUTH_COOKIE_SECURE: bool = False
    AUTH_ALLOW_PUBLIC_REGISTRATION: bool = True
    AUTH_RATE_LIMIT_MAX_ATTEMPTS: int = Field(default=20, ge=1, le=1000)
    AUTH_RATE_LIMIT_WINDOW_SECONDS: int = Field(default=60, ge=5, le=3600)
    AUTH_RESET_TOKEN_TTL_MINUTES: int = Field(default=15, ge=5, le=120)
    RATE_LIMIT_BACKEND: Literal["auto", "redis", "memory"] = "auto"
    REDIS_URL: str = "redis://localhost:6379/0"
    REDIS_KEY_PREFIX: str = "datapilot:ratelimit"
    REDIS_CONNECT_TIMEOUT_SECONDS: float = Field(default=2.0, ge=0.1, le=30.0)
    REDIS_SOCKET_TIMEOUT_SECONDS: float = Field(default=2.0, ge=0.1, le=30.0)
    REDIS_MAX_CONNECTIONS: int = Field(default=20, ge=1, le=500)

    # Phase 12 Investigation Lease & Crash Recovery
    INVESTIGATION_LEASE_TTL_SECONDS: int = Field(default=60, ge=5, le=3600)

    # Phase 18 n8n Automation Integration
    AUTOMATION_IDEMPOTENCY_TTL_HOURS: int = Field(default=24, ge=1, le=720)
    AUTOMATION_POLL_TIMEOUT_SECONDS: int = Field(default=120, ge=5, le=1800)
    AUTOMATION_ALLOW_LOCALHOST_WEBHOOKS: bool = False

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    @model_validator(mode="after")
    def validate_database_credentials(self):
        if not self.DATABASE_URL and (not self.DB_USER or not self.DB_PASSWORD):
            raise ValueError(
                "Either DATABASE_URL or both DB_USER and DB_PASSWORD must be configured."
            )
        if not self.GEMINI_EMBEDDING_MODEL or not self.GEMINI_EMBEDDING_MODEL.strip():
            raise ValueError("GEMINI_EMBEDDING_MODEL must not be empty.")
        if self.GEMINI_EMBEDDING_DIMENSIONS != 1536:
            raise ValueError(
                "GEMINI_EMBEDDING_DIMENSIONS must be 1536 to match the pgvector Vector(1536) storage column."
            )
        if self.DOCUMENT_CHUNK_OVERLAP >= self.DOCUMENT_CHUNK_SIZE:
            raise ValueError(
                "DOCUMENT_CHUNK_OVERLAP must be strictly less than DOCUMENT_CHUNK_SIZE."
            )
        if self.APP_ENV == "production" and self.RATE_LIMIT_BACKEND == "memory":
            raise ValueError(
                "RATE_LIMIT_BACKEND='memory' is not permitted when APP_ENV='production'; use Redis."
            )
        effective_rl = (
            "redis"
            if (
                self.RATE_LIMIT_BACKEND == "redis"
                or (self.APP_ENV == "production" and self.RATE_LIMIT_BACKEND == "auto")
            )
            else "memory"
        )
        if effective_rl == "redis":
            url = (self.REDIS_URL or "").strip()
            if not (url.startswith("redis://") or url.startswith("rediss://")):
                raise ValueError(
                    "REDIS_URL must be a valid redis:// or rediss:// URL when Redis rate limiting is enabled."
                )
        return self


settings = Settings()
