from pydantic import BaseModel, Field

from app.agents.base import Unresolved, given, keep_to_sources, rewrite_from, task_prompt
from app.agents.contracts import AgentResult, Request, Step
from app.agents.prompts import load, quoted
from app.guardrails.messages import text_for
from app.llm.client import LLM, AgentRun, ModelConfig, Tool, as_text
from app.rag.chunking import extract_error_codes
from app.rag.retriever import Passage, Retriever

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
        check_timeout_s: float,
    ):
        self._llm = llm
        self._config = config
        self._retriever = retriever
        self._top_k = top_k
        self._check_timeout_s = check_timeout_s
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

    async def _search(self, args: SearchArgs) -> str | list[dict]:
        passages = await self._retriever.search(args.query, self._top_k)
        return [as_search_result(p) for p in passages] or "No results for this query."

    async def run(self, request: Request, step: Step, previous: list[AgentResult]) -> AgentResult:
        unresolved = Unresolved()
        search = Tool(
            "search_knowledge_base",
            "Search Getnet's website: products, fees, receivables, Pix, card machines, error "
            "codes and help articles. Search again with other words if the results are weak.",
            SearchArgs,
            self._search,
        )
        retrieved: list[dict] = []
        calls: list[str] = []
        if step.knowledge_source != "web":
            # First retrieval happens up front, saving a model round trip on most questions.
            codes = extract_error_codes(" ".join([request.message, *(r.text for r in previous)]))
            query = " ".join([step.search_query or step.task, *codes])
            results = await self._search(SearchArgs(query=query))
            if isinstance(results, list):
                retrieved = results
            calls.append(search.name)
        content = [*retrieved, {"type": "text", "text": task_prompt(request, step, previous)}]

        run = await self._llm.run_agent(
            "knowledge",
            self._config,
            load("knowledge"),
            content,
            [search, unresolved.tool()],
            [self._web_search],
        )
        on_web = step.knowledge_source == "web"
        # Live figures (rates, temperatures) must be in a passage the model cited. Getnet facts
        # must be in the pages it was given.
        known = [*given(request, previous), *map(as_text, retrieved), *run.evidence, *run.excerpts]
        answer = await keep_to_sources(
            "knowledge",
            run.text,
            known,
            request.language,
            lambda figures: (
                self._check_pages(run, figures)
                if on_web
                else rewrite_from(
                    self._llm, "knowledge", self._config, "knowledge", run.text, known, figures
                )
            ),
            self._check_timeout_s,
        )
        return AgentResult(
            "knowledge",
            "unresolved" if unresolved.reason or not answer else "answered",
            answer or text_for("unconfirmed", request.language),
            run.sources,
            calls + run.tool_calls,
        )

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
                "gone, search once for another source that states it. If there is none, say it "
                "could not be confirmed, without describing pages or attempts.",
                quoted("answer", run.text),
                quoted("cited_passages", "\n".join(run.excerpts) or "none"),
                quoted("source_pages", "\n".join(s.url for s in run.sources) or "none"),
            ]
        )
        # A page may refuse to open, so one more search is allowed before giving up.
        tools = [*([WEB_FETCH] if run.sources else []), self._web_search | {"max_uses": 1}]
        revised = await self._llm.run_agent(
            "knowledge", self._config, load("knowledge"), prompt, server_tools=tools
        )
        known = {s.url for s in run.sources}
        run.sources += [s for s in revised.sources if s.url not in known]
        return revised
