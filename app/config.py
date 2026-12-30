from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

Effort = Literal["low", "medium", "high", "xhigh", "max"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://getnet:getnet@localhost:5432/getnet"
    anthropic_api_key: str | None = None

    auth_secret: str | None = None  # signs the tokens that say who is calling
    token_ttl_minutes: int = 60
    rate_limit_per_minute: int = 20  # per customer

    conversation_ttl_hours: int = 24  # without messages; then a new conversation starts
    conversation_retention_days: int = 30  # then it is deleted

    # One model/effort per agent, so cost and latency can be tuned against the evals.
    router_model: str = "claude-opus-5-6"
    router_effort: Effort = "low"
    knowledge_model: str = "claude-opus-5-6"
    knowledge_effort: Effort = "medium"
    support_model: str = "claude-opus-5-6"
    support_effort: Effort = "medium"
    escalation_model: str = "claude-opus-5-6"
    escalation_effort: Effort = "low"
    personality_model: str = "claude-opus-5-6"
    personality_effort: Effort = "low"

    llm_timeout_s: float = 45
    llm_max_retries: int = 1
    max_tokens: int = 8000
    max_agent_turns: int = 6
    # In the recorded evaluation runs the Router took at most 3 s and a whole request 28 s.
    router_timeout_s: float = 20
    step_timeout_s: float = 60
    closing_timeout_s: float = 30  # no step may use it: it opens the ticket and writes the reply
    request_timeout_s: float = 120

    embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    embedding_cache_dir: str = ".cache/models"
    snapshot_path: str = "data/snapshot.jsonl"
    retrieval_top_k: int = 6
    web_search_max_uses: int = 3

    timezone: str = "America/Sao_Paulo"
    max_message_chars: int = 4000

    log_level: str = "INFO"
    otel_exporter_otlp_endpoint: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
