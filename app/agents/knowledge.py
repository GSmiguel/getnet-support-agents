import asyncio
import logging
from dataclasses import replace

from pydantic import BaseModel, Field

from app.agents.base import Unresolved, given, keep_to_sources, rewrite_from, task_prompt
from app.agents.contracts import AgentResult, Request, Step
from app.agents.prompts import load, quoted
from app.errors import LLMError
from app.guardrails.messages import text_for
from app.llm.client import LLM, AgentRun, ModelConfig, Tool, as_text
from app.rag.chunking import extract_error_codes
from app.rag.retriever import Passage, Retriever

logger = logging.getLogger(__name__)

# Opens the pages behind an answer. Direct calls only, as in the search, and never from the
# cache: the figures it checks (rates, forecasts) change during the day.
WEB_FETCH = {
    "type": "web_fetch_20260318",
    "name": "web_fetch",
    "max_uses": 2,
    "max_content_tokens": 8000,
    "use_cache": False,
    "citations": {"enabled": True},
    "allowed_callers": ["direct"],
}


NEXT_FROM_FIRST_SEARCH = 3


class SearchArgs(BaseModel):
    query: str = Field(description="Keywords in Brazilian Portuguese, as in Getnet's own pages.")


def as_search_result(passage: Passage) -> dict:
    """search_result blocks make the API return citations pointing to the page."""
    collected = f"(page collected on {passage.fetched_at:%Y-%m-%d})"
    return {
        "type": "search_result",
        "source": passage.url,
        "title": passage.title,
        "content": [{"type": "text", "text": f"{passage.content}\n{collected}"}],
        "citations": {"enabled": True},
    }


