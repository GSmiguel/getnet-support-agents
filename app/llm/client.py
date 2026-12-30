"""Thin layer over the Anthropic SDK: structured calls and the tool-use loop.

Agents depend on this module only, so retries, refusals, usage accounting and tracing
are handled in one place.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import anthropic
from pydantic import BaseModel, ValidationError

from app.errors import LLMError, LLMRefusal
from app.observability.telemetry import span

logger = logging.getLogger(__name__)

# Models that accept server-side fallbacks when a safety classifier declines.
FALLBACK_MODELS = ("claude-opus-5", "claude-fable-5", "claude-sonnet-5-5", "claude-sonnet-5-6")
FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass(frozen=True)
class ModelConfig:
    model: str
    effort: str


@dataclass
class Tool:
    """A tool the application executes. The handler receives validated arguments."""

    name: str
    description: str
    args: type[BaseModel]
    handler: Callable[[Any], Awaitable[str | list[dict]]]
    final: bool = False  # the run ends once this succeeds: no text is needed after it

    def definition(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": anthropic.transform_schema(self.args),
            "strict": True,
        }


@dataclass
class Source:
    title: str
    url: str


@dataclass
class AgentRun:
    text: str
    sources: list[Source] = field(default_factory=list)
    tool_calls: list[str] = field(default_factory=list)
    excerpts: list[str] = field(default_factory=list)  # passages the model cited
    evidence: list[str] = field(default_factory=list)  # what our tools returned
    pages: list[str] = field(default_factory=list)  # full text of the web pages opened and cited


def _excerpt(citation) -> str:
    """The cited passage, preceded by its title. Fetched pages name the title differently."""
    title = getattr(citation, "title", None) or getattr(citation, "document_title", None)
    return f"{title or ''}: {citation.cited_text}"


def _evidence(block, result: dict) -> list[str]:
    """What a tool call established: its result, and the numbers it was asked for (a period).

    Text the model wrote as an argument is not evidence, nor is an error that repeats it.
    """
    if result.get("is_error"):
        return []
    content = result["content"]
    if not isinstance(content, str):
        content = "\n".join(as_text(c) for c in content)
    return [content, *(str(v) for v in block.input.values() if type(v) is int)]


def _opened_page(block) -> str:
    """The text of a page opened with web_fetch. "" for a page that failed or is not text."""
    if block.type != "web_fetch_tool_result" or block.content.type != "web_fetch_result":
        return ""
    source = block.content.content.source
    return source.data if source.type == "text" else ""


def _cited(page: str, passages: list[str]) -> bool:
    """A citation of an opened page has no URL, only the passage, so the passage is looked up."""
    text = " ".join(page.split())
    return any(p and p in text for p in (" ".join(p.split()) for p in passages))


def as_text(search_result: dict) -> str:
    passages = "\n".join(c["text"] for c in search_result["content"])
    return f"{search_result['title']}\n{passages}"


def _final_text(content: list) -> tuple[str, list[Source]]:
    """Text after the last tool activity, plus the sources it cites."""
    start = 0
    for i, block in enumerate(content):
        if block.type not in ("text", "thinking", "redacted_thinking"):
            start = i + 1
    parts, sources = [], {}
    for block in content[start:]:
        if block.type != "text":
            continue
        parts.append(block.text)
        for citation in block.citations or []:
            url = getattr(citation, "url", None) or getattr(citation, "source", None)
            if url:
                sources.setdefault(url, Source(citation.title or url, url))
    return "".join(parts).strip(), list(sources.values())


class LLM:
    def __init__(self, client: anthropic.AsyncAnthropic, max_tokens: int, max_turns: int):
        self._client = client
        self._max_tokens = max_tokens
        self._max_turns = max_turns

    async def _create(self, name: str, config: ModelConfig, system: str, **params):
        output_config = {"effort": config.effort, **params.pop("output_config", {})}
        if config.model.startswith(FALLBACK_MODELS):
            params |= {"betas": [FALLBACK_BETA], "fallbacks": "default"}
        with span(f"llm.{name}", **{"gen_ai.request.model": config.model}) as current:
            try:
                response = await self._client.beta.messages.create(
                    model=config.model,
                    max_tokens=self._max_tokens,
                    system=[
                        {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}
                    ],
                    output_config=output_config,
                    **params,
                )
            except anthropic.APIStatusError as error:
                logger.error("llm.error", extra={"agent": name, "status": error.status_code})
                raise LLMError(f"API returned {error.status_code}") from error
            except (anthropic.AnthropicError, TypeError) as error:
                # TypeError: the SDK found no credentials to build the request with.
                logger.error("llm.error", extra={"agent": name, "error": type(error).__name__})
                raise LLMError(type(error).__name__) from error
            usage = response.usage
            stats = {
                "gen_ai.response.model": response.model,
                "gen_ai.usage.input_tokens": usage.input_tokens,
                "gen_ai.usage.output_tokens": usage.output_tokens,
                "gen_ai.usage.cache_read_tokens": usage.cache_read_input_tokens or 0,
                "gen_ai.usage.cache_write_tokens": usage.cache_creation_input_tokens or 0,
                "gen_ai.stop_reason": response.stop_reason or "",
            }
            current.set_attributes(stats)
            logger.info("llm.call", extra={"agent": name, **stats})
        if response.stop_reason == "refusal":
            raise LLMRefusal("declined by safety classifier")
        return response

    async def structured[T: BaseModel](
        self, name: str, config: ModelConfig, system: str, prompt: str, schema: type[T]
    ) -> T:
        output_format = {"type": "json_schema", "schema": anthropic.transform_schema(schema)}
        for attempt in (1, 2):
            response = await self._create(
                name,
                config,
                system,
                messages=[{"role": "user", "content": prompt}],
                output_config={"format": output_format},
            )
            if response.stop_reason == "end_turn":
                text = next((b.text for b in reversed(response.content) if b.type == "text"), "")
                try:
                    return schema.model_validate_json(text)
                except ValidationError:
                    pass
            logger.warning(
                "llm.invalid_output",
                extra={"agent": name, "attempt": attempt, "stop_reason": response.stop_reason},
            )
        raise LLMError("no valid structured output")

    async def run_agent(
        self,
        name: str,
        config: ModelConfig,
        system: str,
        content: str | list[dict],
        tools: list[Tool] = (),
        server_tools: list[dict] = (),
    ) -> AgentRun:
        """Call the model until it stops asking for tools."""
        registry = {tool.name: tool for tool in tools}
        definitions = [*(t.definition() for t in tools), *server_tools]
        params = {"tools": definitions} if definitions else {}
        messages: list[dict] = [{"role": "user", "content": content}]
        calls: list[str] = []
        excerpts: list[str] = []
        evidence: list[str] = []
        pages: list[str] = []
        passages: list[str] = []

        for _ in range(self._max_turns):
            response = await self._create(name, config, system, messages=messages, **params)
            calls += [b.name for b in response.content if b.type == "server_tool_use"]
            citations = [c for b in response.content if b.type == "text" for c in b.citations or []]
            excerpts += map(_excerpt, citations)
            passages += [c.cited_text for c in citations if c.type == "char_location"]
            pages += filter(None, map(_opened_page, response.content))
            if response.stop_reason == "end_turn":
                text, sources = _final_text(response.content)
                if not text:
                    raise LLMError("empty answer")
                cited = [p for p in pages if _cited(p, passages)]
                return AgentRun(text, sources, calls, excerpts, evidence, cited)
            if response.stop_reason not in ("tool_use", "pause_turn"):
                raise LLMError(f"stopped early: {response.stop_reason}")

            messages.append({"role": "assistant", "content": response.content})
            if response.stop_reason == "tool_use":
                requested = [b for b in response.content if b.type == "tool_use"]
                calls += [b.name for b in requested]
                results = await asyncio.gather(*(self._run_tool(registry, b) for b in requested))
                for block, result in zip(requested, results, strict=True):
                    evidence += _evidence(block, result)
                    if not result.get("is_error") and registry[block.name].final:
                        return AgentRun("", [], calls, excerpts, evidence)
                messages.append({"role": "user", "content": results})
        raise LLMError(f"no answer after {self._max_turns} turns")

    @staticmethod
    async def _run_tool(registry: dict[str, Tool], block) -> dict:
        result = {"type": "tool_result", "tool_use_id": block.id}
        with span(f"tool.{block.name}") as current:
            try:
                tool = registry[block.name]
                return result | {"content": await tool.handler(tool.args(**block.input))}
            except (KeyError, ValidationError) as error:
                current.set_attribute("error", True)
                return result | {"is_error": True, "content": f"Invalid tool call: {error}"}
            except Exception as error:
                # The model is told the tool failed so it can say so instead of guessing.
                current.record_exception(error)
                current.set_attribute("error", True)
                logger.exception("tool.error", extra={"tool": block.name})
                return result | {
                    "is_error": True,
                    "content": "The tool is unavailable right now. Do not guess its result.",
                }
