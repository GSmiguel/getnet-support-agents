from pydantic import BaseModel, Field

from app.agents.base import Unresolved, task_prompt
from app.agents.contracts import AgentResult, Request, Step
from app.agents.prompts import load
from app.llm.client import LLM, ModelConfig, Tool
from app.rag.chunking import extract_error_codes
from app.rag.retriever import Passage, Retriever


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
        self, llm: LLM, config: ModelConfig, retriever: Retriever, top_k: int, web_max_uses: int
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
        content: list[dict] = []
        calls: list[str] = []
        if step.knowledge_source != "web":
            # First retrieval happens up front, saving a model round trip on most questions.
            codes = extract_error_codes(" ".join([request.message, *(r.text for r in previous)]))
            query = " ".join([step.search_query or step.task, *codes])
            results = await self._search(SearchArgs(query=query))
            if isinstance(results, list):
                content += results
            calls.append(search.name)
        content.append({"type": "text", "text": task_prompt(request, step, previous)})

        run = await self._llm.run_agent(
            "knowledge",
            self._config,
            load("knowledge"),
            content,
            [search, unresolved.tool()],
            [self._web_search],
        )
        return AgentResult(
            "knowledge",
            "unresolved" if unresolved.reason else "answered",
            run.text,
            run.sources,
            calls + run.tool_calls,
        )
