class LLMError(Exception):
    """The model could not produce a usable answer (network, limits, malformed output)."""


class LLMRefusal(LLMError):
    """The model's safety layer declined the request."""


class ConversationNotFound(Exception):
    """No conversation with this id belongs to this customer."""


class ConversationExpired(Exception):
    """Too long since the last message for its context to be trusted."""


class TicketNotFound(Exception):
    """No ticket with this protocol."""


class TicketConflict(Exception):
    """The ticket is closed, or another operator has it."""
