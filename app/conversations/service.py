from app.conversations.store import Conversation, Conversations
from app.guardrails import pii
from app.guardrails.messages import text_for
from app.orchestrator.service import ChatResult, Orchestrator
from app.tools.handoff import Handoff, HandoffQueue

HISTORY_MESSAGES = 10


class ChatService:
    """Remembers the conversation, and keeps the assistant silent while a human has it."""

    def __init__(
        self, conversations: Conversations, queue: HandoffQueue, orchestrator: Orchestrator
    ):
        self._conversations = conversations
        self._queue = queue
        self._orchestrator = orchestrator

    async def reply(self, conversation: Conversation, message: str) -> ChatResult:
        history = await self._conversations.messages(conversation.id, limit=HISTORY_MESSAGES)
        masked = pii.mask_input(message).text
        await self._conversations.add(conversation.id, "customer", masked)

        if ticket := await self._queue.held_by_human(conversation.id):
            text = text_for("with_human", conversation.language).format(protocol=ticket.protocol)
            handoff = Handoff(**ticket.model_dump(include=set(Handoff.model_fields)))
            return ChatResult(text, "with_human", [], handoff=handoff)

        result = await self._orchestrator.handle(
            message, conversation.user_id, history, conversation.id
        )
        await self._conversations.add(conversation.id, "assistant", result.response)
        if result.language != conversation.language:
            await self._conversations.set_language(conversation.id, result.language)
        return result
