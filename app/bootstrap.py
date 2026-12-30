"""Composition root: the only place that knows how the parts fit together."""

from datetime import datetime
from zoneinfo import ZoneInfo

import anthropic
from psycopg_pool import AsyncConnectionPool

from app.agents.escalation import EscalationAgent
from app.agents.knowledge import KnowledgeAgent
from app.agents.personality import PersonalityAgent
from app.agents.router import RouterAgent
from app.agents.support import CustomerSupportAgent
from app.config import Settings
from app.llm.client import LLM, ModelConfig
from app.orchestrator.service import Orchestrator
from app.rag.retriever import Retriever
from app.tools.handoff import HandoffQueue


def create_anthropic(settings: Settings) -> anthropic.AsyncAnthropic:
    """Fails at startup, with a clear message, rather than on the first customer request."""
    client = anthropic.AsyncAnthropic(
        api_key=settings.anthropic_api_key or None,
        timeout=settings.llm_timeout_s,
        max_retries=settings.llm_max_retries,
    )
    if not (client.api_key or client.auth_token or client.credentials):
        raise RuntimeError("No Claude credentials found. Set ANTHROPIC_API_KEY in .env.")
    return client


def build_orchestrator(
    settings: Settings,
    pool: AsyncConnectionPool,
    embedder,
    client: anthropic.AsyncAnthropic,
    clock=None,
) -> Orchestrator:
    llm = LLM(client, settings.max_tokens, settings.max_agent_turns)
    zone = ZoneInfo(settings.timezone)
    # Agents with a fallback that needs no model get half a step, so there is time left to use it.
    model_timeout_s = settings.step_timeout_s / 2
    return Orchestrator(
        router=RouterAgent(llm, ModelConfig(settings.router_model, settings.router_effort)),
        agents={
            "knowledge": KnowledgeAgent(
                llm,
                ModelConfig(settings.knowledge_model, settings.knowledge_effort),
                Retriever(pool, embedder),
                settings.retrieval_top_k,
                settings.web_search_max_uses,
                model_timeout_s,
            ),
            "customer_support": CustomerSupportAgent(
                llm,
                ModelConfig(settings.support_model, settings.support_effort),
                pool,
                model_timeout_s,
            ),
            "escalation": EscalationAgent(
                llm,
                ModelConfig(settings.escalation_model, settings.escalation_effort),
                HandoffQueue(pool),
                model_timeout_s,
            ),
        },
        personality=PersonalityAgent(
            llm,
            ModelConfig(settings.personality_model, settings.personality_effort),
            model_timeout_s,
        ),
        clock=clock or (lambda: datetime.now(zone)),
        step_timeout_s=settings.step_timeout_s,
    )
