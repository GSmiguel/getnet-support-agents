"""Test doubles for the two external dependencies: the Claude API and the embedding model."""

import re
import zlib
from collections.abc import Callable

import numpy as np
from anthropic.types.beta import BetaMessage

from app.agents.prompts import load

PROMPT_OWNER = {
    "router": "router",
    "knowledge": "knowledge",
    "support": "customer_support",
    "escalation": "escalation",
    "personality": "personality",
}


class FakeEmbedder:
    """Bag of hashed words: deterministic and good enough to rank small fixtures."""

    name = "fake"

    def embed(self, texts):
        vectors = []
        for text in texts:
            vector = np.zeros(384)
            for word in re.findall(r"\w+", text.lower()):
                vector[zlib.crc32(word.encode()) % 384] += 1
            vectors.append(vector / (np.linalg.norm(vector) or 1))
        return vectors

    async def embed_query(self, text):
        return self.embed([text])[0]


def message(*content: dict, stop_reason: str = "end_turn") -> BetaMessage:
    return BetaMessage.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "claude-test",
            "content": list(content),
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }
    )


def text(value: str, citations: list[dict] | None = None) -> dict:
    return {"type": "text", "text": value, "citations": citations}


def cite(url: str, title: str = "Page") -> dict:
    return {
        "type": "search_result_location",
        "source": url,
        "title": title,
        "cited_text": "…",
        "search_result_index": 0,
        "start_block_index": 0,
        "end_block_index": 1,
    }


def cite_web(url: str, cited_text: str, title: str = "Page") -> dict:
    return {
        "type": "web_search_result_location",
        "url": url,
        "title": title,
        "cited_text": cited_text,
        "encrypted_index": "x",
    }


def fetched_page(url: str, content: str) -> dict:
    """What the API returns when the model opens a page with web_fetch."""
    source = {"type": "text", "media_type": "text/plain", "data": content}
    document = {"type": "document", "title": "Page", "source": source, "citations": None}
    return {
        "type": "web_fetch_tool_result",
        "tool_use_id": "srvtoolu_fetch",
        "content": {
            "type": "web_fetch_result",
            "url": url,
            "retrieved_at": None,
            "content": document,
        },
    }


def cite_page(cited_text: str, title: str = "Page") -> dict:
    """A citation of a fetched page: the whole passage, with no URL."""
    return {
        "type": "char_location",
        "document_index": 0,
        "document_title": title,
        "file_id": None,
        "start_char_index": 0,
        "end_char_index": len(cited_text),
        "cited_text": cited_text,
    }


def tool_use(name: str, **arguments) -> BetaMessage:
    block = {"type": "tool_use", "id": f"toolu_{name}", "name": name, "input": arguments}
    return message(block, stop_reason="tool_use")


class FakeClaude:
    """Stands in for AsyncAnthropic. Each agent gets a script: a list of replies, or a function.

    Replies are real SDK objects, so the tool loop under test is the production one.
    """

    def __init__(self, **scripts: list | Callable):
        self.scripts = {k: list(v) if isinstance(v, list) else v for k, v in scripts.items()}
        self.calls: list[tuple[str, dict]] = []
        self.beta = self
        self.messages = self

    async def create(self, **request) -> BetaMessage:
        system = request["system"][0]["text"]
        agent = next(owner for file, owner in PROMPT_OWNER.items() if load(file) == system)
        self.calls.append((agent, {**request, "messages": list(request["messages"])}))
        script = self.scripts.get(agent)
        if script is None and agent == "personality":
            return message(text(self._drafts(request)))  # default: leave the draft as is
        if script is None:
            raise AssertionError(f"unexpected call to {agent}")
        reply = script(request) if callable(script) else script.pop(0)
        if hasattr(reply, "__await__"):
            reply = await reply
        if isinstance(reply, Exception):
            raise reply
        return reply

    @staticmethod
    def _drafts(request: dict) -> str:
        drafts = request["messages"][0]["content"].split("<drafts>")[1].split("</drafts>")[0]
        return re.sub(r"^\[\w+, \w+\]$", "", drafts, flags=re.M).strip()

    def requests(self, agent: str) -> list[dict]:
        return [request for name, request in self.calls if name == agent]

    def tool_results(self, agent: str) -> list[dict]:
        last = self.requests(agent)[-1]["messages"]
        return [
            block
            for m in last
            if m["role"] == "user" and isinstance(m["content"], list)
            for block in m["content"]
            if block["type"] == "tool_result"
        ]


def step(agent: str, *, source=None, query=None, after=False) -> dict:
    return {
        "agent": agent,
        "task": f"task for {agent}",
        "knowledge_source": source or ("getnet" if agent == "knowledge" else None),
        "search_query": query,
        "needs_previous_result": after,
    }


def plan(*steps: dict, language: str = "en", safety: str = "ok") -> BetaMessage:
    import json

    return message(text(json.dumps({"language": language, "safety": safety, "steps": steps})))
