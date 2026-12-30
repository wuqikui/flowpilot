# 环境变量使用 FLOWPILOT_ 前缀。进程缓存首次加载的配置，变更后需重启。
"""Application configuration loaded from environment variables / .env."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central settings object. All names map to env vars with FLOWPILOT_ prefix."""

    model_config = SettingsConfigDict(
        env_prefix="FLOWPILOT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Application ---
    env: str = "dev"
    log_level: str = "INFO"
    api_prefix: str = "/api/v1"
    # Comma-separated origins allowed to call the API from a browser (R9 web
    # console). "*" only in dev.
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # --- Databases / cache ---
    # 127.0.0.1 on purpose: Docker Desktop (WSL2) port proxies bind IPv4 only,
    # while `localhost` may resolve to ::1 first and fail intermittently.
    mysql_url: str = "mysql+aiomysql://flowpilot:flowpilot@127.0.0.1:3306/flowpilot"
    postgres_url: str = "postgresql+asyncpg://flowpilot:flowpilot@127.0.0.1:5432/flowpilot"
    redis_url: str = "redis://127.0.0.1:6379/0"

    # --- Connection pool tuning ---
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_timeout: int = 10
    db_pool_recycle: int = 1800

    # 视觉问答默认关闭。地址是完整的兼容接口路径，密钥只在服务端使用。
    memory_url: str = ""
    memory_key: str = ""
    memory_model: str = ""
    vision_url: str = ""
    vision_key: str = ""
    vision_model: str = "qwen3-vl-plus"

    # --- Embeddings ---
    # "hashing" = deterministic feature-hashing embedder (offline/tests, no API);
    # "openai"  = any OpenAI-compatible embedding endpoint (production).
    embedding_provider: str = "hashing"
    embedding_dim: int = 1024
    embedding_api_base: str = "https://api.siliconflow.cn/v1"
    embedding_api_key: str = ""
    embedding_model: str = "BAAI/bge-large-zh-v1.5"

    # --- Retrieval / hybrid search ---
    vector_top_k: int = 20
    fts_top_k: int = 20
    final_top_k: int = 5
    rrf_k: int = 60
    # Layered refusal gate (see retriever.retrieve):
    #  - lexical coverage (matched chars / expected chars) >= min_lexical_coverage, OR
    #  - vector-only with cosine >= vector_refusal_threshold.
    # Coverage — not raw match count — separates short focused queries
    # (年假有多少天: one salient term, fully matched) from incidental
    # single-word collisions inside long out-of-domain queries.
    min_lexical_coverage: float = 0.15
    vector_refusal_threshold: float = 0.45
    chunk_size: int = 500
    chunk_overlap: int = 80

    # --- Reranker ---
    # "noop" = keep fusion order; "api" = OpenAI-compatible rerank endpoint (unused in R2 core).
    rerank_provider: str = "noop"

    # --- Chat / conversation ---
    # 仅限单机部署，生产环境需要将此目录放在持久卷上。
    checkpoint_path: str = ".flowpilot/checkpoints.sqlite"
    context_tokens: int = Field(8192, ge=64, le=131072)
    output_reserve_tokens: int = Field(1024, ge=0)
    summary_tokens: int = Field(512, ge=0, le=4096)
    token_encoding: str = "bytes"
    history_window_chars: int = Field(4000, ge=1, le=65536)
    history_max_messages: int = Field(40, ge=1, le=200)

    # --- Semantic cache (Redis) ---
    # Cache retrieval+answer payloads keyed by embedding similarity of the query.
    semantic_cache_enabled: bool = True
    semantic_cache_threshold: float = 0.92
    semantic_cache_ttl_seconds: int = 3600
    semantic_cache_max_entries: int = 500

    # --- Rate limiting (Redis sliding window) ---
    rate_limit_enabled: bool = True
    rate_limit_per_minute: int = 60

    # --- Observability ---
    # "noop"  = in-memory recording tracer (zero deps, default in dev/tests);
    # "langfuse" = self-hosted Langfuse OTel-style tracing (R8).
    observability_provider: str = "noop"
    langfuse_host: str = "http://127.0.0.1:3100"
    langfuse_public_key: str = "pk-lf-flowpilot-demo"
    langfuse_secret_key: str = "sk-lf-flowpilot-demo-0000000000000000"
    tracing_sample_rate: float = 1.0
    metrics_enabled: bool = True


@lru_cache
def get_settings() -> Settings:
    """Cached settings accessor, overridable in tests via get_settings.cache_clear()."""
    return Settings()