class KnowledgeAgent:
    """RAG over getnet.net, plus web search for general questions."""

    def __init__(
        self,
        llm: LLM,
        config: ModelConfig,
        retriever: Retriever,
        top_k: int,
        web_max_uses: int,
    ):
        self._llm = llm
        self._config = config
        self._retriever = retriever
        self._top_k = top_k
        self._web_search = {
            "type": "web_search_20260318",
            "name": "web_search",
            "max_uses": web_max_uses,
            # Direct calls only: simple lookups do not need the code-execution container.
            "allowed_callers": ["direct"],
            "user_location": {
                "type": "approximate",
                "country": "BR",
                "timezone": "America/Sao_Paulo",
            },
        }

    async def run(self, request: Request, step: Step, previous: list[AgentResult]) -> AgentResult:
        on_web = step.knowledge_source == "web"
        if on_web:
            # The Router wrote a task that stands alone. Earlier replies may hold account data, and
            # what an agent has read can end up in a search query.
            request = replace(request, history=())
        found: list[dict] = []
        queries: list[str] = []

        async def unseen(query: str, limit: int) -> list[dict]:
            passages = await self._retriever.search(query, limit + len(found))
            new = [r for r in map(as_search_result, passages) if r not in found][:limit]
            found.extend(new)
            return new

        async def search(args: SearchArgs) -> str | list[dict]:
            """Only passages not seen yet, so that searching again always goes further. Other words
            can push down a page that just missed the first search, so its next results come too."""
            queries.append(args.query)
            new = await unseen(args.query, self._top_k)
            if len(queries) > 1:
                new += await unseen(queries[0], NEXT_FROM_FIRST_SEARCH)
            return new or "No other results for this query."

        def search_again() -> str | None:
            if on_web or len(queries) > 1:
                return None
            return (
                "Not recorded yet: only one search was made. Call search_knowledge_base with "
                "other words Getnet might use for the same thing. If that does not answer it "
                "either, call report_unresolved again."
            )

        unresolved = Unresolved(search_again)
        tool = Tool(
            "search_knowledge_base",
            "Search Getnet's website: products, fees, receivables, Pix, card machines, error "
            "codes and help articles. Search again with other words if the results are weak.",
            SearchArgs,
            search,
        )
        calls: list[str] = []
        if not on_web:
            # First retrieval happens up front, saving a model round trip on most questions.
            codes = extract_error_codes(" ".join([request.message, *(r.text for r in previous)]))
            await search(SearchArgs(query=" ".join([step.search_query or step.task, *codes])))
            calls.append(tool.name)
        content = [*found, {"type": "text", "text": task_prompt(request, step, previous)}]

        run = await self._llm.run_agent(
            "knowledge",
            self._config,
            load("knowledge"),
            content,
            [tool, unresolved.tool()],
            # Offered only here, so a fact about Getnet cannot come from somebody else's page.
            [self._web_search] if on_web else [],
        )
        calls += run.tool_calls
        if not run.sources and not unresolved.reason:
            run = await self._with_sources(run, found, on_web, request)
            if not run.sources:
                logger.warning("knowledge.no_source")
                nothing = text_for("unconfirmed", request.language)
                return AgentResult("knowledge", "unresolved", nothing, tool_calls=calls)

        # Live figures (rates, temperatures) must be in a passage the model cited. Getnet facts
        # must be in the pages it was given.
        known = [*given(request, previous), *map(as_text, found), *run.evidence, *run.excerpts]
        answer = await keep_to_sources(
            "knowledge",
            run.text,
            known,
            request,
            lambda figures: (
                self._check_pages(run, figures)
                if on_web
                else rewrite_from(
                    self._llm, "knowledge", self._config, "knowledge", run.text, known, figures
                )
            ),
            live=on_web,
        )
        return AgentResult(
            "knowledge",
            "unresolved" if unresolved.reason or not answer else "answered",
            answer or text_for("unconfirmed", request.language),
            run.sources,
            calls,
        )

    async def _with_sources(
        self, run: AgentRun, found: list[dict], on_web: bool, request: Request
    ) -> AgentRun:
        """An answer that cites nothing may have come from memory. The model gets one chance to
        write it again from the passages."""
        if not on_web and not found:
            return run
        where = "a web search result" if on_web else "the search results above"
        prompt = "\n\n".join(
            [
                "This answer cites no source. Write its final version, in the same language, "
                f"citing a passage of {where} for every fact. Leave out what no passage states, "
                "and add no other facts. If nothing is left, say what could not be confirmed.",
                quoted("answer", run.text),
            ]
        )
        try:
            async with asyncio.timeout_at(request.deadline):
                return await self._llm.run_agent(
                    "knowledge",
                    self._config,
                    load("knowledge"),
                    [*found, {"type": "text", "text": prompt}],
                    server_tools=[self._web_search | {"max_uses": 1}] if on_web else [],
                )
        except (LLMError, TimeoutError):
            logger.warning("agent.revision_failed", extra={"agent": "knowledge"})
            return run

    async def _check_pages(self, run: AgentRun, figures: list[str]) -> AgentRun:
        """Search citations stop at 150 characters, which cuts tables short, so the cited pages
        are opened before a figure is given up."""
        prompt = "\n\n".join(
            [
                "Write the final version of this answer, in the same language. These figures are "
                f"not in the passages below, which may be cut short: {', '.join(figures)}. Open "
                "the source pages, the one the figures came from first. Keep a figure only if a "
                "page states it for the same thing, place and date, and cite that passage. "
                "Remove the others and whatever depends on them. Keep what the passages support, "
                "with its date and source name, and add no other facts. If the main figure is "
                "gone, or was calculated, such as a rate turned the other way round, search once "
                "for another source that states it. If there is none, say it could not be "
                "confirmed, without describing pages or attempts.",
                quoted("answer", run.text),
                quoted("cited_passages", "\n".join(run.excerpts) or "none"),
                quoted("source_pages", "\n".join(s.url for s in run.sources)),
            ]
        )
        # A page may refuse to open, so one more search is allowed before giving up.
        tools = [WEB_FETCH, self._web_search | {"max_uses": 1}]
        revised = await self._llm.run_agent(
            "knowledge", self._config, load("knowledge"), prompt, server_tools=tools
        )
        known = {s.url for s in run.sources}
        run.sources += [s for s in revised.sources if s.url not in known]
        return revised
